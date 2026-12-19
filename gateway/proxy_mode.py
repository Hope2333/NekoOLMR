"""提供者绕行四态（proxy_mode）纯逻辑（D3 / P2 / P6）。

不 import gateway：供 gateway.py 与单测共用。
- inherit：现行为（cfg.proxy 有则用，无则直连）
- direct：忽略 cfg.proxy，永不代理
- always：强制代理；无 proxy → ProxyConfigError（明确配置错误，不静默直连）
- on_error：先直连；仅连接级失败（ConnectError/ConnectTimeout/DNS）用代理重试一次；
  ReadTimeout/流中断/4xx/5xx 不重试（请求可能已到达上游/已计费）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

MODES: tuple[str, ...] = ("inherit", "direct", "always", "on_error")
_PROXY_PREFIXES: tuple[str, ...] = ("http://", "https://", "socks5://")
_CONNECT_ERROR_TYPES = (httpx.ConnectError, httpx.ConnectTimeout)


class ProxyConfigError(RuntimeError):
    """proxy_mode 配置错误（非法枚举 / always 缺 proxy / proxy URL 非法）。"""


@dataclass(frozen=True)
class ProxyPlan:
    mode: str
    proxy: str | None = None
    fallback_proxy: str | None = None


# provider 维度计数：key=backend.name，value=已发起的 on_error 代理重试次数。
_NET_BYPASS_RETRIES: dict[str, int] = {}


def note_bypass_retry(provider: str) -> int:
    """记录一次 on_error 直连失败后的代理重试；返回该 provider 累计次数。"""
    key = str(provider or "?")
    _NET_BYPASS_RETRIES[key] = int(_NET_BYPASS_RETRIES.get(key, 0)) + 1
    return _NET_BYPASS_RETRIES[key]


def bypass_retries() -> dict[str, Any]:
    """指标视图：总数 + provider 维度明细。"""
    return {
        "total": sum(_NET_BYPASS_RETRIES.values()),
        "by_provider": dict(_NET_BYPASS_RETRIES),
    }


def validate_proxy_url(proxy: str | None) -> str | None:
    """P6：代理 URL 复用 http(s)/socks5 校验；空值通过，非法返回中文错误。"""
    p = str(proxy or "").strip()
    if p and not p.startswith(_PROXY_PREFIXES):
        return "proxy 须为 http(s):// 或 socks5:// 开头"
    return None


def validate_mode(value: Any) -> str | None:
    """P1：proxy_mode 白名单枚举校验；缺省/空串通过，非法返回中文错误。"""
    if value in (None, ""):
        return None
    mode = str(value).strip()
    if mode not in MODES:
        return f"proxy_mode 须为 {' / '.join(MODES)} 之一"
    return None


def resolve_mode(cfg: dict[str, Any] | None, global_default: Any = "inherit") -> str:
    """后端 cfg.proxy_mode 优先；缺省或 inherit 时回落 settings.net_proxy_mode；
    全局也缺省/inherit → inherit（现行为）。非法值抛 ProxyConfigError。"""
    raw = (cfg or {}).get("proxy_mode")
    mode = str(raw).strip() if raw is not None else ""
    if mode == "":
        mode = "inherit"
    if mode not in MODES:
        raise ProxyConfigError(f"proxy_mode 取值非法：{mode}（可选 {' / '.join(MODES)}）")
    if mode != "inherit":
        return mode
    g = str(global_default).strip() if global_default is not None else ""
    if g == "":
        g = "inherit"
    if g not in MODES:
        raise ProxyConfigError(f"全局 net_proxy_mode 取值非法：{g}（可选 {' / '.join(MODES)}）")
    return g


def plan_for(
    cfg: dict[str, Any] | None,
    global_default: Any = "inherit",
    legacy_proxy: str | None = None,
    *,
    online: bool = True,
) -> ProxyPlan:
    """把四态解析成可执行的代理计划；本地后端忽略绕行（原样直连）。"""
    if not online:
        return ProxyPlan("inherit", None, None)
    mode = resolve_mode(cfg, global_default)
    proxy = str(legacy_proxy).strip() if legacy_proxy else None
    if mode == "inherit":
        return ProxyPlan("inherit", proxy, None)
    if mode == "direct":
        return ProxyPlan("direct", None, None)
    if mode == "always":
        if not proxy:
            raise ProxyConfigError("proxy_mode=always 但未配置 proxy（请填写代理地址或改为 direct/inherit）")
        err = validate_proxy_url(proxy)
        if err:
            raise ProxyConfigError(f"proxy_mode=always：{err}")
        return ProxyPlan("always", proxy, None)
    # on_error：先直连；有 proxy 才保留兜底（无 proxy 等价直连，不报错）
    return ProxyPlan("on_error", None, proxy)


def is_connect_error(exc: BaseException) -> bool:
    """仅连接级网络失败（ConnectError / ConnectTimeout / DNS 解析类）可重试。"""
    return isinstance(exc, _CONNECT_ERROR_TYPES)
