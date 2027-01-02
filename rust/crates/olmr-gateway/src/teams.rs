//! 团组解析器纯逻辑（P1.3 T1），对齐 `gateway/teams.py`：
//! 团组默认值/规范化、成员解析（`model:` / `provider:`）、权重 × ctx 打分、
//! `ctx_range` 双控（下界硬回退 / 上界软回退）、健康冷却过滤。
//!
//! 不依赖 axum/reqwest；`select_member` 的冷却只看调用方传入的
//! `health: HashMap<model, 冷却结束 monotonic>`（P1.4 的 limits provider 冷却
//! 由上层另行接入）。

use olmr_registry::Registry;
use serde_json::{Map, Value};
use std::collections::{BTreeMap, HashMap};

/// 打分参照基线（`gateway/teams.py` `_CTX_BASE`）。
pub const CTX_BASE: f64 = 8192.0;
/// `max_chain` 缺省（`gateway/teams.py` `DEFAULT_MAX_CHAIN`）。
pub const DEFAULT_MAX_CHAIN: i64 = 2;

pub const NO_MEMBERS: &str = "no_members";
pub const ALL_FILTERED: &str = "all_filtered";
pub const ALL_COOLING: &str = "all_cooling";

fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64().map(|f| f != 0.0).unwrap_or(true),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// `_r_float(value, default)`：bool/不可转换 → default。
fn r_float(value: Option<&Value>, default: f64) -> f64 {
    match value {
        Some(Value::Number(n)) => n.as_f64().unwrap_or(default),
        Some(Value::String(s)) => s.trim().parse::<f64>().unwrap_or(default),
        _ => default,
    }
}

/// `_r_int(value, default)`：bool/不可转换 → default；数值/整数字符串截断取整。
fn r_int(value: Option<&Value>, default: i64) -> i64 {
    match value {
        Some(Value::Number(n)) => n
            .as_i64()
            .or_else(|| n.as_f64().map(|f| f.trunc() as i64))
            .unwrap_or(default),
        Some(Value::String(s)) => s.trim().parse::<i64>().unwrap_or(default),
        _ => default,
    }
}

/// `normalize_team(raw, team_id)` 对齐 `gateway/teams.py`。
pub fn normalize_team(raw: &Value, team_id: &str) -> Value {
    let mut out: Map<String, Value> = raw.as_object().cloned().unwrap_or_default();

    let kind = match out.get("kind").and_then(|v| v.as_str()) {
        Some(s) if !s.is_empty() => s.to_string(),
        _ => "policy".to_string(),
    };
    out.insert("kind".to_string(), Value::String(kind.clone()));
    if !truthy(out.get("id")) {
        out.insert("id".to_string(), Value::String(team_id.to_string()));
    }
    if !truthy(out.get("name")) {
        out.insert("name".to_string(), Value::String(team_id.to_string()));
    }
    if !out.contains_key("passthrough") {
        out.insert("passthrough".to_string(), Value::Bool(kind != "gp"));
    }
    let max_chain = out
        .get("max_chain")
        .and_then(valid_chain)
        .or_else(|| {
            out.get("retry")
                .and_then(|r| r.get("max_chain"))
                .and_then(valid_chain)
        })
        .unwrap_or(DEFAULT_MAX_CHAIN);
    out.insert("max_chain".to_string(), Value::Number(max_chain.into()));
    if !matches!(out.get("members"), Some(Value::Array(_))) {
        out.insert("members".to_string(), Value::Array(Vec::new()));
    }
    Value::Object(out)
}

/// `max_chain` 合法性：非 bool 的整数且 >= 1（Python `_max_chain`）。
fn valid_chain(v: &Value) -> Option<i64> {
    match v {
        Value::Number(n) => n.as_i64().filter(|i| *i >= 1),
        _ => None,
    }
}

