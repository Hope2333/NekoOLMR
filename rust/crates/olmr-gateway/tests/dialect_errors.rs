//! Rust 方言错误形状测试（P1.3 T1）：四形状 error_payload / gemini 状态表 /
//! `_json_error_response` 多方言包装 / 端点级错误构造 / 禁用 provider / token 估算。

use axum::body::to_bytes;
use axum::http::StatusCode;
use olmr_gateway::dialect::{check_disabled, est_ctx_hint};
use olmr_gateway::errors::{
    anthropic_error, anthropic_not_found, error_payload, gemini_error, gemini_not_found,
    gemini_status, json_error_response, json_error_response_styled, responses_non_json_upstream,
    responses_plain_error,
};
use olmr_registry::Registry;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};

static SEQ: AtomicUsize = AtomicUsize::new(0);

fn load_registry(value: Value) -> Registry {
    let n = SEQ.fetch_add(1, Ordering::SeqCst);
    let path: PathBuf = std::env::temp_dir().join(format!(
        "olmr_dialect_errors_{}_{}.json",
        std::process::id(),
        n
    ));
    std::fs::write(&path, serde_json::to_vec(&value).unwrap()).unwrap();
    let reg = Registry::load(&path).expect("registry 加载成功");
    let _ = std::fs::remove_file(&path);
    reg
}

async fn body_json(res: axum::response::Response) -> Value {
    let bytes = to_bytes(res.into_body(), usize::MAX).await.unwrap();
    serde_json::from_slice(&bytes).unwrap()
}

async fn body_text(res: axum::response::Response) -> String {
    let bytes = to_bytes(res.into_body(), usize::MAX).await.unwrap();
    String::from_utf8(bytes.to_vec()).unwrap()
}

#[test]
fn error_payload_four_shapes() {
    assert_eq!(
        error_payload("openai", "boom", 400),
        json!({"error": {"message": "boom", "type": "invalid_request_error", "code": 400}})
    );
    // responses / 未知 style 回落 openai 形状
    assert_eq!(
        error_payload("responses", "boom", 400),
        json!({"error": {"message": "boom", "type": "invalid_request_error", "code": 400}})
    );
    assert_eq!(
        error_payload("anthropic", "m", 400),
        json!({"type": "error", "error": {"type": "invalid_request_error", "message": "m"}})
    );
    assert_eq!(error_payload("ollama", "m", 400), json!({"error": "m"}));
    assert_eq!(
        error_payload("gemini", "m", 404),
        json!({"error": {"code": 404, "message": "m", "status": "NOT_FOUND"}})
    );
}

#[test]
fn gemini_status_full_table() {
    assert_eq!(gemini_status(400), "INVALID_ARGUMENT");
    assert_eq!(gemini_status(401), "UNAUTHENTICATED");
    assert_eq!(gemini_status(403), "PERMISSION_DENIED");
    assert_eq!(gemini_status(404), "NOT_FOUND");
    assert_eq!(gemini_status(408), "DEADLINE_EXCEEDED");
    assert_eq!(gemini_status(429), "RESOURCE_EXHAUSTED");
    assert_eq!(gemini_status(418), "INTERNAL");
    assert_eq!(gemini_status(500), "UNAVAILABLE");
    assert_eq!(gemini_status(503), "UNAVAILABLE");
    assert_eq!(gemini_status(599), "UNAVAILABLE");
    assert_eq!(
        gemini_error("m", 503),
        json!({"error": {"code": 503, "message": "m", "status": "UNAVAILABLE"}})
    );
    assert_eq!(
        gemini_error("m", 418),
        json!({"error": {"code": 418, "message": "m", "status": "INTERNAL"}})
    );
}

#[tokio::test]
async fn json_error_response_styled_passthrough() {
    let raw = br#"{"error":{"message":"bad","type":"auth"},"z":1,"a":2}"#;
    // 任意 style 下，JSON 对象原样透传（键序保持）+ 上游状态码
    for style in ["openai", "anthropic", "gemini", "responses"] {
        let res = json_error_response_styled(raw, 401, style);
        assert_eq!(res.status(), StatusCode::UNAUTHORIZED);
        assert_eq!(res.headers().get("content-type").unwrap(), "application/json");
        assert_eq!(
            body_text(res).await,
            r#"{"error":{"message":"bad","type":"auth"},"z":1,"a":2}"#,
            "style={style}"
        );
    }
    // 空 body → ``raw or b"{}"`` → {} 对象透传
    let res = json_error_response_styled(b"", 502, "gemini");
    assert_eq!(res.status(), StatusCode::BAD_GATEWAY);
    assert_eq!(body_text(res).await, "{}");
    // 既有 openai 包装走同一实现
    let res = json_error_response(b"[1,2]", 422);
    let v = body_json(res).await;
    assert_eq!(v["error"]["code"], 422);
    assert_eq!(v["error"]["message"], "[1,2]");
}

