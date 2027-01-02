//! 错误形状 / 分类器 / 错误响应（纯函数，无 I/O）。
//!
//! 逐项对齐 Python 网关：
//! - `gateway/policy.py:46-63` `MODERATION_MARKERS` / `RATE_LIMIT_MARKERS`
//! - `gateway/policy.py:112-141` `classify`
//! - `gateway/gateway.py:3531` `error_payload`、`:3545` `_json_error_response`
//! - `gateway/gateway.py:3569` `_upstream_error_message`
//! - `gateway/gateway.py:2153` `_authored_upstream_error`
//! - `gateway/gateway.py:2550` `_transport_error`
//! - `gateway/gateway.py:2072-2082` `_retry_after_s`
//! - `gateway/gateway.py:6176-6189` `RuntimeError` / `ProxyConfigError` 全局 handler

use axum::body::Body;
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use serde_json::{json, Value};

/// 限流标记（小写匹配；对齐 `gateway/policy.py:54-63`）。
pub const RATE_LIMIT_MARKERS: [&str; 8] = [
    "rps",
    "rate",
    "throttl",
    "too many",
    "quota",
    "cooldown",
    "retry-after",
    "tpm",
];

/// 审核标记（小写匹配；对齐 `gateway/policy.py:46-52`）。
pub const MODERATION_MARKERS: [&str; 5] = [
    "content policy",
    "content_filter",
    "safety",
    "moderation",
    "inappropriate",
];

/// 把上游失败裁决为 error_class 之一（对齐 `gateway/policy.py:112` `classify`，
/// 不含 `exc` 分支：`timeout` 由传输层直接给）。
pub fn classify(status: u16, body: &str) -> &'static str {
    let low = body.to_lowercase();
    if status == 429 {
        return "rate_limit";
    }
    if status == 401 || status == 403 {
        return "auth";
    }
    if status == 404 {
        return "model_missing";
    }
    if (500..=599).contains(&status) {
        if RATE_LIMIT_MARKERS.iter().any(|m| low.contains(m)) {
            return "rate_limit";
        }
        return "server";
    }
    if status == 400 || status == 422 {
        if MODERATION_MARKERS.iter().any(|m| low.contains(m)) {
            return "moderation";
        }
        return "bad_request";
    }
    "other"
}

/// Gemini 错误状态名（对齐 `gateway/gateway.py:3537-3541`）。
pub fn gemini_status(status: u16) -> &'static str {
    match status {
        400 => "INVALID_ARGUMENT",
        401 => "UNAUTHENTICATED",
        403 => "PERMISSION_DENIED",
        404 => "NOT_FOUND",
        408 => "DEADLINE_EXCEEDED",
        429 => "RESOURCE_EXHAUSTED",
        _ if status >= 500 => "UNAVAILABLE",
        _ => "INTERNAL",
    }
}

/// 方言错误体（对齐 `gateway/gateway.py:3531` `error_payload`）。
pub fn error_payload(style: &str, message: &str, status: u16) -> Value {
    match style {
        "anthropic" => json!({
            "type": "error",
            "error": {"type": "invalid_request_error", "message": message},
        }),
        "ollama" => json!({"error": message}),
        "gemini" => {
            let gstatus = gemini_status(status);
            json!({"error": {"code": status, "message": message, "status": gstatus}})
        }
        _ => json!({
            "error": {
                "message": message,
                "type": "invalid_request_error",
                "code": status,
            }
        }),
    }
}

/// Python 真值语义下的 `str(x)`：空/假值 → `None`。
fn truthy_str(v: &Value) -> Option<String> {
    match v {
        Value::Null => None,
        Value::Bool(true) => Some("True".to_string()),
        Value::Bool(false) => None,
        Value::Number(n) => {
            if n.as_f64() == Some(0.0) {
                None
            } else {
                Some(n.to_string())
            }
        }
        Value::String(s) => {
            if s.is_empty() {
                None
            } else {
                Some(s.clone())
            }
        }
        Value::Array(a) => {
            if a.is_empty() {
                None
            } else {
                Some(v.to_string())
            }
        }
        Value::Object(o) => {
            if o.is_empty() {
                None
            } else {
                Some(v.to_string())
            }
        }
    }
}

/// 从上游错误体提取可读 message（对齐 `gateway/gateway.py:3569` `_upstream_error_message`）。
pub fn upstream_error_message(raw: &str) -> String {
    const FALLBACK: &str = "upstream error";
    if let Ok(obj) = serde_json::from_str::<Value>(raw) {
        if let Some(map) = obj.as_object() {
            match map.get("error") {
                Some(Value::Object(err)) => {
                    for key in ["message", "type"] {
                        if let Some(s) = err.get(key).and_then(truthy_str) {
                            return s;
                        }
                    }
                    return FALLBACK.to_string();
                }
                Some(Value::String(s)) => return s.clone(),
                _ => {}
            }
            if let Some(s) = map.get("message").and_then(truthy_str) {
                return s;
            }
        }
    }
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        FALLBACK.to_string()
    } else {
        trimmed.to_string()
    }
}

