//! 错误形状/分类器测试（P1.2 T1）。

use axum::body::to_bytes;
use axum::http::{HeaderMap, HeaderValue, StatusCode};
use axum::response::IntoResponse;
use olmr_gateway::errors::{
    authored_upstream_error, backend_unavailable, bad_request, classify, error_payload,
    json_error_response, non_json_upstream, not_found, proxy_config_error, retry_after_s,
    transport_error, upstream_error_message, GatewayError, MODERATION_MARKERS, RATE_LIMIT_MARKERS,
};
use serde_json::{json, Value};

async fn body_json(res: axum::response::Response) -> Value {
    let bytes = to_bytes(res.into_body(), usize::MAX).await.unwrap();
    serde_json::from_slice(&bytes).unwrap()
}

async fn body_text(res: axum::response::Response) -> String {
    let bytes = to_bytes(res.into_body(), usize::MAX).await.unwrap();
    String::from_utf8(bytes.to_vec()).unwrap()
}

#[test]
fn classify_full_table() {
    assert_eq!(RATE_LIMIT_MARKERS.len(), 8);
    assert_eq!(MODERATION_MARKERS.len(), 5);
    assert_eq!(classify(429, ""), "rate_limit");
    assert_eq!(classify(429, "anything"), "rate_limit");
    assert_eq!(classify(401, ""), "auth");
    assert_eq!(classify(403, ""), "auth");
    assert_eq!(classify(404, ""), "model_missing");
    assert_eq!(classify(500, "internal error"), "server");
    assert_eq!(classify(502, ""), "server");
    assert_eq!(classify(503, "RATE LIMIT exceeded"), "rate_limit");
    assert_eq!(classify(500, "Too Many Requests"), "rate_limit");
    assert_eq!(classify(529, "please retry-after 5"), "rate_limit");
    assert_eq!(classify(400, "violates CONTENT POLICY"), "moderation");
    assert_eq!(classify(422, "content_filter triggered"), "moderation");
    assert_eq!(classify(400, "bad parameter"), "bad_request");
    assert_eq!(classify(422, "unprocessable"), "bad_request");
    assert_eq!(classify(418, "teapot"), "other");
    assert_eq!(classify(200, ""), "other");
    // 429 优先于 body 标记；404 不因 body 含 moderation 改变
    assert_eq!(classify(404, "safety"), "model_missing");
}

#[test]
fn error_payload_openai_shape() {
    let v = error_payload("openai", "boom", 400);
    assert_eq!(
        v,
        json!({"error": {"message": "boom", "type": "invalid_request_error", "code": 400}})
    );
    // 默认/未知 style 回落 openai
    assert_eq!(error_payload("", "boom", 404), v_with(404));
    // anthropic / ollama / gemini 形状
    assert_eq!(
        error_payload("anthropic", "m", 400),
        json!({"type": "error", "error": {"type": "invalid_request_error", "message": "m"}})
    );
    assert_eq!(error_payload("ollama", "m", 400), json!({"error": "m"}));
    assert_eq!(
        error_payload("gemini", "m", 404),
        json!({"error": {"code": 404, "message": "m", "status": "NOT_FOUND"}})
    );
    assert_eq!(
        error_payload("gemini", "m", 503),
        json!({"error": {"code": 503, "message": "m", "status": "UNAVAILABLE"}})
    );
}

fn v_with(code: u16) -> Value {
    json!({"error": {"message": "boom", "type": "invalid_request_error", "code": code}})
}

