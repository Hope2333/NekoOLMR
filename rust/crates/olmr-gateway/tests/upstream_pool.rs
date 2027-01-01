//! upstream 池 / 路由 / 鉴权 / 代理兜底集成测试（P1.2 T2）。
//!
//! 全部用进程内 tokio `TcpListener` 假上游 + 假 HTTP 代理，不依赖外部网络。

use olmr_gateway::proxy::{BypassCounter, ProxyConfigError, ProxyPlan};
use olmr_gateway::upstream::{
    auth_header, base_url, open_stream, parse_pool_limits, parse_upstream_timeout, pool_limits,
    post_json, resolve_route, upstream_timeout_s, with_proxy_fallback, ClientEntry, RouteError,
    UpstreamError, UpstreamPool,
};
use olmr_registry::Registry;
use serde_json::{json, Value};
use std::net::SocketAddr;
use std::path::PathBuf;
use std::pin::Pin;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};

static SEQ: AtomicUsize = AtomicUsize::new(0);
/// 串行化会改写进程 env 的用例（`entry_for` 读取 env 上限）。
static ENV_LOCK: Mutex<()> = Mutex::new(());

fn temp_dir(tag: &str) -> PathBuf {
    let seq = SEQ.fetch_add(1, Ordering::SeqCst);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!(
        "olmr-upstream-test-{}-{}-{}-{}",
        tag,
        std::process::id(),
        seq,
        nanos
    ));
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

struct TempDir(PathBuf);

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

struct Fixture {
    _dir: TempDir,
    path: PathBuf,
}

impl Fixture {
    fn new(tag: &str, doc: &Value) -> Self {
        let dir = temp_dir(tag);
        let path = dir.join("registry.json");
        std::fs::write(&path, serde_json::to_string_pretty(doc).unwrap()).unwrap();
        Self {
            _dir: TempDir(dir),
            path,
        }
    }

    fn reg(&self) -> Registry {
        Registry::load(&self.path).expect("registry 加载成功")
    }
}

fn sample_registry() -> Value {
    json!({
        "default": "conf-ok",
        "models": {
            "local-a": {"backend": "local", "ctx": 4096},
            "conf-ok": {
                "backend": "online",
                "base_url": "http://127.0.0.1:9999/f/auto",
                "key_path": "/tmp/olmr-missing-key",
                "upstream_model": "real-model"
            },
            "conf-plain": {
                "backend": "online",
                "base_url": "http://127.0.0.1:9999/f2/",
                "key_path": "/tmp/olmr-missing-key"
            },
            "aliased": {
                "backend": "online",
                "base_url": "http://alias.example/v1",
                "aliases": [{"id": "Alias-1", "name": "Alias One"}],
                "upstream_model": "real-aliased"
            },
            "prefixed": {
                "backend": "online",
                "base_url": "http://prefix.example",
                "model_prefix": ["Ext-"]
            }
        }
    })
}

// ---------------------------------------------------------------------------
// 假上游 HTTP 服务器（tokio，进程内，不依赖外部网络）
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Default)]
struct FakeRequest {
    request_line: String,
    headers: Vec<(String, String)>,
    body: Vec<u8>,
}

impl FakeRequest {
    fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case(name))
            .map(|(_, v)| v.as_str())
    }

    fn body_json(&self) -> Value {
        serde_json::from_slice(&self.body).unwrap_or(Value::Null)
    }
}

struct Reply {
    status: u16,
    body: Vec<u8>,
    content_type: &'static str,
}

impl Reply {
    fn json(status: u16, body: &Value) -> Self {
        Self {
            status,
            body: serde_json::to_vec(body).unwrap(),
            content_type: "application/json",
        }
    }
}

type HandlerFuture = Pin<Box<dyn std::future::Future<Output = Option<Reply>> + Send>>;
type Handler = Arc<dyn Fn(FakeRequest) -> HandlerFuture + Send + Sync>;

