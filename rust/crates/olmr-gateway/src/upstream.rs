//! 上游出站层（P1.2 T2）：池化 `reqwest::Client`、模型路由、`upstream_model`
//! 映射、Bearer 鉴权、代理兜底。
//!
//! 逐项对齐 Python 网关：
//! - `gateway/gateway.py:2722-2785` `_pool_client` / `_POOL_MAX_CONNECTIONS` /
//!   `_POOL_MAX_KEEPALIVE`（池 key `(proxy, timeout, stream)`、connect 10s、
//!   read 超时、keepalive 过期 90s、并发上限 16）
//! - `gateway/gateway.py:2832-2845` `_with_proxy_fallback`（`on_error` 仅连接级
//!   失败后代理重试一次，重试失败归因原直连错误）
//! - `gateway/gateway.py:861-907` `resolve`（模型精确名 / cfg 别名 / `model_prefix`）
//!   + `:1044-1046` `upstream = cfg.upstream_model or raw_model`
//! - `gateway/gateway.py:386-444` `Backend.headers()` / `Backend.base()` / key_path

use axum::http::HeaderMap;
use olmr_registry::{alias_entries, Registry};
use serde_json::Value;
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::sync::Semaphore;

use crate::proxy::{self, BypassCounter, ProxyConfigError, ProxyPlan};

/// 连接阶段超时（秒）：`httpx.Timeout(timeout, connect=10.0)`（`gateway/gateway.py:2740`）。
pub const CONNECT_TIMEOUT_S: u64 = 10;

/// 非流式默认读超时（秒）：`NEKO_UPSTREAM_TIMEOUT` 缺省 1800.0。
pub const DEFAULT_UPSTREAM_TIMEOUT_S: f64 = 1800.0;

/// 连接池并发上限缺省 16（`gateway/gateway.py:2726`；实测上游 25 路新建连接会挂）。
pub const DEFAULT_POOL_MAX_CONNECTIONS: i64 = 16;

/// keepalive 连接上限缺省 8（`gateway/gateway.py:2727-2729`）。
pub const DEFAULT_POOL_MAX_KEEPALIVE: i64 = 8;

/// keepalive 空闲过期（秒）：`keepalive_expiry=90.0`（`gateway/gateway.py:2745`）。
pub const KEEPALIVE_EXPIRY_S: u64 = 90;

/// 解析 `NEKO_UPSTREAM_TIMEOUT`：缺省/空/非法/非正/非有限 → `1800.0`
/// （对齐 Python `float(os.environ.get("NEKO_UPSTREAM_TIMEOUT", "1800") or 1800)` 的容错版）。
pub fn parse_upstream_timeout(raw: Option<&str>) -> f64 {
    raw.map(str::trim)
        .filter(|s| !s.is_empty())
        .and_then(|s| s.parse::<f64>().ok())
        .filter(|v| v.is_finite() && *v > 0.0)
        .unwrap_or(DEFAULT_UPSTREAM_TIMEOUT_S)
}

/// 读 `NEKO_UPSTREAM_TIMEOUT`（秒）。
pub fn upstream_timeout_s() -> f64 {
    parse_upstream_timeout(std::env::var("NEKO_UPSTREAM_TIMEOUT").ok().as_deref())
}

fn parse_pool_int(raw: Option<&str>) -> Option<i64> {
    raw.map(str::trim)
        .filter(|s| !s.is_empty())
        .and_then(|s| s.parse::<i64>().ok())
}

/// 纯解析：`(max_connections, max_keepalive)`
/// （对齐 `gateway/gateway.py:2726-2729`：`max(2, v)`；`max(1, min(max_conn, v))`）。
pub fn parse_pool_limits(max_connections: Option<&str>, max_keepalive: Option<&str>) -> (usize, usize) {
    let max_conn = parse_pool_int(max_connections)
        .unwrap_or(DEFAULT_POOL_MAX_CONNECTIONS)
        .max(2);
    let keepalive = parse_pool_int(max_keepalive)
        .unwrap_or(DEFAULT_POOL_MAX_KEEPALIVE)
        .max(1)
        .min(max_conn);
    (max_conn as usize, keepalive as usize)
}

