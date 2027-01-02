//! 非流式 `POST /v1/chat/completions` 集成测试（P1.2 T3）。
//! - 内置 tokio TcpListener 假上游（不依赖外网）；
//! - 裸 TCP 手写 HTTP/1.1 客户端（沿用 `tests/readonly_api.rs` 风格，不引 reqwest）。

use axum::http::HeaderMap;
use flate2::read::GzDecoder;
use olmr_gateway::etag::weak_etag;
use olmr_gateway::gzip::{accepts_gzip, gzip_bytes, GZIP_MIN_BYTES};
use olmr_gateway::{build_router, AppState};
use olmr_registry::RegistryStore;
use serde_json::{json, Value};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener as StdTcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

static SEQ: AtomicUsize = AtomicUsize::new(0);

// ---------------------------------------------------------------------------
// 假上游
// ---------------------------------------------------------------------------

#[derive(Debug, Clone)]
struct Record {
    model: String,
    authorization: Option<String>,
    path: String,
}

#[derive(Default)]
struct MockState {
    records: Mutex<Vec<Record>>,
}

impl MockState {
    fn records(&self) -> Vec<Record> {
        self.records.lock().unwrap().clone()
    }
}

async fn start_mock() -> (SocketAddr, Arc<MockState>) {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let state = Arc::new(MockState::default());
    let st = state.clone();
    tokio::spawn(async move {
        loop {
            let (sock, _) = match listener.accept().await {
                Ok(x) => x,
                Err(_) => break,
            };
            let st = st.clone();
            tokio::spawn(async move {
                handle_conn(sock, st).await;
            });
        }
    });
    (addr, state)
}

async fn handle_conn(mut sock: tokio::net::TcpStream, state: Arc<MockState>) {
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    let mut buf: Vec<u8> = Vec::new();
    let mut tmp = [0u8; 4096];
    let header_end;
    loop {
        let n = match sock.read(&mut tmp).await {
            Ok(0) | Err(_) => return,
            Ok(n) => n,
        };
        buf.extend_from_slice(&tmp[..n]);
        if let Some(pos) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
            header_end = pos;
            break;
        }
    }
    let head = String::from_utf8_lossy(&buf[..header_end]).to_string();
    let mut lines = head.split("\r\n");
    let req_line = lines.next().unwrap_or("");
    let path = req_line.split_whitespace().nth(1).unwrap_or("").to_string();
    let mut auth = None;
    let mut content_length = 0usize;
    for line in lines {
        if let Some((k, v)) = line.split_once(':') {
            let k = k.trim().to_ascii_lowercase();
            let v = v.trim();
            if k == "authorization" {
                auth = Some(v.to_string());
            }
            if k == "content-length" {
                content_length = v.parse().unwrap_or(0);
            }
        }
    }
    let body_start = header_end + 4;
    while buf.len() < body_start + content_length {
        let n = match sock.read(&mut tmp).await {
            Ok(0) | Err(_) => break,
            Ok(n) => n,
        };
        buf.extend_from_slice(&tmp[..n]);
    }
    let body = buf[body_start..].to_vec();
    let json: Value = serde_json::from_slice(&body).unwrap_or(Value::Null);
    let model = json
        .get("model")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    state.records.lock().unwrap().push(Record {
        model: model.clone(),
        authorization: auth,
        path,
    });

    let (status, ct, rbody, retry_after): (u16, &str, Vec<u8>, Option<&str>) =
        match model.as_str() {
            "real-model" => (
                200,
                "application/json",
                serde_json::to_vec(&json!({
                    "id": "chatcmpl-1",
                    "object": "chat.completion",
                    "choices": [{
                        "index": 0,
                        "message": {"role": "assistant", "content": "hi"},
                        "finish_reason": "stop"
                    }],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}
                }))
                .unwrap(),
                None,
            ),
            "auth401" => (
                401,
                "application/json",
                br#"{"error":{"message":"bad key","type":"authentication_error","code":"invalid_api_key"}}"#
                    .to_vec(),
                None,
            ),
            "bad400" => (400, "text/plain", b"bad request from upstream".to_vec(), None),
            "rate429" => (
                429,
                "application/json",
                br#"{"error":{"message":"slow down","type":"rate_limit_error"}}"#.to_vec(),
                Some("0"),
            ),
            "err500" => (
                500,
                "application/json",
                br#"{"error":{"message":"boom","type":"server_error"}}"#.to_vec(),
                None,
            ),
            "nonjson" => (200, "text/plain", b"not json at all".to_vec(), None),
            "big" => (
                200,
                "application/json",
                serde_json::to_vec(&json!({
                    "choices": [{
                        "index": 0,
                        "message": {"role": "assistant", "content": "a".repeat(1500)},
                        "finish_reason": "stop"
                    }],
                    "usage": {"total_tokens": 1500}
                }))
                .unwrap(),
                None,
            ),
            "hang" => {
                tokio::time::sleep(Duration::from_secs(3)).await;
                return;
            }
            _ => (200, "application/json", br#"{"choices":[]}"#.to_vec(), None),
        };

    let reason = match status {
        200 => "OK",
        400 => "Bad Request",
        401 => "Unauthorized",
        429 => "Too Many Requests",
        500 => "Internal Server Error",
        _ => "Status",
    };
    let mut resp = format!(
        "HTTP/1.1 {} {}\r\nContent-Type: {}\r\nContent-Length: {}\r\nConnection: close\r\n",
        status,
        reason,
        ct,
        rbody.len()
    );
    if let Some(ra) = retry_after {
        resp.push_str(&format!("Retry-After: {}\r\n", ra));
    }
    resp.push_str("\r\n");
    let mut out = resp.into_bytes();
    out.extend_from_slice(&rbody);
    let _ = sock.write_all(&out).await;
    let _ = sock.shutdown().await;
}

