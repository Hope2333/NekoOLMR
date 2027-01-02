//! `/v1/completions` 集成测试（P1.3 T3）：
//! - 内置 tokio TcpListener 假上游（不依赖外网）；
//! - 裸 TCP 手写 HTTP/1.1 客户端（沿用 `tests/chat_proxy.rs` 风格）。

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
    path: String,
    prompt: Value,
    stream: bool,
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

const SSE_OK_BODY: &str = concat!(
    "data: {\"id\":\"cmpl-s\",\"object\":\"text_completion\",\"choices\":[{\"index\":0,\"text\":\"ok\",\"finish_reason\":null}]}\n\n",
    "data: {\"id\":\"cmpl-s\",\"object\":\"text_completion\",\"choices\":[{\"index\":0,\"text\":\"\",\"finish_reason\":\"stop\"}],\"usage\":{\"prompt_tokens\":2,\"completion_tokens\":1,\"total_tokens\":3}}\n\n",
    "data: [DONE]\n\n",
);

const SSE_CUT_BODY: &str = "data: {\"id\":\"cmpl-c\",\"object\":\"text_completion\",\"choices\":[{\"index\":0,\"text\":\"par\",\"finish_reason\":null}]}\n\n";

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
    let streaming = json.get("stream").and_then(|v| v.as_bool()).unwrap_or(false);
    state.records.lock().unwrap().push(Record {
        model: model.clone(),
        path,
        prompt: json.get("prompt").cloned().unwrap_or(Value::Null),
        stream: streaming,
    });

    let (status, ct, rbody, retry_after): (u16, &str, Vec<u8>, Option<&str>) =
        match model.as_str() {
            "real-model" => (
                200,
                "application/json",
                serde_json::to_vec(&json!({
                    "id": "cmpl-1",
                    "object": "text_completion",
                    "model": "real-model",
                    "choices": [{"index": 0, "text": "hi there", "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}
                }))
                .unwrap(),
                None,
            ),
            "bad400json" => (
                400,
                "application/json",
                br#"{"error":{"message":"bad request json","type":"invalid_request_error","code":"bad"}}"#
                    .to_vec(),
                None,
            ),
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
            "streamok" => (200, "text/event-stream", SSE_OK_BODY.as_bytes().to_vec(), None),
            "streamcut" => (200, "text/event-stream", SSE_CUT_BODY.as_bytes().to_vec(), None),
            _ => (
                200,
                "application/json",
                serde_json::to_vec(&json!({
                    "id": "cmpl-default",
                    "object": "text_completion",
                    "choices": [{"index": 0, "text": "fallback", "finish_reason": "stop"}]
                }))
                .unwrap(),
                None,
            ),
        };

    let reason = match status {
        200 => "OK",
        400 => "Bad Request",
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
        "olmr-gw-completions-test-{}-{}-{}",
        std::process::id(),
        seq,
        nanos
    ));
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn write_key_file(dir: &Path) -> String {
    let path = dir.join("key.txt");
    std::fs::write(&path, "sk-comp-dummy\n").unwrap();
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
        "bad400json": {"kind": "text", "ctx": 8192, "upstream_model": "bad400json"},
        "rate429": {"kind": "text", "ctx": 8192, "upstream_model": "rate429"},
        "err500": {"kind": "text", "ctx": 8192, "upstream_model": "err500"},
        "nonjson": {"kind": "text", "ctx": 8192, "upstream_model": "nonjson"},
        "streamok": {"kind": "text", "ctx": 8192, "upstream_model": "streamok"},
        "streamcut": {"kind": "text", "ctx": 8192, "upstream_model": "streamcut"}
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

fn post_completions(
    addr: SocketAddr,
    body: &Value,
    extra_headers: &[(&str, &str)],
) -> (u16, Vec<(String, String)>, Vec<u8>) {
    let bytes = serde_json::to_vec(body).unwrap();
    let mut hs: Vec<(&str, &str)> = vec![("Content-Type", "application/json")];
    hs.extend_from_slice(extra_headers);
    http_call(addr, "POST", "/v1/completions", &hs, &bytes)
}

fn post_raw(addr: SocketAddr, raw_body: &[u8]) -> (u16, Vec<(String, String)>, Vec<u8>) {
    http_call(
        addr,
        "POST",
        "/v1/completions",
        &[("Content-Type", "application/json")],
        raw_body,
    )
}

// ---------------------------------------------------------------------------
// 用例 ①–⑪
// ---------------------------------------------------------------------------

// ① 200 JSON 透传 + 路径 /completions + upstream_model 映射 + prompt 原样
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn passthrough_upstream_model_and_prompt() {
    let (gw, mock) = setup().await;
    let (status, headers, raw) = post_completions(
        gw.addr,
        &json!({"model": "conf-alias", "prompt": "once upon a time"}),
        &[],
    );
    assert_eq!(status, 200);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["id"], "cmpl-1");
    assert_eq!(body["choices"][0]["text"], "hi there");
    assert_eq!(body["usage"]["total_tokens"], 5);
    assert!(header(&headers, "etag").is_none(), "completions 不应带 ETag");
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].path, "/f/auto/completions");
    assert_eq!(recs[0].model, "real-model", "应发送 upstream_model 映射后的模型名");
    assert_eq!(recs[0].prompt, json!("once upon a time"));
}

