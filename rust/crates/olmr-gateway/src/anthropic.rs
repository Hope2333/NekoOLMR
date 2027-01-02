//! `/v1/messages` Anthropic 方言端点（P1.3 T4；对齐 `gateway/gateway.py:4591-4921`）。
//!
//! - `anthropic_to_openai`（system/messages/tool_use/tool_result/image/tools/
//!   tool_choice/parallel_tool_calls）逐条对齐 Python；
//! - `_openai_message_to_anthropic_blocks` + `ANTHROPIC_STOP`；
//! - `StreamState` 纯状态机（message_start / content_block_start /
//!   content_block_delta / content_block_stop / message_delta / message_stop /
//!   error 中断）；
//! - 非流式：上游 `>=400` → anthropic 形状 + 上游状态码；2xx 非 JSON → 502；
//! - 流式：上游 `>=400` → 非 SSE 的 anthropic JSON 错误 + 上游状态码。

use crate::dialect::{self, PrepareError};
use crate::errors;
use crate::gp;
use crate::gp_http::GpScope;
use crate::gzip;
use crate::sse::LineBuffer;
use crate::upstream;
use crate::AppState;
use axum::body::{Body, Bytes};
use axum::extract::{Extension, State};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::Response;
use futures_util::stream;
use serde_json::{json, Map, Value};
use sha1::{Digest, Sha1};
use std::collections::{BTreeMap, HashMap};
use std::convert::Infallible;
use std::fmt::Write as _;
use std::sync::atomic::{AtomicU64, Ordering};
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

/// Python `str(v)`（用于 `str(name)` / 列表/字典显示）。
fn py_str(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Null => "None".to_string(),
        Value::Bool(true) => "True".to_string(),
        Value::Bool(false) => "False".to_string(),
        Value::Number(n) => n.to_string(),
        Value::Array(a) => {
            let items: Vec<String> = a.iter().map(py_repr).collect();
            format!("[{}]", items.join(", "))
        }
        Value::Object(o) => {
            let items: Vec<String> = o
                .iter()
                .map(|(k, val)| format!("{}: {}", py_repr(&Value::String(k.clone())), py_repr(val)))
                .collect();
            format!("{{{}}}", items.join(", "))
        }
    }
}

/// Python `repr(v)`（字符串单引号）。
fn py_repr(v: &Value) -> String {
    match v {
        Value::String(s) => {
            let escaped = s.replace('\\', "\\\\").replace('\'', "\\'");
            format!("'{escaped}'")
        }
        other => py_str(other),
    }
}

/// Python `str(v or "")` 语义的字符串化。
fn py_str_or_empty(v: Option<&Value>) -> String {
    match v {
        Some(x) if py_truthy(x) => py_str(x),
        _ => String::new(),
    }
}