// ---------------------------------------------------------------------------
// 网关夹具
// ---------------------------------------------------------------------------

fn temp_dir() -> PathBuf {
    let seq = SEQ.fetch_add(1, Ordering::SeqCst);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!(
        "olmr-gw-chat-test-{}-{}-{}",
        std::process::id(),
        seq,
        nanos
    ));
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn write_key_file(dir: &Path) -> String {
    let path = dir.join("key.txt");
    std::fs::write(&path, "sk-conf-dummy\n").unwrap();
    path.to_string_lossy().to_string()
}

struct Gateway {
    addr: SocketAddr,
    dir: PathBuf,
}

impl Drop for Gateway {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

async fn start_gateway_in(dir: PathBuf, registry_content: &str) -> Gateway {
    let registry_path = dir.join("registry.json");
    std::fs::write(&registry_path, registry_content).unwrap();
    let store = RegistryStore::new(&registry_path).expect("registry 加载成功");
    let app = build_router(AppState::new(store, "NekoOLMR"));
    let std_listener = StdTcpListener::bind("127.0.0.1:0").unwrap();
    std_listener.set_nonblocking(true).unwrap();
    let addr = std_listener.local_addr().unwrap();
    let listener = tokio::net::TcpListener::from_std(std_listener).unwrap();
    tokio::spawn(async move {
        let _ = axum::serve(listener, app).await;
    });
    Gateway { addr, dir }
}

fn default_models() -> Value {
    json!({
        "conf-alias": {"display_name": "Conf Alias Model with a long display name for gzip probing", "kind": "text", "ctx": 8192, "upstream_model": "real-model"},
        "auth401": {"display_name": "Auth 401 model", "kind": "text", "ctx": 8192, "upstream_model": "auth401"},
        "bad400": {"display_name": "Bad 400 model", "kind": "text", "ctx": 8192, "upstream_model": "bad400"},
        "rate429": {"display_name": "Rate 429 model", "kind": "text", "ctx": 8192, "upstream_model": "rate429"},
        "err500": {"display_name": "Err 500 model", "kind": "text", "ctx": 8192, "upstream_model": "err500"},
        "nonjson": {"display_name": "Non JSON model", "kind": "text", "ctx": 8192, "upstream_model": "nonjson"},
        "hang": {"display_name": "Hang model", "kind": "text", "ctx": 8192, "upstream_model": "hang"},
        "big": {"display_name": "Big JSON model with an intentionally long display name to push /v1/models over gzip threshold", "kind": "text", "ctx": 8192, "upstream_model": "big"}
    })
}

fn build_registry(mock_addr: SocketAddr, key_path: &str, provider_extra: Value, models: Value) -> String {
    let mut provider = json!({
        "id": "mock",
        "backend": "online",
        "base_url": format!("http://{}/f/auto", mock_addr),
        "key_path": key_path,
        "provider_display_name": "Mock Provider",
        "proxy_mode": "direct",
        "retry": {"max": 0},
        "models": models,
    });
    if let Some(extra) = provider_extra.as_object() {
        let obj = provider.as_object_mut().unwrap();
        for (k, v) in extra {
            obj.insert(k.clone(), v.clone());
        }
    }
    json!({
        "version": 1,
        "default": "conf-alias",
        "providers": {"mock": provider},
        "models": {}
    })
    .to_string()
}

async fn setup(provider_extra: Value) -> (Gateway, Arc<MockState>) {
    let (mock_addr, mock_state) = start_mock().await;
    let dir = temp_dir();
    let key_path = write_key_file(&dir);
    let reg = build_registry(mock_addr, &key_path, provider_extra, default_models());
    let gw = start_gateway_in(dir, &reg).await;
    (gw, mock_state)
}

// ---------------------------------------------------------------------------
// 裸 TCP HTTP 客户端
// ---------------------------------------------------------------------------

fn decode_chunked(mut raw: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    loop {
        let pos = match raw.windows(2).position(|w| w == b"\r\n") {
            Some(p) => p,
            None => break,
        };
        let size_str = String::from_utf8_lossy(&raw[..pos]);
        let size = usize::from_str_radix(size_str.split(';').next().unwrap_or("").trim(), 16)
            .unwrap_or(0);
        raw = &raw[pos + 2..];
        if size == 0 || raw.len() < size {
            break;
        }
        out.extend_from_slice(&raw[..size]);
        raw = if raw.len() >= size + 2 {
            &raw[size + 2..]
        } else {
            &[]
        };
    }
    out
}

fn http_call(
    addr: SocketAddr,
    method: &str,
    path: &str,
    headers: &[(&str, &str)],
    body: &[u8],
) -> (u16, Vec<(String, String)>, Vec<u8>) {
    let mut stream = TcpStream::connect(addr).expect("连接测试服务器");
    stream
        .set_read_timeout(Some(Duration::from_secs(8)))
        .unwrap();
    let mut req = format!(
        "{method} {path} HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\nContent-Length: {}\r\n",
        body.len()
    );
    for (k, v) in headers {
        req.push_str(&format!("{k}: {v}\r\n"));
    }
    req.push_str("\r\n");
    stream.write_all(req.as_bytes()).unwrap();
    stream.write_all(body).unwrap();
    let mut raw = Vec::new();
    stream.read_to_end(&mut raw).unwrap();
    parse_response(raw)
}

fn parse_response(raw: Vec<u8>) -> (u16, Vec<(String, String)>, Vec<u8>) {
    let split = raw
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .expect("HTTP 响应含头体分隔");
    let head = String::from_utf8_lossy(&raw[..split]).to_string();
    let body = raw[split + 4..].to_vec();
    let mut lines = head.split("\r\n");
    let status_line = lines.next().unwrap_or("");
    let status: u16 = status_line
        .split_whitespace()
        .nth(1)
        .and_then(|s| s.parse().ok())
        .unwrap_or(0);
    let mut hs: Vec<(String, String)> = Vec::new();
    for line in lines {
        if let Some((k, v)) = line.split_once(':') {
            hs.push((k.trim().to_ascii_lowercase(), v.trim().to_string()));
        }
    }
    let is_chunked = hs
        .iter()
        .any(|(k, v)| k == "transfer-encoding" && v.to_ascii_lowercase().contains("chunked"));
    let body = if is_chunked { decode_chunked(&body) } else { body };
    (status, hs, body)
}

fn header<'a>(headers: &'a [(String, String)], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|(k, _)| k == name)
        .map(|(_, v)| v.as_str())
}

