//! 重试循环接线集成测试（P1.4 T3）：假上游 + 裸 TCP 客户端，不依赖外网。
//! 覆盖计划 §T3 的 16 个用例（≥14 个 `#[tokio::test]`）。

use olmr_gateway::{build_router, AppState};
use olmr_registry::RegistryStore;
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener as StdTcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

static SEQ: AtomicUsize = AtomicUsize::new(0);

// ---------------------------------------------------------------------------
// 假上游（脚本化响应：按模型名取响应序列，超出后重复最后一个）
// ---------------------------------------------------------------------------

#[derive(Clone, Debug)]
struct ScriptResp {
    status: u16,
    content_type: String,
    body: String,
    retry_after: Option<String>,
    delay_ms: u64,
    raw: Option<String>,
}

impl ScriptResp {
    fn json(status: u16, body: Value) -> Self {
        Self {
            status,
            content_type: "application/json".to_string(),
            body: body.to_string(),
            retry_after: None,
            delay_ms: 0,
            raw: None,
        }
    }
    fn ok() -> Self {
        Self::json(
            200,
            json!({
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": "hi"},
                    "finish_reason": "stop"
                }],
                "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}
            }),
        )
    }
    fn status_body(status: u16, body: &str) -> Self {
        Self {
            status,
            content_type: "application/json".to_string(),
            body: body.to_string(),
            retry_after: None,
            delay_ms: 0,
            raw: None,
        }
    }
    fn with_retry_after(mut self, v: &str) -> Self {
        self.retry_after = Some(v.to_string());
        self
    }
    fn with_delay_ms(mut self, ms: u64) -> Self {
        self.delay_ms = ms;
        self
    }
    fn raw(raw: String) -> Self {
        Self {
            status: 200,
            content_type: "application/json".to_string(),
            body: String::new(),
            retry_after: None,
            delay_ms: 0,
            raw: Some(raw),
        }
    }
    fn stream() -> Self {
        Self {
            status: 200,
            content_type: "text/event-stream".to_string(),
            body: concat!(
                "data: {\"choices\":[{\"index\":0,\"delta\":{\"content\":\"hi\"},\"finish_reason\":\"stop\"}]}\n\n",
                "data: [DONE]\n\n"
            )
            .to_string(),
            retry_after: None,
            delay_ms: 0,
            raw: None,
        }
    }
}

#[derive(Debug, Clone)]
struct Record {
    model: String,
    body: Value,
}

#[derive(Default)]
struct MockState {
    records: Mutex<Vec<Record>>,
    plans: Mutex<HashMap<String, Vec<ScriptResp>>>,
}

