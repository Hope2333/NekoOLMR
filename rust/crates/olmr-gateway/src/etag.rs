//! 弱 ETag + 紧凑 JSON 响应（对齐 `gateway/gateway.py:6667-6684` `_etag_json`）。
//!
//! - 序列化：`serde_json::to_vec`（紧凑、无空格、UTF-8 不转义非 ASCII，
//!   等价 Python `ensure_ascii=False, separators=(",", ":")`）。
//! - ETag：`W/"<sha1(body) hex lowercase>"`。
//! - `If-None-Match` 与 ETag 精确串相等 → 304 空体 + 保留 `ETag` 头；
//!   否则 200 `application/json` + `ETag`。

use crate::gzip;
use axum::body::Body;
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::Response;
use serde_json::Value;
use sha1::{Digest, Sha1};

/// `W/"<sha1 hex>"`（小写 40 位 hex）。
pub fn weak_etag(bytes: &[u8]) -> String {
    let digest = Sha1::digest(bytes);
    let mut hex = String::with_capacity(40);
    for b in digest {
        use std::fmt::Write as _;
        let _ = write!(&mut hex, "{:02x}", b);
    }
    format!("W/\"{}\"", hex)
}

/// `If-None-Match` 精确串比较（Python `request.headers.get("if-none-match") == etag`）。
pub fn is_not_modified(if_none_match: Option<&str>, etag: &str) -> bool {
    if_none_match == Some(etag)
}

/// 由已序列化字节构造响应（保留 304 / ETag 语义）。
pub fn respond(body: &[u8], if_none_match: Option<&str>) -> Response {
    let etag = weak_etag(body);
    let etag_value = HeaderValue::from_str(&etag).expect("etag 是 ASCII");
    if is_not_modified(if_none_match, &etag) {
        let mut res = Response::new(Body::empty());
        *res.status_mut() = StatusCode::NOT_MODIFIED;
        res.headers_mut().insert(header::ETAG, etag_value);
        return res;
    }
    let mut res = Response::new(Body::from(body.to_vec()));
    *res.status_mut() = StatusCode::OK;
    res.headers_mut()
        .insert(header::CONTENT_TYPE, HeaderValue::from_static("application/json"));
    res.headers_mut().insert(header::ETAG, etag_value);
    res
}

/// JSON → 紧凑字节 → 弱 ETag 响应。
pub fn json_response(data: &Value, if_none_match: Option<&str>) -> Response {
    let body = serde_json::to_vec(data).expect("serde_json::Value 序列化不会失败");
    respond(&body, if_none_match)
}

/// JSON → 紧凑字节 → 弱 ETag（按未压缩字节计算）+ 条件 gzip
/// （对齐 Python `_etag_json` 在 GZipMiddleware 之前算 ETag）。
/// 304 分支：空体、保留 `ETag`、不带 `content-encoding`。
pub fn json_response_gz(data: &Value, req_headers: &HeaderMap, if_none_match: Option<&str>) -> Response {
    let body = serde_json::to_vec(data).expect("serde_json::Value 序列化不会失败");
    let etag = weak_etag(&body);
    let etag_value = HeaderValue::from_str(&etag).expect("etag 是 ASCII");
    if is_not_modified(if_none_match, &etag) {
        let mut res = Response::new(Body::empty());
        *res.status_mut() = StatusCode::NOT_MODIFIED;
        res.headers_mut().insert(header::ETAG, etag_value);
        return res;
    }
    gzip::bytes_response(StatusCode::OK, &body, req_headers, Some(&etag))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn weak_etag_matches_sha1_hex() {
        // echo -n '{}' | sha1sum = bf21a9e8fbc5a3846fb05b4fa0859e0917b2202f
        assert_eq!(weak_etag(b"{}"), "W/\"bf21a9e8fbc5a3846fb05b4fa0859e0917b2202f\"");
    }

    #[test]
    fn compact_json_keeps_utf8() {
        let v = serde_json::json!({"name": "中文", "a": 1});
        let bytes = serde_json::to_vec(&v).unwrap();
        // preserve_order：json! 保留书写顺序（name 在前），紧凑无空格、UTF-8 原样
        assert_eq!(String::from_utf8(bytes).unwrap(), "{\"name\":\"中文\",\"a\":1}");
    }
}