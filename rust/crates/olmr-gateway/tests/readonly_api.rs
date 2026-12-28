//! 只读 API 集成测试（P1.1 T2）：起真实 axum 服务（随机端口）用裸 TCP 手写 HTTP/1.1。
//! 不引 reqwest。

use olmr_gateway::{build_router, AppState};
use olmr_registry::RegistryStore;
use serde_json::Value;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener as StdTcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

static SEQ: AtomicUsize = AtomicUsize::new(0);

struct Server {
    addr: SocketAddr,
    registry_path: PathBuf,
    dir: PathBuf,
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn temp_registry(content: &str) -> (PathBuf, PathBuf) {
    let seq = SEQ.fetch_add(1, Ordering::SeqCst);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!(
        "olmr-gw-test-{}-{}-{}",
        std::process::id(),
        seq,
        nanos
    ));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("registry.json");
    std::fs::write(&path, content).unwrap();
    (dir, path)
}

async fn start_server(registry_content: &str, gateway_name: &str) -> Server {
    let (dir, registry_path) = temp_registry(registry_content);
    let store = RegistryStore::new(&registry_path).expect("registry 加载成功");
    let app = build_router(AppState::new(store, gateway_name));
    let std_listener = StdTcpListener::bind("127.0.0.1:0").unwrap();
    std_listener.set_nonblocking(true).unwrap();
    let addr = std_listener.local_addr().unwrap();
    let listener = tokio::net::TcpListener::from_std(std_listener).unwrap();
    tokio::spawn(async move {
        let _ = axum::serve(listener, app).await;
    });
    Server {
        addr,
        registry_path,
        dir,
    }
}

fn http_via_blocking(
    addr: SocketAddr,
    method: &str,
    path: &str,
    headers: &[(&str, &str)],
) -> (u16, Vec<(String, String)>, Vec<u8>) {
    let mut stream = TcpStream::connect(addr).expect("连接测试服务器");
    stream
        .set_read_timeout(Some(Duration::from_secs(5)))
        .unwrap();
    let mut req = format!("{method} {path} HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\n");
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
        if size == 0 {
            break;
        }
        if raw.len() < size {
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

fn header<'a>(headers: &'a [(String, String)], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|(k, _)| k == name)
        .map(|(_, v)| v.as_str())
}

fn get(addr: SocketAddr, path: &str, extra: &[(&str, &str)]) -> (u16, Vec<(String, String)>, Vec<u8>) {
    http_via_blocking(addr, "GET", path, extra)
}

fn get_json(addr: SocketAddr, path: &str) -> (u16, Vec<(String, String)>, Value, Vec<u8>) {
    let (status, headers, body) = get(addr, path, &[]);
    let json: Value = serde_json::from_slice(&body)
        .unwrap_or_else(|e| panic!("{path} 响应不是 JSON: {e}: {}", String::from_utf8_lossy(&body)));
    (status, headers, json, body)
}

const FIXTURE: &str = r#"{
  "version": 1,
  "default": "local-k",
  "models": {
    "local-k": {"display_name": "本地 K", "backend": "local", "ctx": 4096, "kind": "vision", "mmproj": "mm.gguf"},
    "online-k": {"name": "Online K", "backend": "online", "provider": "prov", "tiers": ["local-k"], "aliases": [{"id": "ok-alias", "name": "OK 别名"}]},
    "plain": {"backend": "local"}
  },
  "teams": {
    "hidden-gp": {"kind": "gp", "members": ["model:local-k"]}
  }
}"#;

// 1. /health
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn health_ok() {
    let srv = start_server(FIXTURE, "NekoOLMR").await;
    let (status, _h, body, _) = get_json(srv.addr, "/health");
    assert_eq!(status, 200);
    assert_eq!(body["status"], "ok");
    assert!(body["config_version"].is_u64());
    assert_eq!(body["config_version"], 1);
    assert!(body["backends"].is_object());
    assert!(body["config_mtime"].is_u64());
    assert!(body["config_mtime"].as_u64().unwrap() > 0);
}