impl MockState {
    fn set_plan(&self, model: &str, resps: Vec<ScriptResp>) {
        self.plans
            .lock()
            .unwrap()
            .insert(model.to_string(), resps);
    }
    fn records(&self) -> Vec<Record> {
        self.records.lock().unwrap().clone()
    }
    fn count(&self, model: &str) -> usize {
        self.records
            .lock()
            .unwrap()
            .iter()
            .filter(|r| r.model == model)
            .count()
    }
    fn next_resp(&self, model: &str, idx: usize) -> ScriptResp {
        let plans = self.plans.lock().unwrap();
        match plans.get(model) {
            Some(seq) if !seq.is_empty() => seq
                .get(idx)
                .cloned()
                .unwrap_or_else(|| seq.last().cloned().unwrap()),
            _ => ScriptResp::ok(),
        }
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
    let mut content_length = 0usize;
    for line in head.split("\r\n").skip(1) {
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
    let body = buf[body_start..].to_vec();
    let parsed: Value = serde_json::from_slice(&body).unwrap_or(Value::Null);
    let model = parsed
        .get("model")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    let idx = {
        let mut recs = state.records.lock().unwrap();
        let idx = recs.iter().filter(|r| r.model == model).count();
        recs.push(Record {
            model: model.clone(),
            body: parsed,
        });
        idx
    };
    let resp = state.next_resp(&model, idx);
    if let Some(raw) = resp.raw {
        let _ = sock.write_all(raw.as_bytes()).await;
        let _ = sock.shutdown().await;
        return;
    }
    if resp.delay_ms > 0 {
        tokio::time::sleep(Duration::from_millis(resp.delay_ms)).await;
    }
    let reason = match resp.status {
        200 => "OK",
        400 => "Bad Request",
        401 => "Unauthorized",
        403 => "Forbidden",
        404 => "Not Found",
        413 => "Payload Too Large",
        429 => "Too Many Requests",
        500 => "Internal Server Error",
        503 => "Service Unavailable",
        _ => "Status",
    };
    let mut out = format!(
        "HTTP/1.1 {} {}\r\nContent-Type: {}\r\nContent-Length: {}\r\nConnection: close\r\n",
        resp.status,
        reason,
        resp.content_type,
        resp.body.len()
    );
    if let Some(ra) = &resp.retry_after {
        out.push_str(&format!("Retry-After: {ra}\r\n"));
    }
    out.push_str("\r\n");
    out.push_str(&resp.body);
    let _ = sock.write_all(out.as_bytes()).await;
    let _ = sock.shutdown().await;
}

// ---------------------------------------------------------------------------
// 网关夹具 + 裸 TCP 客户端
// ---------------------------------------------------------------------------

fn temp_dir() -> PathBuf {
    let n = SEQ.fetch_add(1, Ordering::SeqCst);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!(
        "olmr-retry-test-{}-{}-{}",
        std::process::id(),
        n,
        nanos
    ));
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join("key.txt"), "sk-test-dummy\n").unwrap();
    dir
}

struct Gateway {
    addr: SocketAddr,
    state: AppState,
    _dir: PathBuf,
}

fn provider_json(
    id: &str,
    addr: SocketAddr,
    key_path: &str,
    provider_extra: Value,
    models: Value,
) -> Value {
    let mut p = json!({
        "id": id,
        "backend": "online",
        "base_url": format!("http://{addr}/f/auto"),
        "key_path": key_path,
        "provider_display_name": id,
        "proxy_mode": "direct",
        "models": models,
    });
    if let Some(extra) = provider_extra.as_object() {
        let obj = p.as_object_mut().unwrap();
        for (k, v) in extra {
            obj.insert(k.clone(), v.clone());
        }
    }
    p
}

async fn start_gateway(providers: Vec<Value>, default_model: &str) -> Gateway {
    let dir = temp_dir();
    let mut prov_map = Map::new();
    for p in providers {
        let id = p.get("id").and_then(|v| v.as_str()).unwrap().to_string();
        prov_map.insert(id, p);
    }
    let registry = json!({
        "version": 1,
        "default": default_model,
        "providers": prov_map,
        "models": {},
    })
    .to_string();
    let reg_path = dir.join("registry.json");
    std::fs::write(&reg_path, registry).unwrap();
    let store = RegistryStore::new(&reg_path).unwrap();
    let mut state = AppState::with_dirs(
        store,
        "NekoOLMR",
        dir.join("webui"),
        dir.join("outputs"),
    );
    state.limits = Arc::new(olmr_gateway::limits::LimitManager::new(Some(
        dir.join("limits.json"),
    )));
    let app = build_router(state.clone());
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        let _ = axum::serve(listener, app).await;
    });
    Gateway {
        addr,
        state,
        _dir: dir,
    }
}

fn decode_chunked(mut data: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    loop {
        let Some(pos) = data.windows(2).position(|w| w == b"\r\n") else {
            break;
        };
        let line = String::from_utf8_lossy(&data[..pos]);
        let size = usize::from_str_radix(line.trim().split(';').next().unwrap_or(""), 16)
            .unwrap_or(0);
        data = &data[pos + 2..];
        if size == 0 {
            break;
        }
        if data.len() < size {
            out.extend_from_slice(data);
            break;
        }
        out.extend_from_slice(&data[..size]);
        data = &data[size..];
        if data.starts_with(b"\r\n") {
            data = &data[2..];
        }
    }
    out
}

