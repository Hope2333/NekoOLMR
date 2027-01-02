//! `POST /v1/chat/completions` 转发（P1.2 T3 非流式；`stream:true` 走 `sse::chat_stream`，T4）。
//!
//! 逐项对齐 Python 网关：
//! - `gateway/gateway.py:3737-3806` `openai_chat`（非流式分支）
//! - `gateway/gateway.py:2353` JSONDecodeError handler（400 invalid_request_error）
//! - `gateway/gateway.py:2390` `_gp_translate`（`GP/` 前缀未知模型 404）
//! - `gateway/gateway.py:8859` `_disabled_model_error`（禁用 provider 404）
//! - `gateway/gateway.py:3326-3504` `_post_json_with_retry` 的确定性部分
//!   （P1.2 单次尝试，无重试/策略引擎）
//! - `gateway/gateway.py:2153` `_authored_upstream_error`（429/5xx 自撰 503）
//! - `gateway/gateway.py:3545` `_json_error_response`（401/403 与其余 4xx 透传）
//! - `gateway/gateway.py:2550` `_transport_error`（传输层失败 503）

use crate::dialect;
use crate::errors;
use crate::gp;
use crate::gp_http::GpScope;
use crate::gzip;
use crate::proxy;
use crate::upstream::{self, RouteError};
use crate::AppState;
use axum::body::Bytes;
use axum::extract::{Extension, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::Response;
use serde_json::Value;
use std::collections::HashMap;

/// Python 真值语义（用于 `body["stream"]` 判定）。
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

/// `JSON 解析失败：{msg}（第 {line} 行第 {column} 列）`（对齐 `gateway/gateway.py:2353`）。
pub(crate) fn json_decode_detail(e: &serde_json::Error) -> String {
    let line = e.line();
    let column = e.column();
    let full = e.to_string();
    let suffix = format!(" at line {} column {}", line, column);
    let msg = full.strip_suffix(&suffix).unwrap_or(&full);
    format!("JSON 解析失败：{msg}（第 {line} 行第 {column} 列）")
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

/// `POST /v1/chat/completions`（非流式转发；`stream:true` 留 T4 占位 501）。
pub async fn chat_completions(
    State(state): State<AppState>,
    Extension(gp): Extension<GpScope>,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let res = chat_completions_inner(&state, &headers, &body, gp.0).await;
    gzip::maybe_gzip_response(res, &headers).await
}

async fn chat_completions_inner(
    state: &AppState,
    headers: &HeaderMap,
    body: &[u8],
    gp_scope: bool,
) -> Response {
    // 1. JSON 解析 / 对象校验
    let mut value: Value = match serde_json::from_slice(body) {
        Ok(v) => v,
        Err(e) => return errors::bad_request(json_decode_detail(&e)),
    };
    if !value.is_object() {
        return errors::bad_request("请求体须为 JSON 对象".to_string());
    }

    let reg = state.store.current();

    // 2. model（非字符串/缺失/空 → registry default，由 resolve_route 处理）
    let mut raw_model = value
        .get("model")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();

    // 3. 禁用 provider → 404
    if let Some(msg) = dialect::check_disabled(&reg, &raw_model) {
        return errors::not_found(msg);
    }

    // 4. GP 解析（/GP 镜像下 scope=true；成员 → 用成员名路由并改写请求体 model）
    let ctx_hint = dialect::est_ctx_hint(&value, "max_tokens");
    let health: HashMap<String, f64> = HashMap::new();
    let (member, gp_err) =
        gp::gp_translate(&reg, Some(&raw_model), ctx_hint, gp_scope, &health, 0.0);
    if let Some(msg) = gp_err {
        return errors::not_found(msg);
    }
    if let Some(m) = member {
        raw_model = m.clone();
        if let Some(obj) = value.as_object_mut() {
            obj.insert("model".to_string(), Value::String(m));
        }
    }

    // 5. 路由解析 + 代理计划
    let route = match upstream::resolve_route(&reg, &raw_model) {
        Ok(r) => r,
        Err(RouteError::NoOnlineBackend) => {
            return errors::backend_unavailable("没有可用的在线后端".to_string())
        }
    };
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
    let plan = match proxy::plan_for(&route.cfg, global_mode, lp.as_deref(), online) {
        Ok(p) => p,
        Err(e) => return errors::proxy_config_error(e.0),
    };

    // 6. stream:true → SSE 流式转发（P1.2 T4）
    if value.get("stream").map(truthy).unwrap_or(false) {
        return crate::sse::chat_stream(state.clone(), headers.clone(), value, route, plan).await;
    }

    // 7. 非流式转发（P1.4 T3：策略引擎重试循环；429/5xx 终态 503 neko.upstream_error）
    let state_for_attempt = state.clone();
    let timeout_s = upstream::upstream_timeout_s();
    let attempt_fn = move |route: upstream::Route,
                           plan: proxy::ProxyPlan,
                           payload: Value| {
        let st = state_for_attempt.clone();
        async move {
            let url = format!("{}/chat/completions", upstream::base_url(&route.cfg));
            let mut req_headers: Vec<(String, String)> = Vec::new();
            if let Some(auth) = upstream::auth_header(&route.cfg) {
                req_headers.push(("Authorization".to_string(), auth));
            }
            let pool = st.pool.clone();
            let bypass = st.bypass.clone();
            let res = upstream::with_proxy_fallback(
                &pool,
                &plan,
                &bypass,
                &route.name,
                timeout_s,
                false,
                |entry| {
                    let url = url.clone();
                    let payload = payload.clone();
                    let req_headers = req_headers.clone();
                    async move {
                        upstream::post_json(&entry, &url, &payload, &req_headers, timeout_s).await
                    }
                },
            )
            .await;
            match res {
                Err(e) => Err(e),
                Ok(resp) => {
                    let status = resp.status;
                    if (200..300).contains(&status) {
                        let usage = crate::retry::usage_tokens_from_body(&resp.body);
                        Ok(crate::retry::AttemptItem::Success {
                            status,
                            headers: resp.headers.clone(),
                            body: resp,
                            usage_tokens: Some(usage),
                        })
                    } else {
                        Ok(crate::retry::AttemptItem::Error {
                            status,
                            headers: resp.headers.clone(),
                            body: resp.body,
                        })
                    }
                }
            }
        }
    };
    let outcome = crate::retry::run_retry_loop::<upstream::PostResponse, _, _>(
        state,
        &raw_model,
        route,
        plan,
        value.clone(),
        timeout_s,
        false,
        true,
        global_mode,
        attempt_fn,
    )
    .await;
    let out = match outcome {
        Ok(o) => o,
        Err(resp) => return resp,
    };
    // 2xx：JSON 对象原样回传（紧凑重序列化、键序保持）；非 JSON → 502
    let raw = out.body.body;
    match serde_json::from_slice::<Value>(&raw) {
        Ok(data) => gzip::json_response(
            StatusCode::from_u16(out.status).unwrap_or(StatusCode::OK),
            &data,
            headers,
            None,
        ),
        Err(_) => errors::non_json_upstream(),
    }
}
