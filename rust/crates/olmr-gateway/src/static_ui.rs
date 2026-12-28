//! 静态资源：`/ui`、`/ui/`、`/ui/assets/{*path}`、`/outputs/{*path}`
//! （对齐 `gateway/gateway.py:6396-6411` `_ui_entry_html`、`:6544-6598`
//! `ui_index`/`ui_asset`/`outputs` 挂载）。
//!
//! - WEBUI_DIR = env `OLMR_WEBUI_DIR` 或 `<repo>/webui`（运行时按可执行文件
//!   祖先目录定位仓库根，回落到编译期 `CARGO_MANIFEST_DIR/../../../webui`）。
//! - `/ui` 与 `/ui/`：读 `index.html`，把 `/ui/assets/<asset>` 改写为
//!   `/ui/assets/<asset>?v=<mtime>`；缺失 → 503 `webui not built`。
//! - `/ui/assets/{*path}`：canonicalize 后必须位于 webui 根内；越界/不存在 →
//!   404 `{"error":"not found"}`；`.js` 相对 import 改写 `?v=<mtime>`；
//!   `Cache-Control: no-cache, must-revalidate`。
//! - `/outputs/{*path}`：目录 = env `GATEWAY_OUTPUT_DIR` 或 `<repo>/outputs`
//!   （`gateway/gateway.py:5277-5278`），同样根包含校验；目录缺失 → 404。

use crate::AppState;
use axum::body::Body;
use axum::extract::{Path as AxumPath, State};
use axum::http::{header, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use serde_json::json;
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

/// 定位仓库根：从可执行文件向上找含 `webui/` 或 `gateway/gateway.py` 或
/// `rust/Cargo.toml` 的祖先目录；找不到用编译期 `CARGO_MANIFEST_DIR/../../..`。
fn repo_root() -> PathBuf {
    if let Ok(exe) = std::env::current_exe() {
        let mut cur = exe.parent();
        while let Some(dir) = cur {
            if dir.join("webui").is_dir()
                || dir.join("gateway").join("gateway.py").is_file()
                || dir.join("rust").join("Cargo.toml").is_file()
            {
                return dir.to_path_buf();
            }
            cur = dir.parent();
        }
    }
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    manifest
        .parent()
        .and_then(|p| p.parent())
        .and_then(|p| p.parent())
        .map(|p| p.to_path_buf())
        .unwrap_or(manifest)
}

fn env_nonempty(name: &str) -> Option<PathBuf> {
    std::env::var(name)
        .ok()
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
}

/// 解析 `(webui_dir, outputs_dir)`：env 优先，回落 `<repo>/webui` 与 `<repo>/outputs`。
pub fn resolve_dirs() -> (PathBuf, PathBuf) {
    let root = repo_root();
    let webui = env_nonempty("OLMR_WEBUI_DIR").unwrap_or_else(|| root.join("webui"));
    let outputs = env_nonempty("GATEWAY_OUTPUT_DIR").unwrap_or_else(|| root.join("outputs"));
    (webui, outputs)
}

fn error_json(status: StatusCode, value: serde_json::Value) -> Response {
    let mut res = (status, axum::Json(value)).into_response();
    res.headers_mut()
        .insert(header::CONTENT_TYPE, HeaderValue::from_static("application/json"));
    res
}

fn not_found() -> Response {
    error_json(StatusCode::NOT_FOUND, json!({"error": "not found"}))
}

/// 文件 mtime 的整数 epoch 秒（对齐 Python `int(os.path.getmtime(path))`）。
fn mtime_stamp(path: &Path) -> Option<u64> {
    let meta = std::fs::metadata(path).ok()?;
    let modified = meta.modified().ok()?;
    let dur = modified.duration_since(UNIX_EPOCH).ok()?;
    Some(dur.as_secs())
}

fn is_asset_char(c: char) -> bool {
    c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '/' | '-')
}

