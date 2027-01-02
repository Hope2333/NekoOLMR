//! 四方言端点共享辅助（P1.3 T1）：禁用 provider 检查、GP 解析 + 路由/代理
//! 计划准备、上游调用（透传 P1.2 `upstream.rs`）、token 估算与传输层错误映射。
//!
//! 目标 2 的统一映射：传输层 Connect/Read/Other → 503 `backend_unavailable`
//! （`transport_error(后端名, 代理, detail)`）；GP 解析失败 → `PrepareError::Gp`。

use crate::errors;
use crate::gp;
use crate::proxy;
use crate::upstream;
use crate::AppState;
use axum::response::Response;
use olmr_registry::Registry;
use serde_json::Value;
use std::collections::HashMap;
use std::sync::Arc;

/// 禁用 provider 检查（对齐 `gateway/gateway.py:8859` `_disabled_model_error`）。
/// 模型属于被禁用 provider（`enabled=false`）→ 用户可见 404 文案。
pub fn check_disabled(reg: &Registry, model: &str) -> Option<String> {
    let mid = model.trim();
    if mid.is_empty() {
        return None;
    }
    let provs = reg.data().get("providers")?.as_object()?;
    let low = mid.to_lowercase();
    for (pid, pv) in provs {
        let pv = match pv.as_object() {
            Some(o) => o,
            None => continue,
        };
        let enabled = match pv.get("enabled") {
            None | Some(Value::Null) => true,
            Some(Value::Bool(b)) => *b,
            Some(Value::Number(n)) => n.as_f64().map(|f| f != 0.0).unwrap_or(true),
            Some(Value::String(s)) => !s.is_empty(),
            Some(Value::Array(a)) => !a.is_empty(),
            Some(Value::Object(o)) => !o.is_empty(),
        };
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

/// 端点请求准备结果：成员/默认模型解析后的路由 + 代理计划。
#[derive(Debug, Clone)]
pub struct Prepared {
    pub route: upstream::Route,
    pub plan: proxy::ProxyPlan,
}

/// 准备阶段错误（上层按端点方言映射成对应错误体/状态码）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PrepareError {
    /// GP 解析失败文案（404）。
    Gp(String),
    /// 无在线后端可用（503）。
    NoOnlineBackend,
    /// 代理配置错误（400 `proxy_config_error`）。
    ProxyConfig(String),
}

impl std::fmt::Display for PrepareError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            PrepareError::Gp(msg) => write!(f, "{msg}"),
            PrepareError::NoOnlineBackend => write!(f, "没有可用的在线后端"),
            PrepareError::ProxyConfig(msg) => write!(f, "{msg}"),
        }
    }
}

impl std::error::Error for PrepareError {}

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

/// GP 解析（`gp_translate`，health 空）→ 路由解析 → 代理计划。
pub fn prepare(
    reg: &Registry,
    raw_model: Option<&str>,
    gp_scope: bool,
    ctx_hint: i64,
) -> Result<Prepared, PrepareError> {
    let health: HashMap<String, f64> = HashMap::new();
    let (member, gp_err) =
        gp::gp_translate(reg, raw_model, ctx_hint, gp_scope, &health, 0.0);
    if let Some(msg) = gp_err {
        return Err(PrepareError::Gp(msg));
    }
    let effective: Option<String> = member.or_else(|| raw_model.map(str::to_string));
    let route = upstream::resolve_route(reg, effective.as_deref().unwrap_or(""))
        .map_err(|_| PrepareError::NoOnlineBackend)?;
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

/// 上游 URL：`base_url(cfg) + url_path`（`url_path` 以 `/` 开头，如 `/chat/completions`）。
pub fn build_url(route: &upstream::Route, url_path: &str) -> String {
    format!("{}{}", upstream::base_url(&route.cfg), url_path)
}

/// 上游鉴权头（`Authorization: Bearer <key>`；无 key → 空）。
pub fn auth_headers(route: &upstream::Route) -> Vec<(String, String)> {
    match upstream::auth_header(&route.cfg) {
        Some(auth) => vec![("Authorization".to_string(), auth)],
        None => Vec::new(),
    }
}

/// 请求体 `max_key` 值转 i64 并夹到 >=0（`(body.get(max_key) or 0)`）。
pub fn est_ctx_hint(body: &Value, max_key: &str) -> i64 {
    let v = body.get(max_key);
    let n = match v {
        Some(Value::Number(num)) => num
            .as_i64()
            .or_else(|| num.as_f64().map(|f| f as i64))
            .unwrap_or(0),
        Some(Value::String(s)) => s.trim().parse::<i64>().unwrap_or(0),
        _ => 0,
    };
    n.max(0)
}

/// 传输失败 → 503 `backend_unavailable`（`transport_error(后端名, 代理, detail)`）。
fn transport_response(route: &upstream::Route, plan: &proxy::ProxyPlan, err: &upstream::UpstreamError) -> Response {
    errors::backend_unavailable(errors::transport_error(
        &route.name,
        plan.proxy.as_deref(),
        err.detail(),
    ))
}

/// 单次非流式上游 JSON POST（透传 `upstream::post_json` + 代理兜底）。
/// 传输层失败 → 503 响应；成功返回原始 `PostResponse`（状态码/错误体由端点映射）。
pub async fn call_json(
    state: &AppState,
    prepared: &Prepared,
    url_path: &str,
    payload: &Value,
    headers: &[(String, String)],
    timeout_s: f64,
) -> Result<upstream::PostResponse, Response> {
    let url = build_url(&prepared.route, url_path);
    let pool: Arc<upstream::UpstreamPool> = state.pool.clone();
    let bypass: Arc<proxy::BypassCounter> = state.bypass.clone();
    upstream::with_proxy_fallback(
        &pool,
        &prepared.plan,
        &bypass,
        &prepared.route.name,
        timeout_s,
        false,
        |entry| {
            let url = url.clone();
            let payload = payload.clone();
            let headers = headers.to_vec();
            async move { upstream::post_json(&entry, &url, &payload, &headers, timeout_s).await }
        },
    )
    .await
    .map_err(|e| transport_response(&prepared.route, &prepared.plan, &e))
}

/// 单次流式上游开流（透传 `upstream::open_stream` + 代理兜底）。
/// 传输层失败 → 503 响应；成功返回 `reqwest::Response`（响应头已到）。
pub async fn open_stream(
    state: &AppState,
    prepared: &Prepared,
    url_path: &str,
    payload: &Value,
    headers: &[(String, String)],
    timeout_s: f64,
) -> Result<reqwest::Response, Response> {
    let url = build_url(&prepared.route, url_path);
    let pool: Arc<upstream::UpstreamPool> = state.pool.clone();
    let bypass: Arc<proxy::BypassCounter> = state.bypass.clone();
    upstream::with_proxy_fallback(
        &pool,
        &prepared.plan,
        &bypass,
        &prepared.route.name,
        timeout_s,
        true,
        |entry| {
            let url = url.clone();
            let payload = payload.clone();
            let headers = headers.to_vec();
            async move { upstream::open_stream(&entry, &url, &payload, &headers, timeout_s).await }
        },
    )
    .await
    .map_err(|e| transport_response(&prepared.route, &prepared.plan, &e))
}