/// 紧凑 JSON 响应（`content-type: application/json`，键序保持）。
fn json_response_with_status(status: u16, value: &Value) -> Response {
    let body = serde_json::to_vec(value).expect("serde_json::Value 序列化不会失败");
    let mut res = Response::new(Body::from(body));
    *res.status_mut() = StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
    res.headers_mut().insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("application/json"),
    );
    res
}

/// 把上游错误体解析为 JSON；JSON 对象原样透传，否则用指定方言形状包装
/// （对齐 `gateway/gateway.py:3545` `_json_error_response(raw, status, style)`）。
pub fn json_error_response_styled(raw: &[u8], status: u16, style: &str) -> Response {
    let bytes: &[u8] = if raw.is_empty() { b"{}" } else { raw };
    if let Ok(v @ Value::Object(_)) = serde_json::from_slice::<Value>(bytes) {
        return json_response_with_status(status, &v);
    }
    let text = String::from_utf8_lossy(raw);
    let payload = error_payload(style, &upstream_error_message(&text), status);
    json_response_with_status(status, &payload)
}

/// 缺省 openai 风格的 `_json_error_response` 包装（chat 端点无回归）。
pub fn json_error_response(raw: &[u8], status: u16) -> Response {
    json_error_response_styled(raw, status, "openai")
}

// ---------------------------------------------------------------------------
// 端点级错误构造（P1.3 T1）
// ---------------------------------------------------------------------------

/// Anthropic 400 错误体（`gateway/gateway.py:4766` media-only / 校验失败）。
pub fn anthropic_error(message: &str) -> Value {
    json!({
        "type": "error",
        "error": {"type": "invalid_request_error", "message": message},
    })
}

/// Anthropic 404 错误响应（`gateway/gateway.py:4769,4778` disabled / GP 解析失败）。
pub fn anthropic_not_found(message: &str) -> Response {
    json_response_with_status(
        404,
        &json!({
            "type": "error",
            "error": {"type": "not_found_error", "message": message},
        }),
    )
}

/// Gemini 风格错误体（`gateway/gateway.py:6104`）。
pub fn gemini_error(message: &str, status: u16) -> Value {
    error_payload("gemini", message, status)
}

/// Gemini 404 错误响应（`gateway/gateway.py:6107,6112` disabled / GP 解析失败）。
pub fn gemini_not_found(message: &str) -> Response {
    json_response_with_status(404, &gemini_error(message, 404))
}

/// `/v1/responses` 端点级错误（`gateway/gateway.py:4536,4541,4544`）：无 `code` 字段。
pub fn responses_plain_error(message: &str, status: u16) -> Response {
    json_response_with_status(
        status,
        &json!({
            "error": {"message": message, "type": "invalid_request_error"},
        }),
    )
}

/// `/v1/responses` 上游 2xx 非 JSON（`gateway/gateway.py:4552`）。
pub fn responses_non_json_upstream() -> Response {
    json_response_with_status(
        502,
        &json!({"error": {"message": "upstream returned non-JSON", "type": "upstream_error"}}),
    )
}

/// 网关自撰 503（对齐 `gateway/gateway.py:2153` `_authored_upstream_error`）。
///
/// 返回 `(状态码, 可选 Retry-After 头, JSON body)`。
/// - `neko.upstream_error` 按字符截断到 2000（对齐 Python 按码点切片）。
/// - `retry_after_s` 有值 → `Retry-After` 头（整秒：`max(1, int(v + 0.999))`，
///   对齐 Python 公式；`v` 先夹到 `max(0.0, v)`）。
pub fn authored_upstream_error(
    cls: &str,
    name: &str,
    _upstream: Option<&str>,
    body_text: &str,
    attempts: u32,
    retry_after_s: Option<f64>,
) -> (StatusCode, Option<HeaderValue>, Value) {
    let truncated: String = body_text.chars().take(2000).collect();
    let retry_json = match retry_after_s {
        Some(v) if v.is_finite() => json!(v),
        _ => Value::Null,
    };
    let body = json!({
        "error": {
            "message": format!("upstream unavailable ({cls}) after {attempts} attempts (provider: {name})"),
            "type": "neko.upstream_error",
            "code": 503,
            "neko": {
                "upstream_error": truncated,
                "class": cls,
                "attempts": attempts,
                "retry_after_s": retry_json,
            },
        }
    });
    let retry_header = retry_after_s
        .filter(|v| v.is_finite())
        .map(|v| {
            let secs = ((v.max(0.0) + 0.999) as i64).max(1);
            HeaderValue::from_str(&secs.to_string()).expect("整秒是 ASCII")
        });
    (StatusCode::SERVICE_UNAVAILABLE, retry_header, body)
}

