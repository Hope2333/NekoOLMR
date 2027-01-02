//! SSE 流式转发测试（P1.2 T4）：状态机 5 条 + 集成 5 条 + LineBuffer 1 条。
//! - 内置 tokio TcpListener 假上游（不依赖外网）；
//! - 裸 TCP 手写 HTTP/1.1 客户端（沿用 `tests/chat_proxy.rs` 风格）。

use olmr_gateway::sse::{interrupted_frames, FrameKind, LineBuffer, RelayState};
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
// SSE 夹具（与 conformance `_SSE_OK` / `_SSE_CUT` 同形）
// ---------------------------------------------------------------------------

const SSE_FRAME_1: &str = "data: {\"id\":\"chatcmpl-t4\",\"object\":\"chat.completion.chunk\",\"created\":0,\"model\":\"m\",\"choices\":[{\"index\":0,\"delta\":{\"content\":\"ok\"},\"finish_reason\":null}]}\n\n";
const SSE_FRAME_2: &str = "data: {\"id\":\"chatcmpl-t4\",\"object\":\"chat.completion.chunk\",\"created\":0,\"model\":\"m\",\"choices\":[{\"index\":0,\"delta\":{},\"finish_reason\":\"stop\"}],\"usage\":{\"prompt_tokens\":3,\"completion_tokens\":1,\"total_tokens\":4}}\n\n";
const SSE_DONE: &str = "data: [DONE]\n\n";
const SSE_CUT_BODY: &str = "data: {\"id\":\"chatcmpl-t4\",\"object\":\"chat.completion.chunk\",\"created\":0,\"model\":\"m\",\"choices\":[{\"index\":0,\"delta\":{\"content\":\"par\"},\"finish_reason\":null}]}\n\n";

fn sse_ok_body() -> String {
    format!("{SSE_FRAME_1}{SSE_FRAME_2}{SSE_DONE}")
}

fn sse_big_body() -> String {
    let big = "x".repeat(1200);
    format!(
        "data: {{\"id\":\"chatcmpl-t4\",\"object\":\"chat.completion.chunk\",\"created\":0,\"model\":\"m\",\"choices\":[{{\"index\":0,\"delta\":{{\"content\":\"{big}\"}},\"finish_reason\":null}}]}}\n\n{SSE_DONE}"
    )
}

fn parse_sse_payloads(body: &str) -> Vec<String> {
    body.lines()
        .filter_map(|l| l.strip_prefix("data:").map(|r| r.trim().to_string()))
        .collect()
}

fn error_frames(body: &str) -> Vec<Value> {
    parse_sse_payloads(body)
        .into_iter()
        .filter(|p| p != "[DONE]")
        .filter_map(|p| serde_json::from_str::<Value>(&p).ok())
        .filter(|v| v.get("error").is_some())
        .collect()
}

// ---------------------------------------------------------------------------
// 纯状态机模拟（与 relay_task 相同的转发/补帧规则）
// ---------------------------------------------------------------------------

fn relay_lines(lines: &[&str]) -> String {
    let mut st = RelayState::default();
    let mut out = String::new();
    for line in lines {
        if st.on_line(line) != FrameKind::Blank {
            out.push_str(&format!("{line}\n\n"));
        }
    }
    for frame in st.finish_frames() {
        out.push_str(&frame);
    }
    out
}

