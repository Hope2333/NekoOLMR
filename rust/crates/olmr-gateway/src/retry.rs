//! 重试循环接线（P1.4 T3）：策略裁决 / 换后端 / 冷却 / 413 / transport retry /
//! 本地桶（与 `gateway/gateway.py` 的 `_post_json_with_retry` / `_open_stream_with_retry`
//! 对齐）。
//!
//! 关键语义：
//! - `retry.max` 来自 `PolicyEngine`（`retry` 合并全局 `policy_global.retry` + provider
//!   `retry`；`ignore_retry_after` / `no_cooldown` 同层合并）。
//! - 429/5xx 绝不透传：终态一律 503 `neko.upstream_error`（`attempts = attempt + 1`）。
//! - 429 触发冷却（`no_cooldown=true` 时跳过）。
//! - 413 逐级压缩 payload；耗尽后非 pinned 且 `chain < max_chain` 换后端，
//!   否则 503 `class="payload_too_large"`。
//! - transport 仅连接级错误可重试（`transport_retryable`），读超时永不重试。
//! - 本地桶（`limits`）任一非 0 → `try_acquire`；拒绝 → 429 `neko.local_rate_limit`。

use crate::errors;
use crate::limits::{Bucket, Lease, LimitManager};
use crate::policy::{Action, PolicyEngine};
use crate::proxy::{self, ProxyPlan};
use crate::upstream::{self, Route, UpstreamError};
use crate::AppState;
use axum::body::Body;
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::Response;
use olmr_registry::{alias_entries, Registry};
use serde_json::{json, Map, Value};
use std::collections::{HashMap, HashSet, VecDeque};
use std::future::Future;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};
use tokio::time::sleep;

/// 413 压缩重试级数（`GATEWAY_413_LEVELS` 缺省 2，clamp 0..3）。
pub const PAYLOAD_413_LEVELS: u32 = 2;

/// 降级：只连接级错误可重试；`n <= 3` 且 `wall_s < 20.0`（对齐 Python
/// `_TRANSPORT_RETRY_MAX = 3`、`_TRANSPORT_RETRY_WALL_S = 20.0`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UpstreamErrorKind {
    Connect,
    Read,
    Other,
}

/// `UpstreamError` → 分类（`transport_retryable` 输入）。
pub fn error_kind(err: &UpstreamError) -> UpstreamErrorKind {
    match err {
        UpstreamError::Connect { .. } => UpstreamErrorKind::Connect,
        UpstreamError::Read { .. } => UpstreamErrorKind::Read,
        _ => UpstreamErrorKind::Other,
    }
}

/// 传输层可重试判定（仅 `Connect`，`n <= 3`，`wall_s < 20.0`；`Read` 永假）。
pub fn transport_retryable(kind: &UpstreamErrorKind, n: u32, wall_s: f64) -> bool {
    matches!(kind, UpstreamErrorKind::Connect) && n <= 3 && wall_s < 20.0
}

/// 单调时钟（秒）。
static MONO_ORIGIN: std::sync::OnceLock<Instant> = std::sync::OnceLock::new();

pub fn now_mono() -> f64 {
    MONO_ORIGIN
        .get_or_init(Instant::now)
        .elapsed()
        .as_secs_f64()
}

/// 把成功轮次耗时（ms）写入 `latency_ring`（供 adaptive 对冲估算 p50；保留 200 条）。
fn record_latency(state: &AppState, t0: f64) {
    let ms = (now_mono() - t0) * 1000.0;
    if ms.is_finite() && ms > 0.0 {
        let mut ring = lock(&state.policy_state.latency_ring);
        ring.push_back(ms);
        while ring.len() > 200 {
            ring.pop_front();
        }
    }
}

pub fn retry_base_seconds() -> f64 {
    std::env::var("GATEWAY_RETRY_BASE")
        .ok()
        .and_then(|s| s.trim().parse::<f64>().ok())
        .filter(|v| v.is_finite() && *v > 0.0)
        .unwrap_or(1.0)
}

pub fn retry_cap_seconds() -> f64 {
    std::env::var("GATEWAY_RETRY_CAP")
        .ok()
        .and_then(|s| s.trim().parse::<f64>().ok())
        .filter(|v| v.is_finite() && *v > 0.0)
        .unwrap_or(30.0)
}

/// `min(RETRY_BASE_SECONDS * 2^attempt, RETRY_CAP_SECONDS)`。
pub fn retry_delay(attempt: u32) -> f64 {
    let base = retry_base_seconds();
    let cap = retry_cap_seconds();
    (base * 2f64.powi(attempt.min(63) as i32)).min(cap)
}

/// 冷却秒数：`Retry-After` 可解析 → `max(0.5, v)`；否则 `min(retry_delay(attempt)*2, 60.0)`。
pub fn cooldown_seconds(retry_after_s: Option<f64>, attempt: u32) -> f64 {
    match retry_after_s {
        Some(v) if v.is_finite() => v.max(0.5),
        _ => (retry_delay(attempt) * 2.0).min(60.0),
    }
}

/// `GATEWAY_413_LEVELS` 缺省 2、clamp 0..3。
pub fn payload_413_levels() -> u32 {
    std::env::var("GATEWAY_413_LEVELS")
        .ok()
        .and_then(|s| {
            let t = s.trim();
            if t.is_empty() {
                None
            } else {
                t.parse::<i64>().ok()
            }
        })
        .map(|v| v.clamp(0, 3) as u32)
        .unwrap_or(PAYLOAD_413_LEVELS)
}

