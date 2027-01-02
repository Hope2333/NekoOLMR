//! `/v1/messages` Anthropic 方言集成测试（P1.3 T4）：≥13 个用例。
//! 内置 tokio TcpListener 假上游 + 裸 TCP 手写 HTTP 客户端（不引 reqwest）。

use olmr_gateway::anthropic::{self, message_to_blocks, to_openai, StreamState, ANTHROPIC_STOP};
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

const SSE_TEXT: &str = concat!(
    "data: {\"choices\":[{\"delta\":{\"role\":\"assistant\",\"content\":\"Hel\"}}]}\n\n",
    "data: {\"choices\":[{\"delta\":{\"content\":\"lo\"}}]}\n\n",
    "data: {\"choices\":[{\"delta\":{},\"finish_reason\":\"stop\"}]}\n\n",
    "data: {\"choices\":[],\"usage\":{\"prompt_tokens\":3,\"completion_tokens\":9,\"total_tokens\":12}}\n\n",
    "data: [DONE]\n\n",
);

const SSE_TOOL: &str = concat!(
    "data: {\"choices\":[{\"delta\":{\"tool_calls\":[{\"index\":0,\"id\":\"call_1\",\"function\":{\"name\":\"get_weather\",\"arguments\":\"{\\\"ci\"}}]}}]}\n\n",
    "data: {\"choices\":[{\"delta\":{\"tool_calls\":[{\"index\":0,\"function\":{\"arguments\":\"ty\\\":\\\"Paris\\\"}\"}}]}}]}\n\n",
    "data: {\"choices\":[{\"delta\":{},\"finish_reason\":\"tool_calls\"}]}\n\n",
    "data: [DONE]\n\n",
);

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
    let _ = sock.set_nodelay(true);
    state.records.lock().unwrap().push(Record {
        path,
        auth,
        body: json.clone(),
    });

    if model == "upcut" {
        // 声明 Content-Length 5000 但只写部分 SSE 帧即关闭 → 上游读错误（流中断）。
        let head = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: 5000\r\nConnection: close\r\n\r\n";
        let partial = "data: {\"choices\":[{\"delta\":{\"content\":\"Hi\"}}]}\n\n";
        let _ = sock.write_all(head.as_bytes()).await;
        let _ = sock.write_all(partial.as_bytes()).await;
        let _ = sock.shutdown().await;
        return;
    }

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
    let tool_normal = json!({
        "id": "chatcmpl-t",
        "object": "chat.completion",
        "model": model,
        "choices": [{
            "index": 0,
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": "{\"city\":\"Paris\"}"}
                }]
            },
            "finish_reason": "tool_calls"
        }],
        "usage": {"prompt_tokens": 4, "completion_tokens": 6, "total_tokens": 10}
    });
    let len_normal = json!({
        "id": "chatcmpl-l",
        "object": "chat.completion",
        "model": model,
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": ""},
            "finish_reason": "length"
        }],
        "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3}
    });

    let (status, reason, ct, rbody): (u16, &str, &str, Vec<u8>) = match model.as_str() {
        "up400" => (
            400,
            "Bad Request",
            "text/plain",
            b"bad request from upstream".to_vec(),
        ),
        "up429" => (
            429,
            "Too Many Requests",
            "application/json",
            json!({"error": {"message": "rate limit exceeded", "type": "rate_limit_error"}})
                .to_string()
                .into_bytes(),
        ),
        "tool-model" if streaming => (200, "OK", "text/event-stream", SSE_TOOL.as_bytes().to_vec()),
        "tool-model" => (200, "OK", "application/json", tool_normal.to_string().into_bytes()),
        "len-model" => (200, "OK", "application/json", len_normal.to_string().into_bytes()),
        _ if streaming => (200, "OK", "text/event-stream", SSE_TEXT.as_bytes().to_vec()),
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
        "olmr-anthropic-test-{}-{}-{}",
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
                "models": {
                    "conf-alias": {"display_name": "Conf Alias", "kind": "text", "ctx": 8192, "upstream_model": "conf-ok"},
                    "conf-ok": {"display_name": "Conf OK", "kind": "text", "ctx": 8192},
                    "tool-model": {"display_name": "Tool Model", "kind": "text", "ctx": 8192},
                    "len-model": {"display_name": "Len Model", "kind": "text", "ctx": 8192},
                    "up400": {"display_name": "Up 400", "kind": "text", "ctx": 8192},
                    "up429": {"display_name": "Up 429", "kind": "text", "ctx": 4096},
                    "upcut": {"display_name": "Up Cut", "kind": "text", "ctx": 8192}
                }
            },
            "dead": {
                "id": "dead",
                "enabled": false,
                "backend": "online",
                "base_url": "http://127.0.0.1:1/",
                "key_path": key_path,
                "models": {"dead-model": {"display_name": "Dead", "kind": "text", "ctx": 4096}}
            }
        },
        "teams": {
            "gp-on": {"id": "gp-on", "kind": "gp", "passthrough": true, "members": ["model:conf-ok"]}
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

fn header<'a>(headers: &'a [(String, String)], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|(k, _)| k == name)
        .map(|(_, v)| v.as_str())
}

