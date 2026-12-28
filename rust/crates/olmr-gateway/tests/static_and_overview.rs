//! P1.1 T3 单测：静态 `/ui` `/ui/assets/*` `/outputs/*` + `/api/ui/overview`
//! 最小骨架（gzip + 弱 ETag）。起真实 axum 服务（随机端口）用裸 TCP 手写
//! HTTP/1.1，不引 reqwest。

use olmr_gateway::overview::build_overview;
use olmr_gateway::{build_router, AppState};
use olmr_registry::RegistryStore;
use serde_json::Value;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener as StdTcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

static SEQ: AtomicUsize = AtomicUsize::new(0);

const FIXTURE: &str = r#"{
  "version": 1,
  "default": "local-k",
  "models": {
    "local-k": {"display_name": "本地 K", "backend": "local", "ctx": 4096, "kind": "vision", "mmproj": "mm.gguf", "path": "/models/local-k.gguf", "quant": "Q4_K_M", "params": "7B"},
    "online-k": {"name": "Online K", "backend": "online", "provider": "prov", "base_url": "http://127.0.0.1:9000/v1", "tiers": ["local-k"]},
    "plain": {"backend": "local"}
  }
}"#;

struct Server {
    addr: SocketAddr,
    dir: PathBuf,
    webui_dir: PathBuf,
    outputs_dir: PathBuf,
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn temp_dir(tag: &str) -> PathBuf {
    let seq = SEQ.fetch_add(1, Ordering::SeqCst);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!(
        "olmr-static-test-{}-{}-{}-{}",
        tag,
        std::process::id(),
        seq,
        nanos
    ));
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

async fn start_server(
    registry_content: &str,
    with_webui: bool,
    with_outputs: bool,
) -> Server {
    let dir = temp_dir("srv");
    let registry_path = dir.join("registry.json");
    std::fs::write(&registry_path, registry_content).unwrap();

    let webui_dir = dir.join("webui");
    if with_webui {
        std::fs::create_dir_all(webui_dir.join("ui")).unwrap();
        std::fs::write(
            webui_dir.join("index.html"),
            "<!doctype html><link rel=\"stylesheet\" href=\"/ui/assets/app.css\"><script type=\"module\" src=\"/ui/assets/app.js\"></script><script src=\"/ui/assets/missing.js\"></script>",
        )
        .unwrap();
        std::fs::write(webui_dir.join("app.css"), "body{color:red}").unwrap();
        std::fs::write(
            webui_dir.join("app.js"),
            "import { x } from \"./ui/core.js\";\nexport * from './ui/core.js';\nconst s = \"from './ui/nope.js'\";\n",
        )
        .unwrap();
        std::fs::write(webui_dir.join("ui/core.js"), "export const x = 1;\n").unwrap();
    }

    let outputs_dir = dir.join("outputs");
    if with_outputs {
        std::fs::create_dir_all(&outputs_dir).unwrap();
        std::fs::write(outputs_dir.join("hello.txt"), "hello world").unwrap();
    }

    let store = RegistryStore::new(&registry_path).expect("registry 加载成功");
    let state = AppState::with_dirs(
        store,
        "NekoOLMR",
        webui_dir.clone(),
        outputs_dir.clone(),
    );
    let app = build_router(state);
    let std_listener = StdTcpListener::bind("127.0.0.1:0").unwrap();
    std_listener.set_nonblocking(true).unwrap();
    let addr = std_listener.local_addr().unwrap();
    let listener = tokio::net::TcpListener::from_std(std_listener).unwrap();
    tokio::spawn(async move {
        let _ = axum::serve(listener, app).await;
    });
    Server {
        addr,
        dir,
        webui_dir,
        outputs_dir,
    }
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

fn raw_get(
    addr: SocketAddr,
    path: &str,
    headers: &[(&str, &str)],
) -> (u16, Vec<(String, String)>, Vec<u8>) {
    let mut stream = TcpStream::connect(addr).expect("连接测试服务器");
    stream
        .set_read_timeout(Some(Duration::from_secs(5)))
        .unwrap();
    let mut req = format!("GET {path} HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\n");
    for (k, v) in headers {
        req.push_str(&format!("{k}: {v}\r\n"));
    }
    req.push_str("\r\n");
    stream.write_all(req.as_bytes()).unwrap();
    let mut raw = Vec::new();
    stream.read_to_end(&mut raw).unwrap();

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
    let body = if is_chunked {
        decode_chunked(&body)
    } else {
        body
    };
    (status, hs, body)
}

fn get(
    addr: SocketAddr,
    path: &str,
    headers: &[(&str, &str)],
) -> (u16, Vec<(String, String)>, Vec<u8>) {
    raw_get(addr, path, headers)
}

fn header<'a>(headers: &'a [(String, String)], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|(k, _)| k == name)
        .map(|(_, v)| v.as_str())
}