/// Python `int(v or 0)`。
fn py_int_or0(v: Option<&Value>) -> i64 {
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

/// `_anthropic_tools_to_openai`（`gateway/gateway.py:4591-4607`）。
pub fn tools_to_openai(tools: &Value) -> Vec<Value> {
    let mut out: Vec<Value> = Vec::new();
    let Some(arr) = tools.as_array() else {
        return out;
    };
    for tool in arr {
        let Some(t) = tool.as_object() else {
            continue;
        };
        let name = t.get("name");
        if !name.map(py_truthy).unwrap_or(false) {
            continue;
        }
        let mut f = Map::new();
        f.insert("name".to_string(), json!(py_str(name.unwrap())));
        if let Some(desc) = t.get("description") {
            if py_truthy(desc) {
                f.insert("description".to_string(), json!(py_str(desc)));
            }
        }
        let schema = t.get("input_schema");
        let parameters = match schema {
            Some(v) if v.is_object() => v.clone(),
            _ => json!({"type": "object", "properties": {}}),
        };
        f.insert("parameters".to_string(), parameters);
        out.push(json!({"type": "function", "function": Value::Object(f)}));
    }
    out
}

/// `_anthropic_tool_choice`（`gateway/gateway.py:4609-4623`）。
pub fn tool_choice_to_openai(choice: &Value) -> Option<Value> {
    let c = choice.as_object()?;
    let kind = c.get("type").and_then(|v| v.as_str());
    match kind {
        Some("auto") => Some(json!("auto")),
        Some("any") => Some(json!("required")),
        Some("none") => Some(json!("none")),
        Some("tool") if c.get("name").map(py_truthy).unwrap_or(false) => Some(json!({
            "type": "function",
            "function": {"name": py_str(c.get("name").unwrap())},
        })),
        _ => None,
    }
}

/// `_tool_result_text`（`gateway/gateway.py:4625-4637`）。
pub fn tool_result_text(inner: &Value) -> String {
    match inner {
        Value::String(s) => s.clone(),
        Value::Array(items) => {
            let texts: Vec<String> = items
                .iter()
                .filter_map(|p| {
                    let o = p.as_object()?;
                    if o.get("type").and_then(|v| v.as_str()) == Some("text") {
                        Some(
                            o.get("text")
                                .map(py_str)
                                .unwrap_or_default(),
                        )
                    } else {
                        None
                    }
                })
                .collect();
            if !texts.is_empty() {
                return texts.concat();
            }
            py_json_dumps(inner, false)
        }
        Value::Null => String::new(),
        other => py_str(other),
    }
}

/// `anthropic_to_openai`（`gateway/gateway.py:4639-4725`）。
pub fn to_openai(body: &Value) -> Value {
    let mut messages: Vec<Value> = Vec::new();

    match body.get("system") {
        Some(Value::String(s)) if !s.is_empty() => {
            messages.push(json!({"role": "system", "content": s}));
        }
        Some(Value::Array(parts)) => {
            let text: String = parts
                .iter()
                .filter_map(|p| p.as_object())
                .map(|o| o.get("text").map(py_str).unwrap_or_default())
                .collect();
            if !text.is_empty() {
                messages.push(json!({"role": "system", "content": text}));
            }
        }
        _ => {}
    }

    if let Some(Value::Array(msgs)) = body.get("messages") {
        for message in msgs {
            let Some(m) = message.as_object() else {
                continue;
            };
            let role = if m.get("role").and_then(|v| v.as_str()) == Some("assistant") {
                "assistant"
            } else {
                "user"
            };
            let content = m.get("content");
            if let Some(Value::String(s)) = content {
                messages.push(json!({"role": role, "content": s}));
                continue;
            }

            if role == "assistant" {
                let mut parts: Vec<Value> = Vec::new();
                let mut tool_calls: Vec<Value> = Vec::new();
                let blocks: Vec<&Value> = content
                    .and_then(|v| v.as_array())
                    .map(|a| a.iter().collect())
                    .unwrap_or_default();
                for block in blocks {
                    let Some(b) = block.as_object() else {
                        continue;
                    };
                    match b.get("type").and_then(|v| v.as_str()) {
                        Some("text") if b.get("text").map(py_truthy).unwrap_or(false) => {
                            parts.push(json!({"type": "text", "text": b.get("text").unwrap()}));
                        }
                        Some("tool_use") => {
                            let id = match b.get("id") {
                                Some(v) if py_truthy(v) => py_str(v),
                                _ => format!("toolu_{}", hex24()),
                            };
                            let name = match b.get("name") {
                                Some(v) if py_truthy(v) => py_str(v),
                                _ => "unknown".to_string(),
                            };
                            let input = match b.get("input") {
                                Some(v) if py_truthy(v) => v.clone(),
                                _ => json!({}),
                            };
                            tool_calls.push(json!({
                                "id": id,
                                "type": "function",
                                "function": {
                                    "name": name,
                                    "arguments": py_json_dumps(&input, false),
                                }
                            }));
                        }
                        _ => {}
                    }
                }
                if !tool_calls.is_empty() {
                    let mut msg = Map::new();
                    msg.insert("role".to_string(), json!("assistant"));
                    msg.insert("tool_calls".to_string(), Value::Array(tool_calls));
                    if !parts.is_empty() {
                        msg.insert("content".to_string(), Value::Array(parts));
                    }
                    messages.push(Value::Object(msg));
                } else if !parts.is_empty() {
                    messages.push(json!({"role": "assistant", "content": parts}));
                }
                continue;
            }

            // user：tool_result 必须单独成 role="tool" 消息，且排在普通内容之前
            let mut parts: Vec<Value> = Vec::new();
            let blocks: Vec<&Value> = content
                .and_then(|v| v.as_array())
                .map(|a| a.iter().collect())
                .unwrap_or_default();
            for block in blocks {
                let Some(b) = block.as_object() else {
                    continue;
                };
                match b.get("type").and_then(|v| v.as_str()) {
                    Some("tool_result") => {
                        let tool_call_id = match b.get("tool_use_id") {
                            Some(v) if py_truthy(v) => py_str(v),
                            _ => String::new(),
                        };
                        messages.push(json!({
                            "role": "tool",
                            "tool_call_id": tool_call_id,
                            "content": tool_result_text(b.get("content").unwrap_or(&Value::Null)),
                        }));
                    }
                    Some("text") => {
                        let text = b.get("text").cloned().unwrap_or_else(|| json!(""));
                        parts.push(json!({"type": "text", "text": text}));
                    }
                    Some("image") => {
                        let source = b.get("source").and_then(|v| v.as_object());
                        if let Some(src) = source {
                            if src.get("type").and_then(|v| v.as_str()) == Some("base64") {
                                let media_type = src
                                    .get("media_type")
                                    .and_then(|v| v.as_str())
                                    .filter(|s| !s.is_empty());
                                let data = src
                                    .get("data")
                                    .and_then(|v| v.as_str())
                                    .unwrap_or("");
                                parts.push(json!({
                                    "type": "image_url",
                                    "image_url": {"url": data_url(media_type, data)}
                                }));
                            }
                        }
                    }
                    _ => {}
                }
            }
            if !parts.is_empty() {
                messages.push(json!({"role": "user", "content": parts}));
            }
        }
    }

    let mut payload = Map::new();
    payload.insert("messages".to_string(), Value::Array(messages));
    if let Some(v) = body.get("max_tokens") {
        if py_truthy(v) {
            payload.insert("max_tokens".to_string(), v.clone());
        }
    }
    if let Some(v) = body.get("temperature") {
        if !v.is_null() {
            payload.insert("temperature".to_string(), v.clone());
        }
    }
    if let Some(v) = body.get("top_p") {
        if !v.is_null() {
            payload.insert("top_p".to_string(), v.clone());
        }
    }
    if let Some(v) = body.get("stop_sequences") {
        if py_truthy(v) {
            payload.insert("stop".to_string(), v.clone());
        }
    }
    let tools = tools_to_openai(body.get("tools").unwrap_or(&Value::Null));
    if !tools.is_empty() {
        payload.insert("tools".to_string(), Value::Array(tools));
        let choice = tool_choice_to_openai(body.get("tool_choice").unwrap_or(&Value::Null));
        if let Some(c) = choice {
            payload.insert("tool_choice".to_string(), c);
        }
        if let Some(Value::Object(tc)) = body.get("tool_choice") {
            if tc
                .get("disable_parallel_tool_use")
                .map(py_truthy)
                .unwrap_or(false)
            {
                payload.insert("parallel_tool_calls".to_string(), json!(false));
            }
        }
    }
    Value::Object(payload)
}

/// `_openai_message_to_anthropic_blocks`（`gateway/gateway.py:4728-4756`）。
pub fn message_to_blocks(message: &Value) -> Vec<Value> {
    let mut blocks: Vec<Value> = Vec::new();
    match message.get("content") {
        Some(Value::String(s)) if !s.is_empty() => {
            blocks.push(json!({"type": "text", "text": s}));
        }
        Some(Value::Array(parts)) => {
            for part in parts {
                if let Some(p) = part.as_object() {
                    if p.get("type").and_then(|v| v.as_str()) == Some("text")
                        && p.get("text").map(py_truthy).unwrap_or(false)
                    {
                        blocks.push(json!({"type": "text", "text": p.get("text").unwrap()}));
                    }
                }
            }
        }
        _ => {}
    }
    if let Some(Value::Array(calls)) = message.get("tool_calls") {
        for call in calls {
            let Some(c) = call.as_object() else {
                continue;
            };
            let fn_obj = c.get("function").and_then(|v| v.as_object());
            let raw_args = fn_obj.and_then(|f| f.get("arguments"));
            let args: Value = if let Some(Value::String(s)) = raw_args {
                if !s.is_empty() {
                    match serde_json::from_str::<Value>(s) {
                        Ok(v) => v,
                        Err(_) => json!({"_raw": raw_args.cloned().unwrap_or(Value::Null)}),
                    }
                } else {
                    json!({})
                }
            } else {
                match raw_args {
                    Some(v) if py_truthy(v) => v.clone(),
                    _ => json!({}),
                }
            };
            let args = if args.is_object() {
                args
            } else {
                json!({"value": args})
            };
            let id = match c.get("id") {
                Some(v) if py_truthy(v) => py_str(v),
                _ => format!("toolu_{}", hex24()),
            };
            let name = match fn_obj.and_then(|f| f.get("name")) {
                Some(v) if py_truthy(v) => py_str(v),
                _ => "unknown".to_string(),
            };
            blocks.push(json!({
                "type": "tool_use",
                "id": id,
                "name": name,
                "input": args,
            }));
        }
    }
    blocks
}

/// `ANTHROPIC_STOP`（`gateway/gateway.py:4759`）。
pub const ANTHROPIC_STOP: [(&str, &str); 4] = [
    ("stop", "end_turn"),
    ("length", "max_tokens"),
    ("tool_calls", "tool_use"),
    ("function_call", "tool_use"),
];

/// `ANTHROPIC_STOP.get(reason, "end_turn")`。
pub fn anthropic_stop(reason: Option<&str>) -> &'static str {
    match reason {
        Some(r) => ANTHROPIC_STOP
            .iter()
            .find(|(k, _)| *k == r)
            .map(|(_, v)| *v)
            .unwrap_or("end_turn"),
        None => "end_turn",
    }
}