// ② 上游 400 JSON → 状态 400、body 原样
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn upstream_400_json_passthrough() {
    let (gw, _mock) = setup().await;
    let (status, _h, raw) = post_completions(
        gw.addr,
        &json!({"model": "bad400json", "prompt": "x"}),
        &[],
    );
    assert_eq!(status, 400);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["message"], "bad request json");
    assert_eq!(body["error"]["code"], "bad");
}

// ③ 上游 429（Retry-After: 0）→ 503 neko.upstream_error attempts=1 class=rate_limit
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn upstream_429_authored_503() {
    let (gw, mock) = setup().await;
    let (status, headers, raw) = post_completions(
        gw.addr,
        &json!({"model": "rate429", "prompt": "x"}),
        &[],
    );
    assert_eq!(status, 503);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    let err = &body["error"];
    assert_eq!(err["type"], "neko.upstream_error");
    assert_eq!(err["code"], 503);
    assert_eq!(err["neko"]["class"], "rate_limit");
    assert_eq!(err["neko"]["attempts"], 1);
    assert_eq!(err["neko"]["retry_after_s"].as_f64(), Some(0.0));
    assert!(err["neko"]["upstream_error"].as_str().unwrap().contains("slow down"));
    assert!(header(&headers, "retry-after").is_some(), "应回 Retry-After 头");
    assert_eq!(mock.records().len(), 1, "T3 单次尝试不重试");
}

// ④ 上游 500 → 503 class=server
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn upstream_500_authored_503() {
    let (gw, _mock) = setup().await;
    let (status, _h, raw) = post_completions(
        gw.addr,
        &json!({"model": "err500", "prompt": "x"}),
        &[],
    );
    assert_eq!(status, 503);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    let err = &body["error"];
    assert_eq!(err["type"], "neko.upstream_error");
    assert_eq!(err["neko"]["class"], "server");
    assert_eq!(err["neko"]["attempts"], 1);
    assert!(err["neko"]["retry_after_s"].is_null());
}

// ⑤ 2xx 非 JSON → 502
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn upstream_200_non_json_502() {
    let (gw, _mock) = setup().await;
    let (status, _h, raw) = post_completions(
        gw.addr,
        &json!({"model": "nonjson", "prompt": "x"}),
        &[],
    );
    assert_eq!(status, 502);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["message"], "upstream returned non-JSON");
}

