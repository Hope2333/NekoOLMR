//! 错误分类器 + 重试动作矩阵（纯逻辑、无 I/O）。
//!
//! 逐条移植 `gateway/policy.py`（P1.4 T1）：
//! - `ERROR_CLASSES` / `DEFAULT_POLICY`（`gateway/policy.py:35,72`）
//! - `PolicyEngine`（`gateway/policy.py:143`）：`__init__` / `_wait_ms` /
//!   `_sequence_for` / `actions_for` / `_blacklist_once`
//!
//! 语义约定（对齐 Python）：
//! - 默认 `max_chain=2`；`retry.max` 为 `-1` 表示不限次数。
//! - `retry.ignore_retry_after=true` 时不采信上游 Retry-After。
//! - `retry_after_s` 仅对 `rate_limit` 生效，`wait_ms = max(int(s*1000), 100)`。
//! - `pinned=true` 时 `next_provider` 降级为 `stop`（客户端永不卡死）。
//! - `strip_and_retry` 传 `stripped=true` 时降级为 `stop`。
//! - `blacklist_model` 仅首次产出 `Action::BlacklistModel`（`blacklisted` 置位，
//!   后续不再产出）。
//! - `notifications` 元素固定为 `{"event","error_class","ts":0}`（确定性）。

use serde_json::{json, Value};
use std::collections::BTreeMap;

pub use crate::errors::{MODERATION_MARKERS, RATE_LIMIT_MARKERS};

/// 八类错误（对齐 `gateway/policy.py:35`）。
pub const ERROR_CLASSES: [&str; 8] = [
    "rate_limit",
    "server",
    "auth",
    "model_missing",
    "bad_request",
    "timeout",
    "moderation",
    "other",
];

const DEFAULT_MAX_CHAIN: i64 = 2;
const RETRY_AFTER_MIN_WAIT_MS: i64 = 100;
const DEFAULT_BACKOFF_MS: [u64; 3] = [1000, 2000, 4000];

/// 引擎裁决出的动作（对齐 Python 动作 dict 形态）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Action {
    Retry { wait_ms: u64 },
    NextProvider,
    Stop,
    StripAndRetry,
    BlacklistModel,
    Notify { event: String },
}

impl Action {
    /// 转成与 Python `actions_for()` 返回一致的 JSON 形态。
    pub fn to_json(&self) -> Value {
        match self {
            Action::Retry { wait_ms } => json!({"kind": "retry", "wait_ms": wait_ms}),
            Action::NextProvider => json!({"kind": "next_provider"}),
            Action::Stop => json!({"kind": "stop"}),
            Action::StripAndRetry => json!({"kind": "strip_and_retry"}),
            Action::BlacklistModel => json!({"kind": "blacklist_model"}),
            Action::Notify { event } => json!({"kind": "notify", "event": event}),
        }
    }
}

