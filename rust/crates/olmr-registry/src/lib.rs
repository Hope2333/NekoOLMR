//! olmr-registry：registry 文档加载器 + 派生视图 + 热读快照（P1.1 T1）。
//!
//! 行为对齐 Python `gateway/registry.py`：
//! - v1（无 `providers` 键）：`models` 即 source of truth。
//! - v2（有 `providers` 键）：`models` 是由 `providers` 派生的镜像
//!   （`gateway/registry.py:237-252` `_derive_from_providers`：非 online 条目保留 +
//!   启用 provider 的基座字段与子覆盖合并；`enabled:false` 的 provider 子模型排除）。
//! - 单模型解析 `resolve_model`：`policy_global < provider 基座 < 子覆盖` 三层深合并
//!   （`gateway/registry.py:185-204`）。
//! - `version`：`data.get("version", 0)`，非负整数之外一律 0（`:110-112`）。
//! - `alias_entries`：`aliases:[{id,name}]` + 旧 `alias: str|list`，去重保序
//!   （`gateway/gateway.py:5378-5399`）。

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::sync::OnceLock;
use std::fmt;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::UNIX_EPOCH;

/// 数据面契约版本（对齐 `gateway/registry.py:34` `CURRENT_SCHEMA_VERSION = 1`）。
pub const CURRENT_SCHEMA_VERSION: u64 = 1;

/// provider 条目里不进入基座的 meta 键（`gateway/registry.py:41`）。
const META_KEYS: [&str; 4] = ["id", "models", "enabled", "provider_group"];

/// 只能由 provider/全局层决定、模型子条目不可覆盖的字段
/// （`gateway/registry.py:39`）。
pub const FROZEN_FIELDS: [&str; 4] = ["base_url", "key_path", "proxy", "dialect"];

/// registry 加载/解析错误；所有变体都带路径，便于定位。
#[derive(Debug)]
pub enum RegistryError {
    Read {
        path: PathBuf,
        source: std::io::Error,
    },
    Parse {
        path: PathBuf,
        source: serde_json::Error,
    },
    NotObject {
        path: PathBuf,
    },
    FrozenField {
        path: PathBuf,
        model: String,
        fields: Vec<String>,
    },
    UnknownModel {
        name: String,
    },
}

impl fmt::Display for RegistryError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            RegistryError::Read { path, source } => {
                write!(f, "registry 不可读 {}: {}", path.display(), source)
            }
            RegistryError::Parse { path, source } => {
                write!(f, "registry JSON 损坏 {}: {}", path.display(), source)
            }
            RegistryError::NotObject { path } => {
                write!(f, "registry 顶层必须是对象 {}", path.display())
            }
            RegistryError::FrozenField {
                path,
                model,
                fields,
            } => write!(
                f,
                "registry 模型 {} 覆盖了不可继承字段: {}（仅 provider/全局层可设置）（{}）",
                model,
                fields.join(", "),
                path.display()
            ),
            RegistryError::UnknownModel { name } => write!(f, "模型不存在: {}", name),
        }
    }
}

impl std::error::Error for RegistryError {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            RegistryError::Read { source, .. } => Some(source),
            RegistryError::Parse { source, .. } => Some(source),
            _ => None,
        }
    }
}

/// 别名条目（`gateway/gateway.py:5378-5399` `_alias_entries` 的输出元素）。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AliasEntry {
    pub id: String,
    pub name: String,
}

/// registry 文档快照（不可变）。
#[derive(Debug)]
pub struct Registry {
    path: PathBuf,
    data: Value,
    version: u64,
    derived: OnceLock<Map<String, Value>>,
}

/// `_base_fields`：provider 条目去掉 meta 键且剔除 null 值后的基座。
fn base_fields(provider: &Map<String, Value>) -> Map<String, Value> {
    provider
        .iter()
        .filter(|(k, v)| !META_KEYS.contains(&k.as_str()) && !v.is_null())
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect()
}

/// `_provider_enabled`：缺省 true，仅显式 false 才禁用。
fn provider_enabled(provider: &Map<String, Value>) -> bool {
    match provider.get("enabled") {
        None | Some(Value::Null) => true,
        Some(Value::Bool(b)) => *b,
        Some(other) => truthy(other),
    }
}