fn has_stamped_asset(body: &str, asset: &str) -> bool {
    let prefix = format!("/ui/assets/{asset}?v=");
    match body.find(&prefix) {
        Some(pos) => {
            let digits: String = body[pos + prefix.len()..]
                .chars()
                .take_while(|c| c.is_ascii_digit())
                .collect();
            !digits.is_empty() && digits.len() >= 9
        }
        None => false,
    }
}

// ① /ui 200 且 body 含 /ui/assets/app.css?v=
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn ui_index_ok_with_asset_version_stamp() {
    let srv = start_server(FIXTURE, true, false).await;
    let (status, headers, body) = get(srv.addr, "/ui", &[]);
    assert_eq!(status, 200);
    let text = String::from_utf8(body).unwrap();
    assert!(
        has_stamped_asset(&text, "app.css"),
        "应改写 app.css ?v=<mtime>: {text}"
    );
    assert!(has_stamped_asset(&text, "app.js"), "应改写 app.js: {text}");
    // 缺失资产保持原样（对齐 Python _stamp 的 OSError 分支）
    assert!(text.contains("/ui/assets/missing.js\""), "缺失资产不改写: {text}");
    assert!(text.contains("/ui/assets/missing.js?v=") == false);
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("text/html"));
}

// ② /ui/ 同 200 且同内容
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn ui_index_slash_ok() {
    let srv = start_server(FIXTURE, true, false).await;
    let (status, _h, body) = get(srv.addr, "/ui/", &[]);
    assert_eq!(status, 200);
    let text = String::from_utf8(body).unwrap();
    assert!(has_stamped_asset(&text, "app.css"), "应改写 app.css: {text}");
    assert!(text.contains("<!doctype html>"));
}

// ②b index.html 缺失 → 503 webui not built + expected 路径
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn ui_index_missing_webui_returns_503() {
    let srv = start_server(FIXTURE, false, false).await;
    let (status, headers, body) = get(srv.addr, "/ui", &[]);
    assert_eq!(status, 503);
    let json: Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(json["error"], "webui not built");
    let expected = json["expected"].as_str().unwrap();
    assert!(
        expected.ends_with("webui/index.html"),
        "expected 应为 <webui>/index.html: {expected}"
    );
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("application/json"));
}

// ③ /ui/assets/app.css 200 + text/css + Cache-Control
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn ui_asset_css_ok() {
    let srv = start_server(FIXTURE, true, false).await;
    let (status, headers, body) = get(srv.addr, "/ui/assets/app.css", &[]);
    assert_eq!(status, 200);
    assert_eq!(header(&headers, "content-type"), Some("text/css"));
    assert_eq!(
        header(&headers, "cache-control"),
        Some("no-cache, must-revalidate")
    );
    assert_eq!(String::from_utf8(body).unwrap(), "body{color:red}");
}

// ③b /ui/assets/app.js 相对 import 改写 ?v=<mtime> + application/javascript
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn ui_asset_js_rewrites_relative_imports() {
    let srv = start_server(FIXTURE, true, false).await;
    let (status, headers, body) = get(srv.addr, "/ui/assets/app.js", &[]);
    assert_eq!(status, 200);
    assert_eq!(
        header(&headers, "content-type"),
        Some("application/javascript")
    );
    assert_eq!(
        header(&headers, "cache-control"),
        Some("no-cache, must-revalidate")
    );
    let text = String::from_utf8(body).unwrap();
    assert!(
        text.contains("./ui/core.js?v="),
        "相对 import 应带版本戳: {text}"
    );
    // 两条 import/export-from 都应改写（共 2 处 `./ui/core.js?v=`）
    assert_eq!(text.matches("./ui/core.js?v=").count(), 2, "改写数: {text}");
    // 字符串字面量里的 .js 不应被改写（非 from/import 前缀）
    assert!(text.contains("\"from './ui/nope.js'\""), "字符串不应改写: {text}");
}