// ⑥ 坏 JSON body → 400 invalid_request_error
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn bad_json_body_400() {
    let (gw, _mock) = setup().await;
    let (status, _h, raw) = post_raw(gw.addr, b"not json");
    assert_eq!(status, 400);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["type"], "invalid_request_error");
    let msg = body["error"]["message"].as_str().unwrap();
    assert!(msg.starts_with("JSON 解析失败："), "message: {msg}");
    assert!(msg.contains("（第 "), "message 应含行列信息: {msg}");
}

// ⑦ enabled:false provider 模型 → 404 文案含 已禁用
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn disabled_provider_model_404() {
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
    let (status, _h, raw) = post_completions(
        gw.addr,
        &json!({"model": "dead-m", "prompt": "x"}),
        &[],
    );
    assert_eq!(status, 404);
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["type"], "invalid_request_error");
    let msg = body["error"]["message"].as_str().unwrap();
    assert!(msg.contains("已禁用"), "message: {msg}");
    assert_eq!(
        msg,
        "模型 dead-m 所属提供者 off 已禁用（请先在提供者设置中启用）"
    );
}

// ⑧ GP/x 不被翻译（假上游收到 "model":"GP/x"）
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gp_prefix_not_translated() {
    let (gw, mock) = setup().await;
    let (status, _h, raw) = post_completions(
        gw.addr,
        &json!({"model": "GP/x", "prompt": "p"}),
        &[],
    );
    assert_eq!(status, 200, "GP/x 应原样路由到在线后端而非 404");
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["id"], "cmpl-default");
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].model, "GP/x");
    assert_eq!(recs[0].path, "/f/auto/completions");
}

// ⑨ stream:true 正常流 → 200 SSE、末帧 [DONE]、无 content-encoding
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn stream_ok_sse() {
    let (gw, mock) = setup().await;
    let (status, headers, raw) = post_completions(
        gw.addr,
        &json!({"model": "streamok", "prompt": "p", "stream": true}),
        &[],
    );
    assert_eq!(status, 200);
    assert!(mock.records()[0].stream, "上游应收到 stream:true");
    assert!(
        header(&headers, "content-type")
            .unwrap_or("")
            .contains("text/event-stream")
    );
    assert!(header(&headers, "content-encoding").is_none(), "SSE 不 gzip");
    let text = String::from_utf8_lossy(&raw);
    assert!(text.contains("hi") || text.contains("\"text\":\"ok\""), "应转发上游帧: {text}");
    assert!(text.trim_end().ends_with("data: [DONE]"), "末帧 [DONE]: {text}");
    assert_eq!(text.matches("data: [DONE]").count(), 1);
}

// ⑩ stream:true 上游 1 帧后干净关闭 → error 帧 + [DONE]，不合成 finish_reason stop
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn stream_cut_emits_error_and_done() {
    let (gw, _mock) = setup().await;
    let (status, _h, raw) = post_completions(
        gw.addr,
        &json!({"model": "streamcut", "prompt": "p", "stream": true}),
        &[],
    );
    assert_eq!(status, 200);
    let text = String::from_utf8_lossy(&raw);
    assert!(
        text.contains("upstream stream ended without [DONE]"),
        "应含 error 帧: {text}"
    );
    assert!(text.trim_end().ends_with("data: [DONE]"), "末帧 [DONE]: {text}");
    assert!(
        !text.contains("\"finish_reason\":\"stop\""),
        "不得合成 finish_reason stop: {text}"
    );
}

// ⑪ stream:true 上游 500 → 503 JSON neko.upstream_error（非 SSE）
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn stream_upstream_500_authored_503() {
    let (gw, _mock) = setup().await;
    let (status, headers, raw) = post_completions(
        gw.addr,
        &json!({"model": "err500", "prompt": "p", "stream": true}),
        &[],
    );
    assert_eq!(status, 503);
    assert!(
        header(&headers, "content-type")
            .unwrap_or("")
            .contains("application/json"),
        "错误应为 JSON 非 SSE"
    );
    let body: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(body["error"]["type"], "neko.upstream_error");
    assert_eq!(body["error"]["neko"]["class"], "server");
}