// 2. /
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn root_metadata() {
    let srv = start_server(FIXTURE, "NekoOLMR").await;
    let (status, _h, body, _) = get_json(srv.addr, "/");
    assert_eq!(status, 200);
    let obj = body.as_object().unwrap();
    for k in ["service", "ui", "models", "default", "online_backends", "dialects"] {
        assert!(obj.contains_key(k), "缺少键 {k}");
    }
    assert_eq!(body["service"], "NekoOLMR");
    assert_eq!(body["ui"], "/ui");
    assert_eq!(body["default"], "local-k");
    let models: Vec<&str> = body["models"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap())
        .collect();
    for expect in ["local-k", "online-k", "plain"] {
        assert!(models.contains(&expect), "models 缺 {expect}");
    }
    assert_eq!(body["online_backends"], serde_json::json!([]));
    let d = body["dialects"].as_object().unwrap();
    for k in ["openai", "anthropic", "ollama", "gemini"] {
        assert!(d.contains_key(k), "dialects 缺 {k}");
    }
    assert_eq!(
        body["dialects"]["openai"],
        serde_json::json!([
            "POST /v1/chat/completions",
            "POST /v1/completions",
            "POST /v1/responses",
            "GET /v1/models"
        ])
    );
}

// 3. /v1/models 卡片字段 + 别名
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn v1_models_cards_and_alias() {
    let srv = start_server(FIXTURE, "NekoOLMR").await;
    let (status, _h, body, raw) = get_json(srv.addr, "/v1/models");
    assert_eq!(status, 200);
    assert_eq!(body["object"], "list");
    let data = body["data"].as_array().unwrap();
    assert_eq!(data.len(), 4, "3 模型 + 1 别名（hidden-gp 不透传）");

    // UTF-8 不转义（ensure_ascii=False 语义）+ 紧凑 JSON
    let raw_text = String::from_utf8_lossy(&raw);
    assert!(raw_text.contains("本地 K"), "中文应原样 UTF-8: {raw_text}");
    assert!(!raw_text.contains("\\u"), "不应转义非 ASCII: {raw_text}");
    assert!(!raw_text.contains(": "), "紧凑 JSON 无 ': ' 空格");

    let mut regular_keys: Option<Vec<String>> = None;
    let mut alias_card: Option<&Value> = None;
    for item in data {
        let obj = item.as_object().unwrap();
        for k in ["id", "name", "object"] {
            assert!(obj.contains_key(k), "data 条目缺 {k}: {item}");
        }
        assert_eq!(item["object"], "model");
        assert!(item["id"].is_string());
        assert!(item["name"].is_string());
        if item.get("alias_of").is_some() {
            alias_card = Some(item);
            continue;
        }
        let mut keys: Vec<String> = obj.keys().cloned().collect();
        keys.sort();
        match &regular_keys {
            None => regular_keys = Some(keys),
            Some(prev) => assert_eq!(prev, &keys, "普通卡字段集合应一致"),
        }
    }
    // 字段集合与 contracts/fixtures/v1_models.json 普通卡一致
    assert_eq!(
        regular_keys.unwrap(),
        vec![
            "capabilities",
            "context_length",
            "created",
            "id",
            "meta",
            "name",
            "object",
            "owned_by"
        ]
    );
    let alias_card = alias_card.expect("存在别名卡");
    assert_eq!(alias_card["id"], "ok-alias");
    assert_eq!(alias_card["name"], "OK 别名");
    assert_eq!(alias_card["alias_of"], "online-k");
    assert_eq!(alias_card["context_length"], 4096);
    assert_eq!(alias_card["owned_by"], "NekoOLMR/prov");
    let mut alias_keys: Vec<String> = alias_card.as_object().unwrap().keys().cloned().collect();
    alias_keys.sort();
    assert_eq!(
        alias_keys,
        vec![
            "alias_of",
            "capabilities",
            "context_length",
            "created",
            "id",
            "meta",
            "name",
            "object",
            "owned_by"
        ]
    );

    let plain = data.iter().find(|c| c["id"] == "plain").unwrap();
    assert_eq!(plain["context_length"], 32768);
    let online = data.iter().find(|c| c["id"] == "online-k").unwrap();
    assert_eq!(online["owned_by"], "NekoOLMR/prov");
    assert_eq!(online["context_length"], 4096);
    assert_eq!(online["capabilities"], serde_json::json!(["completion", "chat"]));
    let local = data.iter().find(|c| c["id"] == "local-k").unwrap();
    assert_eq!(local["owned_by"], "NekoOLMR/local");
    assert_eq!(
        local["capabilities"],
        serde_json::json!(["completion", "chat", "vision"])
    );
    let meta_keys: Vec<String> = local["meta"].as_object().unwrap().keys().cloned().collect();
    // preserve_order：meta 字段顺序同 Python model_card（parameters, quantization, backend, provider）
    assert_eq!(
        meta_keys,
        vec!["parameters", "quantization", "backend", "provider"]
    );
}