fn json_body(body: &[u8]) -> Value {
    serde_json::from_slice(body).unwrap_or_else(|e| {
        panic!(
            "响应体不是 JSON: {e}; body={}",
            String::from_utf8_lossy(body)
        )
    })
}

fn post_messages(addr: SocketAddr, body: Value) -> (u16, Vec<(String, String)>, Vec<u8>) {
    post_messages_h(addr, &[], body)
}

fn post_messages_h(
    addr: SocketAddr,
    headers: &[(&str, &str)],
    body: Value,
) -> (u16, Vec<(String, String)>, Vec<u8>) {
    http_call(
        addr,
        "POST",
        "/v1/messages",
        headers,
        body.to_string().as_bytes(),
    )
}

/// 解析 `event:` + `data:` 块。
fn sse_events(body: &[u8]) -> Vec<(String, Value)> {
    let text = String::from_utf8_lossy(body);
    let mut out: Vec<(String, Value)> = Vec::new();
    let mut current_event: Option<String> = None;
    let mut current_data: Option<String> = None;
    for line in text.lines() {
        if let Some(rest) = line.strip_prefix("event:") {
            current_event = Some(rest.trim().to_string());
        } else if let Some(rest) = line.strip_prefix("data:") {
            current_data = Some(rest.trim().to_string());
        } else if line.trim().is_empty() {
            if let (Some(ev), Some(d)) = (current_event.take(), current_data.take()) {
                out.push((ev, json_body(d.as_bytes())));
            }
        }
    }
    out
}

fn is_hex(s: &str) -> bool {
    !s.is_empty() && s.chars().all(|c| c.is_ascii_hexdigit())
}

fn assert_msg_id(id: &str) {
    let rest = id.strip_prefix("msg_").expect("id 以 msg_ 开头");
    assert_eq!(rest.len(), 24, "msg_ 后应为 24 位 hex: {id}");
    assert!(is_hex(rest), "msg_ 后应为 hex: {id}");
}

fn assert_toolu_id(id: &str) {
    let rest = id.strip_prefix("toolu_").expect("id 以 toolu_ 开头");
    assert_eq!(rest.len(), 24, "toolu_ 后应为 24 位 hex: {id}");
    assert!(is_hex(rest), "toolu_ 后应为 hex: {id}");
}

