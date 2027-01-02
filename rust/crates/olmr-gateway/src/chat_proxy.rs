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

use crate::errors;
use crate::gzip;
use crate::proxy;
use crate::upstream::{self, RouteError};
use crate::AppState;
use axum::body::Bytes;
use axum::extract::State;
use axum::http::{HeaderMap, StatusCode};
use axum::response::Response;
use serde_json::Value;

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
fn json_decode_detail(e: &serde_json::Error) -> String {
    let line = e.line();
    let column = e.column();
    let full = e.to_string();
    let suffix = format!(" at line {} column {}", line, column);
    let msg = full.strip_suffix(&suffix).unwrap_or(&full);
    format!("JSON 解析失败：{msg}（第 {line} 行第 {column} 列）")
}

/// 禁用 provider 检查（对齐 `gateway/gateway.py:8859` `_disabled_model_error`）。
fn disabled_model_error(data: &Value, model: &str) -> Option<String> {
    let mid = model.trim();
    if mid.is_empty() {
        return None;
    }
    let provs = data.get("providers")?.as_object()?;
    let low = mid.to_lowercase();
    for (pid, pv) in provs {
        let pv = match pv.as_object() {
            Some(o) => o,
            None => continue,
        };
        let enabled = pv.get("enabled").map(truthy).unwrap_or(true);
        if enabled {
            continue;
        }
        let children = match pv.get("models").and_then(|v| v.as_object()) {
            Some(c) => c,
            None => continue,
        };
        if children
            .keys()
            .any(|k| k == mid || k.to_lowercase() == low)
        {
            return Some(format!(
                "模型 {mid} 所属提供者 {pid} 已禁用（请先在提供者设置中启用）"
            ));
        }
    }
    None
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
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let res = chat_completions_inner(&state, &headers, &body).await;
    gzip::maybe_gzip_response(res, &headers).await
}

async fn chat_completions_inner(
    state: &AppState,
    headers: &HeaderMap,
    body: &[u8],
) -> Response {
    // 1. JSON 解析 / 对象校验
    let value: Value = match serde_json::from_slice(body) {
        Ok(v) => v,
        Err(e) => return errors::bad_request(json_decode_detail(&e)),
    };
    if !value.is_object() {
        return errors::bad_request("请求体须为 JSON 对象".to_string());
    }

    let reg = state.store.current();

    // 2. model（非字符串/缺失/空 → registry default，由 resolve_route 处理）
    let raw_model = value
        .get("model")
        .and_then(|v| v.as_str())
        .unwrap_or("");

    // 3. GP/ 前缀未知模型 → 404
    if raw_model.starts_with("GP/") {
        return errors::not_found(format!("GP 模型不存在: {raw_model}"));
    }

    // 4. 禁用 provider → 404
    if let Some(msg) = disabled_model_error(reg.data(), raw_model) {
        return errors::not_found(msg);
    }

    // 5. 路由解析 + 代理计划
    let route = match upstream::resolve_route(&reg, raw_model) {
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
        raw_model,
        route,
        plan,
        value.clone(),
        timeout_s,
        false,
        false,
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