fn post_chat(
    addr: SocketAddr,
    body: &Value,
    extra_headers: &[(&str, &str)],
) -> (u16, Vec<(String, String)>, Vec<u8>) {
    let bytes = serde_json::to_vec(body).unwrap();
    let mut hs: Vec<(&str, &str)> = vec![("Content-Type", "application/json")];
    hs.extend_from_slice(extra_headers);
    http_call(addr, "POST", "/v1/chat/completions", &hs, &bytes)
}

fn post_raw(addr: SocketAddr, raw_body: &[u8]) -> (u16, Vec<(String, String)>, Vec<u8>) {
    http_call(
        addr,
        "POST",
        "/v1/chat/completions",
        &[("Content-Type", "application/json")],
        raw_body,
    )
}

fn gunzip(data: &[u8]) -> Vec<u8> {
    let mut d = GzDecoder::new(data);
    let mut out = Vec::new();
    d.read_to_end(&mut out).unwrap();
    out
}

fn chat_body(model: &str) -> Value {
    json!({"model": model, "messages": [{"role": "user", "content": "hi"}]})
}

// ---------------------------------------------------------------------------
// 用例
// ---------------------------------------------------------------------------

// ① 200 透传 + upstream_model 映射 + Bearer key + 无 ETag
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn passthrough_upstream_model_mapping_and_no_etag() {
    let (gw, mock) = setup(json!({})).await;
    let (status, headers, raw) = post_chat(gw.addr, &chat_body("conf-alias"), &[]);
    assert_eq!(status, 200);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["id"], "chatcmpl-1");
    assert_eq!(body["choices"][0]["message"]["content"], "hi");
    assert_eq!(body["usage"]["total_tokens"], 4);
    assert!(
        header(&headers, "content-type")
            .unwrap_or("")
            .contains("application/json")
    );
    assert!(header(&headers, "etag").is_none(), "chat 响应不应带 ETag");

    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].model, "real-model", "应发送 upstream_model 映射后的模型名");
    assert_eq!(
        recs[0].authorization.as_deref(),
        Some("Bearer sk-conf-dummy"),
        "应带 Authorization: Bearer <key>"
    );
    assert_eq!(recs[0].path, "/f/auto/chat/completions");
}