// ---------------------------------------------------------------------------
// 流式状态机
// ---------------------------------------------------------------------------

#[derive(Debug, Clone)]
struct ToolSlot {
    index: usize,
    id: String,
    name: String,
    started: bool,
}

/// `_anthropic_stream` 的纯状态机（可单测）。
#[derive(Debug, Default)]
pub struct StreamState {
    text_index: Option<usize>,
    next_index: usize,
    tools: BTreeMap<i64, ToolSlot>,
    finish_reason: Option<String>,
    output_tokens: i64,
}

impl StreamState {
    pub fn new() -> Self {
        Self::default()
    }

    /// `event: {kind}\ndata: {json}\n\n`。
    pub fn event_line(kind: &str, data: &Value) -> String {
        let js = serde_json::to_string(data).unwrap_or_else(|_| "null".to_string());
        format!("event: {kind}\ndata: {js}\n\n")
    }

    /// 首帧 `message_start` 数据（`model = model_alias or name`）。
    pub fn message_start(model_alias: &str, name: &str) -> Value {
        let model = if model_alias.is_empty() {
            name
        } else {
            model_alias
        };
        json!({
            "type": "message_start",
            "message": {
                "id": format!("msg_{}", hex24()),
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [],
                "stop_reason": null,
                "stop_sequence": null,
                "usage": {"input_tokens": 0, "output_tokens": 0},
            }
        })
    }