/// 读 `NEKO_UPSTREAM_MAX_CONNECTIONS` / `NEKO_UPSTREAM_MAX_KEEPALIVE`。
pub fn pool_limits() -> (usize, usize) {
    parse_pool_limits(
        std::env::var("NEKO_UPSTREAM_MAX_CONNECTIONS").ok().as_deref(),
        std::env::var("NEKO_UPSTREAM_MAX_KEEPALIVE").ok().as_deref(),
    )
}

// ---------------------------------------------------------------------------
// 路由（resolve / upstream_model）
// ---------------------------------------------------------------------------

/// 路由结果：`name` 注册模型键、`cfg` 该模型合并后的配置、`upstream` 上游模型名。
#[derive(Debug, Clone)]
pub struct Route {
    pub name: String,
    pub cfg: Value,
    pub upstream: String,
}

/// 路由错误（无任何 online 模型可兜底）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RouteError {
    NoOnlineBackend,
}

impl std::fmt::Display for RouteError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            RouteError::NoOnlineBackend => f.write_str("no online backend available"),
        }
    }
}

impl std::error::Error for RouteError {}

fn is_online_cfg(cfg: &Value) -> bool {
    cfg.get("backend").and_then(|b| b.as_str()) == Some("online")
}

/// 模型路由（对齐 `gateway/gateway.py:861-907` `resolve` + `:1044-1046`）：
/// 1. `raw_model` 空 → `reg.default_model()`；
/// 2. 精确命中 `reg.models()`；
/// 3. cfg 别名 `alias_entries(cfg).id` 大小写不敏感匹配（按模型插入序）；
/// 4. online 模型 `model_prefix` 数组小写前缀匹配 → `upstream = raw_model`；
/// 5. 首个 `backend=="online"` 模型兜底 → `upstream = raw_model`；
/// 6. 无 online 模型 → `RouteError::NoOnlineBackend`。
///
/// 命中注册模型时 `upstream = cfg["upstream_model"]`（非空字符串）否则 `raw_model`。
pub fn resolve_route(reg: &Registry, raw_model: &str) -> Result<Route, RouteError> {
    let models = reg.models();
    let raw_trimmed = raw_model.trim();
    let low = raw_trimmed.to_lowercase();

    // `resolved` = 命中注册模型（精确/别名/前缀，走 upstream_model）；`fallback` = 未知模型
    // 回落首个在线模型（对齐 `gateway/gateway.py:1058-1068`：upstream 恒为 raw_model）。
    let (resolved, fallback): (Option<String>, bool) = if raw_trimmed.is_empty() {
        (reg.default_model().map(str::to_string), false)
    } else if models.contains_key(raw_trimmed) {
        (Some(raw_trimmed.to_string()), false)
    } else {
        let alias_hit = models.iter().find_map(|(key, cfg)| {
            alias_entries(cfg)
                .iter()
                .any(|a| a.id.to_lowercase() == low)
                .then(|| key.clone())
        });
        if alias_hit.is_some() {
            (alias_hit, false)
        } else {
            let prefix_hit = models.iter().find_map(|(key, cfg)| {
                if !is_online_cfg(cfg) {
                    return None;
                }
                let prefixes = cfg.get("model_prefix")?.as_array()?;
                prefixes
                    .iter()
                    .any(|p| match p {
                        Value::String(s) => low.starts_with(&s.to_lowercase()),
                        other => low.starts_with(&other.to_string().to_lowercase()),
                    })
                    .then(|| key.clone())
            });
            if prefix_hit.is_some() {
                (prefix_hit, false)
            } else {
                (
                    models
                        .iter()
                        .find(|(_, cfg)| is_online_cfg(cfg))
                        .map(|(key, _)| key.clone()),
                    true,
                )
            }
        }
    };

    let name = resolved.ok_or(RouteError::NoOnlineBackend)?;
    let cfg = models.get(&name).cloned().unwrap_or(Value::Null);
    let upstream = if fallback {
        raw_model.to_string()
    } else {
        cfg.get("upstream_model")
            .and_then(|v| v.as_str())
            .filter(|s| !s.is_empty())
            .map(str::to_string)
            .unwrap_or_else(|| raw_model.to_string())
    };
    Ok(Route {
        name,
        cfg,
        upstream,
    })
}

// ---------------------------------------------------------------------------
// API key / 鉴权
// ---------------------------------------------------------------------------