// 4. 弱 ETag + If-None-Match → 304 空体
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn weak_etag_and_304() {
    let srv = start_server(FIXTURE, "NekoOLMR").await;
    let (status, headers, body1) = get(srv.addr, "/v1/models", &[]);
    assert_eq!(status, 200);
    let etag = header(&headers, "etag").expect("首个响应应有 etag 头").to_string();
    assert!(etag.starts_with("W/\""), "etag 应为弱 ETag: {etag}");
    let hex_part = etag.trim_start_matches("W/\"").trim_end_matches('"');
    assert_eq!(hex_part.len(), 40, "sha1 hex 长度 40: {etag}");
    assert!(hex_part.chars().all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase()));
    assert!(header(&headers, "content-type")
        .unwrap_or("")
        .contains("application/json"));
    assert!(!body1.is_empty());

    let (status2, headers2, body2) = get(srv.addr, "/v1/models", &[("If-None-Match", &etag)]);
    assert_eq!(status2, 304);
    assert!(body2.is_empty(), "304 响应体必须为空");
    assert_eq!(header(&headers2, "etag"), Some(etag.as_str()));

    let (status3, _headers3, body3) = get(srv.addr, "/v1/models", &[("If-None-Match", "W/\"deadbeef\"")]);
    assert_eq!(status3, 200);
    assert!(!body3.is_empty());
}