// ④a /ui/assets/../Cargo.toml（未编码）→ 404
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn ui_asset_traversal_unencoded_404() {
    let srv = start_server(FIXTURE, true, false).await;
    // 放一个真实文件在 webui 根之外，确保"存在但越界"也是 404
    std::fs::write(srv.dir.join("secret.txt"), "top secret").unwrap();
    let (status, headers, body) = get(srv.addr, "/ui/assets/../secret.txt", &[]);
    assert_eq!(status, 404);
    let json: Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(json["error"], "not found");
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("application/json"));
}

// ④b /ui/assets/%2e%2e/（编码穿越）→ 404
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn ui_asset_traversal_encoded_404() {
    let srv = start_server(FIXTURE, true, false).await;
    std::fs::write(srv.dir.join("secret.txt"), "top secret").unwrap();
    let (status, _h, body) = get(srv.addr, "/ui/assets/%2e%2e/secret.txt", &[]);
    assert_eq!(status, 404);
    let json: Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(json["error"], "not found");
}

// ④c /ui/assets/不存在的文件 → 404
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn ui_asset_missing_404() {
    let srv = start_server(FIXTURE, true, false).await;
    let (status, _h, body) = get(srv.addr, "/ui/assets/nope.css", &[]);
    assert_eq!(status, 404);
    let json: Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(json["error"], "not found");
}

// ⑤a /outputs/x 目录缺失 → 404
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn outputs_dir_missing_404() {
    let srv = start_server(FIXTURE, true, false).await;
    let (status, _h, body) = get(srv.addr, "/outputs/whatever.bin", &[]);
    assert_eq!(status, 404);
    let json: Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(json["error"], "not found");
}

// ⑤b /outputs 目录存在时提供文件 + 越界 404
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn outputs_serves_file_and_blocks_traversal() {
    let srv = start_server(FIXTURE, true, true).await;
    let (status, headers, body) = get(srv.addr, "/outputs/hello.txt", &[]);
    assert_eq!(status, 200);
    assert_eq!(String::from_utf8(body).unwrap(), "hello world");
    assert_eq!(header(&headers, "content-type"), Some("text/plain"));

    std::fs::write(srv.dir.join("secret.txt"), "top secret").unwrap();
    let (status2, _h2, _b2) = get(srv.addr, "/outputs/../secret.txt", &[]);
    assert_eq!(status2, 404, "outputs 也必须做根包含校验");
}