/// Python `bool()` 语义的 JSON 近似。
fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().map(|f| f != 0.0).unwrap_or(true),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

fn is_online(cfg: &Value) -> bool {
    cfg.get("backend")
        .and_then(|b| b.as_str())
        .map(|b| b.eq_ignore_ascii_case("online"))
        .unwrap_or(false)
}

/// `_deep_merge`：dict 递归合并，其余按 src 覆盖（原地改 dst）。
fn deep_merge(dst: &mut Map<String, Value>, src: &Map<String, Value>) {
    for (k, v) in src {
        match (dst.get_mut(k), v) {
            (Some(Value::Object(d)), Value::Object(s)) => deep_merge(d, s),
            _ => {
                dst.insert(k.clone(), v.clone());
            }
        }
    }
}

/// Python `str(x or "").strip()` 的 JSON 近似。
fn py_str_trim(v: Option<&Value>) -> String {
    match v {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(s)) => s.trim().to_string(),
        Some(Value::Bool(b)) => {
            if *b {
                "True".to_string()
            } else {
                "False".to_string()
            }
        }
        Some(Value::Number(n)) => n.to_string(),
        Some(other) => other.to_string().trim().to_string(),
    }
}

impl Registry {
    /// 从已解析的 JSON 构造并校验（对齐 `Registry.__init__` + `_validate_overrides`）。
    fn from_value(path: PathBuf, data: Value) -> Result<Registry, RegistryError> {
        let obj = match &data {
            Value::Object(o) => o,
            _ => return Err(RegistryError::NotObject { path }),
        };
        let version = match obj.get("version") {
            Some(Value::Number(n)) => n.as_u64().unwrap_or(0),
            _ => 0,
        };
        let reg = Registry {
            path,
            data,
            version,
            derived: OnceLock::new(),
        };
        reg.validate_overrides()?;
        Ok(reg)
    }

    /// 加载 registry 文件（v1/v2 自动识别）。
    /// 文件缺失/JSON 损坏/顶层非对象 → 带路径的 `RegistryError`
    /// （对齐 `gateway/registry.py:675-700`）。
    pub fn load(path: &Path) -> Result<Registry, RegistryError> {
        let raw = std::fs::read_to_string(path).map_err(|source| RegistryError::Read {
            path: path.to_path_buf(),
            source,
        })?;
        let data: Value = serde_json::from_str(&raw).map_err(|source| RegistryError::Parse {
            path: path.to_path_buf(),
            source,
        })?;
        Registry::from_value(path.to_path_buf(), data)
    }

    /// 文件路径。
    pub fn path(&self) -> &Path {
        &self.path
    }

    /// 原始 JSON 文档。
    pub fn data(&self) -> &Value {
        &self.data
    }

    /// 对外可见 `config_version`：`data["version"]`，非负整数，缺省 0
    /// （对齐 `gateway/registry.py:110-112`）。
    pub fn version(&self) -> u64 {
        self.version
    }

    /// 顶层 `default` 字段（字符串）。
    pub fn default_model(&self) -> Option<&str> {
        self.data.get("default").and_then(|v| v.as_str())
    }

    /// 是否有 `providers` 键（v2）。
    pub fn has_providers(&self) -> bool {
        self.data.get("providers").is_some()
    }

    /// 子条目冻结字段校验（`gateway/registry.py:172-183`）。
    fn validate_overrides(&self) -> Result<(), RegistryError> {
        if !self.has_providers() {
            return Ok(());
        }
        if let Some(providers) = self.data.get("providers").and_then(|v| v.as_object()) {
            for provider in providers.values() {
                let children = match provider.get("models").and_then(|v| v.as_object()) {
                    Some(c) => c,
                    None => continue,
                };
                for (child, override_cfg) in children {
                    if let Some(ov) = override_cfg.as_object() {
                        let mut bad: Vec<String> = FROZEN_FIELDS
                            .iter()
                            .filter(|f| ov.contains_key(**f))
                            .map(|f| f.to_string())
                            .collect();
                        if !bad.is_empty() {
                            bad.sort();
                            return Err(RegistryError::FrozenField {
                                path: self.path.clone(),
                                model: child.clone(),
                                fields: bad,
                            });
                        }
                    }
                }
            }
        }
        Ok(())
    }

