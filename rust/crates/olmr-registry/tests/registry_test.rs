//! olmr-registry 单测（std::fs 临时目录，不引 tempfile）。

use olmr_registry::{alias_entries, AliasEntry, Registry, RegistryStore};
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

static SEQ: AtomicU64 = AtomicU64::new(0);

fn tmp_dir(tag: &str) -> PathBuf {
    let seq = SEQ.fetch_add(1, Ordering::SeqCst);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!(
        "olmr-registry-test-{}-{}-{}-{}",
        tag,
        std::process::id(),
        seq,
        nanos
    ));
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn write_json(path: &std::path::Path, v: &Value) {
    std::fs::write(path, serde_json::to_string_pretty(v).unwrap()).unwrap();
}

fn conformance_like_v2() -> Value {
    // 仿 contracts/conformance/registry.json 形态（6 个 conf-* 子模型）。
    let mut models = serde_json::Map::new();
    for name in ["conf-ok", "conf-429", "conf-500", "conf-hang", "conf-cut", "conf-slow"] {
        models.insert(
            name.to_string(),
            json!({
                "provider": "conformance",
                "kind": "text",
                "ctx": 8192,
                "max_output": 512,
                "upstream_model": name,
            }),
        );
    }
    json!({
        "version": 1,
        "default": "conf-ok",
        "providers": {
            "conf-mock": {
                "id": "conf-mock",
                "backend": "online",
                "base_url": "http://127.0.0.1:9999/f/auto",
                "key_path": "/tmp/does-not-exist-key",
                "provider_display_name": "Conformance Mock",
                "proxy_mode": "direct",
                "retry": {
                    "max": 1,
                    "on": {
                        "rate_limit": [{"kind": "retry", "wait_ms": 0}],
                        "server": [{"kind": "retry", "wait_ms": 0}],
                        "timeout": [{"kind": "retry", "wait_ms": 0}],
                    },
                },
                "models": Value::Object(models),
            }
        },
        "models": {}
    })
}

#[test]
fn v1_load_models_passthrough() {
    let dir = tmp_dir("v1");
    let path = dir.join("registry.json");
    let doc = json!({
        "default": "local-a",
        "models": {
            "local-a": {"backend": "local", "ctx": 4096, "kind": "text"},
            "local-b": {"backend": "local", "ctx": 8192, "kind": "text"},
        }
    });
    write_json(&path, &doc);

    let reg = Registry::load(&path).unwrap();
    assert_eq!(reg.version(), 0, "缺省 version=0");
    assert_eq!(reg.default_model(), Some("local-a"));
    assert!(!reg.has_providers());
    let models = reg.models();
    assert_eq!(models.len(), 2);
    assert_eq!(models["local-a"], doc["models"]["local-a"]);
    assert_eq!(models["local-b"], doc["models"]["local-b"]);
}

#[test]
fn v2_derive_from_providers_inherits_base() {
    let dir = tmp_dir("v2");
    let path = dir.join("registry.json");
    write_json(&path, &conformance_like_v2());

    let reg = Registry::load(&path).unwrap();
    assert_eq!(reg.version(), 1);
    assert_eq!(reg.default_model(), Some("conf-ok"));
    assert!(reg.has_providers());

    let models = reg.models();
    assert_eq!(models.len(), 6);
    for name in ["conf-ok", "conf-429", "conf-500", "conf-hang", "conf-cut", "conf-slow"] {
        let cfg = &models[name];
        assert_eq!(
            cfg["base_url"], "http://127.0.0.1:9999/f/auto",
            "{name} 应继承 base_url"
        );
        assert_eq!(cfg["key_path"], "/tmp/does-not-exist-key");
        assert_eq!(cfg["retry"]["max"], 1);
        assert_eq!(cfg["retry"]["on"]["server"][0]["kind"], "retry");
        assert_eq!(cfg["ctx"], 8192);
        // meta 键不进入镜像
        assert!(cfg.get("id").is_none());
        assert!(cfg.get("models").is_none());
    }
}

#[test]
fn v2_disabled_provider_children_excluded() {
    let dir = tmp_dir("disabled");
    let path = dir.join("registry.json");
    let mut doc = conformance_like_v2();
    // 本地（非 online）模型保留，即便 v2 派生
    doc["models"] = json!({
        "local-keep": {"backend": "local", "ctx": 4096, "kind": "text"}
    });
    doc["providers"]["conf-mock"]["enabled"] = json!(false);
    write_json(&path, &doc);

    let reg = Registry::load(&path).unwrap();
    let models = reg.models();
    assert!(models.contains_key("local-keep"));
    for name in ["conf-ok", "conf-429", "conf-500", "conf-hang", "conf-cut", "conf-slow"] {
        assert!(!models.contains_key(name), "禁用 provider 的 {name} 不应出现");
    }
    assert_eq!(models.len(), 1);
}

#[test]
fn store_hot_reload_updates_version() {
    let dir = tmp_dir("hot");
    let path = dir.join("registry.json");
    write_json(&path, &conformance_like_v2());

    let store = RegistryStore::new(&path).unwrap();
    assert_eq!(store.config_version(), 1);
    assert_eq!(store.current().models().len(), 6);
    let mtime_before = store.config_mtime_ns();
    assert!(mtime_before > 0);

    // 改文件：version:2 + default 改变 + 长度变化（确保 (mtime_ns,len) 必变）
    std::thread::sleep(Duration::from_millis(20));
    let mut doc = conformance_like_v2();
    doc["version"] = json!(2);
    doc["default"] = json!("conf-429");
    doc["models"] = json!({
        "local-added": {"backend": "local", "ctx": 2048, "kind": "text"}
    });
    write_json(&path, &doc);

    let reg = store.current();
    assert_eq!(reg.version(), 2);
    assert_eq!(store.config_version(), 2);
    assert_eq!(reg.default_model(), Some("conf-429"));
    assert_eq!(reg.models().len(), 7, "6 个 provider 子模型 + 1 个本地模型");
    assert!(reg.models().contains_key("local-added"));
    assert!(store.config_mtime_ns() >= mtime_before);
}

