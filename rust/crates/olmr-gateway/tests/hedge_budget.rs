//! P1.4 T4：对冲（hedge）+ 自适应错峰 + 预算测试。
//! 覆盖计划 §T4 的 ①–⑬（≥10 个 `#[tokio::test]`）；假上游 + 裸 TCP 客户端，不依赖外网。

use axum::http::HeaderMap;
use olmr_gateway::hedge::{
    hedge_cfg, hedge_plan, hedge_post_json, recent_p50_ms,
};
use olmr_gateway::retry::{
    now_mono, plan_retry, retry_budget, AttemptItem, PolicyState,
};
use olmr_gateway::upstream::UpstreamError;
use olmr_gateway::{build_router, AppState};
use olmr_registry::RegistryStore;
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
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
    fn with_delay_ms(mut self, ms: u64) -> Self {
        self.delay_ms = ms;
        self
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
        "olmr-hedge-test-{}-{}-{}",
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
    let mut state = AppState::with_dirs(store, "NekoOLMR", dir.join("webui"), dir.join("outputs"));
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

fn approx(a: f64, b: f64) -> bool {
    (a - b).abs() < 1e-9
}

// ---------------------------------------------------------------------------
// ① hedge_plan 固定配置 {n:2,delay_ms:300} → (2, 0.3, 3)
// ---------------------------------------------------------------------------

#[tokio::test]
async fn hedge_plan_fixed_overhead() {
    let st = PolicyState::new();
    let cfg = json!({"retry": {"hedge": {"n": 2, "delay_ms": 300}}});
    let (n, delay, parallel) = hedge_plan(&cfg, &st);
    assert_eq!((n, parallel), (2, 3));
    assert!(approx(delay, 0.3), "delay={delay}");
    let (cn, cd) = hedge_cfg(&cfg);
    assert_eq!(cn, 2);
    assert!(approx(cd, 0.3));
}

// ---------------------------------------------------------------------------
// ② n<2 关闭（含非法/缺省）：hedge_cfg/hedge_plan → (0, 0.0)
// ---------------------------------------------------------------------------

#[tokio::test]
async fn hedge_disabled_when_n_lt_2() {
    let st = PolicyState::new();
    assert_eq!(hedge_cfg(&json!({})), (0, 0.0));
    assert_eq!(hedge_plan(&json!({}), &st), (0, 0.0, 3));
    let one = json!({"retry": {"hedge": {"n": 1, "delay_ms": 50}}});
    assert_eq!(hedge_cfg(&one), (0, 0.0));
    assert_eq!(hedge_plan(&one, &st), (0, 0.0, 3));
    let bad = json!({"retry": {"hedge": {"n": "x"}}});
    assert_eq!(hedge_cfg(&bad), (0, 0.0));
    assert_eq!(hedge_plan(&bad, &st), (0, 0.0, 3));
}

// ---------------------------------------------------------------------------
// ③ parallel 夹在 [2,6] 且 n=min(n,parallel)
// ---------------------------------------------------------------------------

#[tokio::test]
async fn hedge_parallel_clamped() {
    let st = PolicyState::new();
    // max_parallel=1 → clamp 下限 2；n=10 → n=2
    let low = json!({"retry": {"hedge": {"n": 10, "max_parallel": 1}}});
    assert_eq!(hedge_plan(&low, &st), (2, 0.0, 2));
    // max_parallel=99 → clamp 上限 6；n=10 → n=6
    let high = json!({"retry": {"hedge": {"n": 10, "max_parallel": 99}}});
    assert_eq!(hedge_plan(&high, &st), (6, 0.0, 6));
    // max_parallel=0/缺省 → 3；n=9 → n=3
    let def = json!({"retry": {"hedge": {"n": 9}}});
    assert_eq!(hedge_plan(&def, &st), (3, 0.0, 3));
    let zero = json!({"retry": {"hedge": {"n": 2, "max_parallel": 0}}});
    assert_eq!(hedge_plan(&zero, &st), (2, 0.0, 3));
}

// ---------------------------------------------------------------------------
// ④ adaptive 按近期 p50 算 delay：0.6*p50 夹在 [150,1200]
// ---------------------------------------------------------------------------

#[tokio::test]
async fn hedge_adaptive_uses_p50() {
    let st = PolicyState::new();
    {
        let mut ring = st.latency_ring.lock().unwrap();
        ring.push_back(1000.0);
        ring.push_back(2000.0);
        ring.push_back(3000.0);
    }
    assert!(approx(recent_p50_ms(&st, 40), 2000.0));
    let cfg = json!({"retry": {"hedge": {
        "n": 2, "adaptive": true,
        "min_delay_ms": 150, "max_delay_ms": 1200,
        "max_parallel": 3
    }}});
    // 0.6*2000=1200 → 夹到 hi=1200 → 1.2s
    let (n, delay, parallel) = hedge_plan(&cfg, &st);
    assert_eq!((n, parallel), (2, 3));
    assert!(approx(delay, 1.2), "delay={delay}");

    // 快样本：0.6*100=60 → 夹到 lo=150 → 0.15s
    let fast = PolicyState::new();
    fast.latency_ring.lock().unwrap().push_back(100.0);
    let (_, delay_fast, _) = hedge_plan(&cfg, &fast);
    assert!(approx(delay_fast, 0.15), "delay={delay_fast}");

    // 空样本：delay = min_delay_ms = 150 → 0.15s
    let empty = PolicyState::new();
    let (_, delay_empty, _) = hedge_plan(&cfg, &empty);
    assert!(approx(delay_empty, 0.15), "delay={delay_empty}");

    // 非 adaptive：固定 delay_ms 不受 p50 影响
    let fixed = json!({"retry": {"hedge": {"n": 2, "delay_ms": 300}}});
    assert!(approx(hedge_plan(&fixed, &st).1, 0.3));
}

// ---------------------------------------------------------------------------
// ⑤ adaptive 下 rate_limit_hits >= escalate_after → n=min(parallel,3)
// ---------------------------------------------------------------------------

#[tokio::test]
async fn hedge_adaptive_escalates_on_rate_limit() {
    let st = PolicyState::new();
    st.rate_limit_hits.store(2, Ordering::SeqCst);
    let cfg = json!({"retry": {"hedge": {"n": 2, "adaptive": true, "max_parallel": 3}}});
    let (n, _, parallel) = hedge_plan(&cfg, &st);
    assert_eq!((n, parallel), (3, 3));

    // escalate_after=5，hits=2 → 不提升
    let cfg5 = json!({"retry": {"hedge": {
        "n": 2, "adaptive": true, "max_parallel": 3, "escalate_after": 5
    }}});
    assert_eq!(hedge_plan(&cfg5, &st).0, 2);

    // 非 adaptive：即使 hits 很高也不提升
    let st3 = PolicyState::new();
    st3.rate_limit_hits.store(10, Ordering::SeqCst);
    let non_adaptive = json!({"retry": {"hedge": {"n": 2, "max_parallel": 3}}});
    assert_eq!(hedge_plan(&non_adaptive, &st3).0, 2);
}

// ---------------------------------------------------------------------------
// ⑥ retry_budget 缺省/解析（含非法值）
// ---------------------------------------------------------------------------

#[tokio::test]
async fn retry_budget_defaults_and_parsing() {
    let d = retry_budget(&json!({}));
    assert_eq!(d.max_wall_s, 0.0);
    assert_eq!((d.max_waves, d.max_parallel), (0, 3));

    let c = retry_budget(&json!({"retry": {"budget": {
        "max_wall_s": 30, "max_waves": 5, "max_parallel": 2
    }}}));
    assert_eq!(c.max_wall_s, 30.0);
    assert_eq!((c.max_waves, c.max_parallel), (5, 2));

    let bad = retry_budget(&json!({"retry": {"budget": {
        "max_wall_s": "x", "max_waves": -3, "max_parallel": 99
    }}}));
    assert_eq!(bad.max_wall_s, 0.0);
    assert_eq!((bad.max_waves, bad.max_parallel), (0, 99));

    // 小数秒预算（支撑亚秒级墙钟测试/配置）
    let frac = retry_budget(&json!({"retry": {"budget": {"max_wall_s": 0.1}}}));
    assert!(approx(frac.max_wall_s, 0.1), "wall={}", frac.max_wall_s);
}

// ---------------------------------------------------------------------------
// ⑦ plan_retry waves/wall exhausted + hedge 计划产出
// ---------------------------------------------------------------------------

#[tokio::test]
async fn plan_retry_waves_and_wall_exhaustion() {
    let st = PolicyState::new();
    let cfg = json!({"retry": {"max": 5, "budget": {"max_waves": 2, "max_wall_s": 5}}});
    let mut waves = 1u32;
    let (_, w, _, exhausted, _, _) = plan_retry(&cfg, &st, &mut waves, now_mono() - 0.01, true);
    assert_eq!(w, 2);
    assert!(!exhausted);
    let (_, w2, _, exhausted2, _, _) = plan_retry(&cfg, &st, &mut waves, now_mono() - 0.01, true);
    assert_eq!(w2, 3);
    assert!(exhausted2, "waves 超过 max_waves 应 exhausted");

    // 墙钟耗尽
    let wall_cfg = json!({"retry": {"budget": {"max_wall_s": 1}}});
    let mut w3 = 0u32;
    let (_, _, wall_s, exh3, _, _) =
        plan_retry(&wall_cfg, &st, &mut w3, now_mono() - 10.0, true);
    assert!(exh3);
    assert!(wall_s > 1.0);

    // hedge 计划：(n=4,delay=50) 被 parallel 缺省 3 截断 → hn=3, hdelay=0.05
    let hcfg = json!({"retry": {"hedge": {"n": 4, "delay_ms": 50}}});
    let mut w4 = 0u32;
    let (_, _, _, exh4, hn, hdelay) =
        plan_retry(&hcfg, &st, &mut w4, now_mono(), true);
    assert!(!exh4);
    assert_eq!(hn, 3);
    assert!(approx(hdelay, 0.05), "hdelay={hdelay}");
}

// ---------------------------------------------------------------------------
// ⑧ hedge=false → hn=0
// ---------------------------------------------------------------------------

#[tokio::test]
async fn plan_retry_hedge_false_returns_zero() {
    let st = PolicyState::new();
    let cfg = json!({"retry": {"hedge": {"n": 3, "delay_ms": 50}}});
    let mut w = 0u32;
    let (_, _, _, _, hn, hdelay) = plan_retry(&cfg, &st, &mut w, now_mono(), false);
    assert_eq!((hn, hdelay), (0, 0.0));
    let mut w2 = 0u32;
    let (_, _, _, _, hn2, hdelay2) = plan_retry(&cfg, &st, &mut w2, now_mono(), true);
    assert_eq!(hn2, 3);
    assert!(approx(hdelay2, 0.05));
}

// ---------------------------------------------------------------------------
// ⑨ 预算耗尽 → 503 neko.retry_budget_exhausted 信封（waves 打死）
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn budget_exhausted_503_envelope() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "m",
        vec![ScriptResp::status_body(429, r#"{"error":{"message":"slow down"}}"#)],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json(
        "mock",
        addr,
        &key,
        json!({"retry": {
            "max": -1,
            "on": {"rate_limit": [{"kind": "retry", "wait_ms": 0}]},
            "budget": {"max_waves": 2, "max_wall_s": 0}
        }}),
        json!({"m": {}}),
    );
    let gw = start_gateway(vec![p], "m").await;
    let (status, headers, body) = http_call(gw.addr, &json!({"model": "m", "messages": []}));
    assert_eq!(status, 503, "body={body}");
    assert_eq!(headers.get("retry-after").map(|s| s.as_str()), Some("2"));
    let j = body_json(&body);
    assert_eq!(j["error"]["type"], json!("neko.retry_budget_exhausted"));
    assert_eq!(j["error"]["neko"]["provider"], json!("m"));
    assert_eq!(j["error"]["neko"]["upstream_model"], json!("m"));
    assert_eq!(j["error"]["neko"]["waves"], json!(3));
    assert_eq!(j["error"]["neko"]["class"], json!("rate_limit"));
    assert!(j["error"]["neko"]["max_wall_s"].is_null(), "预算 0 → null");
    assert!(j["error"]["neko"]["attempts"].as_u64().unwrap_or(0) >= 3);
    assert!(j["error"]["neko"]["wall_s"].is_number());
    let msg = j["error"]["message"].as_str().unwrap_or("");
    assert!(msg.contains("重试预算耗尽（"), "message={msg}");
    assert_eq!(mock.count("m"), 3, "预算耗尽前应尝试 3 波");
    assert_eq!(
        gw.state
            .policy_state
            .hedge_launches
            .load(Ordering::SeqCst),
        0,
        "无 hedge 配置不应发射对冲"
    );
}

// ---------------------------------------------------------------------------
// ⑩ 非流式 hedge：首路 500（慢）/ 替补 200 → 200 且 launched>=2
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn hedge_non_stream_backup_wins() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "h-m",
        vec![
            // 第一波单路尝试：立即 500 → 策略裁决 retry
            ScriptResp::status_body(500, r#"{"error":{"message":"boom"}}"#),
            // hedge 发射 1：慢 500
            ScriptResp::status_body(500, r#"{"error":{"message":"slow boom"}}"#).with_delay_ms(300),
            // hedge 发射 2：立即 200（胜出）
            ScriptResp::ok(),
        ],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json(
        "mock",
        addr,
        &key,
        json!({"retry": {
            "max": 5,
            "on": {"server": [{"kind": "retry", "wait_ms": 0}]},
            "hedge": {"n": 2, "delay_ms": 10}
        }}),
        json!({"h-m": {}}),
    );
    let gw = start_gateway(vec![p], "h-m").await;
    let (status, _, body) = http_call(gw.addr, &json!({"model": "h-m", "messages": []}));
    assert_eq!(status, 200, "body={body}");
    assert!(body.contains("chatcmpl-test"), "body={body}");
    assert_eq!(mock.count("h-m"), 3, "1 次单路 + 2 次对冲");
    let launches = gw.state.policy_state.hedge_launches.load(Ordering::SeqCst);
    let wins = gw.state.policy_state.hedge_wins.load(Ordering::SeqCst);
    assert!(launches >= 2, "launches={launches}");
    assert_eq!(wins, 1, "wins={wins}");
}

// ---------------------------------------------------------------------------
// ⑪ 发射上限 max_launches=1 → 只发 1 路
// ---------------------------------------------------------------------------

#[tokio::test]
async fn hedge_max_launches_caps_launches() {
    let calls = Arc::new(AtomicUsize::new(0));
    let c2 = calls.clone();
    let launch = move || {
        let c = c2.clone();
        async move {
            c.fetch_add(1, Ordering::SeqCst);
            Err::<AttemptItem<String>, UpstreamError>(UpstreamError::Status {
                status: 500,
                body: vec![],
                headers: HeaderMap::new(),
            })
        }
    };
    let (winner, launched) = hedge_post_json::<String, _, _>(launch, 2, 0.0, 0.0, 1).await;
    assert!(winner.is_none(), "全败应无胜出");
    assert_eq!(launched, 1, "max_launches=1 只发 1 路");
    assert_eq!(calls.load(Ordering::SeqCst), 1);
}

// ---------------------------------------------------------------------------
// ⑫ 流式 hedge：首路慢 500 / 替补 2xx SSE → 200 SSE
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn hedge_stream_backup_wins() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "h-s",
        vec![
            ScriptResp::status_body(500, r#"{"error":{"message":"boom"}}"#),
            ScriptResp::status_body(500, r#"{"error":{"message":"slow boom"}}"#).with_delay_ms(300),
            ScriptResp::stream(),
        ],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json(
        "mock",
        addr,
        &key,
        json!({"retry": {
            "max": 5,
            "on": {"server": [{"kind": "retry", "wait_ms": 0}]},
            "hedge": {"n": 2, "delay_ms": 10}
        }}),
        json!({"h-s": {}}),
    );
    let gw = start_gateway(vec![p], "h-s").await;
    let (status, headers, body) = http_call(
        gw.addr,
        &json!({"model": "h-s", "stream": true, "messages": []}),
    );
    assert_eq!(status, 200, "body={body}");
    assert_eq!(mock.count("h-s"), 3, "1 次单路 + 2 次对冲");
    let ct = headers.get("content-type").cloned().unwrap_or_default();
    assert!(ct.contains("text/event-stream"), "content-type={ct}");
    assert!(body.contains("data:"), "body={body}");
    assert!(body.contains("[DONE]"), "body={body}");
    let launches = gw.state.policy_state.hedge_launches.load(Ordering::SeqCst);
    let wins = gw.state.policy_state.hedge_wins.load(Ordering::SeqCst);
    assert!(launches >= 2, "launches={launches}");
    assert_eq!(wins, 1, "wins={wins}");
}

// ---------------------------------------------------------------------------
// ⑬ max_wall_s=0.1 且上游 0.5s 慢 → 预算耗尽 503
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn max_wall_s_exhausted_on_slow_upstream() {
    let (addr, mock) = start_mock().await;
    mock.set_plan(
        "h-w",
        vec![ScriptResp::status_body(500, r#"{"error":{"message":"boom"}}"#).with_delay_ms(500)],
    );
    let dir = temp_dir();
    let key = dir.join("key.txt").to_string_lossy().to_string();
    let p = provider_json(
        "mock",
        addr,
        &key,
        json!({"retry": {
            "max": 5,
            "on": {"server": [{"kind": "retry", "wait_ms": 0}]},
            "budget": {"max_wall_s": 0.1}
        }}),
        json!({"h-w": {}}),
    );
    let gw = start_gateway(vec![p], "h-w").await;
    let (status, headers, body) = http_call(gw.addr, &json!({"model": "h-w", "messages": []}));
    assert_eq!(status, 503, "body={body}");
    assert_eq!(headers.get("retry-after").map(|s| s.as_str()), Some("2"));
    let j = body_json(&body);
    assert_eq!(j["error"]["type"], json!("neko.retry_budget_exhausted"));
    assert_eq!(j["error"]["neko"]["provider"], json!("h-w"));
    assert_eq!(j["error"]["neko"]["upstream_model"], json!("h-w"));
    assert_eq!(j["error"]["neko"]["max_wall_s"], json!(0.1));
    let wall = j["error"]["neko"]["wall_s"].as_f64().unwrap_or(0.0);
    assert!(wall > 0.1, "wall_s={wall}");
    assert_eq!(mock.count("h-w"), 1, "墙钟耗尽后不应再发请求");
}