// 5. 热改 registry：新模型出现 + config_version 递增，无需重启
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn hot_reload_registry() {
    let srv = start_server(FIXTURE, "NekoOLMR").await;
    let (_, _, health1, _) = get_json(srv.addr, "/health");
    assert_eq!(health1["config_version"], 1);
    let (_, _, models1, _) = get_json(srv.addr, "/v1/models");
    assert!(models1["data"].as_array().unwrap().iter().all(|c| c["id"] != "fresh"));

    let updated = r#"{
      "version": 2,
      "default": "local-k",
      "models": {
        "local-k": {"display_name": "本地 K", "backend": "local", "ctx": 4096, "kind": "vision", "mmproj": "mm.gguf"},
        "online-k": {"name": "Online K", "backend": "online", "provider": "prov", "tiers": ["local-k"], "aliases": [{"id": "ok-alias", "name": "OK 别名"}]},
        "plain": {"backend": "local"},
        "fresh": {"display_name": "新模型", "backend": "local", "ctx": 16384}
      },
      "teams": {
        "hidden-gp": {"kind": "gp", "members": ["model:local-k"]}
      }
    }"#;
    std::fs::write(&srv.registry_path, updated).unwrap();

    let mut ok = false;
    for _ in 0..50 {
        let (_, _, h, _) = get_json(srv.addr, "/health");
        let (_, _, m, _) = get_json(srv.addr, "/v1/models");
        let has_fresh = m["data"]
            .as_array()
            .unwrap()
            .iter()
            .any(|c| c["id"] == "fresh" && c["context_length"] == 16384);
        if h["config_version"] == 2 && has_fresh {
            ok = true;
            break;
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    assert!(ok, "修改 registry 后应热读：config_version=2 且 /v1/models 出现 fresh");
}

// 6. GP passthrough 卡（kind=gp && passthrough=true）+ 无 name（对齐 gp_scope.py）
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn gp_passthrough_card_present() {
    let fixture = r#"{
      "version": 1,
      "default": "local-k",
      "models": {
        "local-k": {"backend": "local", "ctx": 4096, "mmproj": "mm.gguf"},
        "online-k": {"backend": "online", "provider": "prov", "ctx": 8192}
      },
      "teams": {
        "team-gp": {"kind": "gp", "passthrough": true, "members": ["model:local-k", {"ref": "model:online-k"}]},
        "team-off": {"kind": "gp", "members": ["model:online-k"]}
      }
    }"#;
    let srv = start_server(fixture, "NekoOLMR").await;
    let (status, _, body, _) = get_json(srv.addr, "/v1/models");
    assert_eq!(status, 200);
    let data = body["data"].as_array().unwrap();
    let gp = data
        .iter()
        .find(|c| c["id"] == "GP/team-gp")
        .expect("GP/team-gp 透传卡");
    assert_eq!(gp["object"], "model");
    assert_eq!(gp["owned_by"], "neko-olmr/gp");
    assert_eq!(gp["context_length"], 8192);
    assert_eq!(
        gp["capabilities"],
        serde_json::json!(["completion", "chat", "vision"])
    );
    assert_eq!(gp["meta"], serde_json::json!({"kind": "gp", "members": 2}));
    // Python gp_scope._card_for 无 name 字段（计划文字“每条含 id/name/object”与实现冲突，以源码为准）
    assert!(gp.get("name").is_none());
    assert!(data.iter().all(|c| c["id"] != "GP/team-off"), "缺省 passthrough=false");
}

// 7. `/v1/models` 卡片顺序 = registry 插入序（Python 基准；含别名卡按模型顺序追加）
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn v1_models_order_preserves_registry_insertion() {
    let fixture = r#"{
      "version": 1,
      "default": "zeta",
      "models": {
        "zeta": {"backend": "local", "ctx": 1000},
        "alpha": {"backend": "local", "ctx": 2000},
        "mid": {"backend": "local", "ctx": 3000, "aliases": [{"id": "mid-a"}, {"id": "mid-b"}]}
      }
    }"#;
    let srv = start_server(fixture, "NekoOLMR").await;
    let (status, _h, body) = get(srv.addr, "/v1/models", &[]);
    assert_eq!(status, 200);
    let body: Value = serde_json::from_slice(&body).unwrap();
    let ids: Vec<&str> = body["data"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| c["id"].as_str().unwrap())
        .collect();
    assert_eq!(ids, vec!["zeta", "alpha", "mid", "mid-a", "mid-b"]);

    let (status, _h, root) = get(srv.addr, "/", &[]);
    assert_eq!(status, 200);
    let root: Value = serde_json::from_slice(&root).unwrap();
    let root_models: Vec<&str> = root["models"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap())
        .collect();
    assert_eq!(root_models, vec!["zeta", "alpha", "mid"]);

    // 官方 conformance registry 顺序与 Python 基线一致
    let conf_path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../contracts/conformance/registry.json");
    let conf_text = std::fs::read_to_string(&conf_path)
        .unwrap_or_else(|e| panic!("读取 {} 失败: {e}", conf_path.display()));
    let srv2 = start_server(&conf_text, "NekoOLMR").await;
    let (status, _h, body) = get(srv2.addr, "/v1/models", &[]);
    assert_eq!(status, 200);
    let body: Value = serde_json::from_slice(&body).unwrap();
    let ids: Vec<&str> = body["data"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| c["id"].as_str().unwrap())
        .collect();
    assert_eq!(
        ids,
        vec!["conf-ok", "conf-429", "conf-500", "conf-hang", "conf-cut", "conf-slow"]
    );
}
