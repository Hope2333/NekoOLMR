//! `POST /v1/completions` 转发（P1.3 T3；对齐 `gateway/gateway.py:4476-4498`）。
//!
//! - 坏 JSON → 400（同 `chat_proxy` 口径）；非对象 → 400；
//! - `model` 缺失/非字符串/空 → registry `default`；禁用 provider → 404；
//! - **不做** GP 翻译（Python 此端点无 `_gp_translate` 步；`gp` extractor 仅为
//!   与其它方言一致而提取，不参与路由）；
//! - `payload["model"] = route.upstream`，转发到 `{base}/completions`；
//! - `stream:true` → SSE 逐帧转发（复用 `sse` 状态机/补帧规则）；
//! - 非流式 → JSON 响应（无 ETag，>1024 字节按 `Accept-Encoding` gzip）。

use crate::dialect::{self, Prepared, PrepareError};
use crate::errors;
use crate::gp_http::GpScope;
use crate::gzip;
use crate::proxy;
use crate::sse::{self, LineBuffer, RelayState};
use crate::upstream;
use crate::AppState;
use axum::body::{Body, Bytes};
use axum::extract::{Extension, State};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::Response;
use futures_util::stream;
use olmr_registry::Registry;
use serde_json::Value;
use std::convert::Infallible;
use std::time::Duration;
use tokio::sync::mpsc;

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

/// `authored_upstream_error` 三元组 → JSON 响应（可选 `Retry-After` 头）。
pub(crate) fn authored_response(
    (code, retry, value): (StatusCode, Option<HeaderValue>, Value),
) -> Response {
    let body = serde_json::to_vec(&value).expect("serde_json::Value 序列化不会失败");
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

/// `cfg.proxy or os.environ.get("GATEWAY_HTTP_PROXY") or None`（`gateway/gateway.py:446-454`）。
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

/// 路由 + 代理计划准备，**不经** `gp_translate`（对齐 Python `/v1/completions`
/// 无 GP 解析步骤；`GP/x` 原样作为模型名透传上游）。
fn prepare_no_gp(
    reg: &Registry,
    raw_model: &str,
) -> Result<Prepared, PrepareError> {
    let route = upstream::resolve_route(reg, raw_model).map_err(|_| PrepareError::NoOnlineBackend)?;
    let global_mode = reg
        .data()
        .get("settings")
        .and_then(|s| s.get("net_proxy_mode"))
        .and_then(|v| v.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or("inherit");
    let lp = legacy_proxy(&route.cfg);
    let online = route.cfg.get("backend").and_then(|b| b.as_str()) == Some("online");
    let plan = proxy::plan_for(&route.cfg, global_mode, lp.as_deref(), online)
        .map_err(|e| PrepareError::ProxyConfig(e.0))?;
    Ok(Prepared { route, plan })
}

fn read_timeout_of(timeout_s: f64) -> Duration {
    let secs = if timeout_s.is_finite() && timeout_s > 0.0 {
        timeout_s
    } else {
        upstream::DEFAULT_UPSTREAM_TIMEOUT_S
    };
    Duration::from_secs_f64(secs)
}

type FrameSender = mpsc::Sender<Result<Bytes, Infallible>>;

async fn send_frames(tx: &FrameSender, frames: Vec<String>) -> bool {
    for frame in frames {
        if tx.send(Ok(Bytes::from(frame))).await.is_err() {
            return false;
        }
    }
    true
}

async fn emit_line(state: &mut RelayState, tx: &FrameSender, line: &str) -> bool {
    match state.on_line(line) {
        sse::FrameKind::Blank => true,
        _ => tx
            .send(Ok(Bytes::from(format!("{line}\n\n"))))
            .await
            .is_ok(),
    }
}

/// 后台转发任务：逐帧转发 + 收尾/错误帧（与 `sse::chat_stream` 同规则）。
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
                let _ = send_frames(&tx, sse::interrupted_frames(&e.to_string())).await;
                return;
            }
            Err(_) => {
                let _ = send_frames(&tx, sse::interrupted_frames("read timeout")).await;
                return;
            }
        }
    }
}