#[tokio::test]
async fn json_error_response_styled_non_json_dialects() {
    // 非 JSON → error_payload(style, upstream_error_message(raw), status)
    let res = json_error_response_styled(b"upstream exploded", 400, "anthropic");
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
    assert_eq!(
        body_json(res).await,
        json!({"type": "error", "error": {"type": "invalid_request_error", "message": "upstream exploded"}})
    );

    let res = json_error_response_styled(br#"{"error":{"message":"quota"}}"#, 429, "gemini");
    // JSON 对象仍原样透传
    assert_eq!(res.status(), StatusCode::TOO_MANY_REQUESTS);
    assert_eq!(
        body_json(res).await,
        json!({"error": {"message": "quota"}})
    );

    let res = json_error_response_styled(b"<html>bad gateway</html>", 502, "gemini");
    assert_eq!(res.status(), StatusCode::BAD_GATEWAY);
    assert_eq!(
        body_json(res).await,
        json!({"error": {"code": 502, "message": "<html>bad gateway</html>", "status": "UNAVAILABLE"}})
    );

    let res = json_error_response_styled(b"plain", 500, "responses");
    assert_eq!(
        body_json(res).await,
        json!({"error": {"message": "plain", "type": "invalid_request_error", "code": 500}})
    );
}

#[tokio::test]
async fn anthropic_not_found_exact() {
    let res = anthropic_not_found("GP 模型不存在: GP/ghost");
    assert_eq!(res.status(), StatusCode::NOT_FOUND);
    assert_eq!(
        body_json(res).await,
        json!({
            "type": "error",
            "error": {"type": "not_found_error", "message": "GP 模型不存在: GP/ghost"}
        })
    );
    assert_eq!(
        anthropic_error("media only"),
        json!({"type": "error", "error": {"type": "invalid_request_error", "message": "media only"}})
    );
}

#[tokio::test]
async fn gemini_not_found_exact() {
    let res = gemini_not_found("模型 x 所属提供者 p 已禁用（请先在提供者设置中启用）");
    assert_eq!(res.status(), StatusCode::NOT_FOUND);
    assert_eq!(
        body_json(res).await,
        json!({
            "error": {
                "code": 404,
                "message": "模型 x 所属提供者 p 已禁用（请先在提供者设置中启用）",
                "status": "NOT_FOUND"
            }
        })
    );
}

#[tokio::test]
async fn responses_plain_error_omits_code() {
    let res = responses_plain_error("GP 团队 g 未开透传（passthrough=false）", 404);
    assert_eq!(res.status(), StatusCode::NOT_FOUND);
    let v = body_json(res).await;
    assert_eq!(
        v,
        json!({"error": {"message": "GP 团队 g 未开透传（passthrough=false）", "type": "invalid_request_error"}})
    );
    assert!(v["error"].get("code").is_none(), "responses 端点级错误不得带 code");

    let res = responses_plain_error("bad", 400);
    assert_eq!(res.status(), StatusCode::BAD_REQUEST);
    assert_eq!(
        body_json(res).await,
        json!({"error": {"message": "bad", "type": "invalid_request_error"}})
    );
}

#[tokio::test]
async fn responses_non_json_upstream_exact() {
    let res = responses_non_json_upstream();
    assert_eq!(res.status(), StatusCode::BAD_GATEWAY);
    assert_eq!(
        body_json(res).await,
        json!({"error": {"message": "upstream returned non-JSON", "type": "upstream_error"}})
    );
}

#[test]
fn check_disabled_provider_variants() {
    let reg = load_registry(json!({
        "providers": {
            "p-off": {
                "enabled": false,
                "models": {"hid": {"ctx": 1000}, "Mesh": {"ctx": 1000}}
            },
            "p-on": {
                "models": {"vis": {"ctx": 1000}}
            }
        },
        "models": {}
    }));
    assert_eq!(
        check_disabled(&reg, "hid"),
        Some("模型 hid 所属提供者 p-off 已禁用（请先在提供者设置中启用）".to_string())
    );
    // 大小写不敏感
    assert_eq!(
        check_disabled(&reg, "mesh"),
        Some("模型 mesh 所属提供者 p-off 已禁用（请先在提供者设置中启用）".to_string())
    );
    // 启用 provider / 未知 / 空 → None
    assert_eq!(check_disabled(&reg, "vis"), None);
    assert_eq!(check_disabled(&reg, "ghost"), None);
    assert_eq!(check_disabled(&reg, "   "), None);
}

#[test]
fn est_ctx_hint_variants() {
    let body = json!({"max_tokens": 2048, "temperature": 0.2});
    assert_eq!(est_ctx_hint(&body, "max_tokens"), 2048);
    assert_eq!(est_ctx_hint(&body, "max_output_tokens"), 0);
    assert_eq!(est_ctx_hint(&json!({"max_tokens": -5}), "max_tokens"), 0);
    assert_eq!(est_ctx_hint(&json!({"max_tokens": "512"}), "max_tokens"), 512);
    assert_eq!(est_ctx_hint(&json!({"max_tokens": null}), "max_tokens"), 0);
    assert_eq!(est_ctx_hint(&json!({"max_tokens": true}), "max_tokens"), 0);
}
