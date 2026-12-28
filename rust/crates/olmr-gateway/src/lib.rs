//! olmr-gateway：P1.1 T2 只读 API（`/health`、`/`、`/v1/models` + 弱 ETag）。
//!
//! - `build_router(state)` 供单测与 main 复用。
//! - 路由字段逐项对齐 `gateway/gateway.py`（`index` / `health` / `openai_models`
//!   / `model_card` / `_etag_json`）与 `gateway/gp_scope.py`。

pub mod cli;
pub mod etag;
pub mod model_card;

use axum::extract::State;
use axum::http::{header, HeaderMap};
use axum::response::Response;
use axum::routing::get;
use axum::{Json, Router};
use olmr_registry::RegistryStore;
use serde_json::{json, Value};
use std::sync::Arc;

/// 共享应用状态：registry 热读 + 网关名（`GATEWAY_NAME`）。
#[derive(Clone)]
pub struct AppState {
    pub store: Arc<RegistryStore>,
    pub gateway_name: String,
}

impl AppState {
    pub fn new(store: RegistryStore, gateway_name: impl Into<String>) -> Self {
        Self {
            store: Arc::new(store),
            gateway_name: gateway_name.into(),
        }
    }
}

/// 构造路由器（`/`、`/health`、`/v1/models`）。
pub fn build_router(state: AppState) -> Router {
    Router::new()
        .route("/", get(index))
        .route("/health", get(health))
        .route("/v1/models", get(v1_models))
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
    etag::json_response(&payload, inm)
}

/// 启动时读取 `GATEWAY_NAME`（缺省 `NekoOLMR`，空串保留，同 Python `os.environ.get`）。
pub fn gateway_name_from_env() -> String {
    std::env::var("GATEWAY_NAME").unwrap_or_else(|_| cli::DEFAULT_GATEWAY_NAME.to_string())
}