/// 共享策略状态（冷却 / 黑名单 / 通知 / 延迟环形缓冲 / 限流命中计数）。
pub struct PolicyState {
    pub cooldown_until: Mutex<HashMap<String, f64>>,
    pub blacklist: Mutex<HashMap<(String, String), Instant>>,
    pub notifications: Mutex<Vec<Value>>,
    pub latency_ring: Mutex<VecDeque<f64>>,
    pub rate_limit_hits: AtomicU64,
    /// 对冲发射总路数（内部计数，不暴露 API；P1.5 接 metrics）。
    pub hedge_launches: AtomicU64,
    /// 对冲胜出次数（内部计数）。
    pub hedge_wins: AtomicU64,
}

impl PolicyState {
    pub fn new() -> Self {
        Self {
            cooldown_until: Mutex::new(HashMap::new()),
            blacklist: Mutex::new(HashMap::new()),
            notifications: Mutex::new(Vec::new()),
            latency_ring: Mutex::new(VecDeque::new()),
            rate_limit_hits: AtomicU64::new(0),
            hedge_launches: AtomicU64::new(0),
            hedge_wins: AtomicU64::new(0),
        }
    }
}

impl Default for PolicyState {
    fn default() -> Self {
        Self::new()
    }
}

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().map(|x| x != 0.0).unwrap_or(true),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

fn py_int(v: &Value) -> Option<i64> {
    match v {
        Value::Bool(b) => Some(if *b { 1 } else { 0 }),
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                Some(i)
            } else if let Some(u) = n.as_u64() {
                i64::try_from(u).ok()
            } else {
                n.as_f64().filter(|f| f.is_finite()).map(|f| f.trunc() as i64)
            }
        }
        Value::String(s) => s.trim().parse::<i64>().ok(),
        _ => None,
    }
}

fn py_float(v: &Value) -> Option<f64> {
    match v {
        Value::Bool(b) => Some(if *b { 1.0 } else { 0.0 }),
        Value::Number(n) => n.as_f64().filter(|f| f.is_finite()),
        Value::String(s) => s.trim().parse::<f64>().ok().filter(|f| f.is_finite()),
        _ => None,
    }
}

/// 合并 `policy_global.retry` 与 provider `retry`：标量 provider 优先，`on` 按类整表替换。
pub fn retry_cfg(cfg: &Value, policy_global: &Value) -> Value {
    let g = policy_global.get("retry").and_then(|v| v.as_object());
    let p = cfg.get("retry").and_then(|v| v.as_object());
    let mut merged = Map::new();
    if let Some(g) = g {
        for (k, v) in g {
            if k != "on" {
                merged.insert(k.clone(), v.clone());
            }
        }
    }
    if let Some(p) = p {
        for (k, v) in p {
            if k != "on" {
                merged.insert(k.clone(), v.clone());
            }
        }
    }
    let mut on = Map::new();
    if let Some(g) = g {
        if let Some(go) = g.get("on").and_then(|v| v.as_object()) {
            for (k, v) in go {
                if let Some(a) = v.as_array() {
                    on.insert(k.clone(), Value::Array(a.clone()));
                }
            }
        }
    }
    if let Some(p) = p {
        if let Some(po) = p.get("on").and_then(|v| v.as_object()) {
            for (k, v) in po {
                if let Some(a) = v.as_array() {
                    on.insert(k.clone(), Value::Array(a.clone()));
                }
            }
        }
    }
    if !on.is_empty() {
        merged.insert("on".to_string(), Value::Object(on));
    }
    Value::Object(merged)
}

/// `limits` 配置：`cfg.limits` 否则 `policy_global.limits`，缺省 0（`(rpm, tpm, concurrency)`）。
pub fn limits_cfg(cfg: &Value, policy_global: &Value) -> (u32, u32, u32) {
    let src = match cfg.get("limits") {
        Some(v) if truthy(v) => v,
        _ => match policy_global.get("limits") {
            Some(v) if truthy(v) => v,
            _ => return (0, 0, 0),
        },
    };
    let get = |key: &str| -> u32 {
        src.get(key)
            .filter(|v| !v.is_null())
            .and_then(py_int)
            .filter(|v| *v > 0)
            .map(|v| v.min(u32::MAX as i64) as u32)
            .unwrap_or(0)
    };
    (get("rpm"), get("tpm"), get("concurrency"))
}

/// 重试预算（`retry.budget`）。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Budget {
    pub max_wall_s: f64,
    pub max_waves: u32,
    pub max_parallel: u32,
}

/// 读 `retry.budget`：`max_wall_s`/`max_waves` 缺省 0（不限），`max_parallel` 缺省 3。
/// `max_wall_s` 接受小数秒（亚秒级预算配置/测试；整数语义与 Python 一致）。
pub fn retry_budget(cfg: &Value) -> Budget {
    let b = cfg.get("retry").and_then(|r| r.get("budget"));
    let get_int = |key: &str, default: i64| -> i64 {
        let v = b.and_then(|o| o.get(key));
        let raw = match v {
            Some(val) if truthy(val) => py_int(val).unwrap_or(0),
            _ => 0,
        };
        if raw > 0 {
            raw
        } else {
            default
        }
    };
    let wall_raw = match b.and_then(|o| o.get("max_wall_s")) {
        Some(val) if truthy(val) => py_float(val).unwrap_or(0.0),
        _ => 0.0,
    };
    let max_wall_s = if wall_raw > 0.0 && wall_raw.is_finite() {
        wall_raw
    } else {
        0.0
    };
    Budget {
        max_wall_s,
        max_waves: get_int("max_waves", 0).min(u32::MAX as i64) as u32,
        max_parallel: get_int("max_parallel", 3) as u32,
    }
}