// ② 上游 401 JSON 原样透传
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn upstream_401_json_passthrough() {
    let (gw, _mock) = setup(json!({})).await;
    let (status, _h, raw) = post_chat(gw.addr, &chat_body("auth401"), &[]);
    assert_eq!(status, 401);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["message"], "bad key");
    assert_eq!(body["error"]["type"], "authentication_error");
    assert_eq!(body["error"]["code"], "invalid_api_key");
}

// ③ 上游 400 非 JSON body → 400 error_payload
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn upstream_400_non_json_wrapped() {
    let (gw, _mock) = setup(json!({})).await;
    let (status, _h, raw) = post_chat(gw.addr, &chat_body("bad400"), &[]);
    assert_eq!(status, 400);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["type"], "invalid_request_error");
    assert_eq!(body["error"]["code"], 400);
    assert_eq!(body["error"]["message"], "bad request from upstream");
}

// ④ 上游 429（Retry-After: 0）→ 503 neko.upstream_error
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn upstream_429_authored_503() {
    let (gw, _mock) = setup(json!({})).await;
    let (status, headers, raw) = post_chat(gw.addr, &chat_body("rate429"), &[]);
    assert_eq!(status, 503);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    let err = &body["error"];
    assert_eq!(err["type"], "neko.upstream_error");
    assert_eq!(err["code"], 503);
    assert_eq!(err["neko"]["class"], "rate_limit");
    assert_eq!(err["neko"]["attempts"], 1);
    assert_eq!(err["neko"]["retry_after_s"].as_f64(), Some(0.0));
    assert!(err["neko"]["upstream_error"].as_str().unwrap().contains("slow down"));
    assert!(err["message"].as_str().unwrap().contains("rate_limit"));
    assert!(header(&headers, "retry-after").is_some(), "应回 Retry-After 头");
}