    /// 派生镜像（v2 时，`gateway/registry.py:237-252` `_derive_from_providers`）。
    ///
    /// 注意：Python 的镜像派生是**浅合并**（`merged = dict(base); merged.update(override)`），
    /// 不包含 `policy_global` 层；三层深合并只发生在 `resolve_model`（`:185-204`）。
    fn derive_models(&self) -> Map<String, Value> {
        let mut out: Map<String, Value> = Map::new();
        if let Some(models) = self.data.get("models").and_then(|v| v.as_object()) {
            for (name, cfg) in models {
                if !is_online(cfg) {
                    out.insert(name.clone(), cfg.clone());
                }
            }
        }
        if let Some(providers) = self.data.get("providers").and_then(|v| v.as_object()) {
            for provider in providers.values() {
                let pobj = match provider.as_object() {
                    Some(p) => p,
                    None => continue,
                };
                if !provider_enabled(pobj) {
                    continue;
                }
                let base = base_fields(pobj);
                if let Some(children) = pobj.get("models").and_then(|v| v.as_object()) {
                    for (child, override_cfg) in children {
                        let mut merged = base.clone();
                        if let Some(ov) = override_cfg.as_object() {
                            for (k, v) in ov {
                                merged.insert(k.clone(), v.clone());
                            }
                        }
                        out.insert(child.clone(), Value::Object(merged));
                    }
                }
            }
        }
        out
    }

    /// flat 模型视图（派生结果缓存）。
    /// v1（无 `providers`）直接取 `data["models"]`；v2 按 providers 派生。
    pub fn models(&self) -> &Map<String, Value> {
        self.derived.get_or_init(|| {
            if self.has_providers() {
                self.derive_models()
            } else {
                self.data
                    .get("models")
                    .and_then(|v| v.as_object())
                    .cloned()
                    .unwrap_or_default()
            }
        })
    }

    /// 单模型三层解析（深拷贝）：`policy_global < provider 基座 < 子覆盖`
    /// （对齐 `gateway/registry.py:185-204` `resolve_model`）。
    pub fn resolve_model(&self, name: &str) -> Result<Value, RegistryError> {
        let mut merged: Map<String, Value> = Map::new();
        if let Some(global) = self.data.get("policy_global").and_then(|v| v.as_object()) {
            deep_merge(&mut merged, global);
        }
        if self.has_providers() {
            if let Some(providers) = self.data.get("providers").and_then(|v| v.as_object()) {
                for provider in providers.values() {
                    let pobj = match provider.as_object() {
                        Some(p) => p,
                        None => continue,
                    };
                    let children = match pobj.get("models").and_then(|v| v.as_object()) {
                        Some(c) => c,
                        None => continue,
                    };
                    if let Some(override_cfg) = children.get(name) {
                        let mut bad: Vec<String> = FROZEN_FIELDS
                            .iter()
                            .filter(|f| override_cfg
                                .as_object()
                                .map(|o| o.contains_key(**f))
                                .unwrap_or(false))
                            .map(|f| f.to_string())
                            .collect();
                        if !bad.is_empty() {
                            bad.sort();
                            return Err(RegistryError::FrozenField {
                                path: self.path.clone(),
                                model: name.to_string(),
                                fields: bad,
                            });
                        }
                        deep_merge(&mut merged, &base_fields(pobj));
                        if let Some(ov) = override_cfg.as_object() {
                            deep_merge(&mut merged, ov);
                        }
                        return Ok(Value::Object(merged));
                    }
                }
            }
        }
        let models = self.models();
        match models.get(name) {
            Some(cfg) => {
                if let Some(obj) = cfg.as_object() {
                    deep_merge(&mut merged, obj);
                }
                Ok(Value::Object(merged))
            }
            None => Err(RegistryError::UnknownModel {
                name: name.to_string(),
            }),
        }
    }
}