/// 取一个团组（规范化后）；非对象团组或缺失 → None。
pub fn get_team(reg_data: &Value, team_id: &str) -> Option<Value> {
    let teams = reg_data.get("teams")?.as_object()?;
    let raw = teams.get(team_id)?;
    if !raw.is_object() {
        return None;
    }
    Some(normalize_team(raw, team_id))
}

/// 全部团组（按 id 升序）。
pub fn list_teams(reg_data: &Value) -> BTreeMap<String, Value> {
    let mut out = BTreeMap::new();
    if let Some(teams) = reg_data.get("teams").and_then(|v| v.as_object()) {
        for (tid, raw) in teams {
            if raw.is_object() {
                out.insert(tid.clone(), normalize_team(raw, tid));
            }
        }
    }
    out
}

/// 规范化成员（`gateway/teams.py` `_parse_member`）。
#[derive(Debug, Clone, PartialEq)]
pub struct Member {
    pub ref_: String,
    pub weight: f64,
    pub min_ctx: i64,
    pub ctx_pref: f64,
}

pub fn parse_member(raw: &Value) -> Option<Member> {
    let fields: &Map<String, Value> = match raw {
        Value::String(s) => {
            if s.is_empty() {
                return None;
            }
            return Some(Member {
                ref_: s.clone(),
                weight: 1.0,
                min_ctx: 0,
                ctx_pref: 0.0,
            });
        }
        Value::Object(o) => o,
        _ => return None,
    };
    let ref_ = match fields.get("ref") {
        Some(Value::String(s)) if !s.is_empty() => s.clone(),
        _ => return None,
    };
    Some(Member {
        ref_,
        weight: r_float(fields.get("weight"), 1.0),
        min_ctx: r_int(fields.get("min_ctx"), 0).max(0),
        ctx_pref: r_float(fields.get("ctx_pref"), 0.0),
    })
}

fn cfg_of_model(reg: &Registry, name: &str) -> Option<Value> {
    reg.resolve_model(name)
        .ok()
        .or_else(|| reg.models().get(name).cloned())
}

fn provider_of_model(reg: &Registry, name: &str) -> Option<String> {
    let providers = reg.data().get("providers")?.as_object()?;
    for (pid, provider) in providers {
        if provider
            .get("models")
            .and_then(|v| v.as_object())
            .map(|m| m.contains_key(name))
            .unwrap_or(false)
        {
            return Some(pid.clone());
        }
    }
    None
}

/// 成员解析结果 `(model, provider, ctx)`。
fn resolve_member(reg: &Registry, member: &Member) -> Option<(String, Option<String>, i64)> {
    let (kind, name) = member.ref_.split_once(':')?;
    if name.is_empty() {
        return None;
    }
    if kind == "model" {
        let cfg = cfg_of_model(reg, name)?;
        return Some((
            name.to_string(),
            provider_of_model(reg, name),
            r_int(cfg.get("ctx"), 0),
        ));
    }
    if kind == "provider" {
        let providers = reg.data().get("providers")?.as_object()?;
        let provider = providers.get(name)?;
        if !provider.is_object() {
            return None;
        }
        let model = provider.get("default_model").and_then(|v| v.as_str())?;
        if model.is_empty() {
            return None;
        }
        let children = provider.get("models").and_then(|v| v.as_object())?;
        if !children.contains_key(model) {
            return None;
        }
        let cfg = cfg_of_model(reg, model)?;
        return Some((
            model.to_string(),
            Some(name.to_string()),
            r_int(cfg.get("ctx"), 0),
        ));
    }
    None
}

/// 权重 × ctx 双控打分（`gateway/teams.py` `_score`）。
/// `ctx <= 0` → 0；`ctx <= 8192` 无增益；`ctx > 8192` → `weight*(1 + ctx_pref/100*log2(ctx/8192))`。
pub fn score(weight: f64, ctx_pref: f64, ctx: i64) -> f64 {
    if ctx <= 0 {
        return 0.0;
    }
    let boost = if (ctx as f64) > CTX_BASE {
        ((ctx as f64) / CTX_BASE).log2()
    } else {
        0.0
    };
    weight * (1.0 + ctx_pref / 100.0 * boost)
}