/// 把 `html` 中每个 `/ui/assets/<asset>` 改写为带 `?v=<mtime>` 的路径
/// （对齐 `_ui_entry_html` 的 `re.sub(r"/ui/assets/([A-Za-z0-9_./-]+)", ...)`）。
fn rewrite_index_html(html: &str, webui_dir: &Path) -> String {
    const NEEDLE: &str = "/ui/assets/";
    let mut out = String::with_capacity(html.len() + 64);
    let mut rest = html;
    while let Some(pos) = rest.find(NEEDLE) {
        out.push_str(&rest[..pos + NEEDLE.len()]);
        let after = &rest[pos + NEEDLE.len()..];
        let end = after.find(|c: char| !is_asset_char(c)).unwrap_or(after.len());
        let asset = &after[..end];
        if asset.is_empty() {
            rest = after;
            continue;
        }
        match mtime_stamp(&webui_dir.join(asset)) {
            Some(stamp) => {
                out.push_str(asset);
                out.push_str("?v=");
                out.push_str(&stamp.to_string());
            }
            None => out.push_str(asset),
        }
        rest = &after[end..];
    }
    out.push_str(rest);
    out
}

/// `GET /ui` 与 `GET /ui/`。
pub async fn ui_index(State(state): State<AppState>) -> Response {
    let entry = state.webui_dir.join("index.html");
    if !entry.is_file() {
        return error_json(
            StatusCode::SERVICE_UNAVAILABLE,
            json!({
                "error": "webui not built",
                "expected": entry.to_string_lossy(),
            }),
        );
    }
    match std::fs::read_to_string(&entry) {
        Ok(html) => {
            let body = rewrite_index_html(&html, &state.webui_dir);
            let mut res = Response::new(Body::from(body));
            *res.status_mut() = StatusCode::OK;
            res.headers_mut().insert(
                header::CONTENT_TYPE,
                HeaderValue::from_static("text/html; charset=utf-8"),
            );
            res
        }
        Err(_) => error_json(
            StatusCode::SERVICE_UNAVAILABLE,
            json!({
                "error": "webui not built",
                "expected": entry.to_string_lossy(),
            }),
        ),
    }
}

/// 根包含校验：目标 canonicalize 后必须以 root 为前缀且是普通文件。
fn resolve_in_root(root: &Path, rel: &str) -> Option<PathBuf> {
    let root_canon = std::fs::canonicalize(root).ok()?;
    let joined = root.join(rel);
    let target = std::fs::canonicalize(&joined).ok()?;
    if target == root_canon || !target.starts_with(&root_canon) {
        return None;
    }
    if !target.is_file() {
        return None;
    }
    Some(target)
}

/// JS 相对 import 改写：`\bfrom\s*["'](../?…​.js)["']` 或 `import(\s*["']…​.js["']`。
/// 逐字符扫描（不引 regex 依赖，保持直接依赖白名单）。
fn versioned_js(src: &str, full_path: &Path) -> String {
    let dir = full_path.parent().unwrap_or_else(|| Path::new("."));
    let bytes = src.as_bytes();
    let mut out = String::with_capacity(src.len() + 64);
    let mut i = 0usize;
    while i < src.len() {
        let rest = &src[i..];
        let prev_ok = if i == 0 {
            true
        } else {
            let prev = src[..i].chars().next_back().unwrap_or(' ');
            !(prev.is_ascii_alphanumeric() || prev == '_')
        };
        let matched: Option<(usize, char)> = if prev_ok && rest.starts_with("from") {
            let mut j = 4;
            while j < rest.len() && rest.as_bytes()[j].is_ascii_whitespace() {
                j += 1;
            }
            match rest[j..].chars().next() {
                Some(q @ ('"' | '\'')) => Some((j + 1, q)),
                _ => None,
            }
        } else if rest.starts_with("import(") {
            let mut j = 7;
            while j < rest.len() && bytes[i + j].is_ascii_whitespace() {
                j += 1;
            }
            match rest[j..].chars().next() {
                Some(q @ ('"' | '\'')) => Some((j + 1, q)),
                _ => None,
            }
        } else {
            None
        };
        if let Some((prefix_len, quote)) = matched {
            let content_start = i + prefix_len;
            let after = &src[content_start..];
            if let Some(rel_end) = after.find(quote) {
                let rel_str = &after[..rel_end];
                let qualifies =
                    (rel_str.starts_with("./") || rel_str.starts_with("../")) && rel_str.ends_with(".js");
                let stamp = if qualifies {
                    std::fs::canonicalize(dir.join(rel_str))
                        .ok()
                        .and_then(|p| mtime_stamp(&p))
                } else {
                    None
                };
                out.push_str(&src[i..content_start]);
                out.push_str(rel_str);
                if let Some(s) = stamp {
                    out.push_str("?v=");
                    out.push_str(&s.to_string());
                }
                out.push(quote);
                i = content_start + rel_end + 1;
                continue;
            }
        }
        let ch = rest.chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

fn ui_media_type(path: &Path) -> &'static str {
    match path
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase())
        .as_deref()
    {
        Some("css") => "text/css",
        Some("html") => "text/html",
        Some("js") => "application/javascript",
        _ => "application/octet-stream",
    }
}