// ⑤ 上游 500 → 503 neko.upstream_error class=server
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn upstream_500_authored_503() {
    let (gw, _mock) = setup(json!({})).await;
    let (status, _h, raw) = post_chat(gw.addr, &chat_body("err500"), &[]);
    assert_eq!(status, 503);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    let err = &body["error"];
    assert_eq!(err["type"], "neko.upstream_error");
    assert_eq!(err["neko"]["class"], "server");
    assert_eq!(err["neko"]["attempts"], 1);
    assert!(err["neko"]["retry_after_s"].is_null());
}

// ⑥ 上游 200 非 JSON → 502
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn upstream_200_non_json_502() {
    let (gw, _mock) = setup(json!({})).await;
    let (status, _h, raw) = post_chat(gw.addr, &chat_body("nonjson"), &[]);
    assert_eq!(status, 502);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["message"], "upstream returned non-JSON");
}

// ⑦ 读超时 → 503 backend_unavailable（message 含 不可达（直连））
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn read_timeout_backend_unavailable() {
    std::env::set_var("NEKO_UPSTREAM_TIMEOUT", "0.3");
    let (gw, _mock) = setup(json!({})).await;
    let (status, _h, raw) = post_chat(gw.addr, &chat_body("hang"), &[]);
    std::env::remove_var("NEKO_UPSTREAM_TIMEOUT");
    assert_eq!(status, 503);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["type"], "backend_unavailable");
    assert_eq!(body["error"]["code"], 503);
    let msg = body["error"]["message"].as_str().unwrap();
    assert!(msg.contains("不可达（直连）"), "message 应含 不可达（直连）: {msg}");
}

// ⑧ gzip：>1024 字节 JSON + Accept-Encoding: gzip → 压缩；不带则不压
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gzip_conditional_on_large_chat_response() {
    let (gw, _mock) = setup(json!({})).await;
    let (status, headers, raw) = post_chat(
        gw.addr,
        &chat_body("big"),
        &[("Accept-Encoding", "gzip")],
    );
    assert_eq!(status, 200);
    assert_eq!(header(&headers, "content-encoding"), Some("gzip"));
    assert_eq!(header(&headers, "vary"), Some("accept-encoding"));
    let plain = gunzip(&raw);
    assert!(plain.len() > GZIP_MIN_BYTES);
    let body: Value = serde_json::from_slice(&plain).unwrap();
    assert_eq!(body["choices"][0]["message"]["content"].as_str().unwrap().len(), 1500);

    let (status2, headers2, raw2) = post_chat(gw.addr, &chat_body("big"), &[]);
    assert_eq!(status2, 200);
    assert!(header(&headers2, "content-encoding").is_none());
    assert!(raw2.len() > GZIP_MIN_BYTES);
    let body2: Value = serde_json::from_slice(&raw2).unwrap();
    assert_eq!(body2["usage"]["total_tokens"], 1500);
}

// ⑨ 坏 JSON body → 400 invalid_request_error
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn bad_json_body_400() {
    let (gw, _mock) = setup(json!({})).await;
    let (status, _h, raw) = post_raw(gw.addr, b"not json");
    assert_eq!(status, 400);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["type"], "invalid_request_error");
    let msg = body["error"]["message"].as_str().unwrap();
    assert!(msg.starts_with("JSON 解析失败："), "message: {msg}");
    assert!(msg.contains("（第 "), "message 应含行列信息: {msg}");
}

// ⑨b 非对象 JSON body → 400
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn non_object_json_body_400() {
    let (gw, _mock) = setup(json!({})).await;
    let (status, _h, raw) = post_raw(gw.addr, b"[1,2,3]");
    assert_eq!(status, 400);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["type"], "invalid_request_error");
    assert_eq!(body["error"]["message"], "请求体须为 JSON 对象");
}

// ⑩ GP/ 前缀 → 404
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gp_prefix_unknown_model_404() {
    let (gw, _mock) = setup(json!({})).await;
    let (status, _h, raw) = post_chat(gw.addr, &chat_body("GP/x"), &[]);
    assert_eq!(status, 404);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["type"], "invalid_request_error");
    assert_eq!(body["error"]["message"], "GP 模型不存在: GP/x");
}

