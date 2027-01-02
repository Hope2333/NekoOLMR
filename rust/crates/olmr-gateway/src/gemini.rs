//! Gemini 方言端点（P1.3 T2；对齐 `gateway/gateway.py` `gemini_models` ↔ 6076-6095、
//! `gemini_generate` ↔ 6100-6230、`_gemini_to_openai`、`_openai_to_gemini`）。
//!
//! - `GET /v1beta/models`（GP 镜像下只列 GP 分组模型卡）
//! - `POST /v1beta/models/{model}:generateContent`（非流式）
//! - `POST /v1beta/models/{model}:streamGenerateContent`（SSE 流式）

use crate::dialect::{self, PrepareError};
use crate::errors;
use crate::gp;
use crate::gp_http::GpScope;
use crate::gzip;
use crate::sse::LineBuffer;
use crate::upstream;
use crate::AppState;
use axum::body::{Body, Bytes};
use axum::extract::{Extension, Path, State};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::Response;
use futures_util::stream;
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::convert::Infallible;
use std::fmt::Write as _;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tokio::sync::mpsc;

/// Python 真值语义。
fn py_truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().map(|x| x != 0.0).unwrap_or(true),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

/// Python `int(v or 0)` 的数字语义。
fn py_int(v: Option<&Value>) -> i64 {
    match v {
        Some(Value::Number(n)) => n
            .as_i64()
            .or_else(|| n.as_u64().map(|x| x as i64))
            .or_else(|| n.as_f64().map(|x| x as i64))
            .unwrap_or(0),
        Some(Value::String(s)) => s.trim().parse::<i64>().unwrap_or(0),
        Some(Value::Bool(b)) => i64::from(*b),
        _ => 0,
    }
}

/// Python f-string 的显示形式（缺省空串，对齐 `cfg.get('params', '')`）。
fn py_display(v: Option<&Value>) -> String {
    match v {
        None => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Number(n)) => n.to_string(),
        Some(Value::Bool(true)) => "True".to_string(),
        Some(Value::Bool(false)) => "False".to_string(),
        Some(Value::Null) => "None".to_string(),
        Some(other) => other.to_string(),
    }
}

/// Python `json.dumps(v, ensure_ascii=...)`（默认分隔符 `, ` 与 `: `）。
fn py_json_dumps(v: &Value, ensure_ascii: bool) -> String {
    let mut out = String::new();
    write_py_json(v, ensure_ascii, &mut out);
    out
}

fn write_py_json(v: &Value, ensure_ascii: bool, out: &mut String) {
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Number(n) => out.push_str(&n.to_string()),
        Value::String(s) => out.push_str(&py_json_string(s, ensure_ascii)),
        Value::Array(a) => {
            out.push('[');
            for (i, item) in a.iter().enumerate() {
                if i > 0 {
                    out.push_str(", ");
                }
                write_py_json(item, ensure_ascii, out);
            }
            out.push(']');
        }
        Value::Object(o) => {
            out.push('{');
            for (i, (k, val)) in o.iter().enumerate() {
                if i > 0 {
                    out.push_str(", ");
                }
                out.push_str(&py_json_string(k, ensure_ascii));
                out.push_str(": ");
                write_py_json(val, ensure_ascii, out);
            }
            out.push('}');
        }
    }
}