/// 波次预算规划（对齐 `gateway/gateway.py:2933` `_plan_retry`）：
/// `waves += 1`；`wall_s = now - t0`；`exhausted`；`hedge=true` 时
/// `hn/hdelay` 由 `hedge::hedge_plan` 给出，`hedge=false` 时 `hn=0`（不做对冲）。
pub fn plan_retry(
    cfg: &Value,
    state: &PolicyState,
    waves: &mut u32,
    t0: f64,
    hedge: bool,
) -> (Budget, u32, f64, bool, u32, f64) {
    let budget = retry_budget(cfg);
    *waves += 1;
    let wall_s = now_mono() - t0;
    let exhausted = (budget.max_wall_s > 0.0 && wall_s > budget.max_wall_s)
        || (budget.max_waves > 0 && *waves > budget.max_waves);
    let (hn, hdelay) = if hedge {
        let (hn, hdelay, _cap) = crate::hedge::hedge_plan(cfg, state);
        (hn, hdelay)
    } else {
        (0u32, 0.0)
    };
    (budget, *waves, wall_s, exhausted, hn, hdelay)
}

/// 413 剥离：移除 `tools` / `tool_choice` / `response_format`；有改动返回 true。
pub fn strip_retry_payload(payload: &mut Value) -> bool {
    let Some(obj) = payload.as_object_mut() else {
        return false;
    };
    let mut changed = false;
    for key in ["tools", "tool_choice", "response_format"] {
        if obj.remove(key).is_some() {
            changed = true;
        }
    }
    changed
}

fn json_len(v: &Value) -> usize {
    serde_json::to_string(v).map(|s| s.len()).unwrap_or(0)
}

/// 逐级压缩 payload（对齐 `gateway/gateway.py:2096` `_shrink_payload`）：
/// - `max_tokens`/`max_completion_tokens`/`max_output_tokens` 整数超 cap → 截到 cap
///   （cap：level1=1024, level2=512, 其它=256）；
/// - `messages`/`contents`/`input` 数组长度 >2 → 保留 system/developer + 按 ratio
///   （level1=0.6, level2=0.3, 其它=0）逆序保留尾部消息，尾部非 user 弹出 / 为空则取最后
///   一条 user。
pub fn shrink_payload(payload: &mut Value, level: u32) {
    let Some(p) = payload.as_object_mut() else {
        return;
    };
    let cap: i64 = match level {
        1 => 1024,
        2 => 512,
        _ => 256,
    };
    for key in ["max_tokens", "max_completion_tokens", "max_output_tokens"] {
        if let Some(v) = p.get_mut(key) {
            if let Some(i) = py_int(v) {
                if v.is_number() && i > cap {
                    *v = json!(cap);
                }
            }
        }
    }
    let ratio: f64 = match level {
        1 => 0.6,
        2 => 0.3,
        _ => 0.0,
    };
    let is_role = |m: &Value, roles: &[&str]| -> bool {
        m.as_object()
            .and_then(|o| o.get("role"))
            .and_then(|r| r.as_str())
            .map(|r| roles.contains(&r))
            .unwrap_or(false)
    };
    for key in ["messages", "contents", "input"] {
        let Some(Value::Array(arr)) = p.get(key) else {
            continue;
        };
        if arr.len() <= 2 {
            continue;
        }
        let sys: Vec<Value> = arr
            .iter()
            .filter(|m| is_role(m, &["system", "developer"]))
            .cloned()
            .collect();
        let rest: Vec<Value> = arr
            .iter()
            .filter(|m| !is_role(m, &["system", "developer"]))
            .cloned()
            .collect();
        let total: usize = rest.iter().map(json_len).sum::<usize>().max(1);
        let budget = total as f64 * ratio;
        let mut keep: Vec<Value> = Vec::new();
        let mut acc = 0usize;
        for m in rest.iter().rev() {
            let sz = json_len(m);
            if !keep.is_empty() && (acc + sz) as f64 > budget {
                break;
            }
            keep.push(m.clone());
            acc += sz;
        }
        keep.reverse();
        while let Some(last) = keep.last() {
            if is_role(last, &["user"]) {
                break;
            }
            if last.is_object() {
                keep.pop();
            } else {
                break;
            }
        }
        if keep.is_empty() {
            if let Some(last_user) = rest.iter().rev().find(|m| is_role(m, &["user"])) {
                keep.push(last_user.clone());
            }
        }
        let mut out = sys;
        out.extend(keep);
        p.insert(key.to_string(), Value::Array(out));
    }
}

/// 从响应体提取 usage tokens（`usage.total_tokens` 真值 → 否则 `prompt + completion`）。
pub fn usage_tokens_from_body(raw: &[u8]) -> u64 {
    let Ok(v) = serde_json::from_slice::<Value>(raw) else {
        return 0;
    };
    usage_tokens_from_value(&v)
}

fn val_u64(v: &Value) -> u64 {
    match v {
        Value::Number(n) => n
            .as_u64()
            .or_else(|| n.as_f64().filter(|f| f.is_finite()).map(|f| f.max(0.0) as u64))
            .unwrap_or(0),
        Value::String(s) => s.trim().parse::<u64>().unwrap_or(0),
        Value::Bool(b) => *b as u64,
        _ => 0,
    }
}

pub fn usage_tokens_from_value(v: &Value) -> u64 {
    let Some(usage) = v.get("usage") else {
        return 0;
    };
    let total = usage.get("total_tokens").map(val_u64).unwrap_or(0);
    if total > 0 {
        return total;
    }
    let prompt = usage.get("prompt_tokens").map(val_u64).unwrap_or(0);
    let completion = usage.get("completion_tokens").map(val_u64).unwrap_or(0);
    prompt + completion
}