// ⑪ enabled:false provider 的模型 → 404 已禁用
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn disabled_provider_model_404() {
    let (mock_addr, _mock) = start_mock().await;
    let dir = temp_dir();
    let key_path = write_key_file(&dir);
    let base = build_registry(mock_addr, &key_path, json!({}), default_models());
    let mut reg: Value = serde_json::from_str(&base).unwrap();
    reg["providers"]["off"] = json!({
        "id": "off",
        "backend": "online",
        "enabled": false,
        "base_url": format!("http://{}/f/auto", mock_addr),
        "key_path": key_path,
        "proxy_mode": "direct",
        "models": {"dead-m": {"kind": "text", "ctx": 8192}}
    });
    let gw = start_gateway_in(dir, &reg.to_string()).await;
    let (status, _h, raw) = post_chat(gw.addr, &chat_body("dead-m"), &[]);
    assert_eq!(status, 404);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["type"], "invalid_request_error");
    let msg = body["error"]["message"].as_str().unwrap();
    assert!(msg.contains("已禁用"), "message: {msg}");
    assert_eq!(msg, "模型 dead-m 所属提供者 off 已禁用（请先在提供者设置中启用）");
}

// ⑫ proxy_mode:always 且无 proxy → 400 proxy_config_error（精确文案）
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn proxy_mode_always_without_proxy_400() {
    std::env::remove_var("GATEWAY_HTTP_PROXY");
    let (gw, _mock) = setup(json!({"proxy_mode": "always"})).await;
    let (status, _h, raw) = post_chat(gw.addr, &chat_body("conf-alias"), &[]);
    assert_eq!(status, 400);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["type"], "proxy_config_error");
    assert_eq!(body["error"]["code"], 400);
    assert_eq!(
        body["error"]["message"],
        "proxy_mode=always 但未配置 proxy（请填写代理地址或改为 direct/inherit）"
    );
}

// ⑬ /v1/models 带 Accept-Encoding: gzip 且 >1024 → gzip + etag 基于未压缩字节；304 空体
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn v1_models_gzip_and_etag_regression() {
    let (gw, _mock) = setup(json!({})).await;
    let (status, headers, raw) = http_call(
        gw.addr,
        "GET",
        "/v1/models",
        &[("Accept-Encoding", "gzip")],
        &[],
    );
    assert_eq!(status, 200);
    assert_eq!(header(&headers, "content-encoding"), Some("gzip"));
    assert_eq!(header(&headers, "vary"), Some("accept-encoding"));
    let etag = header(&headers, "etag").expect("etag 头").to_string();
    let plain = gunzip(&raw);
    assert!(plain.len() > GZIP_MIN_BYTES);
    assert_eq!(etag, weak_etag(&plain), "ETag 应基于未压缩字节");
    let body: Value = serde_json::from_slice(&plain).unwrap();
    assert_eq!(body["object"], "list");

    // 304 + 空体 + 不带 content-encoding
    let (status2, headers2, raw2) = http_call(
        gw.addr,
        "GET",
        "/v1/models",
        &[("Accept-Encoding", "gzip"), ("If-None-Match", &etag)],
        &[],
    );
    assert_eq!(status2, 304);
    assert!(raw2.is_empty());
    assert!(header(&headers2, "content-encoding").is_none());
    assert_eq!(header(&headers2, "etag"), Some(etag.as_str()));
}

// ⑭ gzip helper 纯函数
#[test]
fn gzip_helpers_basic() {
    let mut hm = HeaderMap::new();
    assert!(!accepts_gzip(&hm));
    hm.insert("accept-encoding", "br, GZIP;q=0.8".parse().unwrap());
    assert!(accepts_gzip(&hm));
    let small = b"{}";
    let comp = gzip_bytes(small);
    assert_ne!(comp, small.to_vec());
    assert_eq!(gunzip(&comp), small.to_vec());
    assert!(GZIP_MIN_BYTES == 1024);
}
