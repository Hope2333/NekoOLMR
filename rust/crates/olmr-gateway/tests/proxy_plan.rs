//! 代理四模式纯逻辑测试（P1.2 T1），逐条镜像 `tests/test_proxy_mode.py` 的 plan 层语义。

use olmr_gateway::proxy::{
    is_connect_error, plan_for, resolve_mode, validate_mode, validate_proxy_url, BypassCounter,
    ProxyConfigError, ProxyPlan, MODES, PROXY_PREFIXES,
};
use serde_json::json;

const PROXY: &str = "http://127.0.0.1:7890";

fn plan(mode: &str, proxy: Option<&str>, fallback: Option<&str>) -> ProxyPlan {
    ProxyPlan {
        mode: mode.to_string(),
        proxy: proxy.map(str::to_string),
        fallback_proxy: fallback.map(str::to_string),
    }
}

#[test]
fn inherit_with_and_without_proxy() {
    let with_p = plan_for(&json!({"proxy_mode": "inherit"}), "inherit", Some(PROXY), true).unwrap();
    assert_eq!(with_p, plan("inherit", Some(PROXY), None));
    let no_p = plan_for(&json!({}), "inherit", None, true).unwrap();
    assert_eq!(no_p, plan("inherit", None, None));
    // 空白 proxy 归一为 None
    let blank = plan_for(&json!({}), "inherit", Some("   "), true).unwrap();
    assert_eq!(blank, plan("inherit", None, None));
}

#[test]
fn direct_ignores_cfg_proxy() {
    let p = plan_for(&json!({"proxy_mode": "direct"}), "inherit", Some(PROXY), true).unwrap();
    assert_eq!(p, plan("direct", None, None));
}

#[test]
fn always_routes_through_proxy() {
    let p = plan_for(&json!({"proxy_mode": "always"}), "inherit", Some(PROXY), true).unwrap();
    assert_eq!(p, plan("always", Some(PROXY), None));
}

#[test]
fn always_without_proxy_is_exact_config_error() {
    let err = plan_for(&json!({"proxy_mode": "always"}), "inherit", None, true).unwrap_err();
    assert_eq!(
        err,
        ProxyConfigError(
            "proxy_mode=always 但未配置 proxy（请填写代理地址或改为 direct/inherit）".to_string()
        )
    );
    let err2 = plan_for(&json!({"proxy_mode": "always"}), "inherit", Some("  "), true).unwrap_err();
    assert_eq!(err2, err);
}

#[test]
fn enum_and_url_validation_messages() {
    assert_eq!(MODES, ["inherit", "direct", "always", "on_error"]);
    assert_eq!(PROXY_PREFIXES, ["http://", "https://", "socks5://"]);

    // validate_mode：None/空串通过；非法/纯空白报错
    assert_eq!(validate_mode(None), None);
    assert_eq!(validate_mode(Some("")), None);
    assert_eq!(validate_mode(Some("direct")), None);
    assert_eq!(validate_mode(Some(" inherit ")), None);
    assert_eq!(
        validate_mode(Some("free-text")),
        Some("proxy_mode 须为 inherit / direct / always / on_error 之一".to_string())
    );
    assert_eq!(
        validate_mode(Some("   ")),
        Some("proxy_mode 须为 inherit / direct / always / on_error 之一".to_string())
    );

    // validate_proxy_url：空值通过；合法前缀通过；非法报错
    assert_eq!(validate_proxy_url(None), None);
    assert_eq!(validate_proxy_url(Some("")), None);
    assert_eq!(validate_proxy_url(Some(PROXY)), None);
    assert_eq!(validate_proxy_url(Some("https://p.example")), None);
    assert_eq!(validate_proxy_url(Some("socks5://127.0.0.1:1080")), None);
    assert_eq!(
        validate_proxy_url(Some("ftp://x:1")),
        Some("proxy 须为 http(s):// 或 socks5:// 开头".to_string())
    );

    // resolve_mode 非法枚举文案
    assert_eq!(
        resolve_mode(&json!({"proxy_mode": "free-text"}), "inherit").unwrap_err(),
        ProxyConfigError(
            "proxy_mode 取值非法：free-text（可选 inherit / direct / always / on_error）".to_string()
        )
    );
    // 全局非法文案
    assert_eq!(
        resolve_mode(&json!({}), "bogus").unwrap_err(),
        ProxyConfigError(
            "全局 net_proxy_mode 取值非法：bogus（可选 inherit / direct / always / on_error）"
                .to_string()
        )
    );
    // always 非法 URL 包装
    let err = plan_for(
        &json!({"proxy_mode": "always"}),
        "inherit",
        Some("ftp://bad:1"),
        true,
    )
    .unwrap_err();
    assert_eq!(
        err,
        ProxyConfigError("proxy_mode=always：proxy 须为 http(s):// 或 socks5:// 开头".to_string())
    );
}