#[test]
fn upstream_error_message_variants() {
    assert_eq!(
        upstream_error_message(r#"{"error":{"message":"bad key","type":"auth"}}"#),
        "bad key"
    );
    // message 缺失/空 → type
    assert_eq!(upstream_error_message(r#"{"error":{"type":"auth"}}"#), "auth");
    assert_eq!(
        upstream_error_message(r#"{"error":{"message":"","type":"auth"}}"#),
        "auth"
    );
    // 两者都空 → fallback
    assert_eq!(upstream_error_message(r#"{"error":{}}"#), "upstream error");
    // error 为字符串
    assert_eq!(upstream_error_message(r#"{"error":"plain error"}"#), "plain error");
    // 顶层 message
    assert_eq!(upstream_error_message(r#"{"message":"top level"}"#), "top level");
    // 纯文本（trim）
    assert_eq!(upstream_error_message("  plain text  "), "plain text");
    // 空白 / 空串 → fallback
    assert_eq!(upstream_error_message("   "), "upstream error");
    assert_eq!(upstream_error_message(""), "upstream error");
    // 非对象 JSON → 原文
    assert_eq!(upstream_error_message("[1,2]"), "[1,2]");
}

#[test]
fn authored_upstream_error_fields_and_truncation() {
    let long: String = "错".repeat(2500);
    let (status, ra, body) = authored_upstream_error(
        "rate_limit",
        "conf-429",
        Some("conf-429"),
        &long,
        1,
        Some(0.0),
    );
    assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE);
    assert_eq!(ra.unwrap().to_str().unwrap(), "1"); // max(1, int(0.0 + 0.999))
    assert_eq!(
        body["error"]["message"],
        "upstream unavailable (rate_limit) after 1 attempts (provider: conf-429)"
    );
    assert_eq!(body["error"]["type"], "neko.upstream_error");
    assert_eq!(body["error"]["code"], 503);
    let stored = body["error"]["neko"]["upstream_error"].as_str().unwrap();
    assert_eq!(stored.chars().count(), 2000);
    assert_eq!(body["error"]["neko"]["class"], "rate_limit");
    assert_eq!(body["error"]["neko"]["attempts"], 1);
    assert_eq!(body["error"]["neko"]["retry_after_s"], json!(0.0));

    // retry_after_s=None → 无 Retry-After 头 + json null
    let (status, ra, body) =
        authored_upstream_error("server", "conf-500", None, "oops", 1, None);
    assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE);
    assert!(ra.is_none());
    assert!(body["error"]["neko"]["retry_after_s"].is_null());
    assert_eq!(body["error"]["neko"]["upstream_error"], "oops");

    // 浮点秒 → 整秒头（int(v + 0.999)，下限 1）
    let (_, ra, _) = authored_upstream_error("rate_limit", "p", None, "", 1, Some(2.5));
    assert_eq!(ra.unwrap().to_str().unwrap(), "3");
    let (_, ra, _) = authored_upstream_error("rate_limit", "p", None, "", 1, Some(0.2));
    assert_eq!(ra.unwrap().to_str().unwrap(), "1");
}

#[test]
fn retry_after_s_values() {
    let mut h = HeaderMap::new();
    assert_eq!(retry_after_s(&h), None); // 缺失
    h.insert("Retry-After", HeaderValue::from_static("5"));
    assert_eq!(retry_after_s(&h), Some(5.0));
    // 大小写不敏感
    let mut h2 = HeaderMap::new();
    h2.insert("retry-after", HeaderValue::from_static("1.5"));
    assert_eq!(retry_after_s(&h2), Some(1.5));
    // 负数 → 夹到 0
    let mut h3 = HeaderMap::new();
    h3.insert("retry-after", HeaderValue::from_static("-3"));
    assert_eq!(retry_after_s(&h3), Some(0.0));
    // NaN / Infinity → None
    for bad in ["NaN", "inf", "-inf", "Infinity"] {
        let mut hb = HeaderMap::new();
        hb.insert("retry-after", HeaderValue::from_str(bad).unwrap());
        assert_eq!(retry_after_s(&hb), None, "bad value {bad}");
    }
    // 非数值 → None
    let mut h4 = HeaderMap::new();
    h4.insert("retry-after", HeaderValue::from_static("soon"));
    assert_eq!(retry_after_s(&h4), None);
    let mut h5 = HeaderMap::new();
    h5.insert("retry-after", HeaderValue::from_static(""));
    assert_eq!(retry_after_s(&h5), None);
}

#[test]
fn transport_error_text() {
    assert_eq!(
        transport_error("conf-hang", Some("http://127.0.0.1:7890"), "ConnectTimeout: timed out"),
        "conf-hang 不可达（http://127.0.0.1:7890）：ConnectTimeout: timed out"
    );
    assert_eq!(
        transport_error("conf-hang", None, "ReadTimeout: slow"),
        "conf-hang 不可达（直连）：ReadTimeout: slow"
    );
    assert_eq!(
        transport_error("conf-hang", Some(""), "ConnectError: refused"),
        "conf-hang 不可达（直连）：ConnectError: refused"
    );
}

#[tokio::test]
async fn json_error_response_passthrough_vs_non_json() {
    // JSON 对象 → 原样透传（键序保持）+ 上游状态码
    let raw = br#"{"error":{"message":"bad key","type":"auth"},"z":1,"a":2}"#;
    let res = json_error_response(raw, 401);
    assert_eq!(res.status(), StatusCode::UNAUTHORIZED);
    assert_eq!(res.headers().get("content-type").unwrap(), "application/json");
    let text = body_text(res).await;
    assert_eq!(text, r#"{"error":{"message":"bad key","type":"auth"},"z":1,"a":2}"#);

    // 非 JSON → error_payload(openai, upstream_error_message(raw), status)
    let res = json_error_response(b"upstream exploded", 400);
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
    assert_eq!(res.headers().get("content-type").unwrap(), "application/json");
    let v = body_json(res).await;
    assert_eq!(
        v,
        json!({"error": {"message": "upstream exploded", "type": "invalid_request_error", "code": 400}})
    );

    // JSON 数组（非对象）→ 也走 error_payload，同状态码
    let res = json_error_response(b"[1,2,3]", 422);
    assert_eq!(res.status(), StatusCode::UNPROCESSABLE_ENTITY);
    let v = body_json(res).await;
    assert_eq!(v["error"]["type"], "invalid_request_error");
    assert_eq!(v["error"]["code"], 422);
    assert_eq!(v["error"]["message"], "[1,2,3]");

    // 空 body → Python `raw or b"{}"` → {} 对象透传
    let res = json_error_response(b"", 502);
    assert_eq!(res.status(), StatusCode::BAD_GATEWAY);
    assert_eq!(body_text(res).await, "{}");
}

#[tokio::test]
async fn response_helpers_status_and_type() {
    let res = non_json_upstream();
    assert_eq!(res.status(), StatusCode::BAD_GATEWAY);
    let v = body_json(res).await;
    assert_eq!(v, json!({"error": {"message": "upstream returned non-JSON"}}));

    let res = backend_unavailable("p 不可达（直连）：ConnectError: refused".to_string());
    assert_eq!(res.status(), StatusCode::SERVICE_UNAVAILABLE);
    let v = body_json(res).await;
    assert_eq!(
        v,
        json!({"error": {
            "message": "p 不可达（直连）：ConnectError: refused",
            "type": "backend_unavailable",
            "code": 503
        }})
    );

    let res = proxy_config_error("bad proxy".to_string());
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
    let v = body_json(res).await;
    assert_eq!(
        v,
        json!({"error": {"message": "bad proxy", "type": "proxy_config_error", "code": 400}})
    );

    let res = bad_request("JSON 解析失败：x".to_string());
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
    let v = body_json(res).await;
    assert_eq!(v["error"]["type"], "invalid_request_error");
    assert_eq!(v["error"]["code"], 400);

    let res = not_found("GP 模型不存在: GP/x".to_string());
    assert_eq!(res.status(), StatusCode::NOT_FOUND);
    let v = body_json(res).await;
    assert_eq!(v["error"]["type"], "invalid_request_error");
    assert_eq!(v["error"]["code"], 404);
    assert_eq!(v["error"]["message"], "GP 模型不存在: GP/x");
}

#[tokio::test]
async fn gateway_error_into_response() {
    let res = GatewayError::ProxyConfig("cfg boom".to_string()).into_response();
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
    let v = body_json(res).await;
    assert_eq!(v["error"]["type"], "proxy_config_error");
    assert_eq!(v["error"]["code"], 400);
    assert_eq!(v["error"]["message"], "cfg boom");

    let res = GatewayError::Transport("net boom".to_string()).into_response();
    assert_eq!(res.status(), StatusCode::SERVICE_UNAVAILABLE);
    let v = body_json(res).await;
    assert_eq!(v["error"]["type"], "backend_unavailable");
    assert_eq!(v["error"]["code"], 503);
    assert_eq!(v["error"]["message"], "net boom");
}