fn expand_home(path: &str) -> PathBuf {
    if path == "~" {
        if let Ok(home) = std::env::var("HOME") {
            return PathBuf::from(home);
        }
    } else if let Some(rest) = path.strip_prefix("~/") {
        if let Ok(home) = std::env::var("HOME") {
            return PathBuf::from(home).join(rest);
        }
    }
    PathBuf::from(path)
}

/// 分号/逗号分隔多路径 → 按序取第一个可读且 `trim` 后非空的 key
/// （对齐 `gateway/gateway.py:157` `_load_api_keys`）。
fn first_key_in_paths(paths: &str) -> Option<String> {
    for part in paths.split([';', ',']) {
        let part = part.trim();
        if part.is_empty() {
            continue;
        }
        let p = expand_home(part);
        if let Ok(content) = std::fs::read_to_string(&p) {
            let key = content.trim();
            if !key.is_empty() {
                return Some(key.to_string());
            }
        }
    }
    None
}

/// 按 cfg 读 key：先 `key_path`（分号/逗号分隔多路径），缺失/空/全不可读 →
/// 尝试 `accounts` 列表 `[{"key_path":…}]` 首个可读；每次调用读盘、不缓存。
fn cfg_api_key(cfg: &Value) -> Option<String> {
    if let Some(Value::String(p)) = cfg.get("key_path") {
        if let Some(k) = first_key_in_paths(p) {
            return Some(k);
        }
    }
    if let Some(Value::Array(accounts)) = cfg.get("accounts") {
        for a in accounts {
            if let Some(Value::String(p)) = a.as_object().and_then(|o| o.get("key_path")) {
                if let Some(k) = first_key_in_paths(p) {
                    return Some(k);
                }
            }
        }
    }
    None
}

/// 在线后端鉴权头（对齐 `gateway/gateway.py:436-444` `Backend.headers()`）：
/// 有 key → `Some("Bearer {key}")`；无 → `None`。
pub fn auth_header(cfg: &Value) -> Option<String> {
    cfg_api_key(cfg).map(|k| format!("Bearer {k}"))
}

/// 后端基址：`cfg.base_url` 去掉尾部 `/`（对齐 `gateway/gateway.py:452-456` `Backend.base()`）。
pub fn base_url(cfg: &Value) -> String {
    cfg.get("base_url")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim_end_matches('/')
        .to_string()
}

// ---------------------------------------------------------------------------
// 池化客户端
// ---------------------------------------------------------------------------

/// 池 key：`(proxy, timeout_ms, stream)`（对齐 `gateway/gateway.py:2737`）。
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct PoolKey {
    pub proxy: Option<String>,
    pub timeout_ms: u64,
    pub stream: bool,
}

/// 池条目：一个 `reqwest::Client` + 一个并发上限 `Semaphore`。
#[derive(Debug, Clone)]
pub struct ClientEntry {
    pub client: reqwest::Client,
    pub permits: Arc<Semaphore>,
}

/// 池化客户端表：同 key 复用，进程退出不关闭/不复用池条目外的清理。
#[derive(Debug, Default)]
pub struct UpstreamPool {
    clients: Mutex<HashMap<PoolKey, Arc<ClientEntry>>>,
}

fn timeout_ms_of(timeout_s: f64) -> u64 {
    if timeout_s.is_finite() && timeout_s > 0.0 {
        (timeout_s * 1000.0) as u64
    } else {
        0
    }
}

fn build_entry(proxy_url: Option<&str>, timeout_s: f64) -> Result<ClientEntry, ProxyConfigError> {
    let (max_connections, max_keepalive) = pool_limits();
    let read_secs = if timeout_s.is_finite() && timeout_s > 0.0 {
        timeout_s
    } else {
        DEFAULT_UPSTREAM_TIMEOUT_S
    };
    let mut builder = reqwest::Client::builder()
        .connect_timeout(Duration::from_secs(CONNECT_TIMEOUT_S))
        .read_timeout(Duration::from_secs_f64(read_secs))
        .pool_max_idle_per_host(max_keepalive)
        .pool_idle_timeout(Duration::from_secs(KEEPALIVE_EXPIRY_S));
    // plan.proxy 为 None 时不调用 `.proxy()`（保持 reqwest 默认：读取 env 代理，
    // 对齐 httpx `trust_env=True`）；也绝不调用 `.no_proxy()`。
    if let Some(p) = proxy_url {
        let proxy = reqwest::Proxy::all(p)
            .map_err(|e| ProxyConfigError(format!("proxy_mode=always：{e}")))?;
        builder = builder.proxy(proxy);
    }
    let client = builder
        .build()
        .map_err(|e| ProxyConfigError(format!("proxy_mode=always：{e}")))?;
    Ok(ClientEntry {
        client,
        permits: Arc::new(Semaphore::new(max_connections)),
    })
}

