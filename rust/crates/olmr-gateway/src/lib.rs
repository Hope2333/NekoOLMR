//! olmr-gateway：P1.1 T2 只读 API（`/health`、`/`、`/v1/models` + 弱 ETag）。
//!
//! - `build_router(state)` 供单测与 main 复用。
//! - 路由字段逐项对齐 `gateway/gateway.py`（`index` / `health` / `openai_models`
//!   / `model_card` / `_etag_json`）与 `gateway/gp_scope.py`。

pub mod bluegraph;
pub mod chat_proxy;
pub mod cli;
pub mod dialect;
pub mod errors;
pub mod etag;
pub mod gp;
pub mod gzip;
pub mod hedge;
pub mod limits;
pub mod model_card;
pub mod overview;
pub mod policy;
pub mod proxy;
pub mod retry;
pub mod sse;
pub mod static_ui;
pub mod teams;
pub mod upstream;

use axum::extract::State;
use axum::http::{header, HeaderMap};
use axum::response::Response;
use axum::routing::{get, post};
use axum::{Json, Router};
use olmr_registry::RegistryStore;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Instant;

/// 共享应用状态：registry 热读 + 网关名（`GATEWAY_NAME`）。
#[derive(Clone)]
pub struct AppState {
    pub store: Arc<RegistryStore>,
    pub gateway_name: String,
    pub webui_dir: PathBuf,
    pub outputs_dir: PathBuf,
    pub started_at: Instant,
    /// 上游池化客户端表（P1.2 T2）。
    pub pool: Arc<upstream::UpstreamPool>,
    /// on_error 代理重试计数（P1.2 T2）。
    pub bypass: Arc<proxy::BypassCounter>,
    /// 限流/冷却管理器（P1.4 T3；main 启动显式 load、退出 close）。
    pub limits: Arc<limits::LimitManager>,
    /// 策略共享状态（冷却/黑名单/通知/延迟环形缓冲/限流命中计数）。
    pub policy_state: Arc<retry::PolicyState>,
}

impl AppState {
    pub fn new(store: RegistryStore, gateway_name: impl Into<String>) -> Self {
        let (webui_dir, outputs_dir) = static_ui::resolve_dirs();
        Self::with_dirs(store, gateway_name, webui_dir, outputs_dir)
    }

    /// 显式指定静态目录（单测夹具用；不影响 env 解析路径）。
    pub fn with_dirs(
        store: RegistryStore,
        gateway_name: impl Into<String>,
        webui_dir: PathBuf,
        outputs_dir: PathBuf,
    ) -> Self {
        Self {
            store: Arc::new(store),
            gateway_name: gateway_name.into(),
            webui_dir,
            outputs_dir,
            started_at: Instant::now(),
            pool: Arc::new(upstream::UpstreamPool::new()),
            bypass: Arc::new(proxy::BypassCounter::new()),
            limits: Arc::new(limits::LimitManager::new_deferred(None)),
            policy_state: Arc::new(retry::PolicyState::new()),
        }
    }
}

/// 构造路由器（`/`、`/health`、`/v1/models`、静态 `/ui` `/outputs`、
/// `/api/ui/overview`）。
pub fn build_router(state: AppState) -> Router {
    Router::new()
        .route("/", get(index))
        .route("/health", get(health))
        .route("/v1/models", get(v1_models))
        .route("/v1/chat/completions", post(chat_proxy::chat_completions))
        .route("/ui", get(static_ui::ui_index))
        .route("/ui/", get(static_ui::ui_index))
        .route("/ui/assets/{*path}", get(static_ui::ui_asset))
        .route("/outputs/{*path}", get(static_ui::outputs_asset))
        .route("/api/ui/overview", get(overview::ui_overview))
        .with_state(state)
}

/// `GET /`（对齐 `gateway/gateway.py` `index`；Rust 骨架无后端进程 →
/// `online_backends` 恒为空数组）。
async fn index(State(state): State<AppState>) -> Json<Value> {
    let reg = state.store.current();
    let models: Vec<String> = reg.models().keys().cloned().collect();
    let online_backends: Vec<String> = Vec::new();
    Json(json!({
        "service": state.gateway_name,
        "ui": "/ui",
        "models": models,
        "default": reg.default_model(),
        "online_backends": online_backends,
        "dialects": {
            "openai": [
                "POST /v1/chat/completions",
                "POST /v1/completions",
                "POST /v1/responses",
                "GET /v1/models"
            ],
            "anthropic": [
                "POST /v1/messages",
                "POST /v1/messages/count_tokens"
            ],
            "ollama": [
                "POST /api/chat",
                "POST /api/generate",
                "GET /api/tags",
                "POST /api/show",
                "GET /api/ps"
            ],
            "gemini": [
                "POST /v1beta/models/{model}:generateContent",
                "POST /v1beta/models/{model}:streamGenerateContent",
                "GET /v1beta/models"
            ]
        }
    }))
}

/// `GET /health`：`{status:"ok", backends:{}, config_version, config_mtime}`。
async fn health(State(state): State<AppState>) -> Json<Value> {
    let config_version = state.store.config_version();
    let mtime_ns = state.store.config_mtime_ns();
    let config_mtime: u64 = mtime_ns.min(u64::MAX as u128) as u64;
    Json(json!({
        "status": "ok",
        "backends": {},
        "config_version": config_version,
        "config_mtime": config_mtime,
    }))
}

/// `GET /v1/models`：紧凑 JSON + 弱 ETag + `If-None-Match` → 304 空体。
async fn v1_models(State(state): State<AppState>, headers: HeaderMap) -> Response {
    let reg = state.store.current();
    let payload = model_card::models_payload(reg.data(), reg.models(), &state.gateway_name);
    let inm = headers
        .get(header::IF_NONE_MATCH)
        .and_then(|v| v.to_str().ok());
    etag::json_response_gz(&payload, &headers, inm)
}

/// 启动时读取 `GATEWAY_NAME`（缺省 `NekoOLMR`，空串保留，同 Python `os.environ.get`）。
pub fn gateway_name_from_env() -> String {
    std::env::var("GATEWAY_NAME").unwrap_or_else(|_| cli::DEFAULT_GATEWAY_NAME.to_string())
}