    /// 处理一个上游 SSE chunk，返回要发出的完整事件行。
    pub fn on_chunk(&mut self, chunk: &Value) -> Vec<String> {
        let mut out: Vec<String> = Vec::new();
        let choice = safe_choice(chunk);
        if let Some(fr) = choice.get("finish_reason") {
            if py_truthy(fr) {
                self.finish_reason = Some(fr.as_str().map(str::to_string).unwrap_or_else(|| py_str(fr)));
            }
        }
        let delta = choice
            .get("delta")
            .and_then(|v| v.as_object())
            .cloned()
            .unwrap_or_default();
        if let Some(content) = delta.get("content") {
            if py_truthy(content) {
                let idx = match self.text_index {
                    Some(i) => i,
                    None => {
                        let i = self.next_index;
                        self.next_index += 1;
                        self.text_index = Some(i);
                        out.push(Self::event_line(
                            "content_block_start",
                            &json!({
                                "type": "content_block_start",
                                "index": i,
                                "content_block": {"type": "text", "text": ""},
                            }),
                        ));
                        i
                    }
                };
                out.push(Self::event_line(
                    "content_block_delta",
                    &json!({
                        "type": "content_block_delta",
                        "index": idx,
                        "delta": {"type": "text_delta", "text": content.clone()},
                    }),
                ));
            }
        }
        if let Some(Value::Array(calls)) = delta.get("tool_calls") {
            for call in calls {
                let Some(c) = call.as_object() else {
                    continue;
                };
                let tidx = py_int_or0(c.get("index"));
                let fn_obj = c.get("function").and_then(|v| v.as_object());
                let fn_name = fn_obj
                    .and_then(|f| f.get("name"))
                    .filter(|v| py_truthy(v))
                    .map(py_str);
                if !self.tools.contains_key(&tidx) {
                    let id = match c.get("id") {
                        Some(v) if py_truthy(v) => py_str(v),
                        _ => format!("toolu_{}", hex24()),
                    };
                    let name = fn_name.clone().unwrap_or_else(|| "unknown".to_string());
                    let slot = ToolSlot {
                        index: self.next_index,
                        id,
                        name,
                        started: false,
                    };
                    self.next_index += 1;
                    self.tools.insert(tidx, slot);
                } else if let Some(name) = &fn_name {
                    if let Some(slot) = self.tools.get_mut(&tidx) {
                        if slot.name == "unknown" {
                            slot.name = name.clone();
                        }
                    }
                }
                let (slot_index, started) = {
                    let slot = self.tools.get(&tidx).expect("槽位已创建");
                    (slot.index, slot.started)
                };
                if !started {
                    let (id, name) = {
                        let slot = self.tools.get_mut(&tidx).expect("槽位已创建");
                        slot.started = true;
                        (slot.id.clone(), slot.name.clone())
                    };
                    out.push(Self::event_line(
                        "content_block_start",
                        &json!({
                            "type": "content_block_start",
                            "index": slot_index,
                            "content_block": {
                                "type": "tool_use",
                                "id": id,
                                "name": name,
                                "input": {},
                            },
                        }),
                    ));
                }
                if let Some(fragment) = fn_obj.and_then(|f| f.get("arguments")).filter(|v| py_truthy(v)) {
                    out.push(Self::event_line(
                        "content_block_delta",
                        &json!({
                            "type": "content_block_delta",
                            "index": slot_index,
                            "delta": {"type": "input_json_delta", "partial_json": fragment},
                        }),
                    ));
                }
            }
        }
        if let Some(Value::Object(usage)) = chunk.get("usage") {
            if !usage.is_empty() {
                if let Some(ct) = usage.get("completion_tokens") {
                    if py_truthy(ct) {
                        self.output_tokens = py_int_or0(Some(ct));
                    }
                }
            }
        }
        out
    }

