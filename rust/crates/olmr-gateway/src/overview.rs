//! `GET /api/ui/overview` 最小骨架（P1.1 T3）+ gzip + 弱 ETag。
//!
//! 对齐 `gateway/gateway.py:6686-6752` `ui_overview` 的外层结构，但只出
//! 真实 registry 模型卡 + 空数组/零值（不伪造指标）：
//! - `gpu: {available:false, error:null}`（能力层 Rust 侧未移植，明确降级）
//! - `t1.decision` 全零/false/[]，`ladder`/`history` 空
//! - `sessions`/`blacklist`/`online` 空数组，`probes` 空对象，
//!   `metrics` 零计数，`metrics24h` 零值 summary + `{}` cache/cost
//! - 12 个 required 键齐备，过 `contracts/schemas/overview.schema.json`
//! - 响应头：弱 ETag（`weak_etag`）+ `If-None-Match` → 304；`Accept-Encoding`
//!   含 gzip 且 body > 1024 字节 → flate2（rust_backend）压缩 +
//!   `content-encoding: gzip` + `vary: accept-encoding`（ETag 基于未压缩字节，
//!   对齐 Python `_etag_json` 在 GZipMiddleware 之前计算）。

use crate::etag::{is_not_modified, weak_etag};
use crate::model_card::{cfg_vision, model_card};
use crate::AppState;
use axum::body::Body;
use axum::extract::State;
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::Response;
use flate2::write::GzEncoder;
use flate2::Compression;
use serde_json::{json, Value};
use std::io::Write;
use std::path::Path;

/// gzip 阈值（对齐 `gateway/gateway.py:2342` `GZipMiddleware(minimum_size=1024)`）。
const GZIP_MIN_BYTES: usize = 1024;

/// `_online_host(cfg)`：`base_url`/`url` 的 netloc（Python `urlsplit(url).netloc or url`）。
fn online_host(cfg: &Value) -> String {
    let url = cfg
        .get("base_url")
        .or_else(|| cfg.get("url"))
        .and_then(|v| v.as_str())
        .unwrap_or("");
    if let Some(idx) = url.find("://") {
        let rest = &url[idx + 3..];
        let end = rest.find(['/', '?', '#']).unwrap_or(rest.len());
        let netloc = &rest[..end];
        if !netloc.is_empty() {
            return netloc.to_string();
        }
    }
    url.to_string()
}

/// `os.path.basename(str(cfg.get("path", ""))) or None` 近似。
fn path_basename(cfg: &Value) -> Value {
    match cfg.get("path").and_then(|v| v.as_str()) {
        Some(p) if !p.is_empty() => match Path::new(p).file_name().and_then(|s| s.to_str()) {
            Some(name) if !name.is_empty() => json!(name),
            _ => Value::Null,
        },
        _ => Value::Null,
    }
}

fn string_or_null(cfg: &Value, key: &str) -> Value {
    match cfg.get(key) {
        Some(Value::String(s)) => json!(s),
        Some(Value::Null) | None => Value::Null,
        Some(other) => json!(other.to_string()),
    }
}

fn ctx_or_null(cfg: &Value) -> Value {
    match cfg.get("ctx") {
        Some(Value::Number(n)) => json!(n),
        _ => Value::Null,
    }
}