// ---------------------------------------------------------------------------
// 纯转换测试（tokio 测试计数）
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn to_openai_system_string_and_blocks() {
    let body = json!({
        "model": "conf-ok",
        "system": "You are helpful.",
        "messages": [{"role": "user", "content": "hi"}]
    });
    let p = to_openai(&body);
    let msgs = p["messages"].as_array().unwrap();
    assert_eq!(msgs[0], json!({"role": "system", "content": "You are helpful."}));
    assert_eq!(msgs[1], json!({"role": "user", "content": "hi"}));

    let body2 = json!({
        "system": [
            {"type": "text", "text": "A"},
            {"type": "text", "text": "B"}
        ],
        "messages": [{"role": "user", "content": "x"}]
    });
    let p2 = to_openai(&body2);
    assert_eq!(p2["messages"][0], json!({"role": "system", "content": "AB"}));
    assert_eq!(p2["messages"].as_array().unwrap().len(), 2);

    // 空 system 不产生 system 消息
    let p3 = to_openai(&json!({"system": "", "messages": [{"role": "user", "content": "y"}]}));
    assert_eq!(p3["messages"], json!([{"role": "user", "content": "y"}]));
    let p4 = to_openai(&json!({"system": [], "messages": []}));
    assert_eq!(p4["messages"], json!([]));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn to_openai_assistant_tool_use_to_tool_calls() {
    let body = json!({
        "model": "conf-ok",
        "messages": [{
            "role": "assistant",
            "content": [
                {"type": "text", "text": "thinking"},
                {"type": "tool_use", "id": "toolu_1", "name": "get_weather", "input": {"city": "Paris"}},
                {"type": "tool_use", "input": {}}
            ]
        }]
    });
    let p = to_openai(&body);
    let msgs = p["messages"].as_array().unwrap();
    assert_eq!(msgs.len(), 1);
    let m = &msgs[0];
    assert_eq!(m["role"], "assistant");
    assert_eq!(m["content"], json!([{"type": "text", "text": "thinking"}]));
    let calls = m["tool_calls"].as_array().unwrap();
    assert_eq!(calls.len(), 2);
    assert_eq!(
        calls[0],
        json!({
            "id": "toolu_1",
            "type": "function",
            "function": {"name": "get_weather", "arguments": "{\"city\": \"Paris\"}"}
        })
    );
    assert_toolu_id(calls[1]["id"].as_str().unwrap());
    assert_eq!(calls[1]["function"]["name"], "unknown");
    assert_eq!(calls[1]["function"]["arguments"], "{}");

    // 纯 tool_use 时不带 content 键
    let body2 = json!({
        "messages": [{
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "t1", "name": "f", "input": {"a": 1}}]
        }]
    });
    let p2 = to_openai(&body2);
    let m2 = &p2["messages"][0];
    assert!(m2.get("content").is_none());
    assert_eq!(m2["tool_calls"][0]["function"]["arguments"], "{\"a\": 1}");

    // 空 assistant content → 无消息
    let p3 = to_openai(&json!({"messages": [{"role": "assistant", "content": []}]}));
    assert_eq!(p3["messages"], json!([]));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn to_openai_user_tool_result_before_normal_content() {
    let body = json!({
        "messages": [{
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "call_1", "content": "42"},
                {"type": "tool_result", "tool_use_id": "call_2", "content": [
                    {"type": "text", "text": "a"}, {"type": "text", "text": "b"}
                ]},
                {"type": "tool_result", "tool_use_id": "call_3", "content": [
                    {"type": "image", "source": {}}
                ]},
                {"type": "tool_result", "tool_use_id": "call_4"},
                {"type": "text", "text": "now?"}
            ]
        }]
    });
    let p = to_openai(&body);
    let msgs = p["messages"].as_array().unwrap();
    assert_eq!(msgs.len(), 5);
    assert_eq!(msgs[0], json!({"role": "tool", "tool_call_id": "call_1", "content": "42"}));
    assert_eq!(msgs[1], json!({"role": "tool", "tool_call_id": "call_2", "content": "ab"}));
    assert_eq!(
        msgs[2],
        json!({
            "role": "tool",
            "tool_call_id": "call_3",
            "content": "[{\"type\": \"image\", \"source\": {}}]"
        })
    );
    assert_eq!(msgs[3], json!({"role": "tool", "tool_call_id": "call_4", "content": ""}));
    assert_eq!(
        msgs[4],
        json!({"role": "user", "content": [{"type": "text", "text": "now?"}]})
    );
    assert_eq!(anthropic::tool_result_text(&json!("s")), "s");
    assert_eq!(anthropic::tool_result_text(&json!(null)), "");
    assert_eq!(anthropic::tool_result_text(&json!({"k": 1})), "{'k': 1}");
    assert_eq!(anthropic::tool_result_text(&json!([1, "a"])), "[1, \"a\"]");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn to_openai_image_base64_urls() {
    let body = json!({
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}},
                {"type": "image", "source": {"type": "base64", "data": "WFla"}},
                {"type": "image", "source": {"type": "url", "url": "http://x/y.png"}},
                {"type": "text", "text": "what?"}
            ]
        }]
    });
    let p = to_openai(&body);
    let content = p["messages"][0]["content"].as_array().unwrap();
    assert_eq!(content.len(), 3);
    assert_eq!(
        content[0],
        json!({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,QUJD"}})
    );
    assert_eq!(
        content[1],
        json!({"type": "image_url", "image_url": {"url": "data:image/png;base64,WFla"}})
    );
    assert_eq!(content[2], json!({"type": "text", "text": "what?"}));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn to_openai_sampling_params_passthrough() {
    let body = json!({
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 1024,
        "temperature": 0.5,
        "top_p": 0.9,
        "stop_sequences": ["END", "STOP"]
    });
    let p = to_openai(&body);
    assert_eq!(p["max_tokens"], 1024);
    assert_eq!(p["temperature"], 0.5);
    assert_eq!(p["top_p"], 0.9);
    assert_eq!(p["stop"], json!(["END", "STOP"]));

    let p2 = to_openai(&json!({"messages": [], "max_tokens": 0, "temperature": null, "stop_sequences": []}));
    assert!(p2.get("max_tokens").is_none());
    assert!(p2.get("temperature").is_none());
    assert!(p2.get("stop").is_none());
    assert!(p2.get("top_p").is_none());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn to_openai_tools_and_tool_choice() {
    let schema = json!({
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"]
    });
    let body = json!({
        "messages": [{"role": "user", "content": "weather?"}],
        "tools": [
            {"name": "get_weather", "description": "Get weather", "input_schema": schema},
            {"name": "no_schema"},
            {"description": "no name"}
        ],
        "tool_choice": {"type": "tool", "name": "get_weather", "disable_parallel_tool_use": true}
    });
    let p = to_openai(&body);
    let tools = p["tools"].as_array().unwrap();
    assert_eq!(tools.len(), 2);
    assert_eq!(
        tools[0],
        json!({
            "type": "function",
            "function": {"name": "get_weather", "description": "Get weather", "parameters": schema}
        })
    );
    assert_eq!(
        tools[1],
        json!({
            "type": "function",
            "function": {"name": "no_schema", "parameters": {"type": "object", "properties": {}}}
        })
    );
    assert_eq!(
        p["tool_choice"],
        json!({"type": "function", "function": {"name": "get_weather"}})
    );
    assert_eq!(p["parallel_tool_calls"], false);

    let base = json!({"messages": [], "tools": [{"name": "f"}]});
    for (choice, expected) in [
        (json!({"type": "auto"}), json!("auto")),
        (json!({"type": "any"}), json!("required")),
        (json!({"type": "none"}), json!("none")),
    ] {
        let mut b = base.clone();
        b["tool_choice"] = choice;
        assert_eq!(to_openai(&b)["tool_choice"], expected);
    }
    // tool 无 name → 不输出 tool_choice；无 tools → 不输出 tool_choice
    let mut b = base.clone();
    b["tool_choice"] = json!({"type": "tool"});
    let out = to_openai(&b);
    assert!(out.get("tool_choice").is_none());
    let out2 = to_openai(&json!({"messages": [], "tool_choice": {"type": "any"}}));
    assert!(out2.get("tool_choice").is_none());
    assert_eq!(anthropic::tool_choice_to_openai(&json!("auto")), None);
}

// ---------------------------------------------------------------------------
// 端点集成测试
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn messages_non_streaming_shape_and_upstream_model() {
    let (gw, mock) = setup().await;
    let (status, headers, body) = post_messages(
        gw.addr,
        json!({
            "model": "conf-alias",
            "max_tokens": 64,
            "messages": [{"role": "user", "content": "Hi"}]
        }),
    );
    assert_eq!(status, 200);
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("application/json"));
    let v = json_body(&body);
    assert_msg_id(v["id"].as_str().unwrap());
    assert_eq!(v["type"], "message");
    assert_eq!(v["role"], "assistant");
    assert_eq!(v["model"], "conf-alias");
    assert_eq!(
        v["content"],
        json!([{"type": "text", "text": "Hello from upstream"}])
    );
    assert_eq!(v["stop_reason"], "end_turn");
    assert_eq!(v["stop_sequence"], Value::Null);
    assert_eq!(v["usage"], json!({"input_tokens": 3, "output_tokens": 5}));

    let recs = mock.records();
    assert_eq!(recs.len(), 1);
    assert_eq!(recs[0].path, "/f/auto/chat/completions");
    assert_eq!(recs[0].auth.as_deref(), Some("Bearer sk-conf-dummy"));
    assert_eq!(recs[0].body["model"], "conf-ok");
    assert_eq!(recs[0].body["max_tokens"], 64);
    assert!(recs[0].body.get("stream").is_none());
    assert_eq!(
        recs[0].body["messages"],
        json!([{"role": "user", "content": "Hi"}])
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn messages_non_streaming_tool_calls_and_finish_mapping() {
    let (gw, _mock) = setup().await;
    // tool_calls → content 仅 tool_use 块，stop_reason tool_use
    let (status, _h, body) = post_messages(
        gw.addr,
        json!({
            "model": "tool-model",
            "max_tokens": 32,
            "messages": [{"role": "user", "content": "weather in Paris?"}],
            "tools": [{"name": "get_weather", "input_schema": {"type": "object"}}]
        }),
    );
    assert_eq!(status, 200);
    let v = json_body(&body);
    assert_eq!(
        v["content"],
        json!([{
            "type": "tool_use",
            "id": "call_1",
            "name": "get_weather",
            "input": {"city": "Paris"}
        }])
    );
    assert_eq!(v["stop_reason"], "tool_use");
    assert_eq!(v["usage"], json!({"input_tokens": 4, "output_tokens": 6}));

    // length → max_tokens；空 content → 默认 text ""
    let (status2, _h2, body2) = post_messages(
        gw.addr,
        json!({
            "model": "len-model",
            "max_tokens": 16,
            "messages": [{"role": "user", "content": "long"}]
        }),
    );
    assert_eq!(status2, 200);
    let v2 = json_body(&body2);
    assert_eq!(v2["content"], json!([{"type": "text", "text": ""}]));
    assert_eq!(v2["stop_reason"], "max_tokens");
    assert_eq!(v2["usage"], json!({"input_tokens": 1, "output_tokens": 2}));

    // ANTHROPIC_STOP 表 + message_to_blocks 兜底
    assert_eq!(ANTHROPIC_STOP.len(), 4);
    assert_eq!(anthropic::anthropic_stop(Some("function_call")), "tool_use");
    assert_eq!(anthropic::anthropic_stop(Some("weird")), "end_turn");
    assert_eq!(anthropic::anthropic_stop(None), "end_turn");
    let blocks = message_to_blocks(&json!({
        "tool_calls": [
            {"id": "c1", "function": {"name": "f", "arguments": "{bad json"}},
            {"function": {"name": "g", "arguments": "[1, 2]"}},
            {"id": "c3", "function": {"arguments": [1, 2]}}
        ]
    }));
    assert_eq!(blocks.len(), 3);
    assert_eq!(blocks[0]["input"], json!({"_raw": "{bad json"}));
    assert_eq!(blocks[1]["input"], json!({"value": [1, 2]}));
    assert_toolu_id(blocks[1]["id"].as_str().unwrap());
    assert_eq!(blocks[1]["name"], "g");
    assert_eq!(blocks[2]["input"], json!({"value": [1, 2]}));
    assert_eq!(blocks[2]["name"], "unknown");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn messages_upstream_400_non_json_anthropic_error() {
    let (gw, _mock) = setup().await;
    let (status, headers, body) = post_messages(
        gw.addr,
        json!({
            "model": "up400",
            "max_tokens": 16,
            "messages": [{"role": "user", "content": "hi"}]
        }),
    );
    assert_eq!(status, 400);
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("application/json"));
    let v = json_body(&body);
    assert_eq!(v["type"], "error");
    assert_eq!(v["error"]["type"], "invalid_request_error");
    assert_eq!(v["error"]["message"], "bad request from upstream");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn messages_upstream_429_passthrough_status() {
    let (gw, _mock) = setup().await;
    let (status, _headers, body) = post_messages(
        gw.addr,
        json!({
            "model": "up429",
            "max_tokens": 16,
            "messages": [{"role": "user", "content": "hi"}]
        }),
    );
    assert_eq!(status, 429);
    let v = json_body(&body);
    assert_eq!(v["type"], "error");
    assert_eq!(v["error"]["type"], "invalid_request_error");
    assert_eq!(v["error"]["message"], "rate limit exceeded");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn messages_disabled_provider_not_found() {
    let (gw, mock) = setup().await;
    let (status, _headers, body) = post_messages(
        gw.addr,
        json!({
            "model": "dead-model",
            "max_tokens": 16,
            "messages": [{"role": "user", "content": "hi"}]
        }),
    );
    assert_eq!(status, 404);
    let v = json_body(&body);
    assert_eq!(v["type"], "error");
    assert_eq!(v["error"]["type"], "not_found_error");
    assert!(!v["error"]["message"].as_str().unwrap().is_empty());
    assert!(mock.records().is_empty(), "禁用 provider 不应打到上游");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn messages_gp_unknown_returns_404() {
    let (gw, mock) = setup().await;
    let (status, _headers, body) = post_messages(
        gw.addr,
        json!({
            "model": "GP/nope",
            "max_tokens": 16,
            "messages": [{"role": "user", "content": "hi"}]
        }),
    );
    assert_eq!(status, 404);
    let v = json_body(&body);
    assert_eq!(v["type"], "error");
    assert_eq!(v["error"]["type"], "not_found_error");
    assert!(v["error"]["message"].as_str().unwrap().contains("nope"));
    assert!(mock.records().is_empty());

    // 语法层坏 JSON → 400 anthropic invalid_request_error
    let (s2, _h2, b2) =
        http_call(gw.addr, "POST", "/v1/messages", &[], b"{not json");
    assert_eq!(s2, 400);
    let v2 = json_body(&b2);
    assert_eq!(v2["error"]["type"], "invalid_request_error");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn messages_stream_text_event_sequence() {
    let (gw, _mock) = setup().await;
    let (status, headers, body) = post_messages_h(
        gw.addr,
        &[("accept-encoding", "gzip")],
        json!({
            "model": "conf-alias",
            "max_tokens": 64,
            "stream": true,
            "messages": [{"role": "user", "content": "Hi"}]
        }),
    );
    assert_eq!(status, 200);
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("text/event-stream"));
    assert!(
        header(&headers, "content-encoding").is_none(),
        "SSE 不压缩"
    );
    let events = sse_events(&body);
    let kinds: Vec<&str> = events.iter().map(|(k, _)| k.as_str()).collect();
    assert_eq!(
        kinds,
        vec![
            "message_start",
            "content_block_start",
            "content_block_delta",
            "content_block_delta",
            "content_block_stop",
            "message_delta",
            "message_stop"
        ]
    );
    let start = &events[0].1;
    assert_msg_id(start["message"]["id"].as_str().unwrap());
    assert_eq!(start["message"]["role"], "assistant");
    assert_eq!(start["message"]["model"], "conf-alias");
    assert_eq!(start["message"]["usage"], json!({"input_tokens": 0, "output_tokens": 0}));
    assert_eq!(
        events[1].1,
        json!({
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "text", "text": ""}
        })
    );
    assert_eq!(events[2].1["delta"], json!({"type": "text_delta", "text": "Hel"}));
    assert_eq!(events[3].1["delta"], json!({"type": "text_delta", "text": "lo"}));
    assert_eq!(events[4].1, json!({"type": "content_block_stop", "index": 0}));
    assert_eq!(events[5].1["delta"]["stop_reason"], "end_turn");
    assert_eq!(events[5].1["delta"]["stop_sequence"], Value::Null);
    assert_eq!(events[5].1["usage"]["output_tokens"], 9);
    assert_eq!(events[6].1, json!({"type": "message_stop"}));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn messages_stream_tool_calls_input_json_deltas() {
    let (gw, _mock) = setup().await;
    let (status, headers, body) = post_messages(
        gw.addr,
        json!({
            "model": "tool-model",
            "max_tokens": 64,
            "stream": true,
            "messages": [{"role": "user", "content": "weather?"}],
            "tools": [{"name": "get_weather", "input_schema": {"type": "object"}}]
        }),
    );
    assert_eq!(status, 200);
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("text/event-stream"));
    let events = sse_events(&body);
    let kinds: Vec<&str> = events.iter().map(|(k, _)| k.as_str()).collect();
    assert_eq!(
        kinds,
        vec![
            "message_start",
            "content_block_start",
            "content_block_delta",
            "content_block_delta",
            "content_block_stop",
            "message_delta",
            "message_stop"
        ]
    );
    assert_eq!(
        events[1].1,
        json!({
            "type": "content_block_start",
            "index": 0,
            "content_block": {
                "type": "tool_use",
                "id": "call_1",
                "name": "get_weather",
                "input": {}
            }
        })
    );
    assert_eq!(
        events[2].1["delta"],
        json!({"type": "input_json_delta", "partial_json": "{\"ci"})
    );
    assert_eq!(
        events[3].1["delta"],
        json!({"type": "input_json_delta", "partial_json": "ty\":\"Paris\"}"})
    );
    assert_eq!(events[4].1, json!({"type": "content_block_stop", "index": 0}));
    assert_eq!(events[5].1["delta"]["stop_reason"], "tool_use");
    assert_eq!(events[5].1["usage"]["output_tokens"], 0);

    // StreamState 纯状态机：多工具 name 后补 / 槽位 / interrupted
    let mut st = StreamState::new();
    let ev1 = st.on_chunk(&json!({
        "choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "call_a", "function": {"arguments": "{\"x\":"}},
            {"index": 1, "function": {"name": "late"}}
        ]}, "finish_reason": null}]
    }));
    assert_eq!(ev1.len(), 3); // start0, delta0, start1
    let ev2 = st.on_chunk(&json!({
        "choices": [{"delta": {"tool_calls": [
            {"index": 0, "function": {"name": "late0", "arguments": "1}"}}
        ]}, "finish_reason": "tool_calls"}]
    }));
    assert_eq!(ev2.len(), 1);
    let fin = st.finish();
    // stop0, stop1（按 index 升序）, message_delta, message_stop
    assert_eq!(fin.len(), 4);
    assert_eq!(sse_events(fin[0].as_bytes())[0].1["index"], 0);
    assert_eq!(sse_events(fin[1].as_bytes())[0].1["index"], 1);
    let intr = StreamState::interrupted("boom");
    let intr_ev = sse_events(intr.join("").as_bytes());
    assert_eq!(intr_ev[0].0, "error");
    assert_eq!(intr_ev[0].1["error"]["type"], "api_error");
    assert!(intr_ev[0].1["error"]["message"]
        .as_str()
        .unwrap()
        .starts_with("upstream stream interrupted: "));
    assert_eq!(intr_ev[1].0, "message_stop");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn messages_stream_interrupted_emits_error_and_message_stop() {
    let (gw, _mock) = setup().await;
    let (status, headers, body) = post_messages(
        gw.addr,
        json!({
            "model": "upcut",
            "max_tokens": 64,
            "stream": true,
            "messages": [{"role": "user", "content": "Hi"}]
        }),
    );
    assert_eq!(status, 200);
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("text/event-stream"));
    let events = sse_events(&body);
    assert_eq!(events[0].0, "message_start", "首帧 message_start: {events:?}");
    let err_idx = events
        .iter()
        .position(|(k, _)| k == "error")
        .unwrap_or_else(|| panic!("应包含 event: error: {events:?}"));
    let (_, err_data) = &events[err_idx];
    assert_eq!(err_data["type"], "error");
    assert_eq!(err_data["error"]["type"], "api_error");
    let msg = err_data["error"]["message"].as_str().unwrap();
    assert!(
        msg.starts_with("upstream stream interrupted: "),
        "message={msg}"
    );
    let last = events.last().unwrap();
    assert_eq!(last.0, "message_stop");
    assert_eq!(last.1, json!({"type": "message_stop"}));
    assert!(err_idx < events.len() - 1);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn messages_stream_upstream_429_non_sse() {
    let (gw, _mock) = setup().await;
    let (status, headers, body) = post_messages(
        gw.addr,
        json!({
            "model": "up429",
            "max_tokens": 16,
            "stream": true,
            "messages": [{"role": "user", "content": "hi"}]
        }),
    );
    assert_eq!(status, 429);
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("application/json"));
    let v = json_body(&body);
    assert_eq!(v["type"], "error");
    assert_eq!(v["error"]["type"], "invalid_request_error");
    assert_eq!(v["error"]["message"], "rate limit exceeded");
    assert!(!String::from_utf8_lossy(&body).contains("event:"));
}