//! SSE 流式转发（P1.2 T4）：逐帧转发 + 收尾/错误帧规则。
//!
//! 逐项对齐 Python 网关 `gateway/gateway.py:3856-3993` `_relay_sse`：
//! - 非空行一律 `line + "\n\n"` 转发，空行丢弃（`continue`）；
//! - `data: [DONE]` → `saw_done`；`data:` JSON 对象里非空 `usage` /
//!   `usageMetadata` → `usage`；`choices[]` 任一 `finish_reason` 真值 → `saw_finish`；
//! - 流干净结束时的补帧：
//!   - 从未收到非空行 → error 帧 `upstream stream closed without data` + `[DONE]`；
//!   - 无 `[DONE]` 但有 `finish_reason` → 只补 `[DONE]`；
//!   - 无 `[DONE]` 且无 `finish_reason` → error 帧 `upstream stream ended without [DONE]`
//!     + `[DONE]`（不得伪装正常结束，见 `tests/test_stream_premature_eof.py`）；
//! - 中途异常（读超时/读错误）→ error 帧 `upstream stream interrupted: {detail}`
//!   + `[DONE]`。
//!
//! 转发不经 `gzip.rs`：响应头 `content-type: text/event-stream; charset=utf-8`、
//! `cache-control: no-cache`，无 `content-encoding` / `content-length` / ETag。

use crate::errors;
use crate::proxy::ProxyPlan;
use crate::upstream::{self, Route};
use crate::AppState;
use axum::body::{Body, Bytes};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::Response;
use futures_util::stream;
use serde_json::{json, Value};
use std::convert::Infallible;
use std::time::Duration;
use tokio::sync::mpsc;

// ---------------------------------------------------------------------------
// 纯状态机（对齐 `gateway/gateway.py:3856-3993` `_relay_sse`）
// ---------------------------------------------------------------------------

/// 行分类：空行 / `data:` 行 / 其它（`event:`、注释行等）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum FrameKind {
    #[default]
    Blank,
    Data,
    Other,
}

/// Python 真值语义（`finish_reason` / `usage` 判定）。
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

/// `line.trim().is_empty()` → Blank；`line.starts_with("data:")` → Data；否则 Other。
pub fn classify_line(line: &str) -> FrameKind {
    if line.trim().is_empty() {
        FrameKind::Blank
    } else if line.starts_with("data:") {
        FrameKind::Data
    } else {
        FrameKind::Other
    }
}

/// 流式收尾/用量状态机（`RelayState::on_line` + `finish_frames`）。
#[derive(Debug, Clone, Default, PartialEq)]
pub struct RelayState {
    pub started: bool,
    pub saw_done: bool,
    pub saw_finish: bool,
    pub usage: Option<Value>,
}

impl RelayState {
    /// 处理一行：返回行分类；Blank 不改状态；`started=true` 仅在非 Blank 行。
    pub fn on_line(&mut self, line: &str) -> FrameKind {
        let kind = classify_line(line);
        if kind == FrameKind::Blank {
            return kind;
        }
        self.started = true;
        if kind == FrameKind::Data {
            let chunk = line[5..].trim();
            if chunk == "[DONE]" {
                self.saw_done = true;
            } else if let Ok(Value::Object(obj)) = serde_json::from_str::<Value>(chunk) {
                // Python: got = obj.get("usage"); if not isinstance(got, dict):
                //         got = obj.get("usageMetadata")
                //         if isinstance(got, dict) and got: usage = got
                let usage = match obj.get("usage").and_then(|v| v.as_object()) {
                    Some(u) => Some(u),
                    None => obj.get("usageMetadata").and_then(|v| v.as_object()),
                };
                if let Some(u) = usage {
                    if !u.is_empty() {
                        self.usage = Some(Value::Object(u.clone()));
                    }
                }
                if let Some(Value::Array(choices)) = obj.get("choices") {
                    let has_finish = choices.iter().any(|c| {
                        c.as_object()
                            .and_then(|o| o.get("finish_reason"))
                            .map(truthy)
                            .unwrap_or(false)
                    });
                    if has_finish {
                        self.saw_finish = true;
                    }
                }
            }
        }
        kind
    }

    /// 上游干净结束后的补帧（顺序即输出顺序；已见 `[DONE]` → 空）。
    pub fn finish_frames(&self) -> Vec<String> {
        if !self.started {
            return vec![
                error_frame("upstream stream closed without data"),
                "data: [DONE]\n\n".to_string(),
            ];
        }
        if self.saw_done {
            return Vec::new();
        }
        if self.saw_finish {
            return vec!["data: [DONE]\n\n".to_string()];
        }
        vec![
            error_frame("upstream stream ended without [DONE]"),
            "data: [DONE]\n\n".to_string(),
        ]
    }
}