/// 默认错误矩阵（对齐 `gateway/policy.py:72` `DEFAULT_POLICY`）。
pub fn default_policy() -> BTreeMap<String, Vec<Value>> {
    let backoff = json!([1000, 2000, 4000]);
    let mut out = BTreeMap::new();
    out.insert(
        "rate_limit".to_string(),
        vec![
            json!({"kind": "retry", "backoff_ms": backoff}),
            json!({"kind": "next_provider"}),
            json!({"kind": "notify", "event": "rate_exhausted"}),
        ],
    );
    out.insert(
        "server".to_string(),
        vec![
            json!({"kind": "retry", "backoff_ms": backoff}),
            json!({"kind": "next_provider"}),
        ],
    );
    out.insert(
        "auth".to_string(),
        vec![
            json!({"kind": "stop"}),
            json!({"kind": "notify", "event": "auth_fail"}),
        ],
    );
    out.insert(
        "model_missing".to_string(),
        vec![
            json!({"kind": "blacklist_model"}),
            json!({"kind": "next_provider"}),
        ],
    );
    out.insert(
        "bad_request".to_string(),
        vec![json!({"kind": "strip_and_retry"})],
    );
    out.insert(
        "timeout".to_string(),
        vec![
            json!({"kind": "retry", "backoff_ms": backoff}),
            json!({"kind": "next_provider"}),
        ],
    );
    out.insert(
        "moderation".to_string(),
        vec![
            json!({"kind": "stop"}),
            json!({"kind": "notify", "event": "moderation"}),
        ],
    );
    out.insert(
        "other".to_string(),
        vec![
            json!({"kind": "stop"}),
            json!({"kind": "notify", "event": "upstream_error"}),
        ],
    );
    out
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

fn py_display(v: &Value) -> String {
    match v {
        Value::Null => "None".to_string(),
        Value::Bool(true) => "True".to_string(),
        Value::Bool(false) => "False".to_string(),
        Value::String(s) => s.clone(),
        Value::Number(n) => n.to_string(),
        other => other.to_string(),
    }
}

/// per-provider 策略引擎（对齐 `gateway/policy.py:143` `PolicyEngine`）。
#[derive(Debug, Clone)]
pub struct PolicyEngine {
    /// provider 覆盖序列：`retry.on[<error_class>]` = 完整动作序列。
    on: BTreeMap<String, Vec<Value>>,
    /// 重试次数 cap（`-1` = 不限次数）。
    max: i64,
    /// 默认退避阶梯（ms）。
    backoff: [u64; 3],
    /// `retry.ignore_retry_after is True`。
    ignore_retry_after: bool,
    /// `retry.backoff_cap_ms`（0 = 不封顶）。
    backoff_cap_ms: i64,
    /// `blacklist_model` 是否已触发过。
    blacklisted: bool,
    /// 兼容字段：provider_cfg 的 model / provider。
    model: String,
    provider: String,
    /// 确定性通知记录（`{"event","error_class","ts":0}`）。
    pub notifications: Vec<Value>,
}

impl PolicyEngine {
    /// `provider_cfg` 可为 `Null`（等价 `{}`）；读取 `retry.{max,on,backoff_cap_ms,ignore_retry_after}`。
    pub fn new(provider_cfg: &Value) -> Self {
        let cfg_obj = provider_cfg.as_object();
        let retry_cfg = cfg_obj
            .and_then(|c| c.get("retry"))
            .and_then(|v| v.as_object());
        let max = retry_cfg
            .and_then(|r| r.get("max"))
            .and_then(py_int)
            .unwrap_or(DEFAULT_MAX_CHAIN);
        let mut on = BTreeMap::new();
        if let Some(on_obj) = retry_cfg
            .and_then(|r| r.get("on"))
            .and_then(|v| v.as_object())
        {
            for (k, v) in on_obj {
                if let Some(arr) = v.as_array() {
                    on.insert(k.clone(), arr.clone());
                } else {
                    on.insert(k.clone(), Vec::new());
                }
            }
        }
        let backoff_cap_ms_raw = retry_cfg
            .and_then(|r| r.get("backoff_cap_ms"))
            .map(|v| if is_truthy(v) { py_int(v).unwrap_or(0) } else { 0 })
            .unwrap_or(0);
        let ignore_retry_after = matches!(
            retry_cfg.and_then(|r| r.get("ignore_retry_after")),
            Some(Value::Bool(true))
        );
        let model = cfg_obj
            .and_then(|c| c.get("model"))
            .map(py_display)
            .unwrap_or_default();
        let provider = match cfg_obj.and_then(|c| c.get("id")) {
            Some(v) if !v.is_null() => py_display(v),
            _ => cfg_obj
                .and_then(|c| c.get("provider"))
                .filter(|v| !v.is_null())
                .map(py_display)
                .unwrap_or_default(),
        };
        Self {
            on,
            max,
            backoff: DEFAULT_BACKOFF_MS,
            ignore_retry_after,
            backoff_cap_ms: backoff_cap_ms_raw,
            blacklisted: false,
            model,
            provider,
            notifications: Vec::new(),
        }
    }

    /// 重试上限 cap（`-1` = 不限）。
    pub fn max(&self) -> i64 {
        self.max
    }

    /// `blacklist_model` 是否已触发过。
    pub fn blacklisted(&self) -> bool {
        self.blacklisted
    }

    /// 是否忽略上游 Retry-After。
    pub fn ignore_retry_after(&self) -> bool {
        self.ignore_retry_after
    }

    /// 兼容字段（provider_cfg.model）。
    pub fn model(&self) -> &str {
        &self.model
    }

    /// 兼容字段（provider_cfg.id 或 provider）。
    pub fn provider(&self) -> &str {
        &self.provider
    }

    fn sequence_for(&self, error_class: &str) -> Vec<Value> {
        if let Some(seq) = self.on.get(error_class) {
            return seq.clone();
        }
        let defaults = default_policy();
        defaults
            .get(error_class)
            .or_else(|| defaults.get("other"))
            .cloned()
            .unwrap_or_default()
    }

    fn wait_ms(
        &self,
        spec: &Value,
        error_class: &str,
        attempt: u32,
        retry_after_s: Option<f64>,
    ) -> u64 {
        let wait_i: i64 = if let Some(ra) = retry_after_s {
            if error_class == "rate_limit" && !self.ignore_retry_after {
                ((ra * 1000.0) as i64).max(RETRY_AFTER_MIN_WAIT_MS)
            } else {
                self.wait_ms_from_spec(spec, attempt)
            }
        } else {
            self.wait_ms_from_spec(spec, attempt)
        };
        let wait = if self.backoff_cap_ms != 0 {
            wait_i.min(self.backoff_cap_ms)
        } else {
            wait_i
        };
        wait.max(0) as u64
    }

    fn wait_ms_from_spec(&self, spec: &Value, attempt: u32) -> i64 {
        if let Some(w) = spec.get("wait_ms") {
            if !w.is_null() {
                return py_int(w).unwrap_or(0);
            }
        }
        let ladder: Vec<i64> = spec
            .get("backoff_ms")
            .and_then(|v| v.as_array())
            .filter(|a| !a.is_empty())
            .map(|a| a.iter().filter_map(py_int).collect::<Vec<_>>())
            .filter(|v| !v.is_empty())
            .unwrap_or_else(|| self.backoff.iter().map(|x| *x as i64).collect());
        let idx = attempt as usize;
        if idx < ladder.len() {
            ladder[idx]
        } else {
            ladder.last().copied().unwrap_or(1000)
        }
    }

    /// 返回当下该执行的动作列表（同一输入恒同一输出）。
    ///
    /// - 含 retry 的动作序列：`attempt < cap`（或 `max < 0`）时仅返回
    ///   `[Retry{wait_ms}]`；穷尽则跳过 retry 槽位继续执行后续动作。
    /// - 终止类按序产出；`pinned` 时 `NextProvider` 降级 `Stop`。
    /// - 序列走完仍无输出时兜底 `pinned ? Stop : NextProvider`。
    pub fn actions_for(
        &mut self,
        error_class: &str,
        attempt: u32,
        pinned: bool,
        retry_after_s: Option<f64>,
        stripped: bool,
    ) -> Vec<Action> {
        let seq = self.sequence_for(error_class);
        let mut out: Vec<Action> = Vec::new();
        for spec in &seq {
            let kind = spec.get("kind").and_then(|v| v.as_str()).unwrap_or("");
            match kind {
                "retry" => {
                    if self.max < 0 || (attempt as i64) < self.max {
                        let wait = self.wait_ms(spec, error_class, attempt, retry_after_s);
                        out.push(Action::Retry { wait_ms: wait });
                        return out;
                    }
                    // 已穷尽：跳过 retry 槽位，执行 then 动作
                }
                "next_provider" => out.push(if pinned {
                    Action::Stop
                } else {
                    Action::NextProvider
                }),
                "stop" => out.push(Action::Stop),
                "strip_and_retry" => out.push(if !stripped {
                    Action::StripAndRetry
                } else {
                    Action::Stop
                }),
                "blacklist_model" => {
                    if !self.blacklisted {
                        self.blacklisted = true;
                        out.push(Action::BlacklistModel);
                    }
                }
                "notify" => {
                    let event = match spec.get("event") {
                        None | Some(Value::Null) => "upstream_error".to_string(),
                        Some(Value::String(s)) => s.clone(),
                        Some(other) => py_display(other),
                    };
                    self.notifications.push(json!({
                        "event": event,
                        "error_class": error_class,
                        "ts": 0,
                    }));
                    out.push(Action::Notify { event });
                }
                _ => {
                    // 未知 kind：保证终止（客户端永不卡死）
                    out.push(Action::Stop);
                }
            }
        }
        if out.is_empty() {
            out.push(if pinned {
                Action::Stop
            } else {
                Action::NextProvider
            });
        }
        out
    }
}

fn is_truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().map(|f| f != 0.0).unwrap_or(false),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

/// 便于测试/调用方把动作列表转成 JSON 数组。
pub fn actions_to_json(actions: &[Action]) -> Vec<Value> {
    actions.iter().map(|a| a.to_json()).collect()
}