/// 上游错误映射（共用）：`429 | 500..=599` → 503 自撰，其余 → 方言透传/包装。
fn map_upstream_error(
    prepared: &Prepared,
    status: u16,
    headers: &HeaderMap,
    raw: &[u8],
) -> Response {
    let text = String::from_utf8_lossy(raw);
    if status == 429 || (500..=599).contains(&status) {
        let (code, retry_header, val) = errors::authored_upstream_error(
            errors::classify(status, &text),
            &prepared.route.name,
            Some(&prepared.route.upstream),
            &text,
            1,
            errors::retry_after_s(headers),
        );
        return authored_response((code, retry_header, val));
    }
    errors::json_error_response_styled(raw, status, "openai")
}

/// `POST /v1/completions`（对齐 `gateway/gateway.py:4476-4498`）。
pub async fn completions(
    State(state): State<AppState>,
    Extension(_gp): Extension<GpScope>,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let res = completions_inner(&state, &headers, &body).await;
    gzip::maybe_gzip_response(res, &headers).await
}

async fn completions_inner(state: &AppState, headers: &HeaderMap, body: &[u8]) -> Response {
    // 1. JSON 解析 / 对象校验
    let mut value: Value = match serde_json::from_slice(body) {
        Ok(v) => v,
        Err(e) => return errors::bad_request(crate::chat_proxy::json_decode_detail(&e)),
    };
    if !value.is_object() {
        return errors::bad_request("请求体须为 JSON 对象".to_string());
    }

    let reg = state.store.current();

    // 2. model：非字符串/空 → registry default；禁用 provider → 404
    let raw_model = value
        .get("model")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    let model = if raw_model.is_empty() {
        reg.default_model().unwrap_or("").to_string()
    } else {
        raw_model
    };
    if let Some(msg) = dialect::check_disabled(&reg, &model) {
        return errors::not_found(msg);
    }

    // 3. 不调用 gp_translate（Python 此端点无此步；GP/x 原样透传）。
    let ctx_hint = dialect::est_ctx_hint(&value, "max_tokens");
    let _ = ctx_hint;

    // 4. 路由 + 代理计划（不经 GP 翻译）
    let prepared = match prepare_no_gp(&reg, &model) {
        Ok(p) => p,
        Err(PrepareError::Gp(msg)) => return errors::not_found(msg),
        Err(PrepareError::NoOnlineBackend) => {
            return errors::backend_unavailable("没有可用的在线后端".to_string())
        }
        Err(PrepareError::ProxyConfig(msg)) => return errors::proxy_config_error(msg),
    };

    // 5. payload model = upstream；目标 `{base}/completions`
    if let Some(obj) = value.as_object_mut() {
        obj.insert(
            "model".to_string(),
            Value::String(prepared.route.upstream.clone()),
        );
    }
    let auth = dialect::auth_headers(&prepared.route);
    let timeout_s = upstream::upstream_timeout_s();
    let streaming = value.get("stream").map(truthy).unwrap_or(false);

    // 6. 流式
    if streaming {
        let resp = match dialect::open_stream(
            state,
            &prepared,
            "/completions",
            &value,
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
            let up_headers = resp.headers().clone();
            let raw = tokio::time::timeout(read_timeout_of(timeout_s), resp.bytes())
                .await
                .ok()
                .and_then(|r| r.ok())
                .unwrap_or_default();
            return map_upstream_error(&prepared, status, &up_headers, &raw);
        }
        let read_timeout = read_timeout_of(timeout_s);
        let (tx, rx) = mpsc::channel::<Result<Bytes, Infallible>>(16);
        tokio::spawn(async move {
            relay_task(resp, tx, read_timeout).await;
        });
        let body_stream = stream::unfold(rx, |mut rx| async move {
            rx.recv().await.map(|item| (item, rx))
        });
        let mut res = Response::new(Body::from_stream(body_stream));
        *res.status_mut() = StatusCode::OK;
        res.headers_mut().insert(
            header::CONTENT_TYPE,
            HeaderValue::from_static("text/event-stream; charset=utf-8"),
        );
        res.headers_mut()
            .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-cache"));
        return res;
    }

    // 7. 非流式
    let resp = match dialect::call_json(
        state,
        &prepared,
        "/completions",
        &value,
        &auth,
        timeout_s,
    )
    .await
    {
        Ok(r) => r,
        Err(r) => return r,
    };
    if resp.status >= 400 {
        return map_upstream_error(&prepared, resp.status, &resp.headers, &resp.body);
    }
    match serde_json::from_slice::<Value>(&resp.body) {
        Ok(data) => gzip::json_response(
            StatusCode::from_u16(resp.status).unwrap_or(StatusCode::OK),
            &data,
            headers,
            None,
        ),
        Err(_) => errors::non_json_upstream(),
    }
}