// ⑥ /api/ui/overview 200、12 键齐全、models 数 == registry 模型数、
//    最小骨架不伪造指标（gpu false / 空数组 / 零值）
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn overview_skeleton_keys_and_models() {
    let srv = start_server(FIXTURE, true, false).await;
    let (status, headers, body) = get(srv.addr, "/api/ui/overview", &[]);
    assert_eq!(status, 200);
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("application/json"));
    let body: Value = serde_json::from_slice(&body).unwrap();
    let obj = body.as_object().unwrap();
    let required = [
        "service",
        "uptime_seconds",
        "default",
        "gpu",
        "t1",
        "models",
        "sessions",
        "blacklist",
        "probes",
        "online",
        "metrics",
        "metrics24h",
    ];
    for k in required {
        assert!(obj.contains_key(k), "overview 缺 required 键 {k}");
    }
    assert_eq!(body["service"], "NekoOLMR");
    assert_eq!(body["default"], "local-k");
    assert!(body["uptime_seconds"].is_number());
    assert_eq!(body["gpu"], serde_json::json!({"available": false, "error": null}));
    assert_eq!(body["sessions"], serde_json::json!([]));
    assert_eq!(body["blacklist"], serde_json::json!([]));
    assert_eq!(body["probes"], serde_json::json!({}));
    assert_eq!(body["online"], serde_json::json!([]));
    assert_eq!(body["metrics"], serde_json::json!({"entries": 0, "max": 0}));

    // t1 全零/false/[]，ladder/history 空
    assert_eq!(body["t1"]["ladder"], serde_json::json!([]));
    assert_eq!(body["t1"]["history"], serde_json::json!([]));
    let decision = body["t1"]["decision"].as_object().unwrap();
    for k in [
        "tier",
        "ctx",
        "need_mib",
        "free_mib",
        "budget_mib",
        "want_ctx",
        "running",
        "vision",
        "reasons",
        "reserve_mib",
    ] {
        assert!(decision.contains_key(k), "t1.decision 缺 {k}");
    }
    assert_eq!(decision["tier"], "");
    assert_eq!(decision["ctx"], 0);
    assert_eq!(decision["vision"], false);
    assert_eq!(decision["reasons"], serde_json::json!([]));

    // models 数 == registry 模型数（3），每条 = model_card + cfg + runtime
    let models = body["models"].as_array().unwrap();
    assert_eq!(models.len(), 3, "models 数应等于 registry 模型数");
    let ids: Vec<&str> = models.iter().map(|m| m["id"].as_str().unwrap()).collect();
    assert_eq!(ids, vec!["local-k", "online-k", "plain"]);
    for m in models {
        for k in ["id", "name", "object", "cfg", "runtime"] {
            assert!(m.get(k).is_some(), "models 条目缺 {k}: {m}");
        }
        assert_eq!(m["object"], "model");
        for k in [
            "backend", "provider", "ctx", "quant", "params", "kind", "estimate", "host", "file",
            "vision",
        ] {
            assert!(m["cfg"].get(k).is_some(), "cfg 缺 {k}: {m}");
        }
        for k in [
            "static",
            "online",
            "running",
            "port",
            "active",
            "idle_seconds",
            "cooldown_seconds",
            "pid",
        ] {
            assert!(m["runtime"].get(k).is_some(), "runtime 缺 {k}: {m}");
        }
    }
    let local = models.iter().find(|m| m["id"] == "local-k").unwrap();
    assert_eq!(local["cfg"]["backend"], "local");
    assert_eq!(local["cfg"]["file"], "local-k.gguf");
    assert_eq!(local["cfg"]["vision"], true);
    assert_eq!(local["cfg"]["host"], Value::Null);
    assert_eq!(local["runtime"]["static"], true);
    assert_eq!(local["runtime"]["online"], false);
    let online = models.iter().find(|m| m["id"] == "online-k").unwrap();
    assert_eq!(online["cfg"]["host"], "127.0.0.1:9000");
    assert_eq!(online["runtime"]["static"], false);
    assert_eq!(online["runtime"]["online"], true);

    // metrics24h 必填字段齐备 + 零值
    let m24 = &body["metrics24h"];
    assert_eq!(m24["window_seconds"], 86400);
    assert_eq!(m24["range"], serde_json::json!({"since": null, "until": null}));
    assert_eq!(m24["cache"], serde_json::json!({}));
    assert_eq!(m24["cost"], serde_json::json!({}));
    let summary = m24["summary"].as_object().unwrap();
    for k in [
        "total",
        "errors",
        "avg_ms",
        "p50_ms",
        "p95_ms",
        "max_ms",
        "by_backend",
        "status_buckets",
        "tokens_per_sec",
        "tokens_in",
        "tokens_out",
        "tokens_total",
        "tokens_prompt",
        "tokens_cached",
        "tokens_cache_write",
        "tokens_reasoning",
    ] {
        assert!(summary.contains_key(k), "metrics24h.summary 缺 {k}");
    }
    assert_eq!(summary["total"], 0);
    assert_eq!(summary["errors"], 0);
    assert_eq!(summary["avg_ms"], 0.0);
    assert_eq!(summary["p50_ms"], 0.0);
    assert_eq!(summary["p95_ms"], 0.0);
    assert_eq!(summary["max_ms"], 0.0);
    assert_eq!(summary["by_backend"], serde_json::json!({}));
    assert_eq!(summary["tokens_total"], 0);
}