const CUT_LINE: &str = r#"data: {"id":"x","object":"chat.completion.chunk","created":0,"model":"m","choices":[{"index":0,"delta":{"content":"par"},"finish_reason":null}]}"#;

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn state_premature_eof_emits_error_and_done() {
    let joined = relay_lines(&[CUT_LINE]);
    let errs = error_frames(&joined);
    assert_eq!(errs.len(), 1);
    assert_eq!(errs[0]["error"]["type"], "upstream_error");
    assert!(
        errs[0]["error"]["message"]
            .as_str()
            .unwrap()
            .contains("upstream stream ended without [DONE]")
    );
    assert!(joined.trim_end().ends_with("data: [DONE]"));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn state_finish_without_done_appends_done_only() {
    let lines = [
        r#"data: {"choices":[{"index":0,"delta":{"content":"ok"},"finish_reason":null}]}"#,
        r#"data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}"#,
    ];
    let joined = relay_lines(&lines);
    assert!(error_frames(&joined).is_empty());
    assert!(joined.contains("finish_reason"));
    assert_eq!(joined.matches("data: [DONE]").count(), 1);
    assert!(joined.trim_end().ends_with("data: [DONE]"));
    let mut st = RelayState::default();
    for line in lines {
        st.on_line(line);
    }
    assert!(st.started && st.saw_finish && !st.saw_done);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn state_done_stream_unchanged() {
    let lines = [CUT_LINE, "data: [DONE]"];
    let joined = relay_lines(&lines);
    assert!(error_frames(&joined).is_empty());
    assert_eq!(joined.matches("data: [DONE]").count(), 1);
    assert!(joined.trim_end().ends_with("data: [DONE]"));
    assert_eq!(joined, format!("{CUT_LINE}\n\ndata: [DONE]\n\n"));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn state_zero_bytes_emits_closed_without_data() {
    let joined = relay_lines(&[]);
    let errs = error_frames(&joined);
    assert_eq!(errs.len(), 1);
    assert_eq!(errs[0]["error"]["type"], "upstream_error");
    assert!(joined.contains("upstream stream closed without data"));
    assert!(joined.trim_end().ends_with("data: [DONE]"));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn state_mid_stream_interrupt_emits_error_and_done() {
    let joined = interrupted_frames("boom").concat();
    let errs = error_frames(&joined);
    assert_eq!(errs.len(), 1);
    assert_eq!(errs[0]["error"]["type"], "upstream_error");
    assert_eq!(
        errs[0]["error"]["message"],
        "upstream stream interrupted: boom"
    );
    assert!(joined.trim_end().ends_with("data: [DONE]"));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn state_usage_and_usage_metadata_captured() {
    let mut st = RelayState::default();
    assert_eq!(
        st.on_line(
            r#"data: {"choices":[{"delta":{},"finish_reason":null}],"usage":{"prompt_tokens":1}}"#
        ),
        FrameKind::Data
    );
    assert_eq!(st.usage, Some(json!({"prompt_tokens": 1})));
    // 空 usage 不覆盖已有 usage，也不回落 usageMetadata（对齐 Python `isinstance(got,dict)`）
    st.on_line(r#"data: {"usage":{},"usageMetadata":{"promptTokenCount":9}}"#);
    assert_eq!(st.usage, Some(json!({"prompt_tokens": 1})));
    // 无 usage 时 usageMetadata 生效
    let mut st2 = RelayState::default();
    st2.on_line(r#"data: {"usageMetadata":{"promptTokenCount":9}}"#);
    assert_eq!(st2.usage, Some(json!({"promptTokenCount": 9})));
    // 非 data 非空行也置 started
    let mut st3 = RelayState::default();
    assert_eq!(st3.on_line("event: message"), FrameKind::Other);
    assert!(st3.started && !st3.saw_done && !st3.saw_finish);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn line_buffer_handles_partial_and_crlf() {
    let mut lb = LineBuffer::new();
    assert!(lb.push_bytes(b"data: {\"a\":1").is_empty());
    let lines = lb.push_bytes(b"}\r\n");
    assert_eq!(lines, vec!["data: {\"a\":1}".to_string()]);
    // 空行 + 多字节 UTF-8 行
    let lines = lb.push_bytes("\r\ndata: \"中文\"\n".as_bytes());
    assert_eq!(lines, vec![String::new(), "data: \"中文\"".to_string()]);
    // 残行（无 \n）在 finish 时产出
    let lines = lb.push_bytes(b"tail");
    assert!(lines.is_empty());
    assert_eq!(lb.finish(), Some("tail".to_string()));
    assert_eq!(lb.finish(), None);
}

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

async fn send_sse(sock: &mut tokio::net::TcpStream, body: &str) {
    use tokio::io::AsyncWriteExt;
    let head = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-cache\r\nConnection: close\r\n\r\n";
    let _ = sock.write_all(head.as_bytes()).await;
    let _ = sock.write_all(body.as_bytes()).await;
    let _ = sock.flush().await;
}

async fn send_json_error(sock: &mut tokio::net::TcpStream, status: u16, body: &[u8]) {
    use tokio::io::AsyncWriteExt;
    let reason = if status == 500 {
        "Internal Server Error"
    } else {
        "Error"
    };
    let head = format!(
        "HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        body.len()
    );
    let _ = sock.write_all(head.as_bytes()).await;
    let _ = sock.write_all(body).await;
    let _ = sock.flush().await;
}

async fn handle_conn(mut sock: tokio::net::TcpStream, state: Arc<MockState>) {
    use tokio::io::AsyncReadExt;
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
    let parsed: Value = serde_json::from_slice(&body).unwrap_or(Value::Null);
    let model = parsed
        .get("model")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    state.records.lock().unwrap().push(Record {
        model: model.clone(),
        authorization: auth,
        path,
    });

    match model.as_str() {
        "cut-stream-up" => send_sse(&mut sock, SSE_CUT_BODY).await,
        "err500-stream-up" => {
            send_json_error(
                &mut sock,
                500,
                br#"{"error":{"message":"boom","type":"server_error"}}"#,
            )
            .await;
        }
        "big-stream-up" => send_sse(&mut sock, &sse_big_body()).await,
        // "ok-stream-up" / "real-model" / 其它 → 正常 SSE
        _ => send_sse(&mut sock, &sse_ok_body()).await,
    }
    use tokio::io::AsyncWriteExt;
    let _ = sock.shutdown().await;
}

// ---------------------------------------------------------------------------
// 网关夹具（沿用 tests/chat_proxy.rs）
// ---------------------------------------------------------------------------

fn temp_dir() -> PathBuf {
    let seq = SEQ.fetch_add(1, Ordering::SeqCst);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!(
        "olmr-gw-sse-test-{}-{}-{}",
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

fn default_models() -> Value {
    json!({
        "ok-stream": {"display_name": "OK Stream", "kind": "text", "ctx": 8192, "upstream_model": "ok-stream-up"},
        "conf-model": {"display_name": "Conf Model", "kind": "text", "ctx": 8192, "upstream_model": "real-model"},
        "cut-stream": {"display_name": "Cut Stream", "kind": "text", "ctx": 8192, "upstream_model": "cut-stream-up"},
        "err500-stream": {"display_name": "Err500 Stream", "kind": "text", "ctx": 8192, "upstream_model": "err500-stream-up"},
        "big-stream": {"display_name": "Big Stream", "kind": "text", "ctx": 8192, "upstream_model": "big-stream-up"}
    })
}

fn build_registry(mock_addr: SocketAddr, key_path: &str) -> String {
    json!({
        "version": 1,
        "default": "ok-stream",
        "providers": {
            "mock": {
                "id": "mock",
                "backend": "online",
                "base_url": format!("http://{}/f/auto", mock_addr),
                "key_path": key_path,
                "provider_display_name": "Mock Provider",
                "proxy_mode": "direct",
                "retry": {"max": 0},
                "models": default_models(),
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
    let registry_path = dir.join("registry.json");
    std::fs::write(&registry_path, build_registry(mock_addr, &key_path)).unwrap();
    let store = RegistryStore::new(&registry_path).expect("registry 加载成功");
    let app = build_router(AppState::new(store, "NekoOLMR"));
    let std_listener = StdTcpListener::bind("127.0.0.1:0").unwrap();
    std_listener.set_nonblocking(true).unwrap();
    let addr = std_listener.local_addr().unwrap();
    let listener = tokio::net::TcpListener::from_std(std_listener).unwrap();
    tokio::spawn(async move {
        let _ = axum::serve(listener, app).await;
    });
    (Gateway { addr, dir }, mock_state)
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

fn header<'a>(headers: &'a [(String, String)], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|(k, _)| k == name)
        .map(|(_, v)| v.as_str())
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

fn chat_body(model: &str) -> Value {
    json!({"model": model, "stream": true, "messages": [{"role": "user", "content": "hi"}]})
}

// ---------------------------------------------------------------------------
// 集成测试（假上游 + 真实网关）
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn integration_normal_sse_relays_frames_and_done() {
    let (gw, mock) = setup().await;
    let (status, headers, body) = post_chat(gw.addr, &chat_body("ok-stream"), &[]);
    assert_eq!(status, 200);
    let ct = header(&headers, "content-type").unwrap_or("");
    assert!(ct.contains("text/event-stream"), "content-type={ct}");
    assert_eq!(header(&headers, "cache-control"), Some("no-cache"));
    assert!(header(&headers, "content-encoding").is_none());
    assert!(header(&headers, "etag").is_none());
    let text = String::from_utf8(body).unwrap();
    let payloads = parse_sse_payloads(&text);
    assert!(payloads.len() >= 3, "payloads={payloads:?}");
    assert_eq!(payloads.last().unwrap(), "[DONE]");
    assert!(error_frames(&text).is_empty());
    // 与上游帧逐字节一致（非空行 + "\n\n"，空行丢弃）
    assert_eq!(text, sse_ok_body());
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].model, "ok-stream-up");
    assert_eq!(
        recs[0].authorization.as_deref(),
        Some("Bearer sk-conf-dummy")
    );
    assert_eq!(recs[0].path, "/f/auto/chat/completions");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn integration_cut_stream_emits_error_and_done_not_stop() {
    let (gw, _mock) = setup().await;
    let (status, headers, body) = post_chat(gw.addr, &chat_body("cut-stream"), &[]);
    assert_eq!(status, 200);
    let ct = header(&headers, "content-type").unwrap_or("");
    assert!(ct.contains("text/event-stream"), "content-type={ct}");
    let text = String::from_utf8(body).unwrap();
    let payloads = parse_sse_payloads(&text);
    let json_frames: Vec<Value> = payloads
        .iter()
        .filter(|p| p.as_str() != "[DONE]")
        .filter_map(|p| serde_json::from_str::<Value>(p).ok())
        .collect();
    assert!(json_frames.len() >= 1);
    let errs = error_frames(&text);
    assert_eq!(errs.len(), 1);
    assert_eq!(errs[0]["error"]["type"], "upstream_error");
    assert!(text.contains("upstream stream ended without [DONE]"));
    assert_eq!(payloads.last().unwrap(), "[DONE]");
    assert!(!text.contains("\"finish_reason\":\"stop\""));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn integration_stream_upstream_500_is_json_503() {
    let (gw, _mock) = setup().await;
    let (status, headers, body) = post_chat(gw.addr, &chat_body("err500-stream"), &[]);
    assert_eq!(status, 503);
    let ct = header(&headers, "content-type").unwrap_or("");
    assert!(ct.contains("application/json"), "content-type={ct}");
    let v: Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(v["error"]["type"], "neko.upstream_error");
    assert_eq!(v["error"]["neko"]["attempts"], 1);
    assert_eq!(v["error"]["neko"]["class"], "server");
    assert_eq!(v["error"]["code"], 503);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn integration_gzip_request_does_not_compress_sse() {
    let (gw, _mock) = setup().await;
    let (status, headers, body) = post_chat(
        gw.addr,
        &chat_body("big-stream"),
        &[("Accept-Encoding", "gzip")],
    );
    assert_eq!(status, 200);
    let ct = header(&headers, "content-type").unwrap_or("");
    assert!(ct.contains("text/event-stream"), "content-type={ct}");
    assert!(header(&headers, "content-encoding").is_none());
    assert!(header(&headers, "etag").is_none());
    let text = String::from_utf8(body).unwrap();
    assert!(text.len() > 1024, "len={}", text.len());
    let payloads = parse_sse_payloads(&text);
    assert_eq!(payloads.last().unwrap(), "[DONE]");
    assert!(text.contains(&"x".repeat(1200)));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn integration_stream_upstream_model_mapping() {
    let (gw, mock) = setup().await;
    let (status, headers, body) = post_chat(gw.addr, &chat_body("conf-model"), &[]);
    assert_eq!(status, 200);
    let ct = header(&headers, "content-type").unwrap_or("");
    assert!(ct.contains("text/event-stream"), "content-type={ct}");
    let text = String::from_utf8(body).unwrap();
    assert_eq!(parse_sse_payloads(&text).last().unwrap(), "[DONE]");
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].model, "real-model");
}
