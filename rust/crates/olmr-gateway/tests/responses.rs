//! `/v1/responses` 集成测试（P1.3 T3）：
//! - `input_to_messages` 转换、参数映射、响应形状、错误映射；
//! - 内置 tokio TcpListener 假上游 + 裸 TCP 手写 HTTP 客户端（沿用 `tests/chat_proxy.rs`）。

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
    path: String,
    body: Value,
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
    let mut content_length = 0usize;
    for line in lines {
        if let Some((k, v)) = line.split_once(':') {
            if k.trim().eq_ignore_ascii_case("content-length") {
                content_length = v.trim().parse().unwrap_or(0);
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
    let raw_body = buf[body_start..].to_vec();
    let json: Value = serde_json::from_slice(&raw_body).unwrap_or(Value::Null);
    let model = json
        .get("model")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    state.records.lock().unwrap().push(Record {
        path,
        body: json.clone(),
    });

    let (status, ct, rbody, retry_after): (u16, &str, Vec<u8>, Option<&str>) =
        match model.as_str() {
            "real-model" => (
                200,
                "application/json",
                serde_json::to_vec(&json!({
                    "id": "chatcmpl-r1",
                    "object": "chat.completion",
                    "model": "real-model",
                    "choices": [{
                        "index": 0,
                        "message": {"role": "assistant", "content": "hello world"},
                        "finish_reason": "stop"
                    }],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}
                }))
                .unwrap(),
                None,
            ),
            "up400nonjson" => (400, "text/plain", b"upstream bad text".to_vec(), None),
            "up400json" => (
                400,
                "application/json",
                br#"{"error":{"message":"upstream bad json","type":"bad_request_custom","code":"mycode"}}"#
                    .to_vec(),
                None,
            ),
            "nonjson" => (200, "text/plain", b"not json at all".to_vec(), None),
            "rate429" => (
                429,
                "application/json",
                br#"{"error":{"message":"slow down","type":"rate_limit_error"}}"#.to_vec(),
                Some("0"),
            ),
            _ => (200, "application/json", br#"{"choices":[]}"#.to_vec(), None),
        };

    let reason = match status {
        200 => "OK",
        400 => "Bad Request",
        429 => "Too Many Requests",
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
        "olmr-gw-responses-test-{}-{}-{}",
        std::process::id(),
        seq,
        nanos
    ));
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn write_key_file(dir: &Path) -> String {
    let path = dir.join("key.txt");
    std::fs::write(&path, "sk-resp-dummy\n").unwrap();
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
        "conf-alias": {"kind": "text", "ctx": 8192, "upstream_model": "real-model"},
        "up400nonjson": {"kind": "text", "ctx": 8192, "upstream_model": "up400nonjson"},
        "up400json": {"kind": "text", "ctx": 8192, "upstream_model": "up400json"},
        "nonjson": {"kind": "text", "ctx": 8192, "upstream_model": "nonjson"},
        "rate429": {"kind": "text", "ctx": 8192, "upstream_model": "rate429"}
    })
}

fn build_registry(mock_addr: SocketAddr, key_path: &str, models: Value) -> String {
    json!({
        "version": 1,
        "default": "conf-alias",
        "providers": {
            "mock": {
                "id": "mock",
                "backend": "online",
                "base_url": format!("http://{}/f/auto", mock_addr),
                "key_path": key_path,
                "provider_display_name": "Mock Provider",
                "proxy_mode": "direct",
                "retry": {"max": 0},
                "models": models
            }
        },
        "models": {}
    })
    .to_string()
}

async fn setup() -> (Gateway, Arc<MockState>) {
    let (mock_addr, mock_state) = start_mock().await;
    let dir = temp_dir();
    let key_path = write_key_file(&dir);
    let reg = build_registry(mock_addr, &key_path, default_models());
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

fn header<'a>(headers: &'a [(String, String)], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|(k, _)| k == name)
        .map(|(_, v)| v.as_str())
}

fn post_responses(
    addr: SocketAddr,
    body: &Value,
    extra_headers: &[(&str, &str)],
) -> (u16, Vec<(String, String)>, Vec<u8>) {
    let bytes = serde_json::to_vec(body).unwrap();
    let mut hs: Vec<(&str, &str)> = vec![("Content-Type", "application/json")];
    hs.extend_from_slice(extra_headers);
    http_call(addr, "POST", "/v1/responses", &hs, &bytes)
}