fn py_json_string(s: &str, ensure_ascii: bool) -> String {
    let mut out = String::from("\"");
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 => {
                let _ = write!(&mut out, "\\u{:04x}", c as u32);
            }
            c if ensure_ascii && (c as u32) > 0x7f => {
                let code = c as u32;
                if code <= 0xffff {
                    let _ = write!(&mut out, "\\u{:04x}", code);
                } else {
                    let v = code - 0x10000;
                    let hi = 0xd800 + (v >> 10);
                    let lo = 0xdc00 + (v & 0x3ff);
                    let _ = write!(&mut out, "\\u{:04x}\\u{:04x}", hi, lo);
                }
            }
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

/// `call_` 默认 id 的 12 位随机 hex。
fn hex12() -> String {
    use sha1::{Digest, Sha1};
    use std::sync::atomic::{AtomicU64, Ordering};
    static COUNTER: AtomicU64 = AtomicU64::new(0);
    let n = COUNTER.fetch_add(1, Ordering::Relaxed);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let seed = format!("{}:{}:{}", nanos, std::process::id(), n);
    let digest = Sha1::digest(seed.as_bytes());
    let mut out = String::with_capacity(12);
    for b in &digest[..6] {
        let _ = write!(&mut out, "{:02x}", b);
    }
    out
}

fn data_url(media_type: Option<&str>, data: &str) -> String {
    let mt = media_type.filter(|s| !s.is_empty()).unwrap_or("image/png");
    format!("data:{mt};base64,{data}")
}

/// `choices[0]`（缺失/非对象 → 空对象）。
fn safe_choice(result: &Value) -> Map<String, Value> {
    result
        .get("choices")
        .and_then(|v| v.as_array())
        .and_then(|a| a.first())
        .and_then(|v| v.as_object())
        .cloned()
        .unwrap_or_default()
}

const GEMINI_FINISH_STOP: &str = "STOP";

fn gemini_finish(reason: Option<&Value>) -> &'static str {
    match reason.and_then(|v| v.as_str()) {
        Some("length") => "MAX_TOKENS",
        _ => GEMINI_FINISH_STOP,
    }
}

/// `GET /v1beta/models`（对齐 `gateway/gateway.py:6076-6095`）。
pub async fn gemini_models(
    State(state): State<AppState>,
    Extension(gp): Extension<GpScope>,
    headers: HeaderMap,
) -> Response {
    let reg = state.store.current();
    let models: Vec<Value> = if gp.0 {
        gp::model_cards(&reg)
            .into_iter()
            .map(|card| {
                let id = card.get("id").and_then(|v| v.as_str()).unwrap_or("");
                let canon = id.strip_prefix("GP/").unwrap_or(id);
                json!({
                    "name": format!("models/{id}"),
                    "displayName": canon,
                    "description": "GP grouped model",
                    "inputTokenLimit": card.get("context_length").cloned().unwrap_or(json!(32768)),
                    "outputTokenLimit": 8192,
                    "supportedGenerationMethods": ["generateContent", "streamGenerateContent"],
                })
            })
            .collect()
    } else {
        reg.models()
            .iter()
            .map(|(name, cfg)| {
                let params = py_display(cfg.get("params"));
                let quant = py_display(cfg.get("quant"));
                let description = format!("local {params} {quant}").trim().to_string();
                let ctx = cfg
                    .get("ctx")
                    .filter(|v| py_truthy(v))
                    .map(|v| py_int(Some(v)))
                    .unwrap_or(32768);
                json!({
                    "name": format!("models/{name}"),
                    "displayName": name,
                    "description": description,
                    "inputTokenLimit": ctx,
                    "outputTokenLimit": 8192,
                    "supportedGenerationMethods": ["generateContent", "streamGenerateContent"],
                })
            })
            .collect()
    };
    let payload = json!({"models": models});
    gzip::json_response(StatusCode::OK, &payload, &headers, None)
}