/// payload 估算 token（对齐 `gateway/gateway.py:3657` `_est_tokens` 启发式部分）。
pub fn est_tokens(body: &Value) -> u64 {
    fn is_data_url(s: &str) -> bool {
        s.starts_with("data:image/")
    }
    fn add_blocks(v: &Value, depth: usize, pieces: &mut Vec<String>) {
        if depth > 6 || v.is_null() {
            return;
        }
        match v {
            Value::String(s) => {
                if !s.is_empty() && !is_data_url(s) {
                    pieces.push(s.clone());
                }
            }
            Value::Array(a) => {
                for x in a {
                    add_blocks(x, depth + 1, pieces);
                }
            }
            Value::Object(o) => {
                for k in [
                    "text",
                    "content",
                    "input_text",
                    "output_text",
                    "output",
                    "arguments",
                ] {
                    if let Some(vv) = o.get(k) {
                        if matches!(vv, Value::String(_) | Value::Array(_) | Value::Object(_)) {
                            add_blocks(vv, depth + 1, pieces);
                        }
                    }
                }
                if let Some(vv) = o.get("parts") {
                    if vv.is_array() {
                        add_blocks(vv, depth + 1, pieces);
                    }
                }
                if let Some(vv) = o.get("input") {
                    match vv {
                        Value::String(s) => {
                            if !s.is_empty() && !is_data_url(s) {
                                pieces.push(s.clone());
                            }
                        }
                        Value::Array(_) | Value::Object(_) => {
                            pieces.push(serde_json::to_string(vv).unwrap_or_default());
                        }
                        _ => {}
                    }
                }
            }
            _ => {}
        }
    }
    let mut pieces: Vec<String> = Vec::new();
    if let Some(Value::Array(msgs)) = body.get("messages") {
        for m in msgs {
            let Some(o) = m.as_object() else { continue };
            add_blocks(o.get("content").unwrap_or(&Value::Null), 0, &mut pieces);
            if let Some(Value::Array(tcs)) = o.get("tool_calls") {
                for tc in tcs {
                    let Some(tco) = tc.as_object() else { continue };
                    if let Some(fn_obj) = tco.get("function").and_then(|f| f.as_object()) {
                        if let Some(name) = fn_obj.get("name") {
                            add_blocks(name, 0, &mut pieces);
                        }
                        if let Some(args) = fn_obj.get("arguments") {
                            match args {
                                Value::String(s) => {
                                    if !s.is_empty() && !is_data_url(s) {
                                        pieces.push(s.clone());
                                    }
                                }
                                Value::Null => {}
                                other => pieces.push(serde_json::to_string(other).unwrap_or_default()),
                            }
                        }
                    }
                }
            }
            if let Some(rc) = o.get("reasoning_content") {
                add_blocks(rc, 0, &mut pieces);
            }
        }
    }
    for key in [
        "prompt",
        "input",
        "system",
        "instructions",
        "systemInstruction",
        "contents",
    ] {
        if let Some(v) = body.get(key) {
            add_blocks(v, 0, &mut pieces);
        }
    }
    if let Some(tl) = body.get("tools").or_else(|| body.get("functions")) {
        if truthy(tl) {
            pieces.push(serde_json::to_string(tl).unwrap_or_default());
        }
    }
    if pieces.is_empty() {
        return 0;
    }
    let text = pieces.join("\n");
    let ascii_n = text.chars().filter(|c| c.is_ascii()).count();
    let total = text.chars().count();
    let other_n = total - ascii_n;
    (ascii_n / 4 + other_n / 2) as u64
}

fn account_label(cfg: &Value) -> String {
    if let Some(a) = cfg.get("account").filter(|v| truthy(v)) {
        return match a {
            Value::String(s) => s.clone(),
            Value::Bool(b) => (if *b { "True" } else { "False" }).to_string(),
            Value::Number(n) => n.to_string(),
            other => other.to_string(),
        };
    }
    String::new()
}

fn is_online_cfg(cfg: &Value) -> bool {
    cfg.get("backend").and_then(|b| b.as_str()) == Some("online")
}

/// `GATEWAY_FAILOVER`（缺省开启；`0`/`false`/`no` 关闭）。
pub fn failover_enabled() -> bool {
    let raw = std::env::var("GATEWAY_FAILOVER").unwrap_or_else(|_| "1".to_string());
    !matches!(raw.as_str(), "0" | "false" | "no")
}

fn max_chain(cfg: &Value) -> i64 {
    match cfg.get("max_chain") {
        Some(v) if truthy(v) => py_int(v).unwrap_or(2),
        _ => 2,
    }
}

fn cfg_backoff_cap_ms(retry: &Value) -> Option<f64> {
    retry
        .get("backoff_cap_ms")
        .filter(|v| truthy(v))
        .and_then(py_float)
        .filter(|v| *v > 0.0)
}

/// 解析 `raw_model` 命中的 registry 模型键（不含未知模型回落）：精确键 / alias /
/// 在线 provider `model_prefix`。未命中 → `None`（对齐 Python `resolve()` 返回 None）。
pub fn resolved_model_name(reg: &Registry, raw_model: &str) -> Option<String> {
    let models = reg.models();
    let raw_trimmed = raw_model.trim();
    let low = raw_trimmed.to_lowercase();
    if raw_trimmed.is_empty() {
        return reg.default_model().map(str::to_string);
    }
    if models.contains_key(raw_trimmed) {
        return Some(raw_trimmed.to_string());
    }
    if let Some(key) = models.iter().find_map(|(key, cfg)| {
        alias_entries(cfg)
            .iter()
            .any(|a| a.id.to_lowercase() == low)
            .then(|| key.clone())
    }) {
        return Some(key);
    }
    models.iter().find_map(|(key, cfg)| {
        if !is_online_cfg(cfg) {
            return None;
        }
        let prefixes = cfg.get("model_prefix")?.as_array()?;
        prefixes
            .iter()
            .any(|p| match p {
                Value::String(s) => low.starts_with(&s.to_lowercase()),
                other => low.starts_with(&other.to_string().to_lowercase()),
            })
            .then(|| key.clone())
    })
}