fn outputs_media_type(path: &Path) -> &'static str {
    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase());
    match ext.as_deref() {
        Some("css") => "text/css",
        Some("html") => "text/html",
        Some("js") => "application/javascript",
        Some("json") => "application/json",
        Some("png") => "image/png",
        Some("jpg") | Some("jpeg") => "image/jpeg",
        Some("gif") => "image/gif",
        Some("webp") => "image/webp",
        Some("svg") => "image/svg+xml",
        Some("mp4") => "video/mp4",
        Some("mp3") => "audio/mpeg",
        Some("wav") => "audio/wav",
        Some("txt") => "text/plain",
        _ => "application/octet-stream",
    }
}

/// `GET /ui/assets/{*path}`。
pub async fn ui_asset(State(state): State<AppState>, AxumPath(asset): AxumPath<String>) -> Response {
    let full = match resolve_in_root(&state.webui_dir, &asset) {
        Some(p) => p,
        None => return not_found(),
    };
    let is_js = full
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.eq_ignore_ascii_case("js"))
        .unwrap_or(false);
    if is_js {
        let src = match std::fs::read_to_string(&full) {
            Ok(s) => s,
            Err(_) => return not_found(),
        };
        let body = versioned_js(&src, &full);
        let mut res = Response::new(Body::from(body));
        *res.status_mut() = StatusCode::OK;
        res.headers_mut().insert(
            header::CONTENT_TYPE,
            HeaderValue::from_static("application/javascript"),
        );
        res.headers_mut().insert(
            header::CACHE_CONTROL,
            HeaderValue::from_static("no-cache, must-revalidate"),
        );
        return res;
    }
    let bytes = match std::fs::read(&full) {
        Ok(b) => b,
        Err(_) => return not_found(),
    };
    let mut res = Response::new(Body::from(bytes));
    *res.status_mut() = StatusCode::OK;
    res.headers_mut().insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static(ui_media_type(&full)),
    );
    res.headers_mut().insert(
        header::CACHE_CONTROL,
        HeaderValue::from_static("no-cache, must-revalidate"),
    );
    res
}

/// `GET /outputs/{*path}`。
pub async fn outputs_asset(
    State(state): State<AppState>,
    AxumPath(asset): AxumPath<String>,
) -> Response {
    let full = match resolve_in_root(&state.outputs_dir, &asset) {
        Some(p) => p,
        None => return not_found(),
    };
    let bytes = match std::fs::read(&full) {
        Ok(b) => b,
        Err(_) => return not_found(),
    };
    let mut res = Response::new(Body::from(bytes));
    *res.status_mut() = StatusCode::OK;
    res.headers_mut().insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static(outputs_media_type(&full)),
    );
    res
}
