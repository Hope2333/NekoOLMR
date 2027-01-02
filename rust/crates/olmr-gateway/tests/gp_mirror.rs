//! `/GP` 镜像中间件集成测试（P1.3 T2；对齐 `gateway/gp_scope.py`）：
//! - `/GP` 307 → `/GP/v1/models`；`/GP/` 前缀去前缀改写并保留 query；
//! - `/GP/v1/models` 只列 canonical GP 卡；整体 `/v1/models` 含成员卡 + passthrough 透传卡；
//! - 作用域内 GP 解析为成员名；作用域外 GP 透传/未透传；未知 GP → 404。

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
    model: String,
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
    let body: Value = serde_json::from_slice(&raw_body).unwrap_or(Value::Null);
    let model = body
        .get("model")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    state.records.lock().unwrap().push(Record {
        path,
        model: model.clone(),
    });
    let resp = json!({
        "id": "chatcmpl-gp",
        "object": "chat.completion",
        "model": model,
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": "GP upstream ok"},
            "finish_reason": "stop"
        }],
        "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3}
    })
    .to_string()
    .into_bytes();
    let head = format!(
        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        resp.len()
    );
    let mut out = head.into_bytes();
    out.extend_from_slice(&resp);
    let _ = sock.write_all(&out).await;
    let _ = sock.shutdown().await;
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

fn temp_dir() -> PathBuf {
    let seq = SEQ.fetch_add(1, Ordering::SeqCst);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!(
        "olmr-gp-mirror-test-{}-{}-{}",
        std::process::id(),
        seq,
        nanos
    ));
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn build_registry(mock_addr: SocketAddr, key_path: &str) -> String {
    json!({
        "version": 1,
        "default": "m1",
        "providers": {
            "mock": {
                "id": "mock",
                "backend": "online",
                "base_url": format!("http://{}/f/auto", mock_addr),
                "key_path": key_path,
                "provider_display_name": "Mock Provider",
                "proxy_mode": "direct",
                "retry": {"max": 0},
                "models": {
                    "m1": {"display_name": "Member One", "kind": "text", "ctx": 8192, "upstream_model": "m1"},
                    "m2": {"display_name": "Member Two", "kind": "text", "ctx": 4096, "upstream_model": "m2"}
                }
            }
        },
        "teams": {
            "gp-on": {"kind": "gp", "passthrough": true, "members": [{"ref": "model:m1"}, {"ref": "model:m2"}]},
            "gp-off": {"kind": "gp", "passthrough": false, "members": [{"ref": "model:m2"}]}
        },
        "models": {}
    })
    .to_string()
}

async fn setup() -> (Gateway, Arc<MockState>) {
    let (mock_addr, mock_state) = start_mock().await;
    let dir = temp_dir();
    let key_path = dir.join("key.txt");
    std::fs::write(&key_path, "sk-conf-dummy\n").unwrap();
    let reg = build_registry(mock_addr, &key_path.to_string_lossy());
    let registry_path = dir.join("registry.json");
    std::fs::write(&registry_path, &reg).unwrap();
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
    let split = raw
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .expect("HTTP 响应含头体分隔");
    let head = String::from_utf8_lossy(&raw[..split]).to_string();
    let b = raw[split + 4..].to_vec();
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
    let b = if is_chunked { decode_chunked(&b) } else { b };
    (status, hs, b)
}

fn header<'a>(headers: &'a [(String, String)], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|(k, _)| k == name)
        .map(|(_, v)| v.as_str())
}

fn json_body(body: &[u8]) -> Value {
    serde_json::from_slice(body).unwrap_or_else(|e| {
        panic!("响应体不是 JSON: {e}; body={}", String::from_utf8_lossy(body))
    })
}

fn ids(v: &Value) -> Vec<String> {
    v["data"]
        .as_array()
        .expect("data 数组")
        .iter()
        .filter_map(|c| c["id"].as_str().map(str::to_string))
        .collect()
}

