//! Gemini 方言端点集成测试（P1.3 T2）：
//! - `GET /v1beta/models`、`POST /v1beta/models/{model}:generateContent` /
//!   `:streamGenerateContent`（含 `/GP` 镜像下的列表与 GP 解析）；
//! - 内置 tokio TcpListener 假上游 + 裸 TCP 手写 HTTP 客户端（不引 reqwest）。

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

// ---------------------------------------------------------------------------
// 假上游
// ---------------------------------------------------------------------------

#[derive(Debug, Clone)]
struct Record {
    path: String,
    auth: Option<String>,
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

const SSE_BODY: &str = concat!(
    "data: {\"choices\":[{\"delta\":{\"role\":\"assistant\",\"content\":\"Hel\"}}]}\n\n",
    "data: {\"choices\":[{\"delta\":{\"content\":\"lo\"}}]}\n\n",
    "data: {\"choices\":[],\"usage\":{\"prompt_tokens\":7,\"completion_tokens\":9,\"total_tokens\":16}}\n\n",
    "data: [DONE]\n\n",
);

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
    let raw_body = buf[body_start..].to_vec();
    let json: Value = serde_json::from_slice(&raw_body).unwrap_or(Value::Null);
    let model = json
        .get("model")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    let streaming = match json.get("stream") {
        Some(Value::Bool(b)) => *b,
        Some(Value::Null) | None => false,
        Some(_) => true,
    };
    state.records.lock().unwrap().push(Record {
        path,
        auth,
        body: json.clone(),
    });

    let normal = json!({
        "id": "chatcmpl-x",
        "object": "chat.completion",
        "model": model,
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": "Hello from upstream"},
            "finish_reason": "stop"
        }],
        "usage": {"prompt_tokens": 3, "completion_tokens": 5, "total_tokens": 8}
    });
    let (status, reason, ct, rbody): (u16, &str, &str, Vec<u8>) = match model.as_str() {
        "up400" => (
            400,
            "Bad Request",
            "application/json",
            json!({"error": {"message": "upstream says bad param", "type": "invalid_request_error"}})
                .to_string()
                .into_bytes(),
        ),
        "up429" => (
            429,
            "Too Many Requests",
            "application/json",
            json!({"error": {"message": "rate limit exceeded", "type": "rate_limit_error"}})
                .to_string()
                .into_bytes(),
        ),
        "upnonjson" => (200, "OK", "application/json", b"not-json{{{".to_vec()),
        _ if streaming => (200, "OK", "text/event-stream", SSE_BODY.as_bytes().to_vec()),
        _ => (200, "OK", "application/json", normal.to_string().into_bytes()),
    };
    let mut out = format!(
        "HTTP/1.1 {status} {reason}\r\nContent-Type: {ct}\r\nConnection: close\r\n"
    );
    if ct != "text/event-stream" {
        out.push_str(&format!("Content-Length: {}\r\n", rbody.len()));
    }
    out.push_str("\r\n");
    let mut bytes = out.into_bytes();
    bytes.extend_from_slice(&rbody);
    let _ = sock.write_all(&bytes).await;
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
        "olmr-gemini-test-{}-{}-{}",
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

fn build_registry(mock_addr: SocketAddr, key_path: &str) -> String {
    json!({
        "version": 1,
        "default": "conf-ok",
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
                    "conf-ok": {"display_name": "Conf OK", "kind": "text", "ctx": 8192, "upstream_model": "conf-ok"},
                    "up400": {"display_name": "Up 400", "kind": "text", "ctx": 8192},
                    "up429": {"display_name": "Up 429", "kind": "text", "ctx": 4096},
                    "upnonjson": {"display_name": "Up NonJSON", "kind": "text", "ctx": 2048},
                    "noctx": {"display_name": "No Ctx", "kind": "text"}
                }
            },
            "dead": {
                "id": "dead",
                "enabled": false,
                "backend": "online",
                "base_url": "http://127.0.0.1:1/",
                "key_path": key_path,
                "models": {"dead-model": {"display_name": "Dead", "kind": "text"}}
            }
        },
        "teams": {
            "gp-on": {"id": "gp-on", "kind": "gp", "passthrough": true, "members": ["model:conf-ok", "model:up400"]},
            "gp-off": {"id": "gp-off", "kind": "gp", "passthrough": false, "members": ["model:up429"]}
        },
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