/// 429 本地桶限流（对齐 `gateway/gateway.py:2138` `_authored_local_rate_limit`）。
///
/// 返回 `(429, Retry-After 头, JSON body)`；`Retry-After = max(1, int(wait_s + 0.999))`。
pub fn authored_local_rate_limit(
    name: &str,
    wait_s: f64,
) -> (StatusCode, HeaderValue, Value) {
    let wait = if wait_s.is_finite() { wait_s.max(0.0) } else { 0.0 };
    let retry_round = (wait * 1000.0).round() / 1000.0;
    let body = json!({
        "error": {
            "message": format!("local rate limit (provider: {name})"),
            "type": "neko.local_rate_limit",
            "code": 429,
            "neko": {
                "local_rate_limit": {
                    "provider": name,
                    "retry_after_s": retry_round,
                }
            }
        }
    });
    let secs = if wait_s.is_finite() {
        ((wait_s + 0.999) as i64).max(1)
    } else {
        1
    };
    let header = HeaderValue::from_str(&secs.to_string()).expect("整秒是 ASCII");
    (StatusCode::TOO_MANY_REQUESTS, header, body)
}

/// 503 重试预算耗尽（对齐 `gateway/gateway.py:2953` `_authored_budget_exhausted`）。
///
/// 返回 `(503, Retry-After: 2, JSON body)`；body 键序 `type` → `neko` → `message`。
pub fn authored_budget_exhausted(
    cls: &str,
    name: &str,
    upstream: Option<&str>,
    attempts: u32,
    wall_s: f64,
    max_wall_s: f64,
    waves: u32,
) -> (StatusCode, Option<HeaderValue>, Value) {
    let wall_round = (wall_s * 100.0).round() / 100.0;
    let max_wall_json = if !(max_wall_s.is_finite()) || max_wall_s <= 0.0 {
        Value::Null
    } else if max_wall_s.fract() == 0.0 {
        json!(max_wall_s as i64)
    } else {
        json!(max_wall_s)
    };
    let max_wall_display = if !(max_wall_s.is_finite()) || max_wall_s <= 0.0 {
        "∞".to_string()
    } else if max_wall_s.fract() == 0.0 {
        format!("{}", max_wall_s as i64)
    } else {
        format!("{max_wall_s}")
    };
    let upstream_json = match upstream {
        Some(u) => json!(u),
        None => Value::Null,
    };
    let body = json!({
        "error": {
            "type": "neko.retry_budget_exhausted",
            "neko": {
                "class": cls,
                "attempts": attempts,
                "wall_s": wall_round,
                "max_wall_s": max_wall_json,
                "waves": waves,
                "provider": name,
                "upstream_model": upstream_json,
            },
            "message": format!(
                "重试预算耗尽（{wall_s:.1}s / {max_wall_display}s，{waves} 波）；请降低并发或调高 retry.budget.max_wall_s"
            ),
        }
    });
    let header = HeaderValue::from_static("2");
    (StatusCode::SERVICE_UNAVAILABLE, Some(header), body)
}

/// 传输层失败文案（对齐 `gateway/gateway.py:2550` `_transport_error` 的
/// `{name} 不可达（{where}）：…` 形状；`detail` 由调用方给出
/// `type(exc).__name__: exc` 部分）。
pub fn transport_error(name: &str, proxy: Option<&str>, detail: &str) -> String {
    let where_ = proxy.filter(|p| !p.is_empty()).unwrap_or("直连");
    format!("{name} 不可达（{where_}）：{detail}")
}

/// 上游 `Retry-After` 秒数（对齐 `gateway/gateway.py:2072-2082` `_retry_after_s`）：
/// 数值、有限 → `Some(max(0.0, v))`；缺失/非数值/NaN/Infinity → `None`。
pub fn retry_after_s(headers: &HeaderMap) -> Option<f64> {
    let raw = headers.get("retry-after")?.to_str().ok()?;
    let v: f64 = raw.trim().parse().ok()?;
    if !v.is_finite() {
        return None;
    }
    Some(v.max(0.0))
}

/// 503 `backend_unavailable`（对齐 `gateway/gateway.py:6176-6182`）。
pub fn backend_unavailable(message: String) -> Response {
    json_response_with_status(
        503,
        &json!({
            "error": {"message": message, "type": "backend_unavailable", "code": 503}
        }),
    )
}

/// 400 `proxy_config_error`（对齐 `gateway/gateway.py:6184-6189`）。
pub fn proxy_config_error(message: String) -> Response {
    json_response_with_status(
        400,
        &json!({
            "error": {"message": message, "type": "proxy_config_error", "code": 400}
        }),
    )
}

/// 400 invalid_request_error。
pub fn bad_request(message: String) -> Response {
    json_response_with_status(400, &error_payload("openai", &message, 400))
}

/// 404 invalid_request_error。
pub fn not_found(message: String) -> Response {
    json_response_with_status(404, &error_payload("openai", &message, 404))
}

/// 502 上游 2xx 但非 JSON（对齐 `gateway/gateway.py:3806` 附近）。
pub fn non_json_upstream() -> Response {
    json_response_with_status(502, &json!({"error": {"message": "upstream returned non-JSON"}}))
}

/// 错误枚举 → HTTP 响应（`ProxyConfig` → 400，`Transport` → 503）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum GatewayError {
    ProxyConfig(String),
    Transport(String),
}

impl IntoResponse for GatewayError {
    fn into_response(self) -> Response {
        match self {
            GatewayError::ProxyConfig(msg) => proxy_config_error(msg),
            GatewayError::Transport(msg) => backend_unavailable(msg),
        }
    }
}