impl UpstreamPool {
    pub fn new() -> Self {
        Self::default()
    }

    /// 取（或首次建）池条目：key = `(plan.proxy, timeout_ms, stream)`
    /// （对齐 `gateway/gateway.py:2737-2750` `_pool_client`）。
    pub fn entry_for(
        &self,
        plan: &ProxyPlan,
        timeout_s: f64,
        stream: bool,
    ) -> Result<Arc<ClientEntry>, ProxyConfigError> {
        let key = PoolKey {
            proxy: plan.proxy.clone(),
            timeout_ms: timeout_ms_of(timeout_s),
            stream,
        };
        {
            let guard = self.clients.lock().unwrap_or_else(|e| e.into_inner());
            if let Some(hit) = guard.get(&key) {
                return Ok(hit.clone());
            }
        }
        let built = Arc::new(build_entry(key.proxy.as_deref(), timeout_s)?);
        let mut guard = self.clients.lock().unwrap_or_else(|e| e.into_inner());
        let entry = guard.entry(key).or_insert_with(|| built).clone();
        Ok(entry)
    }
}

// ---------------------------------------------------------------------------
// 传输 / 错误分类
// ---------------------------------------------------------------------------

/// 上游失败分类（对齐 `proxy_mode.py` 的 Connect/Read 语义与 `transport_error` 的
/// `type(exc).__name__: exc` 文案形态）。
#[derive(Debug, Clone)]
pub enum UpstreamError {
    /// 连接阶段失败（连接拒绝 / DNS / 连接超时）。
    Connect { detail: String },
    /// 连接建立后的读超时 / 流中断 / 响应体读取失败。
    Read { detail: String },
    /// 拿到完整上游响应（状态码 + 响应头 + body）。
    Status {
        status: u16,
        body: Vec<u8>,
        headers: HeaderMap,
    },
    /// 其他传输失败。
    Other { detail: String },
}

impl UpstreamError {
    /// `detail` 文本（`Status` 无 detail → 空串）。
    pub fn detail(&self) -> &str {
        match self {
            UpstreamError::Connect { detail }
            | UpstreamError::Read { detail }
            | UpstreamError::Other { detail } => detail,
            UpstreamError::Status { .. } => "",
        }
    }
}

/// 响应成功结果（与 `UpstreamError::Status` 同形）。
#[derive(Debug, Clone)]
pub struct PostResponse {
    pub status: u16,
    pub body: Vec<u8>,
    pub headers: HeaderMap,
}

impl PostResponse {
    /// 转成统一枚举的 `Status` 形态（便于调用方单枚举匹配）。
    pub fn into_status(self) -> UpstreamError {
        UpstreamError::Status {
            status: self.status,
            body: self.body,
            headers: self.headers,
        }
    }
}

/// 响应头阶段（`send()` await）错误：
/// - `is_connect()` → `Connect`（连接拒绝 / DNS / 连接超时）；
/// - 否则 `is_timeout()`（如等待响应头时的读超时）→ `Read`；
/// - 其余 → `Other`。
fn classify_send_error(err: &reqwest::Error) -> UpstreamError {
    if err.is_connect() {
        let label = if err.is_timeout() {
            "ConnectTimeout"
        } else {
            "ConnectError"
        };
        UpstreamError::Connect {
            detail: format!("{label}: {err}"),
        }
    } else if err.is_timeout() {
        UpstreamError::Read {
            detail: format!("ReadTimeout: {err}"),
        }
    } else {
        UpstreamError::Other {
            detail: err.to_string(),
        }
    }
}

/// 响应体读取阶段错误（响应头已到 → 一律非连接级）。
fn classify_read_error(err: &reqwest::Error) -> UpstreamError {
    if err.is_timeout() {
        UpstreamError::Read {
            detail: format!("ReadTimeout: {err}"),
        }
    } else {
        UpstreamError::Read {
            detail: format!("ReadError: {err}"),
        }
    }
}