/// Gemini `generateContent` 请求 → OpenAI `/chat/completions` 请求体。
pub fn gemini_to_openai(body: &Value) -> Value {
    let mut messages: Vec<Value> = Vec::new();

    let system = body
        .get("systemInstruction")
        .filter(|v| py_truthy(v))
        .or_else(|| body.get("system_instruction").filter(|v| py_truthy(v)));
    if let Some(Value::Object(sys)) = system {
        let mut text = String::new();
        if let Some(Value::Array(parts)) = sys.get("parts") {
            for p in parts {
                if let Some(o) = p.as_object() {
                    if let Some(s) = o.get("text").and_then(|v| v.as_str()) {
                        text.push_str(s);
                    }
                }
            }
        }
        if !text.is_empty() {
            messages.push(json!({"role": "system", "content": text}));
        }
    }

    if let Some(Value::Array(contents)) = body.get("contents") {
        for entry in contents {
            let Some(e) = entry.as_object() else {
                continue;
            };
            let role = if e.get("role").and_then(|v| v.as_str()) == Some("model") {
                "assistant"
            } else {
                "user"
            };
            let mut parts: Vec<Value> = Vec::new();
            let mut tool_calls: Vec<Value> = Vec::new();
            if let Some(Value::Array(entry_parts)) = e.get("parts") {
                for part in entry_parts {
                    let Some(p) = part.as_object() else {
                        continue;
                    };
                    // text
                    if let Some(t) = p.get("text") {
                        parts.push(json!({"type": "text", "text": t.clone()}));
                    }
                    // inlineData / inline_data
                    let inline = p
                        .get("inlineData")
                        .filter(|v| py_truthy(v))
                        .or_else(|| p.get("inline_data").filter(|v| py_truthy(v)));
                    if let Some(Value::Object(inl)) = inline {
                        let mt = inl
                            .get("mimeType")
                            .filter(|v| py_truthy(v))
                            .or_else(|| inl.get("mime_type").filter(|v| py_truthy(v)))
                            .and_then(|v| v.as_str());
                        let data = inl.get("data").and_then(|v| v.as_str()).unwrap_or("");
                        parts.push(json!({
                            "type": "image_url",
                            "image_url": {"url": data_url(mt, data)}
                        }));
                    }
                    // functionCall / function_call
                    let fc = p
                        .get("functionCall")
                        .filter(|v| py_truthy(v))
                        .or_else(|| p.get("function_call").filter(|v| py_truthy(v)));
                    if let Some(Value::Object(fco)) = fc {
                        if let Some(name) = fco.get("name").filter(|v| py_truthy(v)) {
                            let id = fco
                                .get("id")
                                .filter(|v| py_truthy(v))
                                .cloned()
                                .unwrap_or_else(|| json!(format!("call_{}", hex12())));
                            let args = fco
                                .get("args")
                                .filter(|v| py_truthy(v))
                                .cloned()
                                .unwrap_or_else(|| json!({}));
                            tool_calls.push(json!({
                                "id": id,
                                "type": "function",
                                "function": {
                                    "name": name.clone(),
                                    "arguments": py_json_dumps(&args, true),
                                }
                            }));
                        }
                    }
                    // functionResponse / function_response
                    let fr = p
                        .get("functionResponse")
                        .filter(|v| py_truthy(v))
                        .or_else(|| p.get("function_response").filter(|v| py_truthy(v)));
                    if let Some(Value::Object(fro)) = fr {
                        let tool_call_id = fro
                            .get("id")
                            .filter(|v| py_truthy(v))
                            .or_else(|| fro.get("name").filter(|v| py_truthy(v)))
                            .cloned()
                            .unwrap_or_else(|| json!(""));
                        let response = fro
                            .get("response")
                            .filter(|v| py_truthy(v))
                            .cloned()
                            .unwrap_or_else(|| json!({}));
                        messages.push(json!({
                            "role": "tool",
                            "tool_call_id": tool_call_id,
                            "content": py_json_dumps(&response, false),
                        }));
                    }
                }
            }
            if !tool_calls.is_empty() {
                let text_concat: String = parts
                    .iter()
                    .filter(|p| p.get("type").and_then(|v| v.as_str()) == Some("text"))
                    .filter_map(|p| p.get("text").and_then(|v| v.as_str()))
                    .collect::<Vec<_>>()
                    .join("");
                let content = if text_concat.is_empty() {
                    Value::Null
                } else {
                    json!(text_concat)
                };
                messages.push(json!({
                    "role": "assistant",
                    "content": content,
                    "tool_calls": tool_calls,
                }));
            } else if parts.len() == 1
                && parts[0].get("type").and_then(|v| v.as_str()) == Some("text")
            {
                messages.push(json!({
                    "role": role,
                    "content": parts[0].get("text").cloned().unwrap_or(Value::Null),
                }));
            } else if !parts.is_empty() {
                messages.push(json!({"role": role, "content": Value::Array(parts)}));
            }
        }
    }

    let mut payload = Map::new();
    payload.insert("messages".to_string(), Value::Array(messages));

    // tools：functionDeclarations → OpenAI tools
    let mut fn_decls: Vec<Value> = Vec::new();
    if let Some(Value::Array(tools)) = body.get("tools") {
        for tool in tools {
            let Some(t) = tool.as_object() else {
                continue;
            };
            if let Some(Value::Array(decls)) = t.get("functionDeclarations") {
                for d in decls {
                    if d.is_object() {
                        fn_decls.push(d.clone());
                    }
                }
            }
        }
    }
    let mut oai_tools: Vec<Value> = Vec::new();
    for d in &fn_decls {
        let Some(obj) = d.as_object() else { continue };
        let Some(name) = obj.get("name").filter(|v| py_truthy(v)) else {
            continue;
        };
        let description = obj
            .get("description")
            .filter(|v| py_truthy(v))
            .cloned()
            .unwrap_or_else(|| json!(""));
        let parameters = obj
            .get("parameters")
            .filter(|v| py_truthy(v))
            .cloned()
            .unwrap_or_else(|| json!({"type": "object", "properties": {}}));
        oai_tools.push(json!({
            "type": "function",
            "function": {
                "name": name.clone(),
                "description": description,
                "parameters": parameters,
            }
        }));
    }
    if !oai_tools.is_empty() {
        payload.insert("tools".to_string(), Value::Array(oai_tools));
    }

    // generationConfig / generation_config
    let config = body
        .get("generationConfig")
        .filter(|v| py_truthy(v))
        .or_else(|| body.get("generation_config").filter(|v| py_truthy(v)))
        .and_then(|v| v.as_object());
    if let Some(c) = config {
        if let Some(v) = c.get("maxOutputTokens").filter(|v| py_truthy(v)) {
            payload.insert("max_tokens".to_string(), v.clone());
        }
        if let Some(v) = c.get("temperature") {
            if !v.is_null() {
                payload.insert("temperature".to_string(), v.clone());
            }
        }
        if let Some(v) = c.get("topP") {
            if !v.is_null() {
                payload.insert("top_p".to_string(), v.clone());
            }
        }
        if let Some(v) = c.get("stopSequences").filter(|v| py_truthy(v)) {
            payload.insert("stop".to_string(), v.clone());
        }
    }

    Value::Object(payload)
}