async fn serve_conn(mut stream: TcpStream, handler: Handler) -> std::io::Result<()> {
    let mut buf: Vec<u8> = Vec::with_capacity(1024);
    let head_end = loop {
        let mut chunk = [0u8; 1024];
        let n = stream.read(&mut chunk).await?;
        if n == 0 {
            return Ok(());
        }
        buf.extend_from_slice(&chunk[..n]);
        if let Some(pos) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
            break pos;
        }
    };
    let head = String::from_utf8_lossy(&buf[..head_end]).to_string();
    let mut lines = head.split("\r\n");
    let request_line = lines.next().unwrap_or("").to_string();
    let mut headers = Vec::new();
    for line in lines {
        if let Some((k, v)) = line.split_once(':') {
            headers.push((k.trim().to_string(), v.trim().to_string()));
        }
    }
    let content_length: usize = headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("content-length"))
        .and_then(|(_, v)| v.parse().ok())
        .unwrap_or(0);
    let mut body = buf[head_end + 4..].to_vec();
    while body.len() < content_length {
        let mut chunk = [0u8; 1024];
        let n = stream.read(&mut chunk).await?;
        if n == 0 {
            break;
        }
        body.extend_from_slice(&chunk[..n]);
    }
    body.truncate(content_length);
    let req = FakeRequest {
        request_line,
        headers,
        body,
    };
    if let Some(reply) = handler(req).await {
        let reason = match reply.status {
            200 => "OK",
            401 => "Unauthorized",
            429 => "Too Many Requests",
            500 => "Internal Server Error",
            _ => "Status",
        };
        let head = format!(
            "HTTP/1.1 {} {}\r\nContent-Type: {}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
            reply.status,
            reason,
            reply.content_type,
            reply.body.len()
        );
        stream.write_all(head.as_bytes()).await?;
        stream.write_all(&reply.body).await?;
        stream.flush().await?;
    }
    Ok(())
}

async fn spawn_fake<F>(handler: F) -> SocketAddr
where
    F: Fn(FakeRequest) -> HandlerFuture + Send + Sync + 'static,
{
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let handler: Handler = Arc::new(handler);
    tokio::spawn(async move {
        loop {
            let Ok((stream, _)) = listener.accept().await else {
                break;
            };
            let h = handler.clone();
            tokio::spawn(async move {
                let _ = serve_conn(stream, h).await;
            });
        }
    });
    addr
}

fn ok_handler() -> impl Fn(FakeRequest) -> HandlerFuture + Send + Sync + 'static {
    |_req| Box::pin(async { Some(Reply::json(200, &json!({"ok": true}))) })
}

struct EnvRestore {
    conn: Option<String>,
    keep: Option<String>,
    timeout: Option<String>,
}

impl EnvRestore {
    fn capture() -> Self {
        Self {
            conn: std::env::var("NEKO_UPSTREAM_MAX_CONNECTIONS").ok(),
            keep: std::env::var("NEKO_UPSTREAM_MAX_KEEPALIVE").ok(),
            timeout: std::env::var("NEKO_UPSTREAM_TIMEOUT").ok(),
        }
    }

    fn restore(self) {
        for (key, val) in [
            ("NEKO_UPSTREAM_MAX_CONNECTIONS", self.conn),
            ("NEKO_UPSTREAM_MAX_KEEPALIVE", self.keep),
            ("NEKO_UPSTREAM_TIMEOUT", self.timeout),
        ] {
            match val {
                Some(v) => std::env::set_var(key, v),
                None => std::env::remove_var(key),
            }
        }
    }
}

fn direct_plan() -> ProxyPlan {
    ProxyPlan {
        mode: "direct".to_string(),
        proxy: None,
        fallback_proxy: None,
    }
}