fn post_raw(addr: SocketAddr, raw_body: &[u8]) -> (u16, Vec<(String, String)>, Vec<u8>) {
    http_call(
        addr,
        "POST",
        "/v1/responses",
        &[("Content-Type", "application/json")],
        raw_body,
    )
}

fn is_hex24(s: &str) -> bool {
    s.len() == 24 && s.chars().all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
}

// ---------------------------------------------------------------------------
// 用例 ①–⑩
// ---------------------------------------------------------------------------

// ① instructions 字符串 + input 字符串 → messages=[system, user]
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn instructions_and_input_string() {
    let (gw, mock) = setup().await;
    let (status, _h, _raw) = post_responses(
        gw.addr,
        &json!({
            "model": "conf-alias",
            "instructions": "Be brief.",
            "input": "hello"
        }),
        &[],
    );
    assert_eq!(status, 200);
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].path, "/f/auto/chat/completions");
    assert_eq!(recs[0].body["model"], "real-model");
    assert_eq!(
        recs[0].body["messages"],
        json!([
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "hello"}
        ])
    );
}

// ② input 条目：content 字符串原样；块数组 input_text/text/output_text/input_image；
//    无有效块条目丢弃
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn input_entry_blocks_conversion() {
    let (gw, mock) = setup().await;
    let body = json!({
        "model": "conf-alias",
        "input": [
            "not-a-dict",
            {"role": "user", "content": "plain string"},
            {"role": "user", "content": [
                {"type": "input_text", "text": "t1"},
                {"type": "text", "text": "t2"},
                {"type": "output_text", "text": "t3"},
                {"type": "input_image", "image_url": "http://img/1.png"},
                {"type": "input_image", "image_url": {"url": "http://img/2.png"}},
                {"type": "input_image", "image_url": {"url": ""}},
                {"type": "unknown", "foo": "bar"}
            ]},
            {"role": "assistant", "content": [{"type": "unknown"}]}
        ]
    });
    let (status, _h, _raw) = post_responses(gw.addr, &body, &[]);
    assert_eq!(status, 200);
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(
        recs[0].body["messages"],
        json!([
            {"role": "user", "content": "plain string"},
            {"role": "user", "content": [
                {"type": "text", "text": "t1"},
                {"type": "text", "text": "t2"},
                {"type": "text", "text": "t3"},
                {"type": "image_url", "image_url": {"url": "http://img/1.png"}},
                {"type": "image_url", "image_url": {"url": "http://img/2.png"}}
            ]}
        ])
    );
}

// ③ max_output_tokens→max_tokens、temperature/top_p 透传、无 stream 键
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn sampling_params_mapping_and_no_stream() {
    let (gw, mock) = setup().await;
    let (status, _h, _raw) = post_responses(
        gw.addr,
        &json!({
            "model": "conf-alias",
            "input": "hi",
            "max_output_tokens": 100,
            "temperature": 0.2,
            "top_p": 0.9,
            "stream": true
        }),
        &[],
    );
    assert_eq!(status, 200);
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    let sent = &recs[0].body;
    assert_eq!(sent["max_tokens"], 100);
    assert_eq!(sent["temperature"], 0.2);
    assert_eq!(sent["top_p"], 0.9);
    assert!(sent.get("stream").is_none(), "不得写 stream 键: {sent}");
    assert_eq!(sent["model"], "real-model");
}

// ④ 响应形状：id/object/created_at/model/status/output/output_text/usage
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn response_shape() {
    let (gw, _mock) = setup().await;
    let (status, headers, raw) = post_responses(
        gw.addr,
        &json!({"model": "conf-alias", "input": "hi"}),
        &[],
    );
    assert_eq!(status, 200);
    assert!(header(&headers, "etag").is_none(), "responses 不应带 ETag");
    let body: Value = serde_json::from_slice(&raw).unwrap();
    let id = body["id"].as_str().unwrap();
    assert!(id.starts_with("resp_") && is_hex24(&id[5..]), "id: {id}");
    assert_eq!(body["object"], "response");
    assert!(body["created_at"].is_i64() || body["created_at"].is_u64());
    assert_eq!(body["model"], "conf-alias", "model 应为原始请求 model");
    assert_eq!(body["status"], "completed");
    let out0 = &body["output"][0];
    let mid = out0["id"].as_str().unwrap();
    assert!(mid.starts_with("msg_") && is_hex24(&mid[4..]), "msg id: {mid}");
    assert_eq!(out0["role"], "assistant");
    assert_eq!(out0["content"][0]["type"], "output_text");
    assert_eq!(out0["content"][0]["text"], "hello world");
    assert_eq!(out0["content"][0]["annotations"], json!([]));
    assert_eq!(body["output_text"], "hello world");
    assert_eq!(body["usage"]["input_tokens"], 5);
    assert_eq!(body["usage"]["output_tokens"], 2);
    assert_eq!(body["usage"]["total_tokens"], 7);
}

