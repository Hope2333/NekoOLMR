//! `/v1/messages/count_tokens` 集成测试（P1.3 T4）：≥5 个用例。
//! 内置 tokio TcpListener 假 `/tokenize` 上游 + 裸 TCP 手写 HTTP 客户端。

use olmr_gateway::count_tokens::flatten;
use olmr_gateway::{build_router, AppState};
use olmr_registry::RegistryStore;
use serde_json::{json, Value};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener as StdTcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

static SEQ: AtomicUsize = AtomicUsize::new(0);

#[derive(Debug, Clone)]
struct Record {
    path: String,
    auth: Option<String>,
    content_type: Option<String>,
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
    let mut auth = None;
    let mut content_type = None;
    let mut content_length = 0usize;
    for line in lines {
        if let Some((k, v)) = line.split_once(':') {
            let k = k.trim().to_ascii_lowercase();
            let v = v.trim();
            if k == "authorization" {
                auth = Some(v.to_string());
            }
            if k == "content-type" {
                content_type = Some(v.to_string());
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
    let raw_body = buf[body_start..].to_vec();
    let json: Value = serde_json::from_slice(&raw_body).unwrap_or(Value::Null);
    state.records.lock().unwrap().push(Record {
        path: path.clone(),
        auth,
        content_type,
        body: json,
    });

    let (status, reason, rbody) = if path.starts_with("/err") {
        (500u16, "Internal Server Error", json!({"error": "boom"}))
    } else if path.ends_with("/tokenize") {
        (200u16, "OK", json!({"tokens": [1, 2, 3]}))
    } else {
        (404u16, "Not Found", json!({"error": "no route"}))
    };
    let bytes = rbody.to_string().into_bytes();
    let out = format!(
        "HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        bytes.len()
    );
    let mut all = out.into_bytes();
    all.extend_from_slice(&bytes);
    let _ = sock.write_all(&all).await;
    let _ = sock.shutdown().await;
}

// ---------------------------------------------------------------------------
// 测试夹具 / 客户端
// ---------------------------------------------------------------------------

struct Gateway {
    addr: SocketAddr,
    dir: PathBuf,
}

impl Drop for Gateway {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn temp_dir() -> PathBuf {
    let seq = SEQ.fetch_add(1, Ordering::SeqCst);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!(
        "olmr-count-tokens-test-{}-{}-{}",
        std::process::id(),
        seq,
        nanos
    ));
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn write_key_file(dir: &PathBuf) -> String {
    let path = dir.join("key.txt");
    std::fs::write(&path, "sk-conf-dummy\n").unwrap();
    path.to_string_lossy().to_string()
}

fn build_registry(base_url: &str, key_path: &str) -> String {
    json!({
        "version": 1,
        "default": "conf-ok",
        "providers": {
            "mock": {
                "id": "mock",
                "backend": "online",
                "base_url": base_url,
                "key_path": key_path,
                "provider_display_name": "Mock Provider",
                "proxy_mode": "direct",
                "retry": {"max": 0},
                "models": {
                    "conf-ok": {"display_name": "Conf OK", "kind": "text", "ctx": 8192},
                    "deepseek-v4": {"display_name": "DeepSeek V4", "kind": "text", "ctx": 128000}
                }
            }
        },
        "teams": {},
        "models": {}
    })
    .to_string()
}

async fn start_gateway(reg: &str, dir: PathBuf) -> Gateway {
    let registry_path = dir.join("registry.json");
    std::fs::write(&registry_path, reg).unwrap();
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

async fn setup_with(base_url_fn: impl FnOnce(SocketAddr) -> String) -> (Gateway, Arc<MockState>) {
    let (mock_addr, mock_state) = start_mock().await;
    let dir = temp_dir();
    let key_path = write_key_file(&dir);
    let reg = build_registry(&base_url_fn(mock_addr), &key_path);
    let gw = start_gateway(&reg, dir).await;
    (gw, mock_state)
}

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
        .set_read_timeout(Some(Duration::from_secs(10)))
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

fn json_body(body: &[u8]) -> Value {
    serde_json::from_slice(body).unwrap_or_else(|e| {
        panic!(
            "响应体不是 JSON: {e}; body={}",
            String::from_utf8_lossy(body)
        )
    })
}

fn post_count(addr: SocketAddr, body: Value) -> (u16, Value) {
    let (status, _headers, raw) = http_call(
        addr,
        "POST",
        "/v1/messages/count_tokens",
        &[],
        body.to_string().as_bytes(),
    );
    (status, json_body(&raw))
}

// ---------------------------------------------------------------------------
// 测试
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn flatten_joins_content_and_tool_calls() {
    let body = json!({
        "model": "conf-ok",
        "max_tokens": 100,
        "system": "sys",
        "messages": [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": [
                {"type": "text", "text": "thinking"},
                {"type": "tool_use", "id": "call_1", "name": "lookup", "input": {"q": "x"}}
            ]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "call_1", "content": "found"},
                {"type": "text", "text": "thanks"}
            ]}
        ],
        "tools": [{"name": "lookup", "input_schema": {"type": "object"}}]
    });
    let payload = olmr_gateway::anthropic::to_openai(&body);
    let flat = flatten(&payload);
    assert_eq!(
        flat,
        "sys\nhello\nthinking\nlookup {\"q\": \"x\"}\nfound\nthanks"
    );
    assert!(!flat.contains("input_schema"));
    assert!(!flat.contains("tools"));
    // 空 messages → 空串
    assert_eq!(flatten(&json!({"messages": []})), "");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn count_tokens_calls_tokenize() {
    let (gw, mock) =
        setup_with(|mock_addr| format!("http://{mock_addr}/v1")).await;
    let (status, v) = post_count(
        gw.addr,
        json!({
            "model": "conf-ok",
            "max_tokens": 100,
            "messages": [{"role": "user", "content": "hello"}]
        }),
    );
    assert_eq!(status, 200);
    assert_eq!(v, json!({"input_tokens": 3}));

    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].path, "/tokenize", "base_url 结尾 /v1 应裁剪");
    assert_eq!(recs[0].body, json!({"content": "hello"}));
    assert!(recs[0].auth.is_none(), "tokenize 不携带鉴权头");
    assert!(recs[0]
        .content_type
        .as_deref()
        .unwrap_or("")
        .contains("application/json"));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn count_tokens_falls_back_on_non_200() {
    let (gw, mock) =
        setup_with(|mock_addr| format!("http://{mock_addr}/err/v1")).await;
    let (status, v) = post_count(
        gw.addr,
        json!({
            "model": "conf-ok",
            "max_tokens": 100,
            "messages": [{"role": "user", "content": "hello world"}]
        }),
    );
    assert_eq!(status, 200);
    // "hello world" = 11 chars → 11 / 3 = 3
    assert_eq!(v, json!({"input_tokens": 3}));
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].path, "/err/tokenize");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn count_tokens_cjk_counts_chars_not_bytes() {
    let (gw, _mock) =
        setup_with(|mock_addr| format!("http://{mock_addr}/err/v1")).await;
    // 12 个汉字：chars = 12 → 12/3 = 4；按 UTF-8 字节会是 36/3 = 12
    let text = "你好世界一二三四五六七八";
    assert_eq!(text.chars().count(), 12);
    assert_eq!(text.len(), 36);
    let (status, v) = post_count(
        gw.addr,
        json!({
            "model": "conf-ok",
            "max_tokens": 100,
            "messages": [{"role": "user", "content": text}]
        }),
    );
    assert_eq!(status, 200);
    assert_eq!(v, json!({"input_tokens": 4}));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn count_tokens_unreachable_falls_back() {
    // 先绑再释放，得到一个必然拒绝连接的端口
    let std_listener = StdTcpListener::bind("127.0.0.1:0").unwrap();
    let dead_addr = std_listener.local_addr().unwrap();
    drop(std_listener);

    let dir = temp_dir();
    let key_path = write_key_file(&dir);
    let reg = build_registry(&format!("http://{dead_addr}/v1"), &key_path);
    let gw = start_gateway(&reg, dir).await;
    let (status, v) = post_count(
        gw.addr,
        json!({
            "model": "conf-ok",
            "max_tokens": 100,
            "messages": [{"role": "user", "content": "abcdef"}]
        }),
    );
    assert_eq!(status, 200);
    // 6 chars → 6 / 3 = 2
    assert_eq!(v, json!({"input_tokens": 2}));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn count_tokens_no_online_backend_503() {
    let dir = temp_dir();
    let key_path = write_key_file(&dir);
    let reg = json!({
        "version": 1,
        "default": "lm",
        "providers": {
            "localp": {
                "id": "localp",
                "backend": "local",
                "base_url": "http://127.0.0.1:1/",
                "models": {"lm": {"display_name": "Local", "kind": "text", "ctx": 4096}}
            }
        },
        "teams": {},
        "models": {}
    })
    .to_string();
    let _ = key_path;
    let gw = start_gateway(&reg, dir).await;
    let (status, v) = post_count(
        gw.addr,
        json!({
            "model": "conf-ok",
            "max_tokens": 100,
            "messages": [{"role": "user", "content": "hi"}]
        }),
    );
    assert_eq!(status, 503);
    assert_eq!(v["error"]["type"], "backend_unavailable");
    assert_eq!(v["error"]["code"], 503);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn count_tokens_tools_not_flattened() {
    let (gw, mock) =
        setup_with(|mock_addr| format!("http://{mock_addr}/v1")).await;
    let (status, v) = post_count(
        gw.addr,
        json!({
            "model": "conf-ok",
            "max_tokens": 100,
            "messages": [{"role": "user", "content": "hi"}],
            "tools": [{
                "name": "get_weather",
                "description": "Get weather",
                "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}}
            }]
        }),
    );
    assert_eq!(status, 200);
    assert_eq!(v, json!({"input_tokens": 3}));
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    let content = recs[0].body["content"].as_str().unwrap();
    assert_eq!(content, "hi");
    assert!(!content.contains("get_weather"));
    assert!(!content.contains("weather"));
    assert!(!content.contains("city"));
}