    /// 收尾事件：各工具块 stop（按 index 升序）→ text stop → `message_delta`
    /// → `message_stop`。
    pub fn finish(&mut self) -> Vec<String> {
        let mut out: Vec<String> = Vec::new();
        let mut slots: Vec<&ToolSlot> = self.tools.values().collect();
        slots.sort_by_key(|s| s.index);
        for slot in slots {
            if slot.started {
                out.push(Self::event_line(
                    "content_block_stop",
                    &json!({"type": "content_block_stop", "index": slot.index}),
                ));
            }
        }
        if let Some(ti) = self.text_index {
            out.push(Self::event_line(
                "content_block_stop",
                &json!({"type": "content_block_stop", "index": ti}),
            ));
        }
        let stop_reason = if !self.tools.is_empty() {
            "tool_use"
        } else {
            anthropic_stop(self.finish_reason.as_deref())
        };
        out.push(Self::event_line(
            "message_delta",
            &json!({
                "type": "message_delta",
                "delta": {"stop_reason": stop_reason, "stop_sequence": null},
                "usage": {"output_tokens": self.output_tokens},
            }),
        ));
        out.push(Self::event_line(
            "message_stop",
            &json!({"type": "message_stop"}),
        ));
        out
    }

    /// 上游读异常/超时：`event: error`（`api_error`）+ `event: message_stop`。
    pub fn interrupted(detail: &str) -> Vec<String> {
        vec![
            Self::event_line(
                "error",
                &json!({
                    "type": "error",
                    "error": {
                        "type": "api_error",
                        "message": format!("upstream stream interrupted: {detail}"),
                    },
                }),
            ),
            Self::event_line("message_stop", &json!({"type": "message_stop"})),
        ]
    }
}