// ⑤ 上游 400 非 JSON → error_payload("openai") 形状 + 状态 400
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn upstream_400_non_json_wrapped() {
    let (gw, _mock) = setup().await;
    let (status, _h, raw) = post_responses(
        gw.addr,
        &json!({"model": "up400nonjson", "input": "hi"}),
        &[],
    );
    assert_eq!(status, 400);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["type"], "invalid_request_error");
    assert_eq!(body["error"]["code"], 400);
    assert_eq!(body["error"]["message"], "upstream bad text");
}

// ⑥ 上游 400 JSON → 原样透传
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn upstream_400_json_passthrough() {
    let (gw, _mock) = setup().await;
    let (status, _h, raw) = post_responses(
        gw.addr,
        &json!({"model": "up400json", "input": "hi"}),
        &[],
    );
    assert_eq!(status, 400);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["message"], "upstream bad json");
    assert_eq!(body["error"]["type"], "bad_request_custom");
    assert_eq!(body["error"]["code"], "mycode");
}

// ⑦ 2xx 非 JSON → 502
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn upstream_200_non_json_502() {
    let (gw, _mock) = setup().await;
    let (status, _h, raw) = post_responses(
        gw.addr,
        &json!({"model": "nonjson", "input": "hi"}),
        &[],
    );
    assert_eq!(status, 502);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["message"], "upstream returned non-JSON");
    assert_eq!(body["error"]["type"], "upstream_error");
}

// ⑧ 禁用 provider → 404 plain 形状（无 code 键）
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn disabled_provider_404_plain() {
    let (mock_addr, _mock) = start_mock().await;
    let dir = temp_dir();
    let key_path = write_key_file(&dir);
    let base = build_registry(mock_addr, &key_path, default_models());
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
    let (status, _h, raw) = post_responses(
        gw.addr,
        &json!({"model": "dead-m", "input": "hi"}),
        &[],
    );
    assert_eq!(status, 404);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    let err = body["error"].as_object().unwrap();
    assert_eq!(err.get("type").and_then(|v| v.as_str()), Some("invalid_request_error"));
    assert!(err.get("code").is_none(), "plain 形状不应有 code 键: {body}");
    let msg = err.get("message").and_then(|v| v.as_str()).unwrap();
    assert!(msg.contains("已禁用"), "message: {msg}");
}

// ⑨ GP/<未知> → 404 GP 模型不存在
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gp_unknown_model_404() {
    let (gw, _mock) = setup().await;
    let (status, _h, raw) = post_responses(
        gw.addr,
        &json!({"model": "GP/nope", "input": "hi"}),
        &[],
    );
    assert_eq!(status, 404);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["message"], "GP 模型不存在: GP/nope");
    assert_eq!(body["error"]["type"], "invalid_request_error");
}

// ⑩ 上游 429 → 503 neko.upstream_error
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn upstream_429_authored_503() {
    let (gw, _mock) = setup().await;
    let (status, headers, raw) = post_responses(
        gw.addr,
        &json!({"model": "rate429", "input": "hi"}),
        &[],
    );
    assert_eq!(status, 503);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    let err = &body["error"];
    assert_eq!(err["type"], "neko.upstream_error");
    assert_eq!(err["neko"]["class"], "rate_limit");
    assert_eq!(err["neko"]["attempts"], 1);
    assert!(header(&headers, "retry-after").is_some());
}

// ⑪ 坏 JSON body → 400 invalid_request_error
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn bad_json_body_400() {
    let (gw, _mock) = setup().await;
    let (status, _h, raw) = post_raw(gw.addr, b"not json");
    assert_eq!(status, 400);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["type"], "invalid_request_error");
    let msg = body["error"]["message"].as_str().unwrap();
    assert!(msg.starts_with("JSON 解析失败："), "message: {msg}");
}
