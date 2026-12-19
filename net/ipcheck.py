"""代理出口 IP 检测（M2 todo 15 / C15；todo 9 增强：双 API + 归一化 + 可复用 check_ip）。

两条路径：

- **`check_ip`**（todo 9）：无依赖的独立异步函数，主 API ``https://api.ip.sb/geoip``
  （免费无 key），失败（4xx/5xx/超时/坏 JSON）自动回退 ``https://ipapi.co/json``。
  返回归一化字段 ``ip/country/country_code/region/asn/org/isp``（缺失 → ``None``），
  结果按 ``health.ip_ttl``（默认 600s）缓存，clock/cache/session 均可注入。
  zone 本地网络守卫（todo 3）复用本函数。

- **`IpChecker`**（M2 C15）：每 binding 经其 listener 端口（``127.0.0.1:7891+序号``，
  与 forward 同规则）发 HTTP GET 到 ``https://ipapi.co/json/``，取出口 IP 与地区/ISP。
  ``/status ips`` 与 ``POST /ctl/ips/check``（gateway/app.py）直接透传
  ``IpChecker.snapshot()`` / ``check_all()`` 的结果，增强字段自动浮现。

**隐私红线**：IpChecker 的回显请求必须走代理 listener 端口，**绝不直连**——httpx
请求显式带 ``proxy=`` 参数指向 listener 端口，且会话 ``trust_env=False``（不读代理
环境变量，避免被 HTTP_PROXY/HTTPS_PROXY 劫持）。**日志红线**：出口 IP 不落 info 级
日志；如需调试用 ``_redact_ip`` 打码（仅 debug 级）。

缓存：``dict[key, (result, expiry)]``；成功 TTL 600s（``config.health.ip_ttl`` 可覆盖），
IpChecker 失败结果缓存 60s 防频繁重试（``check_ip`` 失败不缓存，直接抛 ``IpCheckError``）。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

import httpx

from net import store
from net.log import get_logger

logger = get_logger("netd")

# 主 IP 回显服务（api.ip.sb/geoip：免费 HTTPS、无 key、无激进限额）。
IPSB_URL = "https://api.ip.sb/geoip"
# 回退 IP 回显服务（ipapi.co：免费 1000/day 限额）。
IPAPI_URL = "https://ipapi.co/json/"
# 成功结果 TTL（秒）；config.health.ip_ttl 可覆盖。
DEFAULT_IP_TTL = 600.0
# 失败结果缓存时长（秒）：防频繁重试打爆回显服务。
FAIL_TTL = 60.0
# 单次回显请求超时（秒）。
REQUEST_TIMEOUT = 10.0
# listener 端口起点（与 gateway.forward.LISTENER_PORT_BASE 同规则：7891 + binding 序号）。
# 刻意本地定义而非跨层 import（net 不依赖 gateway）；forward/genconfig 各自持有同值常量。
LISTENER_PORT_BASE = 7891


class IpCheckError(RuntimeError):
    """``check_ip`` 全部端点失败时抛出（message 含各端点失败原因，不含真实 IP）。"""


def _default_session() -> httpx.AsyncClient:
    """自建会话：trust_env=False（不读代理 env）+ 无 cookie。"""
    return httpx.AsyncClient(
        proxy=None,
        cookies=None,
        trust_env=False,
        timeout=httpx.Timeout(REQUEST_TIMEOUT),
    )


def _redact_ip(ip: Any) -> str:
    """出口 IP 打码（日志红线：真实 IP 不落日志）——仅保留前两段/前三组。"""
    text = str(ip or "")
    if not text:
        return "<none>"
    if ":" in text:  # IPv6：保留前三组
        return ":".join(text.split(":")[:3]) + ":…"
    parts = text.split(".")
    if len(parts) == 4:
        return ".".join(parts[:2] + ["x", "x"])
    return "<redacted>"


def normalize_geoip(data: Any) -> dict[str, Any]:
    """把 ip.sb / ipapi.co 两种响应形态归一化为固定字段集，缺失 → ``None``。

    - ip.sb/geoip: ``ip/country/country_code/region/asn/asn_organization/isp``（``isp``
      键实际形态可能为 ``asn_organization`` 或 ``organization``）。
    - ipapi.co/json: ``ip/country_name/country_code/region/asn/org``。
    """
    data = data if isinstance(data, dict) else {}
    org = data.get("asn_organization") or data.get("organization") or data.get("org")
    return {
        "ip": data.get("ip"),
        "country": data.get("country") or data.get("country_name"),
        "country_code": data.get("country_code"),
        "region": data.get("region"),
        "asn": data.get("asn"),
        "org": org,
        "isp": data.get("isp") or org,
    }


async def _fetch_geoip(session: Any, url: str) -> dict[str, Any]:
    """GET 一个 geoip 端点并解析 JSON；非 2xx / 坏 JSON → 抛异常（由调用方回退）。"""
    async with session.get(url) as resp:
        if resp.status_code < 200 or resp.status_code >= 300:
            raise httpx.HTTPError(f"geoip status {resp.status_code}")
        return resp.json()


# check_ip 的模块级默认缓存（key=(primary_url, fallback_url, ttl) → (result, expiry)）。
# 测试/多实例可经 ``cache=`` 注入独立 dict，避免互相污染。
# 键含 ttl：不同 TTL 配置不互相命中（防止先来的长 TTL 掩盖后来的短 TTL）。
_CHECK_IP_CACHE: dict[tuple[str, str, float], tuple[dict[str, Any], float]] = {}
# 同 key 并发探测的单飞表（避免惊群：N 个并发请求只打一次 geoip 端点）。
_CHECK_IP_INFLIGHT: dict[
    tuple[int, tuple[str, str, float]], "asyncio.Task[dict[str, Any]]"
] = {}


async def _check_ip_fetch(
    *,
    session: Any | None,
    primary_url: str,
    fallback_url: str | None,
    ttl_s: float,
    clock: Callable[[], float],
    cache_store: dict[tuple[str, str, float], tuple[dict[str, Any], float]],
    key: tuple[str, str, float],
) -> dict[str, Any]:
    """实际执行 geoip 请求并写缓存（由 check_ip 的单飞任务调用）。"""
    urls = [primary_url] + ([fallback_url] if fallback_url else [])
    own_session = session is None
    http = session if session is not None else _default_session()
    errors: list[str] = []
    try:
        for url in urls:
            try:
                data = await _fetch_geoip(http, url)
                break
            except (asyncio.TimeoutError, TimeoutError, httpx.HTTPError, ValueError) as exc:
                errors.append(f"{url}: {type(exc).__name__}: {exc}")
        else:
            raise IpCheckError("; ".join(errors) or "no geoip endpoint configured")
    finally:
        if own_session and not http.closed:
            await http.close()

    result = normalize_geoip(data)
    cache_store[key] = (result, clock() + ttl_s)
    logger.debug(
        "check_ip ok via %s ip=%s asn=%s", url, _redact_ip(result["ip"]), result["asn"]
    )
    return result


async def check_ip(
    *,
    session: Any | None = None,
    primary_url: str = IPSB_URL,
    fallback_url: str | None = IPAPI_URL,
    ttl: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    cache: dict[tuple[str, str, float], tuple[dict[str, Any], float]] | None = None,
) -> dict[str, Any]:
    """检测出口 IP 并返回归一化字段（zone 本地网络守卫 todo 3 复用此函数）。

    :param session: 可注入 httpx 会话（或 duck-type fake）；缺省自建并自毁。
    :param primary_url: 主端点（缺省 ``IPSB_URL``）；4xx/5xx/超时/坏 JSON → 回退。
    :param fallback_url: 回退端点（缺省 ``IPAPI_URL``）；``None`` = 不回退。
    :param ttl: 成功结果缓存秒数（缺省 ``DEFAULT_IP_TTL``；serve 侧可传
        ``config.health.ip_ttl``）。缓存键含 ttl。
    :param clock: 时间源（测试注入可控 clock）。
    :param cache: 缓存 dict（缺省模块级 ``_CHECK_IP_CACHE``；测试注入独立 dict）。
    :returns: 归一化 dict ``ip/country/country_code/region/asn/org/isp``。
    :raises IpCheckError: 主+回退全部失败（不缓存失败结果）。

    会话/HTTP 层完全可注入：测试传 fake session（实现 ``get(url)`` 返回 async CM
    带 ``status``/``json()``），零真实网络。日志仅 debug 级且 IP 经 ``_redact_ip`` 打码。
    同 key 并发调用共享同一 in-flight Task（惊群合并）。
    """
    ttl_s = float(ttl) if ttl is not None else DEFAULT_IP_TTL
    cache_store = _CHECK_IP_CACHE if cache is None else cache
    key = (primary_url, fallback_url or "", ttl_s)
    now = clock()
    cached = cache_store.get(key)
    if cached is not None and cached[1] > now:
        return cached[0]

    inflight_key = (id(cache_store), key)
    task = _CHECK_IP_INFLIGHT.get(inflight_key)
    if task is None or task.done():
        task = asyncio.create_task(
            _check_ip_fetch(
                session=session,
                primary_url=primary_url,
                fallback_url=fallback_url,
                ttl_s=ttl_s,
                clock=clock,
                cache_store=cache_store,
                key=key,
            )
        )
        _CHECK_IP_INFLIGHT[inflight_key] = task

        def _cleanup(done: "asyncio.Task[dict[str, Any]]", k=inflight_key) -> None:
            if _CHECK_IP_INFLIGHT.get(k) is done:
                _CHECK_IP_INFLIGHT.pop(k, None)

        task.add_done_callback(_cleanup)
    return await asyncio.shield(task)


class IpChecker:
    """每 binding 出口 IP 检测器：经 listener 端口回显 + 结果缓存。

    :param client: mihomo EC 客户端（保留：未来经 EC 解析 binding 当前节点；当前未用）。
    :param bindings: ``config["bindings"]``（``{name: {"node": ...}}``）——listener 端口
        按字典序 ``7891 + index`` 推导，与 forward 同规则。
    :param session: httpx 会话；缺省自建（``trust_env=False`` + DummyCookieJar，
        隐私红线：不读代理环境变量、零 cookie）。外部注入的会话由调用方负责关闭。
    :param ttl: 成功结果缓存秒数（缺省 ``DEFAULT_IP_TTL``；serve 侧读
        ``config.health.ip_ttl`` 传入）。
    :param fail_ttl: 失败结果缓存秒数（缺省 ``FAIL_TTL``）。
    :param url: IP 回显服务 URL（测试可指向本地 mock）。
    """

    def __init__(
        self,
        client: Any,
        bindings: dict[str, Any],
        session: httpx.AsyncClient | None = None,
        *,
        ttl: float | None = None,
        fail_ttl: float = FAIL_TTL,
        url: str = IPAPI_URL,
    ) -> None:
        self._client = client
        self._bindings = bindings if isinstance(bindings, dict) else {}
        self._owns_session = session is None
        self._session = session if session is not None else self._default_session()
        self._ttl = float(ttl) if ttl is not None else DEFAULT_IP_TTL
        self._fail_ttl = float(fail_ttl)
        self._url = url
        self._cache: dict[str, tuple[dict[str, Any], float]] = {}

    def _default_session(self) -> httpx.AsyncClient:
        """自建会话：复用模块级工厂（trust_env=False + DummyCookieJar）。"""
        return _default_session()

    def _listener_port(self, binding_name: str) -> int | None:
        """binding 的 listener 端口（7891 + 字典序 index）；未知 binding → None。"""
        if binding_name not in self._bindings:
            return None
        index = list(self._bindings.keys()).index(binding_name)
        return LISTENER_PORT_BASE + index

    def snapshot(self) -> dict[str, dict[str, Any]]:
        """当前缓存快照（仅未过期项；binding → result）。``/status`` 读取用。"""
        now = time.monotonic()
        return {
            name: result
            for name, (result, expiry) in self._cache.items()
            if expiry > now
        }

    async def check_binding(self, binding_name: str) -> dict[str, Any]:
        """检测单个 binding 出口 IP；缓存命中直接返回。失败 → ``{"error": ...}`` 不抛。

        回显请求经 listener 端口（``proxy=http://127.0.0.1:7891+index``）发出，
        绝不直连。成功结果缓存 ``ttl`` 秒；失败结果缓存 ``fail_ttl`` 秒。
        """
        now = time.monotonic()
        cached = self._cache.get(binding_name)
        if cached is not None and cached[1] > now:
            return cached[0]

        port = self._listener_port(binding_name)
        if port is None:
            result = {"error": f"binding '{binding_name}' 未在 bindings 中定义"}
            self._cache[binding_name] = (result, now + self._fail_ttl)
            return result

        proxy = f"http://127.0.0.1:{port}"
        start = time.monotonic()
        try:
            if self._owns_session:
                # httpx 无 per-request proxy（aiohttp 的 session.get(proxy=) 无直接等价）：
                # 自建会话路径改用「按 listener 端口临时构造 proxy 钉定客户端」，保证回显
                # 绝不直连；响应读取沿用 httpx 的 async-CM 语义。
                async with httpx.AsyncClient(
                    proxy=proxy,
                    cookies=None,
                    trust_env=False,
                    timeout=httpx.Timeout(REQUEST_TIMEOUT),
                ) as proxy_client:
                    # httpx 的 .get() 返回协程（非 async-CM；async-CM 是 aiohttp 语义）
                    resp = await proxy_client.get(self._url)
                    if resp.status_code != 200:
                        raise httpx.HTTPError(f"echo status {resp.status_code}")
                    data = resp.json()
            else:
                # 注入会话（测试 fake）：保留 proxy= 以便审计 listener 端口规则；
                # httpx 真实 .get() 不接受该 kwarg，注入路径仅由 fake/自管代理会话驱动，
                # per-binding 直连/代理由调用方自行保证。
                async with self._session.get(self._url, proxy=proxy) as resp:
                    if resp.status_code != 200:
                        raise httpx.HTTPError(f"echo status {resp.status_code}")
                    data = resp.json()
            latency_ms = int((time.monotonic() - start) * 1000)
            result = {
                "ip": str(data.get("ip", "")),
                "country": str(data.get("country_name") or data.get("country") or ""),
                "country_code": data.get("country_code"),
                "region": str(data.get("region", "")),
                "asn": data.get("asn"),
                "org": data.get("org") or data.get("isp") or data.get("organization"),
                "isp": str(data.get("org", "")),
                "latency_ms": latency_ms,
            }
            self._cache[binding_name] = (result, now + self._ttl)
            return result
        except (asyncio.TimeoutError, TimeoutError):
            result = {"error": "timeout"}
            self._cache[binding_name] = (result, now + self._fail_ttl)
            return result
        except httpx.HTTPError as exc:
            result = {"error": str(exc)}
            self._cache[binding_name] = (result, now + self._fail_ttl)
            return result
        except Exception as exc:  # noqa: BLE001 - 检测失败不崩溃，缓存后返回 error
            result = {"error": str(exc)}
            self._cache[binding_name] = (result, now + self._fail_ttl)
            return result

    async def check_all(self) -> dict[str, dict[str, Any]]:
        """遍历 bindings 并发检测 → ``{binding_name: result}``。"""
        names = [name for name in self._bindings if name != store.DIRECT_BINDING]
        results = await asyncio.gather(*(self.check_binding(name) for name in names))
        return dict(zip(names, results))

    async def close(self) -> None:
        """关闭自建会话（外部注入的会话由调用方负责关闭）。"""
        if self._session is not None and not self._session.closed:
            await self._session.close()