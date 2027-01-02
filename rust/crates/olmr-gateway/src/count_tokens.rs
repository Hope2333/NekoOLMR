//! `/v1/messages/count_tokens`（P1.3 T4；对齐 `gateway/gateway.py:4923-4949`）。
//!
//! - 不调用 GP 翻译（Python `anthropic_count_tokens` 只 `route(body.model)`）；
//! - `payload = anthropic_to_openai(body)` → `flatten`（只展平 messages，
//!   不含 tools）；
//! - DeepSeek 分支留钩子（`deepseek_count` 恒 `None`，P1.5 接 tokenizer）；
//! - 否则独立一次性客户端 `POST {root}/tokenize {"content": flat}`（120s，
//!   不带 key 头、不走池）；成功 200 + `tokens` 数组 → `{"input_tokens": len}`；
//!   其它/异常 → `{"input_tokens": max(1, chars/3)}`（始终 200）。

use crate::anthropic;
use crate::errors;
use crate::gp_http::GpScope;
use crate::gzip;
use crate::upstream;
use crate::AppState;
use axum::body::Bytes;
use axum::extract::{Extension, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::Response;
use serde_json::{json, Value};
use std::time::Duration;

/// Python f-string 的显示语义。
fn py_display(v: Option<&Value>) -> String {
    match v {
        None => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Null) => "None".to_string(),
        Some(Value::Bool(true)) => "True".to_string(),
        Some(Value::Bool(false)) => "False".to_string(),
        Some(Value::Number(n)) => n.to_string(),
        Some(other) => other.to_string(),
    }
}

/// `gateway/token_count.py:38` `is_deepseek_model`。
pub fn is_deepseek_model(name: &str) -> bool {
    name.to_lowercase().contains("deepseek")
}

/// DeepSeek V4 tokenizer 钩子（P1.3 恒 `None`，P1.5 接入）。
pub fn deepseek_count(_text: &str) -> Option<usize> {
    None
}

/// `anthropic_count_tokens` 的展平（`:4935-4944`）：只展平 `payload["messages"]`，
/// 不含 tools。
pub fn flatten(payload: &Value) -> String {
    let mut pieces: Vec<String> = Vec::new();
    if let Some(Value::Array(messages)) = payload.get("messages") {
        for msg in messages {
            let Some(m) = msg.as_object() else {
                continue;
            };
            match m.get("content") {
                Some(Value::String(s)) => pieces.push(s.clone()),
                Some(Value::Array(parts)) => {
                    for p in parts {
                        if let Some(o) = p.as_object() {
                            if let Some(t) = o.get("text") {
                                pieces.push(py_display(Some(t)));
                            } else {
                                pieces.push(String::new());
                            }
                        }
                    }
                }
                _ => {}
            }
            if let Some(Value::Array(calls)) = m.get("tool_calls") {
                for call in calls {
                    let Some(c) = call.as_object() else {
                        continue;
                    };
                    let fn_obj = c.get("function").and_then(|v| v.as_object());
                    let name = fn_obj
                        .and_then(|f| f.get("name"))
                        .map(|v| py_display(Some(v)))
                        .unwrap_or_default();
                    let args = fn_obj
                        .and_then(|f| f.get("arguments"))
                        .map(|v| py_display(Some(v)))
                        .unwrap_or_default();
                    pieces.push(format!("{name} {args}"));
                }
            }
        }
    }
    pieces.join("\n")
}

/// `POST /v1/messages/count_tokens`（对齐 `gateway/gateway.py:4923-4949`）。
pub async fn count_tokens(
    State(state): State<AppState>,
    Extension(_gp): Extension<GpScope>,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    // 1. JSON 解析 / 对象校验
    let value: Value = match serde_json::from_slice(&body) {
        Ok(v) => v,
        Err(e) => return errors::bad_request(crate::chat_proxy::json_decode_detail(&e)),
    };
    if !value.is_object() {
        return errors::bad_request("请求体须为 JSON 对象".to_string());
    }

    let reg = state.store.current();
    let model = value
        .get("model")
        .and_then(|v| v.as_str())
        .unwrap_or("");

    // 2. route(model, max_tokens or 0)：不调用 GP 翻译（对齐 Python）
    let route = match upstream::resolve_route(&reg, model) {
        Ok(r) => r,
        Err(_) => return errors::backend_unavailable("没有可用的在线后端".to_string()),
    };

    // 3. payload → flatten
    let payload = anthropic::to_openai(&value);
    let flat = flatten(&payload);

    // 4. DeepSeek 分支（钩子恒 None）
    if is_deepseek_model(model) || is_deepseek_model(&route.name) {
        if let Some(n) = deepseek_count(&flat) {
            let out = json!({"input_tokens": n.max(1)});
            return gzip::json_response(StatusCode::OK, &out, &headers, None);
        }
    }

    // 5. 上游 /tokenize（独立一次性客户端，120s，不带 key 头）
    let base = upstream::base_url(&route.cfg);
    let root = if base.ends_with("/v1") {
        &base[..base.len() - 3]
    } else {
        base.as_str()
    };
    let url = format!("{root}/tokenize");
    if let Some(n) = try_tokenize(&url, &flat).await {
        let out = json!({"input_tokens": n});
        return gzip::json_response(StatusCode::OK, &out, &headers, None);
    }

    // 6. 回退启发式：max(1, chars / 3)
    let out = json!({"input_tokens": (flat.chars().count() / 3).max(1)});
    gzip::json_response(StatusCode::OK, &out, &headers, None)
}

async fn try_tokenize(url: &str, flat: &str) -> Option<usize> {
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(120))
        .build()
        .ok()?;
    let body_bytes = serde_json::to_vec(&json!({"content": flat})).ok()?;
    let resp = client
        .post(url)
        .header("content-type", "application/json")
        .body(body_bytes)
        .send()
        .await
        .ok()?;
    if resp.status().as_u16() != 200 {
        return None;
    }
    let raw = resp.bytes().await.ok()?;
    let body: Value = serde_json::from_slice(&raw).ok()?;
    match body.get("tokens") {
        Some(Value::Array(tokens)) => Some(tokens.len()),
        None => Some(0),
        Some(_) => None,
    }
}