/// 被 registry（精确键/别名/前缀）钉死在 `name` 上（对齐 Python `_pinned_model`）。
pub fn is_pinned_model(reg: &Registry, raw_model: &str, name: &str) -> bool {
    resolved_model_name(reg, raw_model).as_deref() == Some(name)
}

/// 冷却中（`now < cooldown_until[name]`）或 LimitManager 冷却中。
fn cooling(state: &AppState, name: &str, now: f64) -> bool {
    let cut = lock(&state.policy_state.cooldown_until).get(name).copied();
    let in_map = cut.map(|d| now < d).unwrap_or(false);
    in_map || state.limits.in_cooldown(name)
}

fn is_blacklisted(state: &AppState, raw_model: &str, name: &str) -> bool {
    let key = (raw_model.trim().to_lowercase(), name.to_string());
    let hit = lock(&state.policy_state.blacklist).get(&key).copied();
    hit.map(|t| t.elapsed().as_secs_f64() <= 600.0).unwrap_or(false)
}

/// 选下一个在线后端（对齐 Python `route()` / `_pick_online_backend`）：
/// 候选顺序 = 在线模型插入序；黑名单 `(model, backend)` 移到末尾；
/// 第一轮跳过 `attempted` 且跳过冷却中；第二轮只跳过 `attempted`；
/// 全被排除时回落首个在线模型（对齐 `_online_fallback_name`，由 `chain` cap 兜底）。
pub fn pick_online_route(
    reg: &Registry,
    raw_model: &str,
    attempted: &HashSet<String>,
    state: &AppState,
) -> Option<Route> {
    let models = reg.models();
    let now = now_mono();
    let mut ordered: Vec<(&String, &Value)> = Vec::new();
    let mut blacklisted: Vec<(&String, &Value)> = Vec::new();
    for (name, cfg) in models.iter() {
        if !is_online_cfg(cfg) {
            continue;
        }
        if is_blacklisted(state, raw_model, name) {
            blacklisted.push((name, cfg));
        } else {
            ordered.push((name, cfg));
        }
    }
    ordered.extend(blacklisted);
    let pick = ordered
        .iter()
        .find(|(name, _)| !attempted.contains(*name) && !cooling(state, name, now))
        .or_else(|| ordered.iter().find(|(name, _)| !attempted.contains(*name)));
    let (name, cfg) = match pick {
        Some((n, c)) => (*n, *c),
        None => {
            // 全被排除：回落首个在线模型（与 resolve_route 未知模型回落一致）。
            let first = models.iter().find(|(_, cfg)| is_online_cfg(cfg))?;
            (first.0, first.1)
        }
    };
    Some(Route {
        name: name.clone(),
        cfg: cfg.clone(),
        upstream: raw_model.to_string(),
    })
}

fn plan_for_route(
    route: &Route,
    global_mode: &str,
    fallback: Option<&ProxyPlan>,
) -> Result<ProxyPlan, Response> {
    let online = is_online_cfg(&route.cfg);
    let lp = legacy_proxy(&route.cfg);
    match proxy::plan_for(&route.cfg, global_mode, lp.as_deref(), online) {
        Ok(p) => Ok(p),
        Err(e) => match fallback {
            Some(f) => Ok(f.clone()),
            None => Err(errors::proxy_config_error(e.0)),
        },
    }
}

fn legacy_proxy(cfg: &Value) -> Option<String> {
    if let Some(p) = cfg
        .get("proxy")
        .and_then(|v| v.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        return Some(p.to_string());
    }
    std::env::var("GATEWAY_HTTP_PROXY")
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
}

// ---------------------------------------------------------------------------
// 错误响应构造
// ---------------------------------------------------------------------------

fn json_error_with_header(
    code: StatusCode,
    retry: Option<HeaderValue>,
    value: &Value,
) -> Response {
    let body = serde_json::to_vec(value).expect("serde_json::Value 序列化不会失败");
    let mut res = Response::new(Body::from(body));
    *res.status_mut() = code;
    res.headers_mut().insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("application/json"),
    );
    if let Some(h) = retry {
        res.headers_mut().insert(header::RETRY_AFTER, h);
    }
    res
}

fn tuple_response(t: (StatusCode, Option<HeaderValue>, Value)) -> Response {
    json_error_with_header(t.0, t.1, &t.2)
}

fn local_rate_limit_response(name: &str, wait_s: f64) -> Response {
    let (code, retry, value) = errors::authored_local_rate_limit(name, wait_s);
    json_error_with_header(code, Some(retry), &value)
}

/// 冷却写入：`merged.no_cooldown` → 跳过；否则写 `cooldown_until[name]` 与
/// `limits.cooldown`（`cooldown_cap_s` 截断）。返回实际写入的冷却秒数（跳过为 0）。
pub fn record_cooldown(
    state: &AppState,
    cfg: &Value,
    name: &str,
    retry_after_s: Option<f64>,
    attempt: u32,
) -> f64 {
    let reg = state.store.current();
    let policy_global = reg
        .data()
        .get("policy_global")
        .cloned()
        .unwrap_or(Value::Null);
    let merged = retry_cfg(cfg, &policy_global);
    if merged.get("no_cooldown").map(truthy).unwrap_or(false) {
        return 0.0;
    }
    let mut cd = cooldown_seconds(retry_after_s, attempt);
    if let Some(cap) = merged.get("cooldown_cap_s").filter(|v| truthy(v)).and_then(py_float) {
        if cap >= 0.0 {
            cd = cd.min(cap);
        }
    }
    let now = now_mono();
    lock(&state.policy_state.cooldown_until).insert(name.to_string(), now + cd);
    state.limits.cooldown(name, cd);
    state.policy_state.rate_limit_hits.fetch_add(1, Ordering::SeqCst);
    cd
}

// ---------------------------------------------------------------------------
// 策略动作执行
// ---------------------------------------------------------------------------