/// OpenAI `/chat/completions` 响应 → Gemini 响应体。
pub fn openai_to_gemini(result: &Value, name: &str) -> Value {
    let choice = safe_choice(result);
    let usage = result.get("usage").and_then(|v| v.as_object());
    let msg = choice.get("message").and_then(|v| v.as_object());

    let mut parts: Vec<Value> = Vec::new();
    let mut has_tool_calls = false;
    if let Some(m) = msg {
        if let Some(content) = m.get("content") {
            if py_truthy(content) {
                parts.push(json!({"text": content.clone()}));
            }
        }
        if let Some(tcs) = m.get("tool_calls") {
            if py_truthy(tcs) {
                has_tool_calls = true;
            }
        }
        if let Some(Value::Array(tcs)) = m.get("tool_calls") {
            for tc in tcs {
                let Some(t) = tc.as_object() else { continue };
                if t.get("type").and_then(|v| v.as_str()) != Some("function") {
                    continue;
                }
                let fn_obj = t.get("function").and_then(|v| v.as_object());
                let fn_name = fn_obj
                    .and_then(|f| f.get("name"))
                    .filter(|v| py_truthy(v))
                    .cloned()
                    .unwrap_or_else(|| json!("unknown"));
                let args_raw = fn_obj
                    .and_then(|f| f.get("arguments"))
                    .filter(|v| py_truthy(v));
                let args_val = match args_raw {
                    Some(Value::String(s)) => serde_json::from_str::<Value>(s).unwrap_or_else(|_| json!({})),
                    _ => json!({}),
                };
                let id = t
                    .get("id")
                    .filter(|v| py_truthy(v))
                    .cloned()
                    .unwrap_or_else(|| json!(""));
                parts.push(json!({
                    "functionCall": {
                        "name": fn_name,
                        "args": args_val,
                        "id": id,
                    }
                }));
            }
        }
    }
    if parts.is_empty() {
        parts.push(json!({"text": ""}));
    }

    let finish = if has_tool_calls {
        Some(json!("tool_calls"))
    } else {
        choice.get("finish_reason").cloned()
    };
    let finish_reason = gemini_finish(finish.as_ref());

    let usage_val = |key: &str| -> Value {
        match usage.and_then(|u| u.get(key)) {
            Some(v) if py_truthy(v) => v.clone(),
            _ => json!(0),
        }
    };

    json!({
        "candidates": [{
            "content": {"parts": parts, "role": "model"},
            "finishReason": finish_reason,
            "index": 0,
        }],
        "usageMetadata": {
            "promptTokenCount": usage_val("prompt_tokens"),
            "candidatesTokenCount": usage_val("completion_tokens"),
            "totalTokenCount": usage_val("total_tokens"),
        },
        "modelVersion": name,
    })
}