// ---------------------------------------------------------------------------
// ①–⑤ 路由 / upstream_model
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn resolve_route_exact_and_upstream_model_override() {
    let fx = Fixture::new("route-exact", &sample_registry());
    let reg = fx.reg();

    let r = resolve_route(&reg, "conf-ok").expect("精确命中");
    assert_eq!(r.name, "conf-ok");
    assert_eq!(r.upstream, "real-model", "命中注册模型时用 upstream_model");
    assert_eq!(base_url(&r.cfg), "http://127.0.0.1:9999/f/auto");

    // 无 upstream_model → upstream = raw_model
    let r = resolve_route(&reg, "conf-plain").expect("精确命中");
    assert_eq!(r.name, "conf-plain");
    assert_eq!(r.upstream, "conf-plain");
    assert_eq!(base_url(&r.cfg), "http://127.0.0.1:9999/f2", "base_url 去除尾部 /");

    // 首尾空白按 Python resolve 的 strip 处理
    let r = resolve_route(&reg, "  conf-ok  ").expect("trim 后命中");
    assert_eq!(r.name, "conf-ok");
    assert_eq!(r.upstream, "real-model");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn resolve_route_alias_is_case_insensitive() {
    let fx = Fixture::new("route-alias", &sample_registry());
    let reg = fx.reg();

    let r = resolve_route(&reg, "alias-1").expect("cfg 别名大小写不敏感命中");
    assert_eq!(r.name, "aliased");
    assert_eq!(r.upstream, "real-aliased");

    let r = resolve_route(&reg, "ALIAS-1").expect("大写别名命中");
    assert_eq!(r.name, "aliased");
    assert_eq!(r.upstream, "real-aliased");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn resolve_route_model_prefix_and_unknown_fallback() {
    let fx = Fixture::new("route-prefix", &sample_registry());
    let reg = fx.reg();

    // model_prefix 小写前缀匹配；upstream = raw_model
    let r = resolve_route(&reg, "EXT-chat-2").expect("前缀命中");
    assert_eq!(r.name, "prefixed");
    assert_eq!(r.upstream, "EXT-chat-2");

    // 未知模型 → 首个 online 模型（跳过排在前面的 local-a）；upstream = raw_model
    let r = resolve_route(&reg, "mystery-model").expect("online 兜底");
    assert_eq!(r.name, "conf-ok");
    assert_eq!(r.upstream, "mystery-model");

    // 非 online 模型的 model_prefix 不参与前缀匹配
    let doc = json!({
        "default": "local-a",
        "models": {
            "local-a": {"backend": "local", "model_prefix": ["Local-"]},
            "online-b": {"backend": "online", "base_url": "http://b.example"}
        }
    });
    let fx = Fixture::new("route-prefix-local", &doc);
    let reg = fx.reg();
    let r = resolve_route(&reg, "Local-x").expect("local 前缀忽略 → online 兜底");
    assert_eq!(r.name, "online-b");
    assert_eq!(r.upstream, "Local-x");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn resolve_route_empty_model_uses_default() {
    let fx = Fixture::new("route-default", &sample_registry());
    let reg = fx.reg();

    let r = resolve_route(&reg, "").expect("空模型 → default");
    assert_eq!(r.name, "conf-ok");
    assert_eq!(r.upstream, "real-model");

    // default 模型无 upstream_model → upstream = raw_model（空串）
    let doc = json!({
        "default": "plain",
        "models": {
            "plain": {"backend": "online", "base_url": "http://p.example"}
        }
    });
    let fx = Fixture::new("route-default-plain", &doc);
    let reg = fx.reg();
    let r = resolve_route(&reg, "").expect("空模型 → default");
    assert_eq!(r.name, "plain");
    assert_eq!(r.upstream, "");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn resolve_route_without_online_backend_is_error() {
    let doc = json!({
        "default": "local-a",
        "models": {
            "local-a": {"backend": "local", "ctx": 4096}
        }
    });
    let fx = Fixture::new("route-no-online", &doc);
    let reg = fx.reg();
    let err = resolve_route(&reg, "zxq").expect_err("无 online 模型应报错");
    assert_eq!(err, RouteError::NoOnlineBackend);
    assert!(!err.to_string().is_empty());
}

// ---------------------------------------------------------------------------
// ⑥ 鉴权
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn auth_header_reads_key_path_with_accounts_fallback() {
    let dir = temp_dir("auth");
    let key_path = dir.join("key.txt");
    std::fs::write(&key_path, "  sk-conf-dummy \n").unwrap();
    let empty_path = dir.join("empty.txt");
    std::fs::write(&empty_path, "  \n\t").unwrap();
    let second_path = dir.join("second.txt");
    std::fs::write(&second_path, "sk-second\n").unwrap();

    // 单 key_path
    let cfg = json!({"backend": "online", "key_path": key_path.to_string_lossy()});
    assert_eq!(auth_header(&cfg).as_deref(), Some("Bearer sk-conf-dummy"));

    // 无 key → None
    let cfg = json!({"backend": "online"});
    assert_eq!(auth_header(&cfg), None);
    let cfg = json!({
        "backend": "online",
        "key_path": dir.join("missing-a").to_string_lossy()
    });
    assert_eq!(auth_header(&cfg), None);

    // 分号/逗号多路径：跳过不可读与空白文件，取第一个可读非空
    let multi = format!(
        "{};{};{}",
        dir.join("missing-b").display(),
        empty_path.display(),
        key_path.display()
    );
    let cfg = json!({"backend": "online", "key_path": multi});
    assert_eq!(auth_header(&cfg).as_deref(), Some("Bearer sk-conf-dummy"));
    let comma_multi = format!("{},{}", empty_path.display(), second_path.display());
    let cfg = json!({"backend": "online", "key_path": comma_multi});
    assert_eq!(auth_header(&cfg).as_deref(), Some("Bearer sk-second"));

    // key_path 缺失/不可读 → accounts 列表首个可读
    let cfg = json!({
        "backend": "online",
        "key_path": dir.join("missing-c").to_string_lossy(),
        "accounts": [
            {"key_path": dir.join("missing-d").to_string_lossy()},
            {"key_path": key_path.to_string_lossy()},
            {"key_path": second_path.to_string_lossy()}
        ]
    });
    assert_eq!(auth_header(&cfg).as_deref(), Some("Bearer sk-conf-dummy"));

    // 只有空白 key 文件 → None
    let cfg = json!({"backend": "online", "key_path": empty_path.to_string_lossy()});
    assert_eq!(auth_header(&cfg), None);

    let _ = std::fs::remove_dir_all(&dir);
}

// ---------------------------------------------------------------------------
// ⑦ 池复用
// ---------------------------------------------------------------------------

#[tokio::test]
async fn pool_reuses_client_by_key_and_separates_stream_proxy_timeout() {
    let pool = UpstreamPool::new();
    let direct = direct_plan();

    let a1 = pool.entry_for(&direct, 1800.0, false).unwrap();
    let a2 = pool.entry_for(&direct, 1800.0, false).unwrap();
    assert!(Arc::ptr_eq(&a1, &a2), "同 key 应复用同一池条目");

    let stream_entry = pool.entry_for(&direct, 1800.0, true).unwrap();
    assert!(!Arc::ptr_eq(&a1, &stream_entry), "stream 应独立池条目");

    let proxied = ProxyPlan {
        mode: "inherit".to_string(),
        proxy: Some("http://127.0.0.1:7890".to_string()),
        fallback_proxy: None,
    };
    let b = pool.entry_for(&proxied, 1800.0, false).unwrap();
    assert!(!Arc::ptr_eq(&a1, &b), "不同 proxy 应独立池条目");

    let short = pool.entry_for(&direct, 2.0, false).unwrap();
    assert!(!Arc::ptr_eq(&a1, &short), "不同 timeout 应独立池条目");

    // 非法代理 URL → ProxyConfigError（文案沿用 proxy_mode=always 前缀）
    let bad = ProxyPlan {
        mode: "always".to_string(),
        proxy: Some("not a proxy url".to_string()),
        fallback_proxy: None,
    };
    let err: ProxyConfigError = pool.entry_for(&bad, 1800.0, false).unwrap_err();
    assert!(err.0.starts_with("proxy_mode=always："), "err={}", err.0);
}

// ---------------------------------------------------------------------------
// ⑧ 上限/超时解析与环境变量
// ---------------------------------------------------------------------------

#[tokio::test]
async fn parse_pool_limits_and_timeout_values() {
    // timeout
    assert_eq!(parse_upstream_timeout(None), 1800.0);
    assert_eq!(parse_upstream_timeout(Some("")), 1800.0);
    assert_eq!(parse_upstream_timeout(Some("abc")), 1800.0);
    assert_eq!(parse_upstream_timeout(Some("-1")), 1800.0);
    assert_eq!(parse_upstream_timeout(Some("inf")), 1800.0);
    assert_eq!(parse_upstream_timeout(Some("2")), 2.0);
    assert!((parse_upstream_timeout(Some(" 0.3 ")) - 0.3).abs() < 1e-12);

    // limits：缺省 (16, 8)；max(2, v)；keepalive = max(1, min(max_conn, v))
    assert_eq!(parse_pool_limits(None, None), (16, 8));
    assert_eq!(parse_pool_limits(Some(""), Some("")), (16, 8));
    assert_eq!(parse_pool_limits(Some("abc"), Some("zzz")), (16, 8));
    assert_eq!(parse_pool_limits(Some("2"), None), (2, 2));
    assert_eq!(parse_pool_limits(Some("30"), None), (30, 8));
    assert_eq!(parse_pool_limits(Some("0"), None), (2, 2));
    assert_eq!(parse_pool_limits(Some("10"), Some("0")), (10, 1));
    assert_eq!(parse_pool_limits(Some("10"), Some("50")), (10, 10));
}

#[tokio::test]
async fn env_limits_and_timeout_are_read() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let restore = EnvRestore::capture();

    // 显式设置 env → 被读取
    std::env::set_var("NEKO_UPSTREAM_MAX_CONNECTIONS", "3");
    std::env::set_var("NEKO_UPSTREAM_MAX_KEEPALIVE", "9");
    std::env::set_var("NEKO_UPSTREAM_TIMEOUT", "0.3");
    assert_eq!(pool_limits(), (3, 3));
    assert!((upstream_timeout_s() - 0.3).abs() < 1e-12);

    // 缺省值（干净 env 下）
    std::env::remove_var("NEKO_UPSTREAM_MAX_CONNECTIONS");
    std::env::remove_var("NEKO_UPSTREAM_MAX_KEEPALIVE");
    std::env::remove_var("NEKO_UPSTREAM_TIMEOUT");
    assert_eq!(pool_limits(), (16, 8));
    assert_eq!(upstream_timeout_s(), 1800.0);

    restore.restore();
}

// ---------------------------------------------------------------------------
// ⑨ 并发上限（假上游观测峰值在途连接 ≤ 2）
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn concurrency_limit_caps_inflight_requests() {
    let active = Arc::new(AtomicUsize::new(0));
    let peak = Arc::new(AtomicUsize::new(0));
    let active_h = active.clone();
    let peak_h = peak.clone();
    let addr = spawn_fake(move |_req| {
        let active = active_h.clone();
        let peak = peak_h.clone();
        Box::pin(async move {
            let cur = active.fetch_add(1, Ordering::SeqCst) + 1;
            peak.fetch_max(cur, Ordering::SeqCst);
            tokio::time::sleep(Duration::from_millis(150)).await;
            active.fetch_sub(1, Ordering::SeqCst);
            Some(Reply::json(200, &json!({"ok": true})))
        })
    })
    .await;

    // 用 env 注入上限 2 建池条目（建完后立即恢复 env，避免污染其他用例）
    let entry = {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let restore = EnvRestore::capture();
        std::env::set_var("NEKO_UPSTREAM_MAX_CONNECTIONS", "2");
        std::env::set_var("NEKO_UPSTREAM_MAX_KEEPALIVE", "8");
        let pool = UpstreamPool::new();
        let e = pool.entry_for(&direct_plan(), 30.0, false).unwrap();
        restore.restore();
        e
    };

    let url = format!("http://{addr}/v1/chat/completions");
    let mut tasks = Vec::new();
    for _ in 0..4 {
        let entry = entry.clone();
        let url = url.clone();
        tasks.push(tokio::spawn(async move {
            post_json(&entry, &url, &json!({"model": "m"}), &[], 30.0).await
        }));
    }
    for t in tasks {
        let resp = t.await.unwrap().expect("请求应成功");
        assert_eq!(resp.status, 200);
        assert_eq!(String::from_utf8_lossy(&resp.body), "{\"ok\":true}");
    }
    let peak = peak.load(Ordering::SeqCst);
    assert_eq!(peak, 2, "4 路并发经 2 许可上限应排队摊平，峰值=2（实际 {peak}）");
}

// ---------------------------------------------------------------------------
// ⑩ 读超时 → Read；⑪ 连接拒绝 → Connect
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn read_timeout_after_accept_is_read_not_connect() {
    // 假上游 accept 并读完请求后挂起，不回响应头
    let addr = spawn_fake(|_req| {
        Box::pin(async {
            tokio::time::sleep(Duration::from_secs(30)).await;
            None
        })
    })
    .await;

    let pool = UpstreamPool::new();
    let entry = pool.entry_for(&direct_plan(), 0.3, false).unwrap();
    let url = format!("http://{addr}/v1/chat/completions");
    let started = Instant::now();
    let err = post_json(&entry, &url, &json!({"model": "m"}), &[], 0.3)
        .await
        .expect_err("应读超时");
    let elapsed = started.elapsed();
    match &err {
        UpstreamError::Read { detail } => {
            assert!(detail.starts_with("ReadTimeout"), "detail={detail}");
        }
        other => panic!("挂起后超时应为 Read，实际 {other:?}"),
    }
    assert!(
        elapsed < Duration::from_secs(5),
        "不应等到 connect 10s 超时：{elapsed:?}"
    );
    assert!(elapsed >= Duration::from_millis(200), "elapsed={elapsed:?}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn connect_refused_is_connect_error() {
    let pool = UpstreamPool::new();
    let entry = pool.entry_for(&direct_plan(), 5.0, false).unwrap();
    let err = post_json(
        &entry,
        "http://127.0.0.1:1/v1/chat/completions",
        &json!({"model": "m"}),
        &[],
        5.0,
    )
    .await
    .expect_err("连接拒绝应失败");
    match &err {
        UpstreamError::Connect { detail } => {
            assert!(
                detail.starts_with("ConnectError") || detail.starts_with("ConnectTimeout"),
                "detail={detail}"
            );
        }
        other => panic!("连接拒绝应为 Connect，实际 {other:?}"),
    }
}

// ---------------------------------------------------------------------------
// ⑫ on_error 代理兜底
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn on_error_retries_via_proxy_once_and_counts() {
    let seen: Arc<Mutex<Vec<FakeRequest>>> = Arc::new(Mutex::new(Vec::new()));
    let seen_h = seen.clone();
    let proxy_addr = spawn_fake(move |req| {
        seen_h.lock().unwrap().push(req);
        Box::pin(async { Some(Reply::json(200, &json!({"via": "proxy"}))) })
    })
    .await;

    let pool = UpstreamPool::new();
    let bypass = BypassCounter::new();
    let plan = ProxyPlan {
        mode: "on_error".to_string(),
        proxy: None,
        fallback_proxy: Some(format!("http://{proxy_addr}")),
    };
    let url = "http://127.0.0.1:1/v1/chat/completions".to_string();
    let resp = with_proxy_fallback(
        &pool,
        &plan,
        &bypass,
        "conf-ok",
        5.0,
        false,
        |entry: Arc<ClientEntry>| {
            let url = url.clone();
            async move {
                post_json(
                    &entry,
                    &url,
                    &json!({"model": "real-model"}),
                    &[(
                        "Authorization".to_string(),
                        "Bearer sk-conf-dummy".to_string(),
                    )],
                    5.0,
                )
                .await
            }
        },
    )
    .await
    .expect("直连拒绝后应经代理成功");

    assert_eq!(resp.status, 200);
    assert!(String::from_utf8_lossy(&resp.body).contains("\"via\":\"proxy\""));
    assert_eq!(bypass.snapshot().get("conf-ok"), Some(&1));

    let reqs = seen.lock().unwrap();
    assert_eq!(reqs.len(), 1, "仅代理重试一次");
    let r = &reqs[0];
    assert!(
        r.request_line
            .starts_with("POST http://127.0.0.1:1/v1/chat/completions "),
        "request_line={}",
        r.request_line
    );
    assert_eq!(r.header("authorization"), Some("Bearer sk-conf-dummy"));
    assert_eq!(
        r.body_json().get("model").and_then(|v| v.as_str()),
        Some("real-model")
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn on_error_both_fail_returns_original_direct_error() {
    let pool = UpstreamPool::new();
    let bypass = BypassCounter::new();
    let plan = ProxyPlan {
        mode: "on_error".to_string(),
        proxy: None,
        // 代理端口也拒绝连接
        fallback_proxy: Some("http://127.0.0.1:2".to_string()),
    };
    let url = "http://127.0.0.1:1/v1/chat/completions".to_string();
    let err = with_proxy_fallback(
        &pool,
        &plan,
        &bypass,
        "conf-ok",
        5.0,
        false,
        |entry: Arc<ClientEntry>| {
            let url = url.clone();
            async move { post_json(&entry, &url, &json!({"model": "m"}), &[], 5.0).await }
        },
    )
    .await
    .expect_err("两者皆失败");
    match &err {
        UpstreamError::Connect { detail } => {
            assert!(
                detail.contains("127.0.0.1:1"),
                "重试失败应归因原直连错误（含 127.0.0.1:1），实际 detail={detail}"
            );
        }
        other => panic!("应为原直连 Connect，实际 {other:?}"),
    }
    assert_eq!(bypass.snapshot().get("conf-ok"), Some(&1));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn read_timeout_is_not_retried_in_on_error() {
    // 直连假上游挂起 → Read 超时；on_error 不得重试代理（请求可能已达上游/已计费）
    let hang_addr = spawn_fake(|_req| {
        Box::pin(async {
            tokio::time::sleep(Duration::from_secs(30)).await;
            None
        })
    })
    .await;
    let proxy_seen = Arc::new(AtomicUsize::new(0));
    let proxy_seen_h = proxy_seen.clone();
    let proxy_addr = spawn_fake(move |_req| {
        proxy_seen_h.fetch_add(1, Ordering::SeqCst);
        Box::pin(async { Some(Reply::json(200, &json!({"via": "proxy"}))) })
    })
    .await;

    let pool = UpstreamPool::new();
    let bypass = BypassCounter::new();
    let plan = ProxyPlan {
        mode: "on_error".to_string(),
        proxy: None,
        fallback_proxy: Some(format!("http://{proxy_addr}")),
    };
    let url = format!("http://{hang_addr}/v1/chat/completions");
    let err = with_proxy_fallback(
        &pool,
        &plan,
        &bypass,
        "conf-ok",
        0.3,
        false,
        |entry: Arc<ClientEntry>| {
            let url = url.clone();
            async move { post_json(&entry, &url, &json!({"model": "m"}), &[], 0.3).await }
        },
    )
    .await
    .expect_err("读超时");
    assert!(matches!(err, UpstreamError::Read { .. }), "err={err:?}");
    assert_eq!(proxy_seen.load(Ordering::SeqCst), 0, "Read 超时不得重试代理");
    assert!(bypass.snapshot().is_empty(), "不计数 bypass 重试");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn non_on_error_mode_never_retries_proxy() {
    let proxy_seen = Arc::new(AtomicUsize::new(0));
    let proxy_seen_h = proxy_seen.clone();
    let proxy_addr = spawn_fake(move |_req| {
        proxy_seen_h.fetch_add(1, Ordering::SeqCst);
        Box::pin(async { Some(Reply::json(200, &json!({"via": "proxy"}))) })
    })
    .await;

    let pool = UpstreamPool::new();
    let bypass = BypassCounter::new();
    // 即使误配了 fallback_proxy，mode=direct 也不得重试
    let plan = ProxyPlan {
        mode: "direct".to_string(),
        proxy: None,
        fallback_proxy: Some(format!("http://{proxy_addr}")),
    };
    let url = "http://127.0.0.1:1/v1/chat/completions".to_string();
    let err = with_proxy_fallback(
        &pool,
        &plan,
        &bypass,
        "conf-ok",
        5.0,
        false,
        |entry: Arc<ClientEntry>| {
            let url = url.clone();
            async move { post_json(&entry, &url, &json!({"model": "m"}), &[], 5.0).await }
        },
    )
    .await
    .expect_err("direct 失败");
    assert!(matches!(err, UpstreamError::Connect { .. }), "err={err:?}");
    assert_eq!(proxy_seen.load(Ordering::SeqCst), 0);
    assert!(bypass.snapshot().is_empty());
}

// ---------------------------------------------------------------------------
// 流式开流（open_stream）
// ---------------------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn open_stream_returns_response_and_reads_chunks() {
    let addr = spawn_fake(ok_handler()).await;
    let pool = UpstreamPool::new();
    let entry = pool.entry_for(&direct_plan(), 5.0, true).unwrap();
    let url = format!("http://{addr}/v1/chat/completions");
    let mut resp = open_stream(&entry, &url, &json!({"model": "m", "stream": true}), &[], 5.0)
        .await
        .expect("开流成功");
    assert_eq!(resp.status().as_u16(), 200);
    let mut body = Vec::new();
    while let Some(chunk) = resp.chunk().await.expect("读块") {
        body.extend_from_slice(&chunk);
    }
    assert_eq!(String::from_utf8_lossy(&body), "{\"ok\":true}");

    // 连接拒绝 → Connect
    let err = open_stream(
        &entry,
        "http://127.0.0.1:1/v1/chat/completions",
        &json!({"model": "m", "stream": true}),
        &[],
        5.0,
    )
    .await
    .expect_err("连接拒绝");
    assert!(matches!(err, UpstreamError::Connect { .. }), "err={err:?}");
}