// ---------------------------------------------------------------------------
// 流式中继 / 响应构造
// ---------------------------------------------------------------------------

type FrameSender = mpsc::Sender<Result<Bytes, Infallible>>;

enum LineAction {
    Continue,
    Done,
    Closed,
}

async fn send_line(tx: &FrameSender, line: String) -> LineAction {
    if tx.send(Ok(Bytes::from(line))).await.is_err() {
        LineAction::Closed
    } else {
        LineAction::Continue
    }
}

async fn process_anthropic_line(
    line: &str,
    state: &mut StreamState,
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
    for ev in state.on_chunk(&chunk) {
        if let LineAction::Closed = send_line(tx, ev).await {
            return LineAction::Closed;
        }
    }
    LineAction::Continue
}

async fn send_all(tx: &FrameSender, lines: Vec<String>) {
    for line in lines {
        if let LineAction::Closed = send_line(tx, line).await {
            return;
        }
    }
}

async fn anthropic_relay_task(
    mut resp: reqwest::Response,
    tx: FrameSender,
    read_timeout: Duration,
    model_alias: String,
    name: String,
) {
    let start = StreamState::event_line(
        "message_start",
        &StreamState::message_start(&model_alias, &name),
    );
    if let LineAction::Closed = send_line(&tx, start).await {
        return;
    }
    let mut state = StreamState::new();
    let mut buf = LineBuffer::new();
    'outer: loop {
        match tokio::time::timeout(read_timeout, resp.chunk()).await {
            Ok(Ok(Some(bytes))) => {
                for line in buf.push_bytes(&bytes) {
                    match process_anthropic_line(&line, &mut state, &tx).await {
                        LineAction::Continue => {}
                        LineAction::Done => break 'outer,
                        LineAction::Closed => return,
                    }
                }
            }
            Ok(Ok(None)) => {
                if let Some(line) = buf.finish() {
                    match process_anthropic_line(&line, &mut state, &tx).await {
                        LineAction::Continue | LineAction::Done => {}
                        LineAction::Closed => return,
                    }
                }
                break 'outer;
            }
            Ok(Err(e)) => {
                let detail = format!("{e}");
                send_all(&tx, StreamState::interrupted(&detail)).await;
                return;
            }
            Err(_) => {
                send_all(&tx, StreamState::interrupted("read timeout")).await;
                return;
            }
        }
    }
    send_all(&tx, state.finish()).await;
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

/// `POST /v1/messages`（对齐 `gateway/gateway.py:4762-4813`）。
pub async fn messages(
    State(state): State<AppState>,
    Extension(gp): Extension<GpScope>,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let res = messages_inner(&state, gp.0, &headers, &body).await;
    gzip::maybe_gzip_response(res, &headers).await
}