/// SSE error 帧（compact JSON，键序 `message` 在前、`type` 在后）。
pub fn error_frame(message: &str) -> String {
    let payload = json!({"error": {"message": message, "type": "upstream_error"}});
    let text = serde_json::to_string(&payload).expect("serde_json::Value 序列化不会失败");
    format!("data: {text}\n\n")
}

/// 中途异常文案内的 detail 串（`upstream stream interrupted: {detail}`）。
pub fn interrupted_detail(detail: &str) -> String {
    format!("upstream stream interrupted: {detail}")
}

/// 中途异常补帧：error 帧（`upstream stream interrupted: {detail}`）+ `[DONE]`。
pub fn interrupted_frames(detail: &str) -> Vec<String> {
    vec![
        error_frame(&interrupted_detail(detail)),
        "data: [DONE]\n\n".to_string(),
    ]
}

// ---------------------------------------------------------------------------
// 行切分（对齐 `httpx.Response.aiter_lines()`）
// ---------------------------------------------------------------------------

/// 上游字节块 → 行：按 `\n` 切分、去行尾 `\r`、残行留到下次；流结束 `finish()`。
#[derive(Debug, Default)]
pub struct LineBuffer {
    buf: Vec<u8>,
}

impl LineBuffer {
    pub fn new() -> Self {
        Self::default()
    }

    /// 喂入一个字节块，返回本次可确定的完整行（不含 `\n`，去掉行尾 `\r`）。
    pub fn push_bytes(&mut self, bytes: &[u8]) -> Vec<String> {
        self.buf.extend_from_slice(bytes);
        let mut lines = Vec::new();
        while let Some(pos) = self.buf.iter().position(|&b| b == b'\n') {
            let mut line = self.buf[..pos].to_vec();
            self.buf.drain(..=pos);
            if line.last() == Some(&b'\r') {
                line.pop();
            }
            lines.push(String::from_utf8_lossy(&line).into_owned());
        }
        lines
    }

    /// 流结束时处理残行（非空才返回，去行尾 `\r`）。
    pub fn finish(&mut self) -> Option<String> {
        if self.buf.is_empty() {
            return None;
        }
        let mut line = std::mem::take(&mut self.buf);
        if line.last() == Some(&b'\r') {
            line.pop();
        }
        Some(String::from_utf8_lossy(&line).into_owned())
    }
}

// ---------------------------------------------------------------------------
// 转发器
// ---------------------------------------------------------------------------

fn json_response(status: u16, value: &Value) -> Response {
    let body = serde_json::to_vec(value).expect("serde_json::Value 序列化不会失败");
    let mut res = Response::new(Body::from(body));
    *res.status_mut() = StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
    res.headers_mut().insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("application/json"),
    );
    res
}

/// 上游非 2xx 错误体裁决（与 T3 非流式同一规则）：
/// `429/5xx` → 自撰 503 `neko.upstream_error`（attempts=1，可选 `Retry-After`）；
/// `401/403` 与其余 `>=400` → `json_error_response`。
fn upstream_error_response(
    route: &Route,
    status: u16,
    raw: &[u8],
    up_headers: &HeaderMap,
) -> Response {
    if status == 429 || (500..=599).contains(&status) {
        let text = String::from_utf8_lossy(raw).to_string();
        let cls = if status == 429 {
            "rate_limit"
        } else {
            errors::classify(status, &text)
        };
        let ra = if cls == "rate_limit" {
            errors::retry_after_s(up_headers)
        } else {
            None
        };
        let (code, retry_header, val) = errors::authored_upstream_error(
            cls,
            &route.name,
            Some(&route.upstream),
            &text,
            1,
            ra,
        );
        let mut res = json_response(code.as_u16(), &val);
        if let Some(h) = retry_header {
            res.headers_mut().insert(header::RETRY_AFTER, h);
        }
        return res;
    }
    errors::json_error_response(raw, status)
}

fn read_timeout_of(timeout_s: f64) -> Duration {
    let secs = if timeout_s.is_finite() && timeout_s > 0.0 {
        timeout_s
    } else {
        upstream::DEFAULT_UPSTREAM_TIMEOUT_S
    };
    Duration::from_secs_f64(secs)
}

/// 客户端断开标记：`send` 失败 → 后台任务退出并 drop `reqwest::Response`。
type FrameSender = mpsc::Sender<Result<Bytes, Infallible>>;

async fn send_frames(tx: &FrameSender, frames: Vec<String>) -> bool {
    for frame in frames {
        if tx.send(Ok(Bytes::from(frame))).await.is_err() {
            return false;
        }
    }
    true
}