/// 构造 overview 最小骨架（导出供单测直接校验）。
pub fn build_overview(state: &AppState) -> Value {
    let reg = state.store.current();
    let models = reg.models();
    let gateway_name = &state.gateway_name;

    let mut model_entries: Vec<Value> = Vec::new();
    for (name, cfg) in models {
        let is_online = cfg.get("backend").and_then(|b| b.as_str()) == Some("online");
        let backend = cfg
            .get("backend")
            .and_then(|b| b.as_str())
            .unwrap_or("local");
        let kind = cfg
            .get("kind")
            .and_then(|k| k.as_str())
            .unwrap_or("text");
        let provider = string_or_null(cfg, "provider");
        let cfg_out = json!({
            "backend": backend,
            "provider": provider,
            "ctx": ctx_or_null(cfg),
            "quant": string_or_null(cfg, "quant"),
            "params": string_or_null(cfg, "params"),
            "kind": kind,
            "estimate": string_or_null(cfg, "estimate"),
            "host": if is_online { json!(online_host(cfg)) } else { Value::Null },
            "file": path_basename(cfg),
            "vision": cfg_vision(cfg),
        });
        let runtime_out = json!({
            "static": !is_online,
            "online": is_online,
            "running": false,
            "port": Value::Null,
            "active": 0,
            "idle_seconds": 0.0,
            "cooldown_seconds": 0.0,
            "pid": Value::Null,
        });
        let mut entry = model_card(name, cfg, gateway_name, models);
        if let Some(obj) = entry.as_object_mut() {
            obj.insert("cfg".to_string(), cfg_out);
            obj.insert("runtime".to_string(), runtime_out);
        }
        model_entries.push(entry);
    }

    let uptime_seconds = state.started_at.elapsed().as_secs();
    let default_model = reg.default_model().unwrap_or("").to_string();

    json!({
        "service": gateway_name,
        "uptime_seconds": uptime_seconds,
        "default": default_model,
        "gpu": {"available": false, "error": Value::Null},
        "t1": {
            "decision": {
                "tier": "",
                "ctx": 0,
                "need_mib": 0,
                "free_mib": 0,
                "budget_mib": 0,
                "want_ctx": 0,
                "running": 0,
                "vision": false,
                "reasons": [],
                "reserve_mib": 0,
            },
            "ladder": [],
            "history": [],
        },
        "models": model_entries,
        "sessions": [],
        "blacklist": [],
        "probes": {},
        "online": [],
        "metrics": {"entries": 0, "max": 0},
        "metrics24h": {
            "window_seconds": 86400,
            "range": {"since": Value::Null, "until": Value::Null},
            "summary": {
                "total": 0,
                "errors": 0,
                "avg_ms": 0.0,
                "p50_ms": 0.0,
                "p95_ms": 0.0,
                "max_ms": 0.0,
                "by_backend": {},
                "status_buckets": {"ok": 0, "rate_limited": 0, "client_error": 0, "server_error": 0},
                "tokens_per_sec": 0.0,
                "tokens_in": 0,
                "tokens_out": 0,
                "tokens_total": 0,
                "tokens_prompt": 0,
                "tokens_cached": 0,
                "tokens_cache_write": 0,
                "tokens_reasoning": 0,
            },
            "cache": {},
            "cost": {},
        },
    })
}

/// `GET /api/ui/overview`：紧凑 JSON + 弱 ETag/304 + 条件 gzip。
pub async fn ui_overview(State(state): State<AppState>, headers: HeaderMap) -> Response {
    let data = build_overview(&state);
    let body = serde_json::to_vec(&data).expect("overview 序列化不会失败");
    let etag = weak_etag(&body);
    let etag_value = HeaderValue::from_str(&etag).expect("etag ASCII");
    let inm = headers
        .get(header::IF_NONE_MATCH)
        .and_then(|v| v.to_str().ok());
    if is_not_modified(inm, &etag) {
        let mut res = Response::new(Body::empty());
        *res.status_mut() = StatusCode::NOT_MODIFIED;
        res.headers_mut().insert(header::ETAG, etag_value);
        return res;
    }

    let accepts_gzip = headers
        .get(header::ACCEPT_ENCODING)
        .and_then(|v| v.to_str().ok())
        .map(|v| v.to_ascii_lowercase().contains("gzip"))
        .unwrap_or(false);

    let mut res = if accepts_gzip && body.len() > GZIP_MIN_BYTES {
        let mut encoder = GzEncoder::new(Vec::new(), Compression::default());
        encoder.write_all(&body).expect("gzip 写入内存不会失败");
        let compressed = encoder.finish().expect("gzip 结束不会失败");
        let mut res = Response::new(Body::from(compressed));
        res.headers_mut()
            .insert(header::CONTENT_ENCODING, HeaderValue::from_static("gzip"));
        res.headers_mut()
            .insert(header::VARY, HeaderValue::from_static("accept-encoding"));
        res
    } else {
        Response::new(Body::from(body))
    };
    *res.status_mut() = StatusCode::OK;
    res.headers_mut().insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("application/json"),
    );
    res.headers_mut().insert(header::ETAG, etag_value);
    res
}