// ---------------------------------------------------------------------------
// 流式中继
// ---------------------------------------------------------------------------

type FrameSender = mpsc::Sender<Result<Bytes, Infallible>>;

enum LineAction {
    Continue,
    Done,
    Closed,
}

async fn send_frame(tx: &FrameSender, frame: &Value) -> LineAction {
    let mut s = String::from("data: ");
    match serde_json::to_string(frame) {
        Ok(js) => s.push_str(&js),
        Err(_) => return LineAction::Continue,
    }
    s.push_str("\n\n");
    if tx.send(Ok(Bytes::from(s))).await.is_err() {
        LineAction::Closed
    } else {
        LineAction::Continue
    }
}

async fn process_line(
    line: &str,
    usage_meta: &mut Option<Map<String, Value>>,
    tx: &FrameSender,
) -> LineAction {
    let trimmed = line.trim();
    if trimmed.is_empty() || !trimmed.starts_with("data:") {
        return LineAction::Continue;
    }
    let payload = trimmed[5..].trim();
    if payload == "[DONE]" {
        return LineAction::Done;
    }
    let chunk: Value = match serde_json::from_str(payload) {
        Ok(v) => v,
        Err(_) => return LineAction::Continue,
    };
    if let Some(u) = chunk.get("usage").and_then(|v| v.as_object()) {
        if !u.is_empty() {
            *usage_meta = Some(u.clone());
        }
    }
    let choice = safe_choice(&chunk);
    let Some(delta) = choice.get("delta").and_then(|v| v.as_object()) else {
        return LineAction::Continue;
    };
    let mut parts: Vec<Value> = Vec::new();
    if let Some(content) = delta.get("content") {
        if py_truthy(content) {
            parts.push(json!({"text": content.clone()}));
        }
    }
    if let Some(tcs) = delta.get("tool_calls").and_then(|v| v.as_array()) {
        for tc in tcs {
            let Some(tco) = tc.as_object() else { continue };
            let fn_obj = tco.get("function").and_then(|v| v.as_object());
            let args_frag = fn_obj
                .and_then(|f| f.get("arguments"))
                .filter(|v| py_truthy(v));
            if let Some(args) = args_frag {
                let name = fn_obj
                    .and_then(|f| f.get("name"))
                    .filter(|v| py_truthy(v))
                    .cloned()
                    .unwrap_or_else(|| json!("unknown"));
                let id = tco
                    .get("id")
                    .filter(|v| py_truthy(v))
                    .cloned()
                    .unwrap_or_else(|| json!(""));
                parts.push(json!({
                    "functionCall": {"name": name, "args": args.clone(), "id": id}
                }));
            }
        }
    }
    if parts.is_empty() {
        return LineAction::Continue;
    }
    let frame = json!({
        "candidates": [{
            "content": {"parts": parts, "role": "model"},
            "index": 0,
        }]
    });
    send_frame(tx, &frame).await
}