fn http_call(addr: SocketAddr, body: &Value) -> (u16, HashMap<String, String>, String) {
    let mut stream = TcpStream::connect(addr).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(15)))
        .unwrap();
    let body_bytes = serde_json::to_vec(body).unwrap();
    let head = format!(
        "POST /v1/chat/completions HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        body_bytes.len()
    );
    stream.write_all(head.as_bytes()).unwrap();
    stream.write_all(&body_bytes).unwrap();
    stream.flush().unwrap();
    let mut all = Vec::new();
    stream.read_to_end(&mut all).unwrap();
    let pos = all
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .expect("HTTP 响应头缺少分隔");
    let head_txt = String::from_utf8_lossy(&all[..pos]).to_string();
    let mut lines = head_txt.split("\r\n");
    let status = lines
        .next()
        .unwrap_or("")
        .split_whitespace()
        .nth(1)
        .unwrap_or("0")
        .parse::<u16>()
        .unwrap_or(0);
    let mut headers = HashMap::new();
    for line in lines {
        if let Some((k, v)) = line.split_once(':') {
            headers.insert(k.trim().to_ascii_lowercase(), v.trim().to_string());
        }
    }
    let raw_body = &all[pos + 4..];
    let decoded = if headers
        .get("transfer-encoding")
        .map(|v| v.to_ascii_lowercase().contains("chunked"))
        .unwrap_or(false)
    {
        decode_chunked(raw_body)
    } else {
        raw_body.to_vec()
    };
    (status, headers, String::from_utf8_lossy(&decoded).to_string())
}

fn body_json(body: &str) -> Value {
    serde_json::from_str(body).unwrap_or(Value::Null)
}

// ---------------------------------------------------------------------------
// ① 429 → 429 → 200（retry.max=2, wait_ms=0）→ 200，假上游收到 3 次
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn retry_429_twice_then_200() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "m",
        vec![
            ScriptResp::status_body(429, r#"{"error":{"message":"slow down","type":"rate_limit"}}"#),
            ScriptResp::status_body(429, r#"{"error":{"message":"slow down","type":"rate_limit"}}"#),
            ScriptResp::ok(),
        ],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json(
        "mock",
        addr,
        &key,
        json!({"retry": {"max": 2, "on": {"rate_limit": [{"kind": "retry", "wait_ms": 0}]}}}),
        json!({"m": {}}),
    );
    let gw = start_gateway(vec![p], "m").await;
    let (status, _, body) = http_call(gw.addr, &json!({"model": "m", "messages": []}));
    assert_eq!(status, 200, "body={body}");
    assert!(body.contains("chatcmpl-test"), "body={body}");
    assert_eq!(mock.count("m"), 3);
}

// ---------------------------------------------------------------------------
// ② 429 重试耗尽 → 503 neko.upstream_error class=rate_limit attempts==3（非 429）
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn retry_429_exhausted_authored_503_not_429() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "m",
        vec![ScriptResp::status_body(
            429,
            r#"{"error":{"message":"slow down","type":"rate_limit"}}"#,
        )],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json(
        "mock",
        addr,
        &key,
        json!({"retry": {"max": 2, "on": {"rate_limit": [{"kind": "retry", "wait_ms": 0}]}}}),
        json!({"m": {}}),
    );
    let gw = start_gateway(vec![p], "m").await;
    let (status, _, body) = http_call(gw.addr, &json!({"model": "m", "messages": []}));
    assert_eq!(status, 503, "body={body}");
    let v = body_json(&body);
    assert_eq!(v["error"]["type"], "neko.upstream_error");
    assert_eq!(v["error"]["neko"]["class"], "rate_limit");
    assert_eq!(v["error"]["neko"]["attempts"], 3);
    assert_eq!(mock.count("m"), 3);
    // ③ 客户端响应体为自撰 503（非上游 429 透传）：顶层无上游 429 字段
    assert!(v["error"]["message"]
        .as_str()
        .unwrap()
        .starts_with("upstream unavailable (rate_limit)"));
    assert!(v["error"]["rate_limit_error"].is_null());
    assert!(v["error"]["neko"]["upstream_error"].is_string());
}