fn build_post_request(
    client: &reqwest::Client,
    url: &str,
    body: &Value,
    headers: &[(String, String)],
) -> reqwest::RequestBuilder {
    let payload = serde_json::to_vec(body).expect("serde_json::Value 序列化不会失败");
    let mut req = client
        .post(url)
        .header(reqwest::header::CONTENT_TYPE, "application/json")
        .body(payload);
    for (k, v) in headers {
        req = req.header(k.as_str(), v.as_str());
    }
    req
}

/// 单次上游 JSON POST（非流式）：持信号量许可直到响应体读完。
/// 超时由池条目的 `read_timeout`（= `timeout_s`）覆盖响应头等待与 body 读取；
/// `timeout_s` 参数用于调用方形状对齐（池 key 已按它隔离）。
pub async fn post_json(
    entry: &ClientEntry,
    url: &str,
    body: &Value,
    headers: &[(String, String)],
    _timeout_s: f64,
) -> Result<PostResponse, UpstreamError> {
    let _permit = entry
        .permits
        .acquire()
        .await
        .map_err(|e| UpstreamError::Other {
            detail: e.to_string(),
        })?;
    let resp = build_post_request(&entry.client, url, body, headers)
        .send()
        .await
        .map_err(|e| classify_send_error(&e))?;
    let status = resp.status().as_u16();
    let resp_headers = resp.headers().clone();
    let bytes = resp.bytes().await.map_err(|e| classify_read_error(&e))?;
    Ok(PostResponse {
        status,
        body: bytes.to_vec(),
        headers: resp_headers,
    })
}

/// 单次上游流式开流（`stream=true` 池条目，独立于非流式）：
/// 成功返回 `reqwest::Response`（响应头已到，body 由调用方逐块读取）；
/// 响应头之前失败与 `post_json` 同样分类。信号量许可覆盖建连 + 响应头阶段。
pub async fn open_stream(
    entry: &ClientEntry,
    url: &str,
    body: &Value,
    headers: &[(String, String)],
    _timeout_s: f64,
) -> Result<reqwest::Response, UpstreamError> {
    let _permit = entry
        .permits
        .acquire()
        .await
        .map_err(|e| UpstreamError::Other {
            detail: e.to_string(),
        })?;
    build_post_request(&entry.client, url, body, headers)
        .send()
        .await
        .map_err(|e| classify_send_error(&e))
}

/// 按 `proxy_mode` 执行 `f(entry)`；`on_error` 仅连接级失败后代理重试一次
/// （对齐 `gateway/gateway.py:2832-2858` `_with_proxy_fallback`）：
/// - `Read` / 4xx / 5xx 不重试（请求可能已达上游/已计费）；
/// - 重试前 `bypass.note(provider)` 计数；
/// - 重试仍失败 → 返回**原直连错误**（不归因代理错误）；
/// - `entry_for` 配置错误映射为 `UpstreamError::Other { detail }`。
pub async fn with_proxy_fallback<F, Fut, T>(
    pool: &UpstreamPool,
    plan: &ProxyPlan,
    bypass: &BypassCounter,
    provider: &str,
    timeout_s: f64,
    stream: bool,
    f: F,
) -> Result<T, UpstreamError>
where
    F: Fn(Arc<ClientEntry>) -> Fut,
    Fut: std::future::Future<Output = Result<T, UpstreamError>>,
{
    let entry = pool
        .entry_for(plan, timeout_s, stream)
        .map_err(|e| UpstreamError::Other { detail: e.0 })?;
    let err = match f(entry).await {
        Ok(v) => return Ok(v),
        Err(err) => err,
    };
    let connect_level = proxy::is_connect_error(
        true,
        matches!(err, UpstreamError::Connect { .. }),
        false,
    );
    if plan.mode != "on_error" || plan.fallback_proxy.is_none() || !connect_level {
        return Err(err);
    }
    let fallback_proxy = plan.fallback_proxy.clone().unwrap_or_default();
    bypass.note(provider);
    let retry_plan = ProxyPlan {
        mode: plan.mode.clone(),
        proxy: Some(fallback_proxy),
        fallback_proxy: None,
    };
    let retry_entry = match pool.entry_for(&retry_plan, timeout_s, stream) {
        Ok(e) => e,
        Err(_) => return Err(err),
    };
    match f(retry_entry).await {
        Ok(v) => Ok(v),
        Err(_) => Err(err),
    }
}