// ---------------------------------------------------------------------------
// 测试
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gp_root_redirects_307() {
    let (gw, _mock) = setup().await;
    let (status, headers, body) = http_call(gw.addr, "GET", "/GP", &[], b"");
    assert_eq!(status, 307);
    assert_eq!(header(&headers, "location"), Some("/GP/v1/models"));
    assert_eq!(header(&headers, "content-length"), Some("0"));
    assert!(body.is_empty());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gp_models_only_canonical_cards() {
    let (gw, _mock) = setup().await;
    let (status, headers, body) =
        http_call(gw.addr, "GET", "/GP/v1/models", &[], b"");
    assert_eq!(status, 200);
    let etag = header(&headers, "etag")
        .expect("GP /v1/models 带弱 ETag")
        .to_string();
    assert!(etag.starts_with("W/\""), "etag={etag}");
    let v = json_body(&body);
    assert_eq!(v["object"], "list");
    let got = ids(&v);
    assert_eq!(got, vec!["GP/gp-off".to_string(), "GP/gp-on".to_string()]);
    let on = v["data"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["id"] == "GP/gp-on")
        .unwrap();
    assert_eq!(on["object"], "model");
    assert_eq!(on["owned_by"], "neko-olmr/gp");
    assert_eq!(on["context_length"], 8192);
    let off = v["data"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["id"] == "GP/gp-off")
        .unwrap();
    assert_eq!(off["context_length"], 4096);

    // If-None-Match → 304 空体
    let (status304, _h304, b304) = http_call(
        gw.addr,
        "GET",
        "/GP/v1/models",
        &[("if-none-match", &etag)],
        b"",
    );
    assert_eq!(status304, 304);
    assert!(b304.is_empty());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn overall_v1_models_includes_members_and_passthrough_team() {
    let (gw, _mock) = setup().await;
    let (status, _headers, body) = http_call(gw.addr, "GET", "/v1/models", &[], b"");
    assert_eq!(status, 200);
    let got = ids(&json_body(&body));
    assert!(got.contains(&"m1".to_string()), "got={got:?}");
    assert!(got.contains(&"m2".to_string()), "got={got:?}");
    assert!(got.contains(&"GP/gp-on".to_string()), "got={got:?}");
    assert!(!got.contains(&"GP/gp-off".to_string()), "got={got:?}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gp_chat_completions_translates_member() {
    let (gw, mock) = setup().await;
    let req = json!({"model": "GP/gp-on", "messages": [{"role": "user", "content": "hi"}]});
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/GP/v1/chat/completions",
        &[("content-type", "application/json")],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 200);
    let v = json_body(&body);
    assert_eq!(v["choices"][0]["message"]["content"], "GP upstream ok");
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].path, "/f/auto/chat/completions");
    assert_eq!(recs[0].model, "m1");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gp_chat_completions_non_gp_model_passthrough() {
    let (gw, mock) = setup().await;
    let req = json!({"model": "m2", "messages": [{"role": "user", "content": "hi"}]});
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/GP/v1/chat/completions",
        &[("content-type", "application/json")],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 200);
    let _ = json_body(&body);
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].model, "m2");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gp_gemini_generate_translates_member() {
    let (gw, mock) = setup().await;
    let req = json!({"contents": [{"role": "user", "parts": [{"text": "hi"}]}]});
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/GP/v1beta/models/GP/gp-on:generateContent",
        &[("content-type", "application/json")],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 200);
    let v = json_body(&body);
    assert_eq!(
        v["candidates"][0]["content"]["parts"][0]["text"],
        "GP upstream ok"
    );
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].path, "/f/auto/chat/completions");
    assert_eq!(recs[0].model, "m1");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn non_gp_prefix_not_rewritten() {
    let (gw, _mock) = setup().await;
    // `/GPfoo` 不匹配 `/GP/` 前缀 → 不重写 → 404
    let (status, _h, _b) = http_call(gw.addr, "GET", "/GPfoo", &[], b"");
    assert_eq!(status, 404);
    let (status2, _h2, _b2) = http_call(gw.addr, "GET", "/GP/v1/models", &[], b"");
    assert_eq!(status2, 200);
    // 整体面仍为 200
    let (status3, _h3, b3) = http_call(gw.addr, "GET", "/v1/models", &[], b"");
    assert_eq!(status3, 200);
    let got = ids(&json_body(&b3));
    assert!(got.contains(&"m1".to_string()));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gp_team_without_passthrough_404_outside_scope() {
    let (gw, _mock) = setup().await;
    let req = json!({"model": "GP/gp-off", "messages": [{"role": "user", "content": "hi"}]});
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1/chat/completions",
        &[("content-type", "application/json")],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 404);
    let v = json_body(&body);
    assert_eq!(
        v["error"]["message"],
        "GP 团队 gp-off 未开透传（passthrough=false）"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gp_passthrough_team_outside_scope_resolves_member() {
    let (gw, mock) = setup().await;
    let req = json!({"model": "GP/gp-on", "messages": [{"role": "user", "content": "hi"}]});
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1/chat/completions",
        &[("content-type", "application/json")],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 200);
    let _ = json_body(&body);
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].model, "m1");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gp_models_preserves_query_string() {
    let (gw, _mock) = setup().await;
    let (status, _headers, body) =
        http_call(gw.addr, "GET", "/GP/v1/models?probe=1", &[], b"");
    assert_eq!(status, 200);
    let got = ids(&json_body(&body));
    assert_eq!(got, vec!["GP/gp-off".to_string(), "GP/gp-on".to_string()]);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gp_chat_unknown_model_404() {
    let (gw, _mock) = setup().await;
    let req = json!({"model": "GP/nope", "messages": [{"role": "user", "content": "hi"}]});
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/GP/v1/chat/completions",
        &[("content-type", "application/json")],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 404);
    assert_eq!(json_body(&body)["error"]["message"], "GP 模型不存在: GP/nope");
}