/// 逐行转发：`on_line` 后非 Blank 行发 `format!("{line}\n\n")`；Blank 丢弃。
async fn emit_line(state: &mut RelayState, tx: &FrameSender, line: &str) -> bool {
    match state.on_line(line) {
        FrameKind::Blank => true,
        _ => tx
            .send(Ok(Bytes::from(format!("{line}\n\n"))))
            .await
            .is_ok(),
    }
}

/// 后台转发任务：逐 `chunk()` 读（每次读受 `read_timeout` 约束），EOF 补帧，
/// 读超时/读错误补中断帧，客户端断开即刻退出。
async fn relay_task(mut resp: reqwest::Response, tx: FrameSender, read_timeout: Duration) {
    let mut buf = LineBuffer::new();
    let mut state = RelayState::default();
    loop {
        match tokio::time::timeout(read_timeout, resp.chunk()).await {
            Ok(Ok(Some(bytes))) => {
                for line in buf.push_bytes(&bytes) {
                    if !emit_line(&mut state, &tx, &line).await {
                        return;
                    }
                }
            }
            Ok(Ok(None)) => {
                if let Some(line) = buf.finish() {
                    if !emit_line(&mut state, &tx, &line).await {
                        return;
                    }
                }
                let _ = send_frames(&tx, state.finish_frames()).await;
                return;
            }
            Ok(Err(e)) => {
                let _ = send_frames(&tx, interrupted_frames(&e.to_string())).await;
                return;
            }
            Err(_) => {
                let _ = send_frames(&tx, interrupted_frames("read timeout")).await;
                return;
            }
        }
    }
}

/// `stream:true` 流式转发入口（`chat_proxy.rs` 分支调用）。
pub async fn chat_stream(
    state: AppState,
    _req_headers: HeaderMap,
    body: Value,
    route: Route,
    plan: ProxyPlan,
) -> Response {
    let mut payload = body;
    if let Some(obj) = payload.as_object_mut() {
        obj.insert("model".to_string(), Value::String(route.upstream.clone()));
    }
    let url = format!("{}/chat/completions", upstream::base_url(&route.cfg));
    let mut req_headers: Vec<(String, String)> = Vec::new();
    if let Some(auth) = upstream::auth_header(&route.cfg) {
        req_headers.push(("Authorization".to_string(), auth));
    }
    let timeout = upstream::upstream_timeout_s();
    let pool = state.pool.clone();
    let bypass = state.bypass.clone();
    // `stream=true` 池条目，独立于非流式；on_error 仅连接级失败后代理重试一次。
    let upstream_res = upstream::with_proxy_fallback(
        &pool,
        &plan,
        &bypass,
        &route.name,
        timeout,
        true,
        |entry| {
            let url = url.clone();
            let payload = payload.clone();
            let req_headers = req_headers.clone();
            async move { upstream::open_stream(&entry, &url, &payload, &req_headers, timeout).await }
        },
    )
    .await;

    let resp = match upstream_res {
        Ok(r) => r,
        Err(err) => {
            let detail = err.detail().to_string();
            return errors::backend_unavailable(errors::transport_error(
                &route.name,
                plan.proxy.as_deref(),
                &detail,
            ));
        }
    };

    let status = resp.status().as_u16();
    if !(200..300).contains(&status) {
        let up_headers = resp.headers().clone();
        let raw = match tokio::time::timeout(read_timeout_of(timeout), resp.bytes()).await {
            Ok(Ok(b)) => b.to_vec(),
            Ok(Err(e)) => {
                return errors::backend_unavailable(errors::transport_error(
                    &route.name,
                    plan.proxy.as_deref(),
                    &format!("ReadError: {e}"),
                ));
            }
            Err(_) => {
                return errors::backend_unavailable(errors::transport_error(
                    &route.name,
                    plan.proxy.as_deref(),
                    "ReadTimeout: upstream error body read timed out",
                ));
            }
        };
        return upstream_error_response(&route, status, &raw, &up_headers);
    }

    let read_timeout = read_timeout_of(timeout);
    let (tx, rx) = mpsc::channel::<Result<Bytes, Infallible>>(16);
    tokio::spawn(async move {
        relay_task(resp, tx, read_timeout).await;
    });

    let body_stream = stream::unfold(rx, |mut rx| async move {
        rx.recv().await.map(|item| (item, rx))
    });
    let mut res = Response::new(Body::from_stream(body_stream));
    *res.status_mut() = StatusCode::from_u16(status).unwrap_or(StatusCode::OK);
    res.headers_mut().insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("text/event-stream; charset=utf-8"),
    );
    res.headers_mut()
        .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-cache"));
    res
}