#[test]
fn global_default_and_provider_override() {
    // 全局 direct：cfg 缺省 / 显式 inherit 都回落全局 direct
    let inherited = plan_for(&json!({}), "direct", Some(PROXY), true).unwrap();
    assert_eq!(inherited, plan("direct", None, None));
    let explicit_inherit = plan_for(&json!({"proxy_mode": "inherit"}), "direct", Some(PROXY), true).unwrap();
    assert_eq!(explicit_inherit, plan("direct", None, None));

    // cfg 显式非 inherit 压过全局
    let overridden = plan_for(&json!({"proxy_mode": "always"}), "direct", Some(PROXY), true).unwrap();
    assert_eq!(overridden, plan("always", Some(PROXY), None));

    // 全局缺省/空串 → inherit
    let g_empty = resolve_mode(&json!({}), "").unwrap();
    assert_eq!(g_empty, "inherit");
    assert_eq!(resolve_mode(&json!({"proxy_mode": "  "}), "direct").unwrap(), "direct");
}

#[test]
fn on_error_plan_and_local_backend() {
    // on_error：先直连，proxy 进 fallback
    let oe = plan_for(&json!({"proxy_mode": "on_error"}), "inherit", Some(PROXY), true).unwrap();
    assert_eq!(oe, plan("on_error", None, Some(PROXY)));
    // 无 proxy 的 on_error 等价直连，不报错
    let oe_none = plan_for(&json!({"proxy_mode": "on_error"}), "inherit", None, true).unwrap();
    assert_eq!(oe_none, plan("on_error", None, None));

    // 非 online 后端：即使 always 也原样直连，全 None
    let local = plan_for(
        &json!({"proxy_mode": "always"}),
        "inherit",
        Some(PROXY),
        false,
    )
    .unwrap();
    assert_eq!(local, plan("inherit", None, None));
    // 非 online 时非法枚举也不报错（忽略绕行）
    let local_bad = plan_for(&json!({"proxy_mode": "bogus"}), "bogus", Some(PROXY), false).unwrap();
    assert_eq!(local_bad, plan("inherit", None, None));
}

#[test]
fn bypass_counter_counts() {
    let c = BypassCounter::new();
    assert_eq!(c.note("p-agnes"), 1);
    assert_eq!(c.note("p-agnes"), 2);
    assert_eq!(c.note("p-other"), 1);
    assert_eq!(c.note(""), 1); // 空 provider → "?"
    assert_eq!(c.note(""), 2);
    let snap = c.snapshot();
    assert_eq!(snap.get("p-agnes"), Some(&2));
    assert_eq!(snap.get("p-other"), Some(&1));
    assert_eq!(snap.get("?"), Some(&2));
    assert_eq!(snap.len(), 3);
    // 克隆共享同一计数（Arc）
    let c2 = c.clone();
    assert_eq!(c2.note("p-agnes"), 3);
    assert_eq!(c.snapshot().get("p-agnes"), Some(&3));
}

#[test]
fn is_connect_error_phases() {
    // 连接阶段内：连接错误或连接超时 → true
    assert!(is_connect_error(true, true, false));
    assert!(is_connect_error(true, false, true));
    assert!(is_connect_error(true, true, true));
    assert!(!is_connect_error(true, false, false));
    // 响应头之后一律 false（读超时不重试）
    assert!(!is_connect_error(false, true, false));
    assert!(!is_connect_error(false, false, true));
    assert!(!is_connect_error(false, false, false));
}