fn make_final_frame(usage_meta: &Option<Map<String, Value>>) -> Value {
    let mut obj = json!({
        "candidates": [{
            "content": {"parts": [{"text": ""}], "role": "model"},
            "finishReason": "STOP",
            "index": 0,
        }]
    });
    if let Some(u) = usage_meta {
        if !u.is_empty() {
            let pt = py_int(u.get("prompt_tokens"));
            let ct = py_int(u.get("completion_tokens"));
            if let Some(o) = obj.as_object_mut() {
                o.insert(
                    "usageMetadata".to_string(),
                    json!({
                        "promptTokenCount": pt,
                        "candidatesTokenCount": ct,
                        "totalTokenCount": pt + ct,
                    }),
                );
            }
        }
    }
    obj
}

async fn gemini_relay_task(
    mut resp: reqwest::Response,
    tx: FrameSender,
    read_timeout: Duration,
) {
    let mut buf = LineBuffer::new();
    let mut usage_meta: Option<Map<String, Value>> = None;
    let mut done = false;
    loop {
        match tokio::time::timeout(read_timeout, resp.chunk()).await {
            Ok(Ok(Some(bytes))) => {
                for line in buf.push_bytes(&bytes) {
                    match process_line(&line, &mut usage_meta, &tx).await {
                        LineAction::Continue => {}
                        LineAction::Done => {
                            done = true;
                            break;
                        }
                        LineAction::Closed => return,
                    }
                }
                if done {
                    break;
                }
            }
            Ok(Ok(None)) => {
                if let Some(line) = buf.finish() {
                    match process_line(&line, &mut usage_meta, &tx).await {
                        LineAction::Continue | LineAction::Done => {}
                        LineAction::Closed => return,
                    }
                }
                break;
            }
            Ok(Err(_)) | Err(_) => return,
        }
    }
    let frame = make_final_frame(&usage_meta);
    let _ = send_frame(&tx, &frame).await;
}

fn sse_response(body: Body) -> Response {
    let mut res = Response::new(body);
    *res.status_mut() = StatusCode::OK;
    res.headers_mut().insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("text/event-stream; charset=utf-8"),
    );
    res
}

fn read_timeout_of(timeout_s: f64) -> Duration {
    let secs = if timeout_s.is_finite() && timeout_s > 0.0 {
        timeout_s
    } else {
        upstream::DEFAULT_UPSTREAM_TIMEOUT_S
    };
    Duration::from_secs_f64(secs)
}

// ---------------------------------------------------------------------------
// 端点
// ---------------------------------------------------------------------------

/// `POST /v1beta/models/{model_path}`：按后缀分派流式/非流式。
pub async fn gemini_generate(
    State(state): State<AppState>,
    Path(model_path): Path<String>,
    Extension(gp): Extension<GpScope>,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let res = gemini_generate_inner(&state, &model_path, gp.0, &headers, &body).await;
    gzip::maybe_gzip_response(res, &headers).await
}

