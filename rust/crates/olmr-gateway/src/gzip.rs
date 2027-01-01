//! 共享 gzip 响应层（P1.2 T3）：对齐 `gateway/gateway.py:2342`
//! `GZipMiddleware(minimum_size=1024)`。
//!
//! - 仅当 `Accept-Encoding` 含 `gzip` 且响应体 > `GZIP_MIN_BYTES` 时压缩；
//! - 压缩响应加 `content-encoding: gzip` + `vary: accept-encoding`；
//! - SSE 不经过本模块（`gateway/gateway.py:2341` 注释：text/event-stream 被排除）；
//! - ETag 一律按未压缩字节计算（调用方先算再传）。

use axum::body::Body;
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::Response;
use flate2::write::GzEncoder;
use flate2::Compression;
use serde_json::Value;
use std::io::Write;

/// gzip 阈值（对齐 `gateway/gateway.py:2342` `GZipMiddleware(minimum_size=1024)`）。
pub const GZIP_MIN_BYTES: usize = 1024;

/// `Accept-Encoding` 小写含 `gzip`（对齐 Starlette `GZipMiddleware` 的 `gzip` 判定）。
pub fn accepts_gzip(headers: &HeaderMap) -> bool {
    headers
        .get(header::ACCEPT_ENCODING)
        .and_then(|v| v.to_str().ok())
        .map(|v| v.to_ascii_lowercase().contains("gzip"))
        .unwrap_or(false)
}

/// flate2（rust_backend）gzip 压缩。
pub fn gzip_bytes(body: &[u8]) -> Vec<u8> {
    let mut encoder = GzEncoder::new(Vec::new(), Compression::default());
    encoder.write_all(body).expect("gzip 写入内存不会失败");
    encoder.finish().expect("gzip 结束不会失败")
}

/// 已序列化 JSON 字节 → 条件 gzip + `content-type: application/json`
/// （可选 `ETag` 头；调用方负责 304 分支与基于未压缩字节的 etag 计算）。
pub fn bytes_response(
    status: StatusCode,
    body: &[u8],
    req_headers: &HeaderMap,
    etag: Option<&str>,
) -> Response {
    let compress = accepts_gzip(req_headers) && body.len() > GZIP_MIN_BYTES;
    let payload = if compress {
        gzip_bytes(body)
    } else {
        body.to_vec()
    };
    let mut res = Response::new(Body::from(payload));
    *res.status_mut() = status;
    res.headers_mut().insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("application/json"),
    );
    if let Some(etag) = etag {
        if let Ok(v) = HeaderValue::from_str(etag) {
            res.headers_mut().insert(header::ETAG, v);
        }
    }
    if compress {
        res.headers_mut()
            .insert(header::CONTENT_ENCODING, HeaderValue::from_static("gzip"));
        res.headers_mut()
            .insert(header::VARY, HeaderValue::from_static("accept-encoding"));
    }
    res
}

/// JSON 值 → 紧凑序列化 → 条件 gzip 响应（`etag` 传入已算好的弱 ETag 串）。
pub fn json_response(
    status: StatusCode,
    value: &Value,
    req_headers: &HeaderMap,
    etag: Option<&str>,
) -> Response {
    let body = serde_json::to_vec(value).expect("serde_json::Value 序列化不会失败");
    bytes_response(status, &body, req_headers, etag)
}

/// 对已构造的 JSON 响应按需 gzip（错误体等走既有构造器时统一补压缩）。
/// 已有 `content-encoding`、非 JSON、或未带 `Accept-Encoding: gzip` → 原样返回。
pub async fn maybe_gzip_response(res: Response, req_headers: &HeaderMap) -> Response {
    let is_json = res
        .headers()
        .get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .map(|v| v.to_ascii_lowercase().contains("application/json"))
        .unwrap_or(false);
    if !is_json
        || res.headers().contains_key(header::CONTENT_ENCODING)
        || !accepts_gzip(req_headers)
    {
        return res;
    }
    let (parts, body) = res.into_parts();
    let bytes = match axum::body::to_bytes(body, usize::MAX).await {
        Ok(b) => b,
        Err(_) => return Response::from_parts(parts, Body::empty()),
    };
    if bytes.len() <= GZIP_MIN_BYTES {
        return Response::from_parts(parts, Body::from(bytes));
    }
    let compressed = gzip_bytes(&bytes);
    let mut out = Response::from_parts(parts, Body::from(compressed));
    out.headers_mut()
        .insert(header::CONTENT_ENCODING, HeaderValue::from_static("gzip"));
    out.headers_mut()
        .insert(header::VARY, HeaderValue::from_static("accept-encoding"));
    out
}