async fn messages_inner(
    state: &AppState,
    gp_scope: bool,
    headers: &HeaderMap,
    body: &[u8],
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
    let requested_model = py_str_or_empty(value.get("model"));

    // 2. 禁用 provider → 404 not_found_error
    if let Some(msg) = dialect::check_disabled(&reg, &requested_model) {
        return errors::anthropic_not_found(&msg);
    }

    // 3. GP 翻译（命中成员 → 改写 body.model）
    let ctx_hint = dialect::est_ctx_hint(&value, "max_tokens");
    let health: HashMap<String, f64> = HashMap::new();
    let gp_model = if value.get("model").is_some() {
        Some(requested_model.as_str())
    } else {
        None
    };
    let (member, gp_err) = gp::gp_translate(&reg, gp_model, ctx_hint, gp_scope, &health, 0.0);
    if let Some(msg) = gp_err {
        return errors::anthropic_not_found(&msg);
    }
    let mut effective_model = requested_model.clone();
    if let Some(m) = member {
        effective_model = m.clone();
        if let Some(obj) = value.as_object_mut() {
            obj.insert("model".to_string(), Value::String(m));
        }
    }

    // 4. 路由准备
    let prepared = match dialect::prepare(&reg, Some(&effective_model), false, ctx_hint) {
        Ok(p) => p,
        Err(PrepareError::Gp(msg)) => return errors::anthropic_not_found(&msg),
        Err(PrepareError::NoOnlineBackend) => {
            return errors::backend_unavailable("没有可用的在线后端".to_string())
        }
        Err(PrepareError::ProxyConfig(msg)) => return errors::proxy_config_error(msg),
    };

    // 5. 请求转换
    let mut payload = to_openai(&value);
    if let Some(obj) = payload.as_object_mut() {
        obj.insert(
            "model".to_string(),
            Value::String(prepared.route.upstream.clone()),
        );
    }
    let auth = dialect::auth_headers(&prepared.route);
    let timeout_s = upstream::upstream_timeout_s();
    let streaming = value.get("stream").map(py_truthy).unwrap_or(false);

    // 6. 流式
    if streaming {
        if let Some(obj) = payload.as_object_mut() {
            obj.insert("stream".to_string(), Value::Bool(true));
        }
        let resp = match dialect::open_stream(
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
        let status = resp.status().as_u16();
        if status >= 400 {
            let raw = tokio::time::timeout(read_timeout_of(timeout_s), resp.bytes())
                .await
                .ok()
                .and_then(|r| r.ok())
                .unwrap_or_default();
            let text = String::from_utf8_lossy(&raw);
            let msg = errors::upstream_error_message(&text);
            return json_response_with_status(
                status,
                &errors::error_payload("anthropic", &msg, status),
            );
        }
        let (tx, rx) = mpsc::channel::<Result<Bytes, Infallible>>(32);
        let read_timeout = read_timeout_of(timeout_s);
        let model_alias = requested_model.clone();
        let name = prepared.route.name.clone();
        tokio::spawn(async move {
            anthropic_relay_task(resp, tx, read_timeout, model_alias, name).await;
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
        return json_response_with_status(
            resp.status,
            &errors::error_payload("anthropic", &msg, resp.status),
        );
    }
    let result: Value = match serde_json::from_slice(&resp.body) {
        Ok(v) => v,
        Err(_) => return errors::responses_non_json_upstream(),
    };
    let choice = safe_choice(&result);
    let usage = result.get("usage").and_then(|v| v.as_object());
    let blocks = message_to_blocks(
        choice
            .get("message")
            .filter(|v| py_truthy(v))
            .unwrap_or(&Value::Object(Map::new())),
    );
    let finish = choice.get("finish_reason").and_then(|v| v.as_str());
    let stop_reason = if blocks
        .iter()
        .any(|b| b.get("type").and_then(|v| v.as_str()) == Some("tool_use"))
    {
        "tool_use"
    } else {
        anthropic_stop(finish)
    };
    let usage_val = |key: &str| -> Value {
        usage
            .and_then(|u| u.get(key))
            .cloned()
            .unwrap_or_else(|| json!(0))
    };
    let content = if blocks.is_empty() {
        vec![json!({"type": "text", "text": ""})]
    } else {
        blocks
    };
    let model_out = if requested_model.is_empty() {
        prepared.route.name.clone()
    } else {
        requested_model.clone()
    };
    let out = json!({
        "id": format!("msg_{}", hex24()),
        "type": "message",
        "role": "assistant",
        "model": model_out,
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": null,
        "usage": {
            "input_tokens": usage_val("prompt_tokens"),
            "output_tokens": usage_val("completion_tokens"),
        },
    });
    gzip::json_response(StatusCode::OK, &out, headers, None)
}