/// 团队上下文区间 `(lo, hi)`；`hi == 0` 表示无上界。
pub fn ctx_range_of(team: &Value) -> (i64, i64) {
    let raw = match team.get("ctx_range").and_then(|v| v.as_array()) {
        Some(a) if a.len() == 2 => a,
        _ => return (0, 0),
    };
    let mut lo = r_int(raw.first(), 0).max(0);
    let mut hi = r_int(raw.get(1), 0).max(0);
    if hi != 0 && hi < lo {
        std::mem::swap(&mut lo, &mut hi);
    }
    (lo, hi)
}

fn cooling(model: &str, health: &HashMap<String, f64>, now: f64) -> bool {
    match health.get(model) {
        Some(deadline) => now < *deadline,
        None => false,
    }
}

/// 选出一个成员（返回成员 model 名）；失败返回 reason ∈ {NO_MEMBERS, ALL_FILTERED, ALL_COOLING}。
///
/// 流程对齐 `gateway/teams.py` `select_member`：ctx 过滤 → 打分 →
/// `ctx_range`（下界硬约束但清空时回退；上界软约束）→ 冷却过滤 → 取 `(-score, ref)` 最小。
pub fn select_member(
    reg: &Registry,
    team: &Value,
    ctx_hint: i64,
    health: &HashMap<String, f64>,
    now: f64,
) -> Result<String, &'static str> {
    let raw_members = match team.get("members").and_then(|v| v.as_array()) {
        Some(m) if !m.is_empty() => m,
        _ => return Err(NO_MEMBERS),
    };

    let required_hint = ctx_hint.max(0);
    let (range_lo, range_hi) = ctx_range_of(team);
    let mut parsed: Vec<(String, String, i64, f64)> = Vec::new();
    let mut pre_range: Vec<(String, String, i64, f64)> = Vec::new();
    let mut any_ctx_ok = false;
    for raw in raw_members {
        let Some(member) = parse_member(raw) else {
            continue;
        };
        let Some((model, _provider, ctx)) = resolve_member(reg, &member) else {
            continue;
        };
        if ctx < required_hint.max(member.min_ctx) {
            continue;
        }
        any_ctx_ok = true;
        let entry = (
            member.ref_.clone(),
            model,
            ctx,
            score(member.weight, member.ctx_pref, ctx),
        );
        pre_range.push(entry.clone());
        if range_lo != 0 && ctx < range_lo {
            continue;
        }
        parsed.push(entry);
    }

    if parsed.is_empty() && !pre_range.is_empty() {
        parsed = pre_range;
    }

    let in_range: Vec<(String, String, i64, f64)> = parsed
        .iter()
        .filter(|(_, _, ctx, _)| range_hi == 0 || *ctx <= range_hi)
        .cloned()
        .collect();
    let pool = if in_range.is_empty() { &parsed } else { &in_range };

    let candidates: Vec<&(String, String, i64, f64)> = pool
        .iter()
        .filter(|(_, model, _, _)| !cooling(model, health, now))
        .collect();

    if any_ctx_ok && candidates.is_empty() {
        return Err(ALL_COOLING);
    }
    if candidates.is_empty() {
        return Err(ALL_FILTERED);
    }
    // Python min(key=(-score, ref))：score 大者优先；同分 ref 字典序小者优先。
    let mut best = candidates[0];
    for cand in &candidates[1..] {
        let better = match cand.3.partial_cmp(&best.3) {
            Some(std::cmp::Ordering::Greater) => true,
            Some(std::cmp::Ordering::Equal) => cand.0 < best.0,
            _ => false,
        };
        if better {
            best = cand;
        }
    }
    Ok(best.1.clone())
}