/// `run_policy_actions` 的裁决。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Decision {
    Retry,
    Route,
    Terminal,
}

/// 依 `PolicyEngine.actions_for` 输出执行动作（对齐 `gateway/gateway.py:2177` `_run_policy_actions`）。
///
/// - `Retry{wait_ms}`：`wait_s = min(wait_ms/1000, retry_cap_s)`，再有 `backoff_cap_ms`
///   截断；`sleep(wait_s)`；`attempt += 1`；`decision = Retry`。
/// - `StripAndRetry`：未剥离时 `strip_retry_payload(payload)` 并置 `stripped=true`；
///   `decision = Retry`（不增加 attempt）。
/// - `NextProvider` → `Route`；`BlacklistModel` → `on_blacklist()`；
///   `Notify` → 已入 `engine.notifications`；`Stop` → `Terminal`；默认 `Terminal`。
pub async fn run_policy_actions(
    engine: &mut PolicyEngine,
    cls: &str,
    attempt: &mut u32,
    pinned: bool,
    stripped: &mut bool,
    payload: &mut Value,
    retry_after_s: Option<f64>,
    retry_cap_s: f64,
    backoff_cap_ms: Option<f64>,
    on_blacklist: &mut (dyn FnMut() + Send),
) -> Decision {
    let actions: Vec<Action> = engine.actions_for(cls, *attempt, pinned, retry_after_s, *stripped);
    let mut decision = Decision::Terminal;
    for action in actions {
        match action {
            Action::Retry { wait_ms } => {
                let mut wait_s = (wait_ms as f64 / 1000.0).min(retry_cap_s.max(0.0));
                if let Some(cap) = backoff_cap_ms {
                    if cap > 0.0 {
                        wait_s = wait_s.min(cap / 1000.0);
                    }
                }
                if wait_s > 0.0 && wait_s.is_finite() {
                    sleep(Duration::from_secs_f64(wait_s)).await;
                }
                *attempt += 1;
                decision = Decision::Retry;
            }
            Action::StripAndRetry => {
                if !*stripped {
                    strip_retry_payload(payload);
                    *stripped = true;
                    decision = Decision::Retry;
                }
            }
            Action::NextProvider => {
                decision = Decision::Route;
            }
            Action::BlacklistModel => {
                on_blacklist();
            }
            Action::Notify { .. } => {
                // `actions_for` 已把通知记入 `engine.notifications`。
            }
            Action::Stop => {
                decision = Decision::Terminal;
            }
        }
    }
    decision
}

// ---------------------------------------------------------------------------
// 共享重试循环（非流式 + 流式）
// ---------------------------------------------------------------------------

/// 单次尝试结果：2xx 成功（带响应体）或非 2xx 错误（已读完 body）。
pub enum AttemptItem<T> {
    Success {
        status: u16,
        headers: HeaderMap,
        body: T,
        /// `Some(u)` → 成功回写用该值；`None` → 用请求估算值（流式）。
        usage_tokens: Option<u64>,
    },
    Error {
        status: u16,
        headers: HeaderMap,
        body: Vec<u8>,
    },
}

/// 终态 2xx 成功结果。
pub struct UpstreamOutcome<T> {
    pub status: u16,
    pub headers: HeaderMap,
    pub body: T,
}

/// 重试循环状态机（非流式/流式共用）。
pub struct RetryDriver {
    pub attempted: HashSet<String>,
    pub attempt: u32,
    pub chain: i64,
    pub stripped: bool,
    pub shrink_level: u32,
    pub p0: Value,
    pub t0: f64,
    pub waves: u32,
    pub transport_n: u32,
}

impl RetryDriver {
    pub fn new(p0: Value) -> Self {
        Self {
            attempted: HashSet::new(),
            attempt: 0,
            chain: 0,
            stripped: false,
            shrink_level: 0,
            p0,
            t0: now_mono(),
            waves: 0,
            transport_n: 0,
        }
    }
}

struct LeaseGuard {
    limits: Arc<LimitManager>,
    bucket: Arc<Mutex<Bucket>>,
    lease: Option<Lease>,
    fallback_tokens: u64,
}

impl LeaseGuard {
    fn new(limits: Arc<LimitManager>, bucket: Arc<Mutex<Bucket>>, lease: Lease, est: u64) -> Self {
        Self {
            limits,
            bucket,
            lease: Some(lease),
            fallback_tokens: est,
        }
    }

    fn finish(&mut self, tokens: u64) {
        if let Some(mut lease) = self.lease.take() {
            lock(&self.bucket).record(&mut lease, tokens);
            self.limits.persist();
        }
    }
}

impl Drop for LeaseGuard {
    fn drop(&mut self) {
        let est = self.fallback_tokens;
        self.finish(est);
    }
}

fn duration_from_timeout_s(timeout_s: f64) -> f64 {
    if timeout_s.is_finite() && timeout_s > 0.0 {
        timeout_s
    } else {
        upstream::DEFAULT_UPSTREAM_TIMEOUT_S
    }
}

