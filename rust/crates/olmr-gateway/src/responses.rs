//! `POST /v1/responses` 转发（P1.3 T3；对齐 `gateway/gateway.py:4500-4552`）。
//!
//! - `responses_input_to_messages` 逐条对齐 Python（instructions / input 字符串 /
//!   条目与 content 块：`input_text`/`text`/`output_text` → `{type:text}`，
//!   `input_image` → `{type:image_url,image_url:{url}}`，无有效块条目丢弃）；
//! - 响应体构造：`resp_<24hex>` / `msg_<24hex>`、`created_at`、`output[0]`、
//!   `usage` 映射、`model` 为原始请求 model；
//! - 上游转发 `{base}/chat/completions`（非流式）。

use crate::completions::authored_response;
use crate::dialect::{self, PrepareError};
use crate::errors;
use crate::gp;
use crate::gp_http::GpScope;
use crate::gzip;
use crate::upstream;
use crate::AppState;
use axum::body::Bytes;
use axum::extract::{Extension, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::Response;
use serde_json::{json, Map, Value};
use sha1::{Digest, Sha1};
use std::collections::HashMap;
use std::fmt::Write as _;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

/// Python 真值语义。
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

/// 24 位 hex id 段：sha1(nanos:pid:counter) 前 12 字节。
fn hex24() -> String {
    static COUNTER: AtomicU64 = AtomicU64::new(0);
    let n = COUNTER.fetch_add(1, Ordering::Relaxed);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let seed = format!("{}:{}:{}", nanos, std::process::id(), n);
    let digest = Sha1::digest(seed.as_bytes());
    let mut out = String::with_capacity(24);
    for b in &digest[..12] {
        let _ = write!(&mut out, "{:02x}", b);
    }
    out
}

/// `responses_input_to_messages`（对齐 `gateway/gateway.py:4500-4529`）。
pub fn input_to_messages(body: &Value) -> Vec<Value> {
    let mut messages: Vec<Value> = Vec::new();
    if let Some(Value::String(instructions)) = body.get("instructions") {
        if !instructions.is_empty() {
            messages.push(json!({"role": "system", "content": instructions}));
        }
    }
    let raw = body.get("input");
    if let Some(Value::String(s)) = raw {
        messages.push(json!({"role": "user", "content": s}));
        return messages;
    }
    let Some(items) = raw.and_then(|v| v.as_array()) else {
        return messages;
    };
    for item in items {
        let Some(item_obj) = item.as_object() else {
            continue;
        };
        let role = item_obj
            .get("role")
            .cloned()
            .unwrap_or_else(|| json!("user"));
        let content = item_obj.get("content");
        if let Some(Value::String(s)) = content {
            messages.push(json!({"role": role, "content": s}));
            continue;
        }
        let mut parts: Vec<Value> = Vec::new();
        if let Some(Value::Array(blocks)) = content {
            for block in blocks {
                let Some(b) = block.as_object() else {
                    continue;
                };
                match b.get("type").and_then(|v| v.as_str()) {
                    Some("input_text") | Some("text") | Some("output_text") => {
                        let text = b.get("text").cloned().unwrap_or_else(|| json!(""));
                        parts.push(json!({"type": "text", "text": text}));
                    }
                    Some("input_image") => {
                        let mut url = b.get("image_url").cloned();
                        if let Some(Value::Object(ref u)) = url {
                            url = u.get("url").cloned();
                        }
                        if let Some(u) = url.filter(|v| truthy(v)) {
                            parts.push(json!({"type": "image_url", "image_url": {"url": u}}));
                        }
                    }
                    _ => {}
                }
            }
        }
        if !parts.is_empty() {
            messages.push(json!({"role": role, "content": parts}));
        }
    }
    messages
}

/// 构造 `/v1/responses` 成功响应体（对齐 `gateway/gateway.py:4545-4572`）。
pub fn build_response(body_model: &str, result: &Value) -> Value {
    let choice = result
        .get("choices")
        .and_then(|v| v.as_array())
        .and_then(|a| a.first())
        .and_then(|v| v.as_object());
    let message = choice
        .and_then(|c| c.get("message"))
        .and_then(|v| v.as_object());
    let text = message
        .and_then(|m| m.get("content"))
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    let usage = result.get("usage").and_then(|v| v.as_object());
    let usage_field = |key: &str| -> Value {
        usage
            .and_then(|u| u.get(key))
            .cloned()
            .unwrap_or_else(|| json!(0))
    };
    let created_at = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let mut out = Map::new();
    out.insert("id".to_string(), json!(format!("resp_{}", hex24())));
    out.insert("object".to_string(), json!("response"));
    out.insert("created_at".to_string(), json!(created_at));
    out.insert("model".to_string(), json!(body_model));
    out.insert("status".to_string(), json!("completed"));
    out.insert(
        "output".to_string(),
        json!([{
            "type": "message",
            "id": format!("msg_{}", hex24()),
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
        }]),
    );
    out.insert("output_text".to_string(), json!(text));
    out.insert(
        "usage".to_string(),
        json!({
            "input_tokens": usage_field("prompt_tokens"),
            "output_tokens": usage_field("completion_tokens"),
            "total_tokens": usage_field("total_tokens"),
        }),
    );
    Value::Object(out)
}

/// `POST /v1/responses`（对齐 `gateway/gateway.py:4530-4572`）。
pub async fn responses(
    State(state): State<AppState>,
    Extension(gp): Extension<GpScope>,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let res = responses_inner(&state, &headers, &body, gp.0).await;
    gzip::maybe_gzip_response(res, &headers).await
}

async fn responses_inner(
    state: &AppState,
    headers: &HeaderMap,
    body: &[u8],
    gp_scope: bool,
) -> Response {
    // 1. JSON 解析 / 对象校验
    let mut value: Value = match serde_json::from_slice(body) {
        Ok(v) => v,
        Err(e) => return errors::bad_request(crate::chat_proxy::json_decode_detail(&e)),
    };
    if !value.is_object() {
        return errors::bad_request("请求体须为 JSON 对象".to_string());
    }

    let reg = state.store.current();
    let original_model = value
        .get("model")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();

    // 2. 禁用 provider → 404（plain 形状，无 code）
    if let Some(msg) = dialect::check_disabled(&reg, &original_model) {
        return errors::responses_plain_error(&msg, 404);
    }

    // 3. GP 解析（命中成员 → 改写 body.model）
    let ctx_hint = dialect::est_ctx_hint(&value, "max_output_tokens");
    let health: HashMap<String, f64> = HashMap::new();
    let (member, gp_err) = gp::gp_translate(
        &reg,
        Some(&original_model),
        ctx_hint,
        gp_scope,
        &health,
        0.0,
    );
    if let Some(msg) = gp_err {
        return errors::responses_plain_error(&msg, 404);
    }
    let mut effective_model = original_model.clone();
    if let Some(m) = member {
        effective_model = m.clone();
        if let Some(obj) = value.as_object_mut() {
            obj.insert("model".to_string(), Value::String(m));
        }
    }

    // 4. 请求体转换（messages + 可选采样参数；不写 stream）
    let mut payload = Map::new();
    payload.insert("messages".to_string(), json!(input_to_messages(&value)));
    if let Some(v) = value.get("max_output_tokens") {
        if truthy(v) {
            payload.insert("max_tokens".to_string(), v.clone());
        }
    }
    if let Some(v) = value.get("temperature") {
        if !v.is_null() {
            payload.insert("temperature".to_string(), v.clone());
        }
    }
    if let Some(v) = value.get("top_p") {
        if !v.is_null() {
            payload.insert("top_p".to_string(), v.clone());
        }
    }

    // 5. 路由准备
    let prepared = match dialect::prepare(&reg, Some(&effective_model), false, ctx_hint) {
        Ok(p) => p,
        Err(PrepareError::Gp(msg)) => return errors::responses_plain_error(&msg, 404),
        Err(PrepareError::NoOnlineBackend) => {
            return errors::backend_unavailable("没有可用的在线后端".to_string())
        }
        Err(PrepareError::ProxyConfig(msg)) => return errors::proxy_config_error(msg),
    };
    payload.insert(
        "model".to_string(),
        Value::String(prepared.route.upstream.clone()),
    );
    let payload = Value::Object(payload);
    let auth = dialect::auth_headers(&prepared.route);
    let timeout_s = upstream::upstream_timeout_s();

    // 6. 上游调用（/chat/completions，非流式）
    let resp = match dialect::call_json(
        state,
        &prepared,
        "/chat/completions",
        &payload,
        &auth,
        timeout_s,
    )
    .await
    {
        Ok(r) => r,
        Err(r) => return r,
    };
    if resp.status >= 400 {
        if resp.status == 429 || (500..=599).contains(&resp.status) {
            let text = String::from_utf8_lossy(&resp.body);
            let (code, retry_header, val) = errors::authored_upstream_error(
                errors::classify(resp.status, &text),
                &prepared.route.name,
                Some(&prepared.route.upstream),
                &text,
                1,
                errors::retry_after_s(&resp.headers),
            );
            return authored_response((code, retry_header, val));
        }
        return errors::json_error_response_styled(&resp.body, resp.status, "responses");
    }

    // 7. 成功 → 组装 responses 形状
    match serde_json::from_slice::<Value>(&resp.body) {
        Ok(result) => {
            let out = build_response(&original_model, &result);
            gzip::json_response(StatusCode::OK, &out, headers, None)
        }
        Err(_) => errors::responses_non_json_upstream(),
    }
}