// ---------------------------------------------------------------------------
// ④ retry.max=0（off）→ 单次尝试 503 attempts==1
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn retry_max_zero_single_attempt() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "m",
        vec![ScriptResp::status_body(
            429,
            r#"{"error":{"message":"slow down","type":"rate_limit"}}"#,
        )],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json(
        "mock",
        addr,
        &key,
        json!({"retry": {"max": 0}}),
        json!({"m": {}}),
    );
    let gw = start_gateway(vec![p], "m").await;
    let (status, _, body) = http_call(gw.addr, &json!({"model": "m", "messages": []}));
    assert_eq!(status, 503, "body={body}");
    let v = body_json(&body);
    assert_eq!(v["error"]["neko"]["class"], "rate_limit");
    assert_eq!(v["error"]["neko"]["attempts"], 1);
    assert_eq!(mock.count("m"), 1);
}

// ---------------------------------------------------------------------------
// ⑤ 换后端：两个在线 provider，A 500 → 路由到 B 200
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn failover_from_a_500_to_b_200() {
    let (addr_a, mock_a) = start_mock().await;
    let (addr_b, mock_b) = start_mock().await;
    mock_a.set_plan(
        "shared",
        vec![ScriptResp::status_body(500, r#"{"error":{"message":"boom"}}"#)],
    );
    mock_b.set_plan("shared", vec![ScriptResp::ok()]);
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let pa = provider_json(
        "mock-a",
        addr_a,
        &key,
        json!({"retry": {"max": 0}}),
        json!({"a-model": {}}),
    );
    let pb = provider_json(
        "mock-b",
        addr_b,
        &key,
        json!({"retry": {"max": 0}}),
        json!({"b-model": {}}),
    );
    let gw = start_gateway(vec![pa, pb], "a-model").await;
    let (status, _, body) = http_call(gw.addr, &json!({"model": "shared", "messages": []}));
    assert_eq!(status, 200, "body={body}");
    assert_eq!(mock_a.count("shared"), 1);
    assert_eq!(mock_b.count("shared"), 1);
}

// ---------------------------------------------------------------------------
// ⑥ pinned（模型键属于 A）→ 不换后端，A 500 → 503 attempts==1
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn pinned_model_no_failover() {
    let (addr_a, mock_a) = start_mock().await;
    let (addr_b, mock_b) = start_mock().await;
    mock_a.set_plan(
        "pinned-m",
        vec![ScriptResp::status_body(500, r#"{"error":{"message":"boom"}}"#)],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let pa = provider_json(
        "mock-a",
        addr_a,
        &key,
        json!({"retry": {"max": 0}}),
        json!({"pinned-m": {}}),
    );
    let pb = provider_json(
        "mock-b",
        addr_b,
        &key,
        json!({"retry": {"max": 0}}),
        json!({"b-model": {}}),
    );
    let gw = start_gateway(vec![pa, pb], "pinned-m").await;
    let (status, _, body) = http_call(gw.addr, &json!({"model": "pinned-m", "messages": []}));
    assert_eq!(status, 503, "body={body}");
    let v = body_json(&body);
    assert_eq!(v["error"]["neko"]["attempts"], 1);
    assert_eq!(mock_a.count("pinned-m"), 1);
    assert_eq!(mock_b.count("pinned-m"), 0);
}

// ---------------------------------------------------------------------------
// ⑦ max_chain=1 两后端全 500 → 503
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn max_chain_one_two_backends_all_500() {
    let (addr_a, mock_a) = start_mock().await;
    let (addr_b, mock_b) = start_mock().await;
    mock_a.set_plan(
        "shared",
        vec![ScriptResp::status_body(500, r#"{"error":{"message":"boom"}}"#)],
    );
    mock_b.set_plan(
        "shared",
        vec![ScriptResp::status_body(500, r#"{"error":{"message":"boom"}}"#)],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let pa = provider_json(
        "mock-a",
        addr_a,
        &key,
        json!({"retry": {"max": 0}, "max_chain": 1}),
        json!({"a-model": {}}),
    );
    let pb = provider_json(
        "mock-b",
        addr_b,
        &key,
        json!({"retry": {"max": 0}, "max_chain": 1}),
        json!({"b-model": {}}),
    );
    let gw = start_gateway(vec![pa, pb], "a-model").await;
    let (status, _, body) = http_call(gw.addr, &json!({"model": "shared", "messages": []}));
    assert_eq!(status, 503, "body={body}");
    let v = body_json(&body);
    assert_eq!(v["error"]["type"], "neko.upstream_error");
    assert_eq!(mock_a.count("shared"), 1);
    assert_eq!(mock_b.count("shared"), 1);
}

// ---------------------------------------------------------------------------
// ⑧ bad_request 带 tools → 剥离后重试成功
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn bad_request_strip_retry_success() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "m",
        vec![
            ScriptResp::status_body(400, r#"{"error":{"message":"invalid tools"}}"#),
            ScriptResp::ok(),
        ],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json("mock", addr, &key, json!({}), json!({"m": {}}));
    let gw = start_gateway(vec![p], "m").await;
    let (status, _, body) = http_call(
        gw.addr,
        &json!({
            "model": "m",
            "messages": [{"role": "user", "content": "hi"}],
            "tools": [{"type": "function", "function": {"name": "f", "parameters": {}}}],
            "tool_choice": "auto",
            "response_format": {"type": "json_object"},
        }),
    );
    assert_eq!(status, 200, "body={body}");
    let recs = mock.records();
    assert_eq!(recs.len(), 2);
    assert!(recs[0].body.get("tools").is_some());
    assert!(recs[1].body.get("tools").is_none());
    assert!(recs[1].body.get("tool_choice").is_none());
    assert!(recs[1].body.get("response_format").is_none());
}

// ---------------------------------------------------------------------------
// ⑨ auth 401 → 原样 401 透传一次 + notify 事件记录
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn auth_401_passthrough_and_notify() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "m",
        vec![ScriptResp::status_body(
            401,
            r#"{"error":{"message":"bad key","type":"authentication_error","code":"invalid_api_key"}}"#,
        )],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json("mock", addr, &key, json!({}), json!({"m": {}}));
    let gw = start_gateway(vec![p], "m").await;
    let (status, _, body) = http_call(gw.addr, &json!({"model": "m", "messages": []}));
    assert_eq!(status, 401);
    assert!(body.contains("bad key"), "body={body}");
    assert_eq!(mock.count("m"), 1);
    let notes = gw.state.policy_state.notifications.lock().unwrap().clone();
    assert!(
        notes.iter().any(|n| n["event"] == "auth_fail"),
        "notes={notes:?}"
    );
}

// ---------------------------------------------------------------------------
// ⑩ moderation 400 → 原样 400 不重试
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn moderation_400_passthrough_no_retry() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "m",
        vec![ScriptResp::status_body(
            400,
            r#"{"error":{"message":"content policy violation","type":"invalid_request_error"}}"#,
        )],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json("mock", addr, &key, json!({}), json!({"m": {}}));
    let gw = start_gateway(vec![p], "m").await;
    let (status, _, body) = http_call(gw.addr, &json!({"model": "m", "messages": []}));
    assert_eq!(status, 400);
    assert!(body.contains("content policy"), "body={body}");
    assert_eq!(mock.count("m"), 1);
}

// ---------------------------------------------------------------------------
// ⑪ 413 → 压缩重试成功；耗尽 + 非 pinned → 换后端；pinned → 503 payload_too_large
// ---------------------------------------------------------------------------

fn big_payload(model: &str) -> Value {
    json!({
        "model": model,
        "max_tokens": 4000,
        "messages": [
            {"role": "user", "content": "a".repeat(400)},
            {"role": "user", "content": "b".repeat(400)},
            {"role": "user", "content": "c".repeat(400)},
            {"role": "user", "content": "d".repeat(400)},
        ]
    })
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn payload_413_shrink_retry_success() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "m413",
        vec![
            ScriptResp::status_body(413, r#"{"error":{"message":"too large"}}"#),
            ScriptResp::ok(),
        ],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json("mock", addr, &key, json!({}), json!({"m413": {}}));
    let gw = start_gateway(vec![p], "m413").await;
    let (status, _, body) = http_call(gw.addr, &big_payload("m413"));
    assert_eq!(status, 200, "body={body}");
    let recs = mock.records();
    assert_eq!(recs.len(), 2);
    // level 1：max_tokens 4000 → 1024；messages 体量缩减
    assert_eq!(recs[1].body["max_tokens"], 1024);
    let n1 = recs[1].body["messages"].as_array().unwrap().len();
    assert!(n1 < 4, "messages len={n1}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn payload_413_exhausted_non_pinned_failover() {
    let (addr_a, mock_a) = start_mock().await;
    let (addr_b, mock_b) = start_mock().await;
    mock_a.set_plan(
        "shared413",
        vec![ScriptResp::status_body(413, r#"{"error":{"message":"too large"}}"#)],
    );
    mock_b.set_plan("shared413", vec![ScriptResp::ok()]);
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let pa = provider_json("mock-a", addr_a, &key, json!({"retry": {"max": 0}}), json!({"a": {}}));
    let pb = provider_json("mock-b", addr_b, &key, json!({"retry": {"max": 0}}), json!({"b": {}}));
    let gw = start_gateway(vec![pa, pb], "a").await;
    let (status, _, body) = http_call(gw.addr, &big_payload("shared413"));
    assert_eq!(status, 200, "body={body}");
    assert_eq!(mock_a.count("shared413"), 3); // 初次 + 2 级压缩
    assert_eq!(mock_b.count("shared413"), 1);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn payload_413_pinned_exhausted_503() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "p413",
        vec![ScriptResp::status_body(413, r#"{"error":{"message":"too large"}}"#)],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json("mock", addr, &key, json!({}), json!({"p413": {}}));
    let gw = start_gateway(vec![p], "p413").await;
    let (status, _, body) = http_call(gw.addr, &big_payload("p413"));
    assert_eq!(status, 503, "body={body}");
    let v = body_json(&body);
    assert_eq!(v["error"]["type"], "neko.upstream_error");
    assert_eq!(v["error"]["neko"]["class"], "payload_too_large");
    // 压缩重试不递增 policy attempt（对齐 Python attempt + 1）
    assert_eq!(v["error"]["neko"]["attempts"], 1);
    assert_eq!(mock.count("p413"), 3);
}

// ---------------------------------------------------------------------------
// ⑫ transport：连接拒绝 → 重试后成功；读错误（响应体截断）→ 不重试 backend_unavailable
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn transport_connect_refused_retry_success() {
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    // 先占一个端口再释放，随后延迟绑定（让首次连接失败为 ConnectError，0.15s 后重试命中）。
    let probe = StdTcpListener::bind("127.0.0.1:0").unwrap();
    let port = probe.local_addr().unwrap().port();
    drop(probe);
    let bind_addr = format!("127.0.0.1:{port}");
    tokio::spawn(async move {
        let mut listener = None;
        for _ in 0..200 {
            if let Ok(l) = tokio::net::TcpListener::bind(&bind_addr).await {
                listener = Some(l);
                break;
            }
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
        let Some(listener) = listener else { return };
        if let Ok((mut sock, _)) = listener.accept().await {
            let mut buf = vec![0u8; 4096];
            let _ = sock.read(&mut buf).await;
            let body = json!({
                "choices": [{"index":0,"message":{"role":"assistant","content":"recovered"},"finish_reason":"stop"}],
                "usage": {"total_tokens": 2}
            })
            .to_string();
            let resp = format!(
                "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                body.len(),
                body
            );
            let _ = sock.write_all(resp.as_bytes()).await;
            let _ = sock.shutdown().await;
        }
    });
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    // base_url 指向释放后的端口
    let p = json!({
        "id": "mockconn",
        "backend": "online",
        "base_url": format!("http://127.0.0.1:{port}/f/auto"),
        "key_path": key,
        "proxy_mode": "direct",
        "models": {"conn-m": {}},
    });
    let gw = start_gateway(vec![p], "conn-m").await;
    let (status, _, body) = http_call(gw.addr, &json!({"model": "conn-m", "messages": []}));
    assert_eq!(status, 200, "body={body}");
    assert!(body.contains("recovered"), "body={body}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn read_error_not_retried_backend_unavailable() {
    let (addr, mock) = start_mock().await;
    // 响应头声称 Content-Length=100 但只发 10 字节就关闭 → 读错误（Read），不重试。
    mock.set_plan(
        "m-read",
        vec![ScriptResp::raw(
            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100\r\nConnection: close\r\n\r\n{\"partial\":".to_string(),
        )],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json("mock", addr, &key, json!({}), json!({"m-read": {}}));
    let gw = start_gateway(vec![p], "m-read").await;
    let (status, _, body) = http_call(gw.addr, &json!({"model": "m-read", "messages": []}));
    assert_eq!(status, 503, "body={body}");
    let v = body_json(&body);
    assert_eq!(v["error"]["type"], "backend_unavailable");
    assert_eq!(mock.count("m-read"), 1);
}

// ---------------------------------------------------------------------------
// ⑬ cooldown：429 后 cooldown_until 写入（Retry-After: 1 → ≥0.5s）；
//    no_cooldown=true → 不写；无 Retry-After → min(delay*2, 60)
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn cooldown_written_and_capped() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "cool-m",
        vec![ScriptResp::status_body(
            429,
            r#"{"error":{"message":"slow down","type":"rate_limit"}}"#,
        )
        .with_retry_after("1")],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json(
        "mock",
        addr,
        &key,
        json!({"retry": {"max": 0}}),
        json!({"cool-m": {}}),
    );
    let gw = start_gateway(vec![p], "cool-m").await;
    let (status, _, _) = http_call(gw.addr, &json!({"model": "cool-m", "messages": []}));
    assert_eq!(status, 503);
    let now = olmr_gateway::retry::now_mono();
    let deadline = gw
        .state
        .policy_state
        .cooldown_until
        .lock()
        .unwrap()
        .get("cool-m")
        .copied()
        .expect("cooldown_until 应写入");
    let remain = deadline - now;
    assert!(remain >= 0.4 && remain <= 1.2, "remain={remain}");
    assert!(gw.state.limits.in_cooldown("cool-m"));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn cooldown_no_cooldown_skips_write() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "nc-m",
        vec![ScriptResp::status_body(
            429,
            r#"{"error":{"message":"slow down","type":"rate_limit"}}"#,
        )
        .with_retry_after("1")],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json(
        "mock",
        addr,
        &key,
        json!({"retry": {"max": 0, "no_cooldown": true}}),
        json!({"nc-m": {}}),
    );
    let gw = start_gateway(vec![p], "nc-m").await;
    let (status, _, _) = http_call(gw.addr, &json!({"model": "nc-m", "messages": []}));
    assert_eq!(status, 503);
    assert!(!gw
        .state
        .policy_state
        .cooldown_until
        .lock()
        .unwrap()
        .contains_key("nc-m"));
    assert!(!gw.state.limits.in_cooldown("nc-m"));
}

// ---------------------------------------------------------------------------
// ⑭ 本地桶：limits:{rpm:2} 三连发 → 第 3 个 429 neko.local_rate_limit；
//    两个 account 各自 2 次互不影响
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn local_bucket_rpm_limit_and_accounts() {
    let (addr, _mock) = start_mock().await;
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json(
        "mock",
        addr,
        &key,
        json!({"limits": {"rpm": 2}, "retry": {"max": 0}}),
        json!({"m": {}}),
    );
    let gw = start_gateway(vec![p], "m").await;
    for i in 0..2 {
        let (status, _, body) = http_call(gw.addr, &json!({"model": "m", "messages": []}));
        assert_eq!(status, 200, "call {i} body={body}");
    }
    let (status, headers, body) = http_call(gw.addr, &json!({"model": "m", "messages": []}));
    assert_eq!(status, 429, "body={body}");
    let v = body_json(&body);
    assert_eq!(v["error"]["type"], "neko.local_rate_limit");
    assert_eq!(v["error"]["neko"]["local_rate_limit"]["provider"], "m");
    assert!(headers.contains_key("retry-after"), "headers={headers:?}");
    assert!(v["error"]["neko"]["local_rate_limit"]["retry_after_s"].is_number());

    // 两个 account 各自 2 次互不影响（各自独立桶）。
    let (addr2, _mock2) = start_mock().await;
    let dir2 = temp_dir();
    let key2 = dir2.join("key.txt").to_string_lossy().to_string();
    let p2 = provider_json(
        "mock",
        addr2,
        &key2,
        json!({"limits": {"rpm": 2}, "retry": {"max": 0}}),
        json!({"m-a": {"account": "acct-a"}, "m-b": {"account": "acct-b"}}),
    );
    let gw2 = start_gateway(vec![p2], "m-a").await;
    for model in ["m-a", "m-b"] {
        for i in 0..2 {
            let (status, _, body) = http_call(gw2.addr, &json!({"model": model, "messages": []}));
            assert_eq!(status, 200, "{model} call {i} body={body}");
        }
    }
}

// ---------------------------------------------------------------------------
// ⑮ 流式 stream:true 的 429 重试后成功开流（content-type: text/event-stream）
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn stream_429_retry_then_open_sse() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "s-m",
        vec![
            ScriptResp::status_body(429, r#"{"error":{"message":"slow down"}}"#),
            ScriptResp::stream(),
        ],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json(
        "mock",
        addr,
        &key,
        json!({"retry": {"max": 1, "on": {"rate_limit": [{"kind": "retry", "wait_ms": 0}]}}}),
        json!({"s-m": {}}),
    );
    let gw = start_gateway(vec![p], "s-m").await;
    let (status, headers, body) = http_call(
        gw.addr,
        &json!({"model": "s-m", "stream": true, "messages": []}),
    );
    assert_eq!(status, 200, "body={body}");
    assert_eq!(mock.count("s-m"), 2);
    let ct = headers.get("content-type").cloned().unwrap_or_default();
    assert!(ct.contains("text/event-stream"), "content-type={ct}");
    assert!(body.contains("data:"), "body={body}");
    assert!(body.contains("[DONE]"), "body={body}");
}

// ---------------------------------------------------------------------------
// ⑯ 并发 concurrency:1 第二个请求本地 429
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn local_bucket_concurrency_second_429() {
    let (addr, mock) = start_mock().await;
    mock.set_plan("c-m", vec![ScriptResp::ok().with_delay_ms(500)]);
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json(
        "mock",
        addr,
        &key,
        json!({"limits": {"concurrency": 1}, "retry": {"max": 0}}),
        json!({"c-m": {}}),
    );
    let gw = start_gateway(vec![p], "c-m").await;
    let gw_addr = gw.addr;
    let first = tokio::task::spawn_blocking(move || {
        http_call(gw_addr, &json!({"model": "c-m", "messages": []}))
    });
    // 等首个请求进入假上游（已持租约）
    for _ in 0..200 {
        if mock.count("c-m") >= 1 {
            break;
        }
        tokio::time::sleep(Duration::from_millis(10)).await;
    }
    assert_eq!(mock.count("c-m"), 1);
    let (status2, _, body2) = http_call(gw.addr, &json!({"model": "c-m", "messages": []}));
    assert_eq!(status2, 429, "body2={body2}");
    let v2 = body_json(&body2);
    assert_eq!(v2["error"]["type"], "neko.local_rate_limit");
    assert_eq!(v2["error"]["neko"]["local_rate_limit"]["provider"], "c-m");
    let (status1, _, body1) = first.await.unwrap();
    assert_eq!(status1, 200, "body1={body1}");
}