/// 共享重试循环（对齐 `_post_json_with_retry` / `_open_stream_with_retry` 的
/// 策略裁决部分）。`attempt_fn` 负责单次上游调用（含代理兜底），返回 2xx 成功
/// 或已读完成的非 2xx 错误。
#[allow(clippy::too_many_arguments)]
pub async fn run_retry_loop<T, F, Fut>(
    state: &AppState,
    raw_model: &str,
    initial_route: Route,
    initial_plan: ProxyPlan,
    p0: Value,
    timeout_s: f64,
    stream: bool,
    hedge: bool,
    global_mode: &str,
    attempt_fn: F,
) -> Result<UpstreamOutcome<T>, Response>
where
    T: Send + 'static,
    F: Fn(Route, ProxyPlan, Value) -> Fut + Send + Sync + 'static,
    Fut: Future<Output = Result<AttemptItem<T>, UpstreamError>> + Send + 'static,
{
    let reg = state.store.current();
    let policy_global = reg
        .data()
        .get("policy_global")
        .cloned()
        .unwrap_or(Value::Null);
    let mut driver = RetryDriver::new(p0);
    let attempt_arc: Arc<F> = Arc::new(attempt_fn);

    let mut current_route = initial_route;
    let mut current_plan = initial_plan;
    // 未知模型：首轮也按冷却/黑名单挑在线后端（对齐 Python route()）。
    if resolved_model_name(&reg, raw_model).is_none() {
        if let Some(alt) = pick_online_route(&reg, raw_model, &driver.attempted, state) {
            if alt.name != current_route.name {
                let plan = plan_for_route(&alt, global_mode, Some(&current_plan))?;
                current_route = alt;
                current_plan = plan;
            }
        }
    }

    loop {
        let route = current_route.clone();
        let plan = current_plan.clone();
        let cfg = route.cfg.clone();
        let online = is_online_cfg(&cfg);

        // 构造本次尝试 payload（model 改 upstream）。
        let mut payload = driver.p0.clone();
        if let Some(obj) = payload.as_object_mut() {
            obj.insert("model".to_string(), Value::String(route.upstream.clone()));
        }

        // 本地桶：任一非 0 → try_acquire（est）；拒绝 → 429 neko.local_rate_limit。
        let (rpm, tpm, conc) = limits_cfg(&cfg, &policy_global);
        let mut guard: Option<LeaseGuard> = None;
        if rpm > 0 || tpm > 0 || conc > 0 {
            let est = est_tokens(&driver.p0);
            let acct = account_label(&cfg);
            let bucket = state.limits.bucket(&route.name, &acct, rpm, tpm, conc);
            let lease = {
                let mut b = lock(&bucket);
                match b.try_acquire(est) {
                    Ok(l) => l,
                    Err(rl) => {
                        state.policy_state.rate_limit_hits.fetch_add(1, Ordering::SeqCst);
                        return Err(local_rate_limit_response(&route.name, rl.wait_s));
                    }
                }
            };
            guard = Some(LeaseGuard::new(state.limits.clone(), bucket, lease, est));
        }

        let outcome = attempt_arc.as_ref()(route.clone(), plan.clone(), payload.clone()).await;

        match outcome {
            Err(err) => {
                drop(guard.take());
                let detail = err.detail().to_string();
                let kind = error_kind(&err);
                driver.transport_n += 1;
                let wall_s = now_mono() - driver.t0;
                if transport_retryable(&kind, driver.transport_n, wall_s) {
                    sleep(Duration::from_secs_f64(0.15 * driver.transport_n as f64)).await;
                    continue;
                }
                // 不可重试：非 pinned 在线且 failover 开启 → 换后端，否则 503。读超时永不重试。
                let pinned = is_pinned_model(&reg, raw_model, &route.name)
                    || !online
                    || !failover_enabled();
                if !pinned {
                    driver.attempted.insert(route.name.clone());
                    driver.chain += 1;
                    if let Some(next) = pick_online_route(&reg, raw_model, &driver.attempted, state)
                    {
                        let np = plan_for_route(&next, global_mode, Some(&plan))?;
                        current_route = next;
                        current_plan = np;
                        continue;
                    }
                }
                return Err(errors::backend_unavailable(errors::transport_error(
                    &route.name,
                    plan.proxy.as_deref(),
                    &detail,
                )));
            }
            Ok(item) => match item {
                AttemptItem::Success {
                    status,
                    headers,
                    body,
                    usage_tokens,
                } => {
                    let tokens = match usage_tokens {
                        Some(u) => u,
                        None => guard.as_ref().map(|g| g.fallback_tokens).unwrap_or(0),
                    };
                    if let Some(g) = guard.as_mut() {
                        g.finish(tokens);
                    }
                    let _ = duration_from_timeout_s(timeout_s);
                    record_latency(state, driver.t0);
                    return Ok(UpstreamOutcome {
                        status,
                        headers,
                        body,
                    });
                }
                AttemptItem::Error {
                    status,
                    headers,
                    body,
                } => {
                    let text = String::from_utf8_lossy(&body).to_string();

                    // 401/403：原样透传 + notify(auth_fail)。
                    if status == 401 || status == 403 {
                        drop(guard.take());
                        lock(&state.policy_state.notifications).push(json!({
                            "event": "auth_fail",
                            "error_class": "auth",
                            "provider": route.name,
                            "upstream_model": route.upstream,
                            "status": status,
                            "ts": 0,
                        }));
                        return Err(errors::json_error_response(&body, status));
                    }

                    // 本地后端非 429 且 <500：原样返回。
                    if !online && status != 429 && status < 500 {
                        drop(guard.take());
                        return Err(errors::json_error_response(&body, status));
                    }

                    let cls = errors::classify(status, &text);

                    // 413：逐级压缩 payload；耗尽 → 非 pinned 且 chain < max_chain 换后端，
                    // 否则 503 class="payload_too_large"。
                    if status == 413 {
                        drop(guard.take());
                        if driver.shrink_level < payload_413_levels() {
                            driver.shrink_level += 1;
                            let lvl = driver.shrink_level;
                            shrink_payload(&mut driver.p0, lvl);
                            continue;
                        }
                        let pinned413 = is_pinned_model(&reg, raw_model, &route.name)
                            || !online
                            || !failover_enabled();
                        if !pinned413 && driver.chain < max_chain(&cfg) {
                            driver.attempted.insert(route.name.clone());
                            driver.chain += 1;
                            if let Some(next) =
                                pick_online_route(&reg, raw_model, &driver.attempted, state)
                            {
                                let np = plan_for_route(&next, global_mode, Some(&plan))?;
                                current_route = next;
                                current_plan = np;
                                continue;
                            }
                        }
                        let (code, retry_header, val) = errors::authored_upstream_error(
                            "payload_too_large",
                            &route.name,
                            Some(&route.upstream),
                            &text,
                            driver.attempt + 1,
                            None,
                        );
                        return Err(tuple_response((code, retry_header, val)));
                    }

                    let retry_after = errors::retry_after_s(&headers);
                    if cls == "rate_limit" {
                        record_cooldown(state, &cfg, &route.name, retry_after, driver.attempt);
                    }

                    let pinned = is_pinned_model(&reg, raw_model, &route.name)
                        || !online
                        || !failover_enabled();
                    let merged = retry_cfg(&cfg, &policy_global);
                    let backoff_cap = cfg_backoff_cap_ms(&merged);
                    let engine_cfg = json!({
                        "retry": merged,
                        "model": route.upstream,
                        "id": route.name,
                    });
                    let mut engine = PolicyEngine::new(&engine_cfg);
                    let mut on_blacklist = || {
                        lock(&state.policy_state.blacklist).insert(
                            (raw_model.trim().to_lowercase(), route.name.clone()),
                            Instant::now(),
                        );
                    };
                    let decision = run_policy_actions(
                        &mut engine,
                        cls,
                        &mut driver.attempt,
                        pinned,
                        &mut driver.stripped,
                        &mut driver.p0,
                        retry_after,
                        retry_cap_seconds(),
                        backoff_cap,
                        &mut on_blacklist,
                    )
                    .await;
                    if !engine.notifications.is_empty() {
                        lock(&state.policy_state.notifications)
                            .extend(engine.notifications.iter().cloned());
                    }
                    drop(guard.take());

                    match decision {
                        Decision::Route => {
                            if !pinned {
                                driver.attempted.insert(route.name.clone());
                            }
                            driver.chain += 1;
                            let mc = max_chain(&cfg);
                            if driver.chain > mc {
                                let (code, retry_header, val) = errors::authored_upstream_error(
                                    cls,
                                    &route.name,
                                    Some(&route.upstream),
                                    &text,
                                    driver.attempt + 1,
                                    retry_after,
                                );
                                return Err(tuple_response((code, retry_header, val)));
                            }
                            if let Some(next) =
                                pick_online_route(&reg, raw_model, &driver.attempted, state)
                            {
                                let np = plan_for_route(&next, global_mode, Some(&plan))?;
                                current_route = next;
                                current_plan = np;
                                continue;
                            }
                            let (code, retry_header, val) = errors::authored_upstream_error(
                                cls,
                                &route.name,
                                Some(&route.upstream),
                                &text,
                                driver.attempt + 1,
                                retry_after,
                            );
                            return Err(tuple_response((code, retry_header, val)));
                        }
                        Decision::Retry => {
                            let (budget, _waves, wall_s, exhausted, hn, hdelay) =
                                plan_retry(&cfg, &state.policy_state, &mut driver.waves, driver.t0, hedge);
                            if exhausted {
                                let (code, retry_header, val) = errors::authored_budget_exhausted(
                                    cls,
                                    &route.name,
                                    Some(&route.upstream),
                                    driver.attempt + 1,
                                    wall_s,
                                    budget.max_wall_s,
                                    driver.waves,
                                );
                                return Err(tuple_response((code, retry_header, val)));
                            }
                            if hn >= 2 && online {
                                let route_h = route.clone();
                                let plan_h = plan.clone();
                                let payload_h = payload.clone();
                                let af = attempt_arc.clone();
                                let launch = move || {
                                    let r = route_h.clone();
                                    let p = plan_h.clone();
                                    let pl = payload_h.clone();
                                    let af = af.clone();
                                    async move { af.as_ref()(r, p, pl).await }
                                };
                                let (winner, launched) = if stream {
                                    crate::hedge::hedge_open_stream::<T, _, _>(
                                        launch,
                                        hn,
                                        hdelay,
                                        budget.max_wall_s,
                                        budget.max_waves,
                                    )
                                    .await
                                } else {
                                    crate::hedge::hedge_post_json::<T, _, _>(
                                        launch,
                                        hn,
                                        hdelay,
                                        budget.max_wall_s,
                                        budget.max_waves,
                                    )
                                    .await
                                };
                                state
                                    .policy_state
                                    .hedge_launches
                                    .fetch_add(launched as u64, Ordering::SeqCst);
                                if let Some(item) = winner {
                                    state
                                        .policy_state
                                        .hedge_wins
                                        .fetch_add(1, Ordering::SeqCst);
                                    match item {
                                        AttemptItem::Success {
                                            status,
                                            headers,
                                            body,
                                            usage_tokens: _,
                                        } => {
                                            let tokens = guard
                                                .as_ref()
                                                .map(|g| g.fallback_tokens)
                                                .unwrap_or(0);
                                            if let Some(g) = guard.as_mut() {
                                                g.finish(tokens);
                                            }
                                            record_latency(state, driver.t0);
                                            return Ok(UpstreamOutcome {
                                                status,
                                                headers,
                                                body,
                                            });
                                        }
                                        AttemptItem::Error { .. } => {}
                                    }
                                }
                                continue;
                            }
                            continue;
                        }
                        Decision::Terminal => {
                            if matches!(cls, "rate_limit" | "server" | "timeout") {
                                let (code, retry_header, val) = errors::authored_upstream_error(
                                    cls,
                                    &route.name,
                                    Some(&route.upstream),
                                    &text,
                                    driver.attempt + 1,
                                    retry_after,
                                );
                                return Err(tuple_response((code, retry_header, val)));
                            }
                            return Err(errors::json_error_response(&body, status));
                        }
                    }
                }
            },
        }
    }
}