/// 模型 cfg 里的下游 ID 别名（`gateway/gateway.py:5378-5399` `_alias_entries`）。
/// 兼容 `aliases:[{id,name}]`（或字符串列表）与旧 `alias: str|list`，去重保序。
pub fn alias_entries(cfg: &Value) -> Vec<AliasEntry> {
    let obj = match cfg.as_object() {
        Some(o) => o,
        None => return Vec::new(),
    };
    let mut out: Vec<AliasEntry> = Vec::new();
    let mut seen: Vec<String> = Vec::new();
    if let Some(Value::Array(items)) = obj.get("aliases") {
        for it in items {
            let (aid, name) = match it {
                Value::Object(m) => (py_str_trim(m.get("id")), py_str_trim(m.get("name"))),
                other => (py_str_trim(Some(other)), String::new()),
            };
            if !aid.is_empty() && !seen.contains(&aid) {
                seen.push(aid.clone());
                let name = if name.is_empty() { aid.clone() } else { name };
                out.push(AliasEntry { id: aid, name });
            }
        }
    }
    let legacy: Vec<Value> = match obj.get("alias") {
        Some(Value::String(_)) => vec![obj.get("alias").cloned().unwrap()],
        Some(Value::Array(a)) => a.clone(),
        _ => Vec::new(),
    };
    for a in legacy {
        let aid = py_str_trim(Some(&a));
        if !aid.is_empty() && !seen.contains(&aid) {
            seen.push(aid.clone());
            out.push(AliasEntry {
                id: aid.clone(),
                name: aid,
            });
        }
    }
    out
}

/// 快照 + 文件元数据（热读用）。
struct StoreState {
    snapshot: Arc<Registry>,
    mtime_ns: u128,
    len: u64,
}

/// registry 热读：按 `(mtime_ns, len)` 变化重读，失败保留旧快照（不 panic）。
pub struct RegistryStore {
    path: PathBuf,
    state: Mutex<StoreState>,
}

fn file_stamp(path: &Path) -> std::io::Result<(u128, u64)> {
    let md = std::fs::metadata(path)?;
    let mtime_ns = md
        .modified()?
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    Ok((mtime_ns, md.len()))
}

impl RegistryStore {
    /// 加载首份快照。首份加载失败 → `Err`（调用方决定退出）。
    pub fn new(path: &Path) -> Result<RegistryStore, RegistryError> {
        let snapshot = Registry::load(path)?;
        let (mtime_ns, len) = file_stamp(path).unwrap_or((0, 0));
        Ok(RegistryStore {
            path: path.to_path_buf(),
            state: Mutex::new(StoreState {
                snapshot: Arc::new(snapshot),
                mtime_ns,
                len,
            }),
        })
    }

    /// 当前快照；文件 `(mtime_ns, len)` 变化时重读并替换。
    /// 重读失败 → 保留旧快照并 `eprintln!` 告警（下次调用会再试）。
    pub fn current(&self) -> Arc<Registry> {
        let stamp = file_stamp(&self.path);
        let mut st = match self.state.lock() {
            Ok(g) => g,
            Err(poisoned) => poisoned.into_inner(),
        };
        let (mtime_ns, len) = match stamp {
            Ok(s) => s,
            Err(e) => {
                eprintln!(
                    "registry 热读失败，保留旧快照 {}: {}",
                    self.path.display(),
                    e
                );
                return st.snapshot.clone();
            }
        };
        if mtime_ns != st.mtime_ns || len != st.len {
            match Registry::load(&self.path) {
                Ok(reg) => {
                    st.snapshot = Arc::new(reg);
                    st.mtime_ns = mtime_ns;
                    st.len = len;
                }
                Err(e) => {
                    eprintln!("registry 热读失败，保留旧快照: {}", e);
                }
            }
        }
        st.snapshot.clone()
    }

    /// 当前快照的 `version`。
    pub fn config_version(&self) -> u64 {
        self.current().version()
    }

    /// 当前快照对应文件的 mtime（Unix 纳秒）。
    pub fn config_mtime_ns(&self) -> u128 {
        match self.state.lock() {
            Ok(g) => g.mtime_ns,
            Err(poisoned) => poisoned.into_inner().mtime_ns,
        }
    }
}