#[test]
fn store_keeps_old_snapshot_on_corrupt_json() {
    let dir = tmp_dir("corrupt");
    let path = dir.join("registry.json");
    write_json(&path, &conformance_like_v2());

    let store = RegistryStore::new(&path).unwrap();
    assert_eq!(store.config_version(), 1);
    let before = store.current();

    std::thread::sleep(Duration::from_millis(20));
    std::fs::write(&path, "{ not valid json ").unwrap();

    // 不 panic，仍返回旧快照
    let after = store.current();
    assert_eq!(after.version(), 1);
    assert_eq!(store.config_version(), 1);
    assert_eq!(after.models().len(), 6);
    assert!(std::sync::Arc::ptr_eq(&before, &after), "应复用旧快照 Arc");

    // 修好后恢复热读（失败时不更新 stamp，故下一次调用会再试）
    std::thread::sleep(Duration::from_millis(20));
    let mut doc = conformance_like_v2();
    doc["version"] = json!(3);
    write_json(&path, &doc);
    assert_eq!(store.config_version(), 3);
}

#[test]
fn alias_entries_modern_and_legacy() {
    // 现代 aliases:[{id,name}] + 去重 + name 缺省回落 id
    let cfg = json!({
        "aliases": [
            {"id": "  sensenova-6.8-flash  ", "name": "SenseNova 6.8"},
            {"id": "dup", "name": "first"},
            {"id": "dup", "name": "second"},
            {"id": "no-name"},
            "plain-string",
            {"id": "", "name": "ignored"},
        ],
        "alias": ["dup", "legacy-a", "  legacy-b  ", ""],
    });
    let got = alias_entries(&cfg);
    assert_eq!(
        got,
        vec![
            AliasEntry { id: "sensenova-6.8-flash".into(), name: "SenseNova 6.8".into() },
            AliasEntry { id: "dup".into(), name: "first".into() },
            AliasEntry { id: "no-name".into(), name: "no-name".into() },
            AliasEntry { id: "plain-string".into(), name: "plain-string".into() },
            AliasEntry { id: "legacy-a".into(), name: "legacy-a".into() },
            AliasEntry { id: "legacy-b".into(), name: "legacy-b".into() },
        ]
    );

    // 旧 alias: str
    let cfg = json!({"alias": "old-single"});
    assert_eq!(
        alias_entries(&cfg),
        vec![AliasEntry { id: "old-single".into(), name: "old-single".into() }]
    );

    // 旧 alias: list
    let cfg = json!({"alias": ["a1", "a2", "a1"]});
    assert_eq!(
        alias_entries(&cfg),
        vec![
            AliasEntry { id: "a1".into(), name: "a1".into() },
            AliasEntry { id: "a2".into(), name: "a2".into() },
        ]
    );

    // 非对象 / 空
    assert!(alias_entries(&json!(null)).is_empty());
    assert!(alias_entries(&json!({})).is_empty());
}

#[test]
fn resolve_model_layers_policy_global_provider_override() {
    let dir = tmp_dir("resolve");
    let path = dir.join("registry.json");
    let mut doc = conformance_like_v2();
    doc["policy_global"] = json!({
        "ctx": 111,
        "limits": {"rpm": 10, "concurrency": 2},
    });
    doc["providers"]["conf-mock"]["limits"] = json!({"rpm": 60});
    doc["providers"]["conf-mock"]["models"]["conf-ok"]["ctx"] = json!(4096);
    write_json(&path, &doc);

    let reg = Registry::load(&path).unwrap();
    let m = reg.resolve_model("conf-ok").unwrap();
    // 三层深合并：policy_global < provider 基座 < 子覆盖
    assert_eq!(m["ctx"], 4096, "子覆盖优先于全局层");
    assert_eq!(m["limits"]["rpm"], 60, "provider 层覆盖全局层");
    assert_eq!(m["limits"]["concurrency"], 2, "深合并保留全局层未覆盖的键");
    assert_eq!(m["base_url"], "http://127.0.0.1:9999/f/auto");
    assert!(reg.resolve_model("nope").is_err());
}

#[test]
fn load_errors_carry_path() {
    let dir = tmp_dir("errors");
    let missing = dir.join("missing.json");
    let err = Registry::load(&missing).unwrap_err();
    let msg = err.to_string();
    assert!(msg.contains("missing.json"), "错误应带路径: {msg}");

    let bad = dir.join("bad.json");
    std::fs::write(&bad, "{ broken").unwrap();
    let msg = Registry::load(&bad).unwrap_err().to_string();
    assert!(msg.contains("bad.json"), "错误应带路径: {msg}");

    let arr = dir.join("arr.json");
    std::fs::write(&arr, "[1,2,3]").unwrap();
    let msg = Registry::load(&arr).unwrap_err().to_string();
    assert!(msg.contains("arr.json"), "错误应带路径: {msg}");

    // 子条目覆盖冻结字段 → 加载失败并带路径
    let frozen = dir.join("frozen.json");
    let mut doc = conformance_like_v2();
    doc["providers"]["conf-mock"]["models"]["conf-ok"]["base_url"] = json!("http://evil");
    write_json(&frozen, &doc);
    let msg = Registry::load(&frozen).unwrap_err().to_string();
    assert!(msg.contains("frozen.json"), "错误应带路径: {msg}");
    assert!(msg.contains("base_url"), "错误应指出字段: {msg}");
}