async fn gemini_generate_inner(
    state: &AppState,
    model_path: &str,
    gp_scope: bool,
    headers: &HeaderMap,
    body: &[u8],
) -> Response {
    let streaming = model_path.ends_with(":streamGenerateContent");
    let base = model_path
        .rsplit_once(':')
        .map(|(a, _)| a)
        .unwrap_or(model_path);
    let mut raw_name = base.strip_prefix("models/").unwrap_or(base).to_string();

    // 1. JSON 解析 / 对象校验
    let value: Value = match serde_json::from_slice(body) {
        Ok(v) => v,
        Err(e) => return errors::bad_request(crate::chat_proxy::json_decode_detail(&e)),
    };
    if !value.is_object() {
        return errors::bad_request("请求体须为 JSON 对象".to_string());
    }

    let reg = state.store.current();

    // 2. 禁用 provider → 404（Gemini 错误形状）
    if let Some(msg) = dialect::check_disabled(&reg, &raw_name) {
        return errors::gemini_not_found(&msg);
    }

    // 3. GP 解析（/GP 镜像下 scope=true）
    let gen_cfg = value
        .get("generationConfig")
        .filter(|v| py_truthy(v))
        .or_else(|| value.get("generation_config").filter(|v| py_truthy(v)));
    let ctx_hint = gen_cfg
        .map(|c| dialect::est_ctx_hint(c, "maxOutputTokens"))
        .unwrap_or(0);
    let health: HashMap<String, f64> = HashMap::new();
    let (member, gp_err) = gp::gp_translate(&reg, Some(&raw_name), ctx_hint, gp_scope, &health, 0.0);
    if let Some(msg) = gp_err {
        return errors::gemini_not_found(&msg);
    }
    if let Some(m) = member {
        raw_name = m;
    }

    // 4. 路由准备
    let prepared = match dialect::prepare(&reg, Some(&raw_name), false, ctx_hint) {
        Ok(p) => p,
        Err(PrepareError::Gp(msg)) => return errors::gemini_not_found(&msg),
        Err(PrepareError::NoOnlineBackend) => {
            return errors::backend_unavailable("没有可用的在线后端".to_string())
        }
        Err(PrepareError::ProxyConfig(msg)) => return errors::proxy_config_error(msg),
    };

    // 5. 请求转换
    let mut payload = gemini_to_openai(&value);
    if let Some(obj) = payload.as_object_mut() {
        obj.insert("model".to_string(), Value::String(prepared.route.upstream.clone()));
    }
    let auth = dialect::auth_headers(&prepared.route);
    let timeout_s = upstream::upstream_timeout_s();

    // 6. 流式
    if streaming {
        let mut up = payload.clone();
        if let Some(obj) = up.as_object_mut() {
            obj.insert("stream".to_string(), Value::Bool(true));
        }
        let resp = match dialect::open_stream(
            state,
            &prepared,
            "/chat/completions",
            &up,
            &auth,
            timeout_s,
        )
        .await
        {
            Ok(r) => r,
            Err(r) => return r,
        };
        let status = resp.status().as_u16();
        if status >= 400 {
            let raw = tokio::time::timeout(read_timeout_of(timeout_s), resp.bytes())
                .await
                .ok()
                .and_then(|r| r.ok())
                .unwrap_or_default();
            let text = String::from_utf8_lossy(&raw);
            let msg = errors::upstream_error_message(&text);
            let frame_val = errors::error_payload("gemini", &msg, 400);
            let frame = format!(
                "data: {}\n\n",
                serde_json::to_string(&frame_val).expect("Value 序列化不会失败")
            );
            return sse_response(Body::from(frame));
        }
        let (tx, rx) = mpsc::channel::<Result<Bytes, Infallible>>(16);
        let read_timeout = read_timeout_of(timeout_s);
        tokio::spawn(async move {
            gemini_relay_task(resp, tx, read_timeout).await;
        });
        let body_stream = stream::unfold(rx, |mut rx| async move {
            rx.recv().await.map(|item| (item, rx))
        });
        let _ = headers;
        return sse_response(Body::from_stream(body_stream));
    }

    // 7. 非流式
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
        let text = String::from_utf8_lossy(&resp.body);
        let msg = errors::upstream_error_message(&text);
        return json_response_with_status(resp.status, &errors::error_payload("gemini", &msg, resp.status));
    }
    match serde_json::from_slice::<Value>(&resp.body) {
        Ok(result) => {
            let out = openai_to_gemini(&result, &prepared.route.name);
            gzip::json_response(StatusCode::OK, &out, headers, None)
        }
        Err(_) => errors::responses_non_json_upstream(),
    }
}

fn json_response_with_status(status: u16, value: &Value) -> Response {
    let bytes = serde_json::to_vec(value).expect("serde_json::Value 序列化不会失败");
    let mut res = Response::new(Body::from(bytes));
    *res.status_mut() = StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
    res.headers_mut().insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("application/json"),
    );
    res
}