// ⑥b build_overview 对 conformance v2 registry（provider 派生 6 个模型）模型数一致
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn overview_models_match_conformance_registry() {
    let conf_path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../contracts/conformance/registry.json");
    let conf_text = std::fs::read_to_string(&conf_path)
        .unwrap_or_else(|e| panic!("读取 {} 失败: {e}", conf_path.display()));
    let srv = start_server(&conf_text, true, false).await;
    let store = RegistryStore::new(&srv.dir.join("registry.json")).unwrap();
    let state = AppState::with_dirs(
        store,
        "NekoOLMR",
        srv.webui_dir.clone(),
        srv.outputs_dir.clone(),
    );
    let overview = build_overview(&state);
    assert_eq!(overview["default"], "conf-ok");
    assert_eq!(overview["models"].as_array().unwrap().len(), 6);
    let first = &overview["models"][0];
    assert_eq!(first["id"], "conf-ok");
    assert_eq!(first["cfg"]["backend"], "online");
    assert_eq!(first["cfg"]["provider"], "conformance");
    assert_eq!(first["cfg"]["ctx"], 8192);
    assert_eq!(first["cfg"]["kind"], "text");
    assert_eq!(first["runtime"]["online"], true);
    assert_eq!(first["runtime"]["static"], false);
}

// ⑦ Accept-Encoding: gzip → content-encoding: gzip + vary，解压后与不压缩版 JSON 等值
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn overview_gzip_roundtrip() {
    let srv = start_server(FIXTURE, true, false).await;
    let (status_plain, plain_headers, plain_body) = get(srv.addr, "/api/ui/overview", &[]);
    assert_eq!(status_plain, 200);
    assert!(header(&plain_headers, "content-encoding").is_none());
    assert!(
        plain_body.len() > 1024,
        "夹具 body 应 >1024 字节才能触发 gzip: {}",
        plain_body.len()
    );

    let (status, headers, gz_body) = get(
        srv.addr,
        "/api/ui/overview",
        &[("Accept-Encoding", "gzip")],
    );
    assert_eq!(status, 200);
    assert_eq!(header(&headers, "content-encoding"), Some("gzip"));
    assert_eq!(header(&headers, "vary"), Some("accept-encoding"));
    assert!(header(&headers, "etag").is_some());
    assert!(gz_body.len() < plain_body.len(), "压缩后应更小");

    let mut decoder = flate2::read::GzDecoder::new(&gz_body[..]);
    let mut decompressed = Vec::new();
    decoder
        .read_to_end(&mut decompressed)
        .expect("gzip 解压成功");
    assert_eq!(decompressed, plain_body, "解压后字节应与不压缩版等值");
    let a: Value = serde_json::from_slice(&decompressed).unwrap();
    let b: Value = serde_json::from_slice(&plain_body).unwrap();
    // uptime_seconds 可能跨秒变化；比较除 uptime 外的核心结构
    assert_eq!(a["models"], b["models"]);
    assert_eq!(a["t1"], b["t1"]);
    assert_eq!(a["metrics24h"], b["metrics24h"]);
    for k in [
        "service",
        "default",
        "gpu",
        "sessions",
        "blacklist",
        "probes",
        "online",
        "metrics",
    ] {
        assert_eq!(a[k], b[k], "键 {k} 应一致");
    }
}

// ⑧ ETag 弱校验 + If-None-Match → 304 空体（保留 ETag 头），不匹配 → 200
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn overview_weak_etag_and_304() {
    let srv = start_server(FIXTURE, true, false).await;
    let (status, headers, body1) = get(srv.addr, "/api/ui/overview", &[]);
    assert_eq!(status, 200);
    let etag = header(&headers, "etag")
        .expect("overview 应有 etag 头")
        .to_string();
    assert!(etag.starts_with("W/\""), "应为弱 ETag: {etag}");
    let hex_part = etag.trim_start_matches("W/\"").trim_end_matches('"');
    assert_eq!(hex_part.len(), 40, "sha1 hex 长度 40: {etag}");
    assert!(
        hex_part
            .chars()
            .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
    );
    assert!(!body1.is_empty());

    let (status2, headers2, body2) = get(
        srv.addr,
        "/api/ui/overview",
        &[("If-None-Match", &etag)],
    );
    assert_eq!(status2, 304);
    assert!(body2.is_empty(), "304 响应体必须为空");
    assert_eq!(header(&headers2, "etag"), Some(etag.as_str()));

    let (status3, _h3, body3) = get(
        srv.addr,
        "/api/ui/overview",
        &[("If-None-Match", "W/\"deadbeef\"")],
    );
    assert_eq!(status3, 200);
    assert!(!body3.is_empty());
}
