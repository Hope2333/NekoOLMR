//! `/GP/` 镜像作用域纯逻辑（P1.3 T1），对齐 `gateway/gp_scope.py` 与
//! `gateway/gateway.py:2390-2409` `_gp_translate`：
//! canonical 解析（`GP/<canon>` 前缀 / 裸名）、GP 与非 GP 所需错误文案、
//! 成员委派（`teams::select_member`）、GP 模型卡与透传卡（成员名不外泄）。
//! 模型卡为 `/GP/v1beta/models` 的 "GP grouped model" 描述提供 `GP/<canon>` 投影。

use crate::teams;
use olmr_registry::Registry;
use serde_json::{json, Value};
use std::collections::HashMap;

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

fn py_int_or_zero(v: Option<&Value>) -> i64 {
    match v {
        Some(Value::Number(n)) => n
            .as_i64()
            .or_else(|| n.as_f64().map(|f| f.trunc() as i64))
            .unwrap_or(0),
        Some(Value::String(s)) => s.trim().parse::<f64>().map(|f| f as i64).unwrap_or(0),
        Some(Value::Bool(b)) => i64::from(*b),
        _ => 0,
    }
}

/// `_canon_of(model)`：返回 `(canonical, 是否带 GP/ 前缀)`。
pub fn canonical_of(model: &str) -> (String, bool) {
    let m = model.trim();
    match m.strip_prefix("GP/") {
        Some(rest) => (rest.trim().to_string(), true),
        None => (m.to_string(), false),
    }
}

/// GP 作用域内把 canonical 解析成团队成员（`gateway/gp_scope.py` `translate`）。
/// 非 GP 裸名原样放行 → `(None, None)`。
pub fn translate(
    reg: &Registry,
    model: Option<&str>,
    ctx_hint: i64,
    health: &HashMap<String, f64>,
    now: f64,
) -> (Option<String>, Option<String>) {
    let Some(model) = model else {
        return (None, None);
    };
    let (canon, prefixed) = canonical_of(model);
    if canon.is_empty() {
        if prefixed {
            return (None, Some(format!("GP 模型不存在: {model}")));
        }
        return (None, None);
    }
    let team = match teams::get_team(reg.data(), &canon) {
        Some(t) if t.get("kind").and_then(|k| k.as_str()) == Some("gp") => t,
        _ => {
            if prefixed {
                return (None, Some(format!("GP 模型不存在: GP/{canon}")));
            }
            return (None, None);
        }
    };
    match teams::select_member(reg, &team, ctx_hint, health, now) {
        Ok(member) => (Some(member), None),
        Err(reason) => (
            None,
            Some(format!("GP 模型 {canon} 无可用成员（{reason}）")),
        ),
    }
}

/// `_gp_translate(model, ctx_hint)`（`gateway/gateway.py:2390-2409`）：
/// 作用域内直接 translate；作用域外仅接受开启 `passthrough` 的 `GP/` 别名。
pub fn gp_translate(
    reg: &Registry,
    model: Option<&str>,
    ctx_hint: i64,
    gp_scope: bool,
    health: &HashMap<String, f64>,
    now: f64,
) -> (Option<String>, Option<String>) {
    if gp_scope {
        return translate(reg, model, ctx_hint, health, now);
    }
    let Some(model) = model else {
        return (None, None);
    };
    if model.starts_with("GP/") {
        let canon = model[3..].trim();
        let team = match teams::get_team(reg.data(), canon) {
            Some(t) if t.get("kind").and_then(|k| k.as_str()) == Some("gp") => t,
            _ => return (None, Some(format!("GP 模型不存在: {model}"))),
        };
        if !truthy(team.get("passthrough")) {
            return (
                None,
                Some(format!("GP 团队 {canon} 未开透传（passthrough=false）")),
            );
        }
        return translate(reg, Some(model), ctx_hint, health, now);
    }
    (None, None)
}

/// team 成员模型名（去重保序，对齐 `gateway/gp_scope.py` `_member_names`）。
fn member_names(team: &Value) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    if let Some(Value::Array(members)) = team.get("members") {
        for raw in members {
            let ref_val = match raw {
                Value::Object(m) => m.get("ref"),
                other => Some(other),
            };
            let r = match ref_val.and_then(|v| v.as_str()) {
                Some(s) if !s.is_empty() => s,
                _ => continue,
            };
            let name = match r.split_once(':') {
                Some((_, rest)) => rest,
                None => r,
            };
            if !name.is_empty() && !out.iter().any(|x| x == name) {
                out.push(name.to_string());
            }
        }
    }
    out
}

/// 单张 GP 卡（`gateway/gp_scope.py` `_card_for`）：成员名不外泄，无 `name` 字段。
fn card_for(canon: &str, team: &Value, models: &serde_json::Map<String, Value>) -> Value {
    let names = member_names(team);
    let mut max_ctx: i64 = 0;
    let mut vision = false;
    for n in &names {
        if let Some(cfg) = models.get(n) {
            let c = py_int_or_zero(cfg.get("ctx"));
            if c > max_ctx {
                max_ctx = c;
            }
            if truthy(cfg.get("mmproj"))
                || cfg.get("kind").and_then(|k| k.as_str()) == Some("vision")
            {
                vision = true;
            }
        }
    }
    let mut caps = vec![json!("completion"), json!("chat")];
    if vision {
        caps.push(json!("vision"));
    }
    json!({
        "id": format!("GP/{canon}"),
        "object": "model",
        "created": 0,
        "owned_by": "neko-olmr/gp",
        "context_length": if max_ctx > 0 { max_ctx } else { 32768 },
        "capabilities": caps,
        "meta": {"kind": "gp", "members": names.len()},
    })
}

/// GP 作用域 `/v1/models` 列表（`gateway/gp_scope.py` `model_cards`）：
/// 每个 `kind=="gp"` 团组一张 canonical 卡，按团组 id 升序。
pub fn model_cards(reg: &Registry) -> Vec<Value> {
    let teams = teams::list_teams(reg.data());
    let models = reg.models();
    let mut out = Vec::new();
    for (tid, team) in &teams {
        if team.get("kind").and_then(|k| k.as_str()) != Some("gp") {
            continue;
        }
        out.push(card_for(tid, team, models));
    }
    out
}

/// 整体面 `/v1/models` 的 GP 透传卡（`gateway/gp_scope.py` `passthrough_alias_cards`）：
/// `kind=="gp"` 且 `passthrough` 为真（升序）。
pub fn passthrough_alias_cards(reg: &Registry) -> Vec<Value> {
    let teams = teams::list_teams(reg.data());
    let models = reg.models();
    let mut out = Vec::new();
    for (tid, team) in &teams {
        if team.get("kind").and_then(|k| k.as_str()) != Some("gp") {
            continue;
        }
        if !truthy(team.get("passthrough")) {
            continue;
        }
        out.push(card_for(tid, team, models));
    }
    out
}

/// 全部 GP canonical 名（`gateway/gp_scope.py` `canonical_names`，升序）。
pub fn canonical_names(reg: &Registry) -> Vec<String> {
    teams::list_teams(reg.data())
        .into_iter()
        .filter(|(_, t)| t.get("kind").and_then(|k| k.as_str()) == Some("gp"))
        .map(|(tid, _)| tid)
        .collect()
}