async fn setup() -> (Gateway, Arc<MockState>) {
    let (mock_addr, mock_state) = start_mock().await;
    let dir = temp_dir();
    let key_path = write_key_file(&dir);
    let reg = build_registry(mock_addr, &key_path);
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

fn json_body(body: &[u8]) -> Value {
    serde_json::from_slice(body).unwrap_or_else(|e| {
        panic!("响应体不是 JSON: {e}; body={}", String::from_utf8_lossy(body))
    })
}

/// 解析 SSE `data:` 帧（跳过 `[DONE]`）。
fn sse_frames(body: &[u8]) -> Vec<Value> {
    let text = String::from_utf8_lossy(body);
    let mut frames = Vec::new();
    for line in text.lines() {
        let line = line.trim();
        if let Some(rest) = line.strip_prefix("data:") {
            let payload = rest.trim();
            if payload == "[DONE]" {
                continue;
            }
            frames.push(json_body(payload.as_bytes()));
        }
    }
    frames
}

// ---------------------------------------------------------------------------
// 测试
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gemini_models_lists_registered_models() {
    let (gw, _mock) = setup().await;
    let (status, headers, body) =
        http_call(gw.addr, "GET", "/v1beta/models", &[], b"");
    assert_eq!(status, 200);
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("application/json"));
    let v = json_body(&body);
    let models = v["models"].as_array().expect("models 数组");
    let ok = models
        .iter()
        .find(|m| m["name"] == "models/conf-ok")
        .expect("包含 models/conf-ok");
    assert_eq!(ok["displayName"], "conf-ok");
    assert_eq!(ok["description"], "local");
    assert_eq!(ok["inputTokenLimit"], 8192);
    assert_eq!(ok["outputTokenLimit"], 8192);
    assert_eq!(
        ok["supportedGenerationMethods"],
        json!(["generateContent", "streamGenerateContent"])
    );
    let noctx = models
        .iter()
        .find(|m| m["name"] == "models/noctx")
        .expect("包含 models/noctx");
    assert_eq!(noctx["inputTokenLimit"], 32768);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gp_gemini_models_lists_group_cards() {
    let (gw, _mock) = setup().await;
    let (status, _headers, body) =
        http_call(gw.addr, "GET", "/GP/v1beta/models", &[], b"");
    assert_eq!(status, 200);
    let v = json_body(&body);
    let models = v["models"].as_array().expect("models 数组");
    assert_eq!(models.len(), 2);
    let on = models
        .iter()
        .find(|m| m["name"] == "models/GP/gp-on")
        .expect("包含 models/GP/gp-on");
    assert_eq!(on["displayName"], "gp-on");
    assert_eq!(on["description"], "GP grouped model");
    assert_eq!(on["inputTokenLimit"], 8192);
    assert_eq!(on["outputTokenLimit"], 8192);
    assert_eq!(
        on["supportedGenerationMethods"],
        json!(["generateContent", "streamGenerateContent"])
    );
    assert!(models.iter().any(|m| m["name"] == "models/GP/gp-off"));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn generate_content_nonstream_alignment() {
    let (gw, mock) = setup().await;
    let req = json!({
        "systemInstruction": {"parts": [{"text": "Be brief"}]},
        "contents": [{"role": "user", "parts": [{"text": "hi"}]}],
        "generationConfig": {
            "maxOutputTokens": 64,
            "temperature": 0.5,
            "topP": 0.9,
            "stopSequences": ["END"]
        }
    });
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1beta/models/conf-ok:generateContent",
        &[("content-type", "application/json")],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 200);
    let v = json_body(&body);
    let cand = &v["candidates"][0];
    assert_eq!(cand["content"]["role"], "model");
    assert_eq!(cand["content"]["parts"][0]["text"], "Hello from upstream");
    assert_eq!(cand["finishReason"], "STOP");
    assert_eq!(cand["index"], 0);
    assert_eq!(v["usageMetadata"]["promptTokenCount"], 3);
    assert_eq!(v["usageMetadata"]["candidatesTokenCount"], 5);
    assert_eq!(v["usageMetadata"]["totalTokenCount"], 8);
    assert_eq!(v["modelVersion"], "conf-ok");

    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    let r = &recs[0];
    assert_eq!(r.path, "/f/auto/chat/completions");
    assert_eq!(r.auth.as_deref(), Some("Bearer sk-conf-dummy"));
    assert_eq!(r.body["model"], "conf-ok");
    assert_eq!(
        r.body["messages"],
        json!([
            {"role": "system", "content": "Be brief"},
            {"role": "user", "content": "hi"}
        ])
    );
    assert_eq!(r.body["max_tokens"], 64);
    assert_eq!(r.body["temperature"], 0.5);
    assert_eq!(r.body["top_p"], 0.9);
    assert_eq!(r.body["stop"], json!(["END"]));
    assert!(r.body.get("stream").is_none());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn generate_content_models_prefix_and_upstream_model() {
    let (gw, mock) = setup().await;
    let req = json!({"contents": [{"role": "user", "parts": [{"text": "ping"}]}]});
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1beta/models/models/conf-ok:generateContent",
        &[("content-type", "application/json")],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 200);
    let v = json_body(&body);
    assert_eq!(v["modelVersion"], "conf-ok");
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].body["model"], "conf-ok");
    assert_eq!(recs[0].body["messages"], json!([{"role": "user", "content": "ping"}]));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn generate_content_function_call_defaults() {
    let (gw, mock) = setup().await;
    let req = json!({
        "contents": [{
            "role": "model",
            "parts": [
                {"text": "calling"},
                {"functionCall": {"name": "get_weather", "args": {"city": "Paris"}}}
            ]
        }]
    });
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1beta/models/conf-ok:generateContent",
        &[("content-type", "application/json")],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 200);
    let _ = json_body(&body);
    let recs = mock.records();
    let msgs = recs[0].body["messages"].as_array().unwrap();
    assert_eq!(msgs.len(), 1);
    assert_eq!(msgs[0]["role"], "assistant");
    assert_eq!(msgs[0]["content"], "calling");
    let tcs = msgs[0]["tool_calls"].as_array().unwrap();
    assert_eq!(tcs.len(), 1);
    let id = tcs[0]["id"].as_str().unwrap();
    assert!(id.starts_with("call_"), "id={id}");
    assert_eq!(id.len(), "call_".len() + 12);
    assert_eq!(tcs[0]["type"], "function");
    assert_eq!(tcs[0]["function"]["name"], "get_weather");
    assert_eq!(
        tcs[0]["function"]["arguments"],
        "{\"city\": \"Paris\"}"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn generate_content_function_response_tool_message() {
    let (gw, mock) = setup().await;
    let req = json!({
        "contents": [{
            "role": "user",
            "parts": [{
                "functionResponse": {
                    "name": "get_weather",
                    "response": {"temp": 22, "note": "晴"}
                }
            }, {
                "functionResponse": {
                    "id": "call_abc",
                    "name": "ignored",
                    "response": {"ok": true}
                }
            }]
        }]
    });
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1beta/models/conf-ok:generateContent",
        &[("content-type", "application/json")],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 200);
    let _ = json_body(&body);
    let recs = mock.records();
    let msgs = recs[0].body["messages"].as_array().unwrap();
    assert_eq!(msgs.len(), 2);
    assert_eq!(msgs[0]["role"], "tool");
    assert_eq!(msgs[0]["tool_call_id"], "get_weather");
    assert_eq!(msgs[0]["content"], "{\"temp\": 22, \"note\": \"晴\"}");
    assert_eq!(msgs[1]["role"], "tool");
    assert_eq!(msgs[1]["tool_call_id"], "call_abc");
    assert_eq!(msgs[1]["content"], "{\"ok\": true}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn generate_content_function_declarations_to_tools() {
    let (gw, mock) = setup().await;
    let req = json!({
        "contents": [{"role": "user", "parts": [{"text": "hi"}]}],
        "tools": [{
            "functionDeclarations": [
                {
                    "name": "a",
                    "description": "desc a",
                    "parameters": {"type": "object", "properties": {"x": {"type": "string"}}}
                },
                {"name": "b"},
                {"description": "no name skipped"}
            ]
        }]
    });
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1beta/models/conf-ok:generateContent",
        &[("content-type", "application/json")],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 200);
    let _ = json_body(&body);
    let recs = mock.records();
    let tools = recs[0].body["tools"].as_array().unwrap();
    assert_eq!(tools.len(), 2);
    assert_eq!(tools[0]["type"], "function");
    assert_eq!(tools[0]["function"]["name"], "a");
    assert_eq!(tools[0]["function"]["description"], "desc a");
    assert_eq!(
        tools[0]["function"]["parameters"],
        json!({"type": "object", "properties": {"x": {"type": "string"}}})
    );
    assert_eq!(tools[1]["function"]["name"], "b");
    assert_eq!(tools[1]["function"]["description"], "");
    assert_eq!(
        tools[1]["function"]["parameters"],
        json!({"type": "object", "properties": {}})
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn generate_content_inline_data_and_snake_aliases() {
    let (gw, mock) = setup().await;
    let req = json!({
        "system_instruction": {"parts": [{"text": "S"}]},
        "contents": [{
            "role": "user",
            "parts": [
                {"inline_data": {"mime_type": "image/jpeg", "data": "QUJD"}},
                {"text": "what"}
            ]
        }],
        "generation_config": {"maxOutputTokens": 5}
    });
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1beta/models/conf-ok:generateContent",
        &[("content-type", "application/json")],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 200);
    let _ = json_body(&body);
    let recs = mock.records();
    let r = &recs[0];
    assert_eq!(r.body["max_tokens"], 5);
    assert_eq!(
        r.body["messages"],
        json!([
            {"role": "system", "content": "S"},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,QUJD"}},
                {"type": "text", "text": "what"}
            ]}
        ])
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn generate_content_upstream_400_gemini_error() {
    let (gw, _mock) = setup().await;
    let (status, headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1beta/models/up400:generateContent",
        &[("content-type", "application/json")],
        b"{\"contents\":[]}",
    );
    assert_eq!(status, 400);
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("application/json"));
    assert_eq!(
        json_body(&body),
        json!({
            "error": {
                "code": 400,
                "message": "upstream says bad param",
                "status": "INVALID_ARGUMENT"
            }
        })
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn stream_generate_content_sse_frames() {
    let (gw, mock) = setup().await;
    let req = json!({"contents": [{"role": "user", "parts": [{"text": "hi"}]}]});
    let (status, headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1beta/models/conf-ok:streamGenerateContent",
        &[("content-type", "application/json")],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 200);
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("text/event-stream"));
    let frames = sse_frames(&body);
    assert_eq!(frames.len(), 3, "frames={frames:?}");
    assert_eq!(frames[0]["candidates"][0]["content"]["role"], "model");
    assert_eq!(frames[0]["candidates"][0]["content"]["parts"][0]["text"], "Hel");
    assert_eq!(frames[0]["candidates"][0]["index"], 0);
    assert!(frames[0].get("usageMetadata").is_none());
    assert_eq!(frames[1]["candidates"][0]["content"]["parts"][0]["text"], "lo");
    let last = &frames[2];
    assert_eq!(last["candidates"][0]["content"]["parts"], json!([{"text": ""}]));
    assert_eq!(last["candidates"][0]["content"]["role"], "model");
    assert_eq!(last["candidates"][0]["finishReason"], "STOP");
    assert_eq!(last["candidates"][0]["index"], 0);
    assert_eq!(
        last["usageMetadata"],
        json!({"promptTokenCount": 7, "candidatesTokenCount": 9, "totalTokenCount": 16})
    );
    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].body["stream"], true);
    assert_eq!(recs[0].body["model"], "conf-ok");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn stream_upstream_429_single_error_frame() {
    let (gw, mock) = setup().await;
    let req = json!({"contents": [{"role": "user", "parts": [{"text": "hi"}]}]});
    let (status, headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1beta/models/up429:streamGenerateContent",
        &[("content-type", "application/json")],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 200);
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("text/event-stream"));
    let frames = sse_frames(&body);
    assert_eq!(frames.len(), 1, "frames={frames:?}");
    assert_eq!(
        frames[0],
        json!({
            "error": {
                "code": 400,
                "message": "rate limit exceeded",
                "status": "INVALID_ARGUMENT"
            }
        })
    );
    let recs = mock.records();
    assert_eq!(recs[0].body["stream"], true);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gemini_disabled_provider_model_404() {
    let (gw, _mock) = setup().await;
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1beta/models/dead-model:generateContent",
        &[("content-type", "application/json")],
        b"{\"contents\":[]}",
    );
    assert_eq!(status, 404);
    assert_eq!(
        json_body(&body),
        json!({
            "error": {
                "code": 404,
                "message": "模型 dead-model 所属提供者 dead 已禁用（请先在提供者设置中启用）",
                "status": "NOT_FOUND"
            }
        })
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gemini_gp_unknown_model_404() {
    let (gw, _mock) = setup().await;
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1beta/models/GP/nope:generateContent",
        &[("content-type", "application/json")],
        b"{\"contents\":[]}",
    );
    assert_eq!(status, 404);
    assert_eq!(
        json_body(&body),
        json!({
            "error": {
                "code": 404,
                "message": "GP 模型不存在: GP/nope",
                "status": "NOT_FOUND"
            }
        })
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gemini_upstream_non_json_502() {
    let (gw, _mock) = setup().await;
    let (status, _headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1beta/models/upnonjson:generateContent",
        &[("content-type", "application/json")],
        b"{\"contents\":[]}",
    );
    assert_eq!(status, 502);
    assert_eq!(
        json_body(&body),
        json!({"error": {"message": "upstream returned non-JSON", "type": "upstream_error"}})
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn stream_response_is_not_gzipped() {
    let (gw, _mock) = setup().await;
    let req = json!({"contents": [{"role": "user", "parts": [{"text": "hi"}]}]});
    let (status, headers, body) = http_call(
        gw.addr,
        "POST",
        "/v1beta/models/conf-ok:streamGenerateContent",
        &[
            ("content-type", "application/json"),
            ("accept-encoding", "gzip"),
        ],
        req.to_string().as_bytes(),
    );
    assert_eq!(status, 200);
    assert!(header(&headers, "content-encoding").is_none());
    assert_ne!(&body[..2], &[0x1f, 0x8b]);
    let frames = sse_frames(&body);
    assert_eq!(frames.len(), 3);
}