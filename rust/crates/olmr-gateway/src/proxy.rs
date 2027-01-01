//! 提供者绕行四态（proxy_mode）纯逻辑，逐条移植 `gateway/proxy_mode.py`。
//!
//! - `inherit`：现行为（cfg.proxy 有则用，无则直连）
//! - `direct`：忽略 cfg.proxy，永不代理
//! - `always`：强制代理；无 proxy → `ProxyConfigError`（明确配置错误，不静默直连）
//! - `on_error`：先直连；仅连接级失败用代理重试一次；读超时/4xx/5xx 不重试
//!
//! 不 import 网络层：本模块无 I/O、无新依赖。

use serde_json::Value;
use std::collections::{BTreeMap, HashMap};
use std::sync::{Arc, Mutex};

/// 可选枚举（对齐 `gateway/proxy_mode.py:17`）。
pub const MODES: [&str; 4] = ["inherit", "direct", "always", "on_error"];

/// 代理 URL 允许前缀（对齐 `gateway/proxy_mode.py:18`）。
pub const PROXY_PREFIXES: [&str; 3] = ["http://", "https://", "socks5://"];

/// 可执行代理计划（对齐 `gateway/proxy_mode.py:27`）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProxyPlan {
    pub mode: String,
    pub proxy: Option<String>,
    pub fallback_proxy: Option<String>,
}

/// proxy_mode 配置错误（对齐 `gateway/proxy_mode.py:22`）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProxyConfigError(pub String);

impl std::fmt::Display for ProxyConfigError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for ProxyConfigError {}

/// 枚举拼接文案（对齐 Python `' / '.join(MODES)`）。
pub const MODES_JOINED: &str = "inherit / direct / always / on_error";

/// P6：代理 URL 复用 http(s)/socks5 校验；空值通过，非法返回中文错误
/// （对齐 `gateway/proxy_mode.py:52`）。
pub fn validate_proxy_url(proxy: Option<&str>) -> Option<String> {
    let p = proxy.unwrap_or("").trim();
    if !p.is_empty() && !PROXY_PREFIXES.iter().any(|pre| p.starts_with(pre)) {
        return Some("proxy 须为 http(s):// 或 socks5:// 开头".to_string());
    }
    None
}

/// P1：proxy_mode 白名单枚举校验；缺省/空串通过，非法返回中文错误
/// （对齐 `gateway/proxy_mode.py:60`）。
pub fn validate_mode(value: Option<&str>) -> Option<String> {
    let raw = match value {
        None => return None,
        Some("") => return None,
        Some(v) => v,
    };
    let mode = raw.trim();
    if !MODES.contains(&mode) {
        return Some(format!("proxy_mode 须为 {} 之一", MODES_JOINED));
    }
    None
}

fn value_trimmed(v: Option<&Value>) -> String {
    match v {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(s)) => s.trim().to_string(),
        Some(other) => other.to_string().trim().to_string(),
    }
}

/// 后端 cfg.proxy_mode 优先；缺省或 inherit 时回落 settings.net_proxy_mode；
/// 全局也缺省/inherit → inherit。非法值报 `ProxyConfigError`
/// （对齐 `gateway/proxy_mode.py:70`）。
pub fn resolve_mode(cfg: &Value, global_default: &str) -> Result<String, ProxyConfigError> {
    let mut mode = value_trimmed(cfg.get("proxy_mode"));
    if mode.is_empty() {
        mode = "inherit".to_string();
    }
    if !MODES.contains(&mode.as_str()) {
        return Err(ProxyConfigError(format!(
            "proxy_mode 取值非法：{mode}（可选 {}）",
            MODES_JOINED
        )));
    }
    if mode != "inherit" {
        return Ok(mode);
    }
    let mut g = global_default.trim().to_string();
    if g.is_empty() {
        g = "inherit".to_string();
    }
    if !MODES.contains(&g.as_str()) {
        return Err(ProxyConfigError(format!(
            "全局 net_proxy_mode 取值非法：{g}（可选 {}）",
            MODES_JOINED
        )));
    }
    Ok(g)
}

/// 把四态解析成可执行的代理计划；本地后端忽略绕行（原样直连）
/// （对齐 `gateway/proxy_mode.py:89` `plan_for`）。
pub fn plan_for(
    cfg: &Value,
    global_default: &str,
    legacy_proxy: Option<&str>,
    online: bool,
) -> Result<ProxyPlan, ProxyConfigError> {
    if !online {
        return Ok(ProxyPlan {
            mode: "inherit".to_string(),
            proxy: None,
            fallback_proxy: None,
        });
    }
    let mode = resolve_mode(cfg, global_default)?;
    let proxy: Option<String> = legacy_proxy
        .map(|p| p.trim().to_string())
        .filter(|p| !p.is_empty());
    match mode.as_str() {
        "inherit" => Ok(ProxyPlan {
            mode,
            proxy,
            fallback_proxy: None,
        }),
        "direct" => Ok(ProxyPlan {
            mode,
            proxy: None,
            fallback_proxy: None,
        }),
        "always" => {
            let p = proxy.ok_or_else(|| {
                ProxyConfigError(
                    "proxy_mode=always 但未配置 proxy（请填写代理地址或改为 direct/inherit）"
                        .to_string(),
                )
            })?;
            if let Some(err) = validate_proxy_url(Some(&p)) {
                return Err(ProxyConfigError(format!("proxy_mode=always：{err}")));
            }
            Ok(ProxyPlan {
                mode,
                proxy: Some(p),
                fallback_proxy: None,
            })
        }
        // on_error：先直连；有 proxy 才保留兜底（无 proxy 等价直连，不报错）
        _ => Ok(ProxyPlan {
            mode,
            proxy: None,
            fallback_proxy: proxy,
        }),
    }
}

/// provider 维度计数：key=provider 名，value=已发起的 on_error 代理重试次数
/// （对齐 `gateway/proxy_mode.py:34/37/44`；P1.2 不暴露 API）。
#[derive(Debug, Clone, Default)]
pub struct BypassCounter {
    counts: Arc<Mutex<HashMap<String, u64>>>,
}

impl BypassCounter {
    pub fn new() -> Self {
        Self::default()
    }

    /// 记录一次 on_error 直连失败后的代理重试；返回该 provider 累计次数。
    pub fn note(&self, provider: &str) -> u64 {
        let key = if provider.is_empty() { "?" } else { provider };
        let mut guard = self.counts.lock().unwrap_or_else(|e| e.into_inner());
        let c = guard.entry(key.to_string()).or_insert(0);
        *c += 1;
        *c
    }

    /// 指标视图：provider → 累计次数。
    pub fn snapshot(&self) -> BTreeMap<String, u64> {
        let guard = self.counts.lock().unwrap_or_else(|e| e.into_inner());
        guard.iter().map(|(k, v)| (k.clone(), *v)).collect()
    }
}

/// 仅连接级网络失败可重试（对齐 `gateway/proxy_mode.py:116` 语义）：
/// 连接阶段（响应头之前）内的连接错误/连接超时；响应头之后一律 false。
pub fn is_connect_error(phase_connect: bool, is_connect: bool, is_timeout: bool) -> bool {
    phase_connect && (is_connect || is_timeout)
}
