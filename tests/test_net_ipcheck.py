"""出口 IP 检测与脱敏测试（nekorouter net/ipcheck 1:1 迁入，aiohttp→httpx 换型）。

覆盖（自 nekorouter/tests/test_ipcheck.py 移植，仅替换传输层伪造对象）：
- ``check_binding``：经 listener 端口（``proxy=http://127.0.0.1:7891+index``，与 forward 同规则）
  请求 IP 回显服务；结果解析（ip/country/region/isp/latency_ms）；未知 binding → error。
- 缓存：TTL 内命中不重复请求；过期重查；失败结果缓存（fail_ttl）防频繁重试。
- 超时 / 回显非 200 → ``{"error": ...}`` 不崩溃。
- ``check_all``：遍历 bindings 并发检测 → ``{binding_name: result}``。
- 配置契约：``config.health.ip_ttl`` 默认 600（可覆盖 TTL）。
- ``check_ip``：主端点成功 → 归一化字段；主端点 5xx/超时 → 回退 ipapi.co；字段归一化
  （缺失 → None）；TTL 缓存（可注入 clock/cache）；双端点全失败 → ``IpCheckError``；
  ``fallback_url=None`` 禁用回退。
- ``check_binding`` 增强字段（country_code/asn/org）浮现。
- 新增（plan 验收）：固定 JSON → ``check_ip`` 解析出 ip/country；``_redact_ip`` 打码
  结果 != 原始 IP。

传输层换型说明：
- 原 aiohttp ``FakeResponse``/``FakeSession``（async context manager + ``json()``）保留同一
  形状——ipcheck 消费端（``_fetch_geoip``/``check_binding``）本就以 ``async with session.get(...)``
  取响应，httpx 同为 async-CM，故 fake 无需改动语义；仅把状态属性 ``status`` → ``status_code``。
- 真实 ``httpx.AsyncClient`` 由 ``net.ipcheck`` 顶层导入；两个解释器（/usr/bin/python3 与
  ~/.venvs/oxr）均装 httpx 0.28.1，故 fake 路径与真实路径都无需懒加载。

未移植：原套件中 4 个 gateway app 接线用例（``/status ips`` / ``POST /ctl/ips/check``，
依赖 ``gateway.app.create_app`` + aiohttp ``TestClient``/``TestServer``）——NekoOLMR net 层
不含 gateway，超出本任务（todo 6 仅迁 net/ipcheck.py）；其断言由 gateway 迁移任务承接。
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import pytest

from net import store
from net.ipcheck import (
    IPAPI_URL,
    IPSB_URL,
    IpChecker,
    IpCheckError,
    _redact_ip,
    check_ip,
    normalize_geoip,
)

ECHO_PAYLOAD = {
    "ip": "203.0.113.7",
    "country_name": "United States",
    "region": "California",
    "org": "AS15169 Google LLC",
}

# api.ip.sb/geoip 响应形态（主端点）。
IPSB_PAYLOAD = {
    "ip": "198.51.100.23",
    "country": "Japan",
    "country_code": "JP",
    "region": "Tokyo",
    "asn": 4713,
    "asn_organization": "NTT Communications Corporation",
}


class FakeResponse:
    """fake httpx 响应：async context manager + 同步 ``json()`` + ``status_code``。"""

    def __init__(
        self,
        status: int = 200,
        payload: dict | None = None,
        exc: Exception | None = None,
    ) -> None:
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self._exc = exc

    async def __aenter__(self) -> "FakeResponse":
        if self._exc is not None:
            raise self._exc
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False

    def json(self) -> dict:
        # httpx 语义：真实 Response.json() 为同步；消费端已从 aiohttp 的 ``await resp.json()``
        # 改为 ``resp.json()``（唯一 divergent case，见 evidence 映射表）。
        return self._payload


class FakeSession:
    """fake httpx 会话：记录 ``get(url, proxy)`` 调用，返回预设响应/异常。

    httpx 语义下 ``AsyncClient.closed`` 为属性、``close()`` 为协程——这里补齐，
    使 ``check_ip`` 的自建会话关闭分支可对注入 fake 安全走通。
    """

    def __init__(
        self,
        response: FakeResponse | None = None,
        exc: Exception | None = None,
        routes: dict[str, FakeResponse | Exception] | None = None,
    ) -> None:
        self.calls: list[tuple[str, str | None]] = []
        self._response = response
        self._exc = exc
        self._routes = routes or {}

    @property
    def closed(self) -> bool:
        return False

    async def close(self) -> None:
        return None

    def get(self, url: str, *, proxy: str | None = None, **kwargs: Any):
        # 注入路径仍记录 proxy（供 test_check_binding_goes_through_listener_port 审计
        # listener 端口规则）；httpx 真实 .get() 不接受该 kwarg，自建路径改走临时
        # proxy-pinned 客户端（见 ipcheck.check_binding 分支注释）。
        self.calls.append((url, proxy))
        route = self._routes.get(url)
        if isinstance(route, Exception):
            raise route
        if isinstance(route, FakeResponse):
            return route
        if self._exc is not None:
            raise self._exc
        return self._response or FakeResponse()


def _checker(bindings: dict, session: FakeSession, **kwargs: Any) -> IpChecker:
    return IpChecker(None, bindings, session, **kwargs)


# --- check_binding：经 listener 端口 + 结果解析 -----------------------------

async def _run_test_check_binding_goes_through_listener_port():
    """check_binding 经 listener 端口请求（proxy=127.0.0.1:7891+index）。"""
    bindings = {"muse": {"node": ""}, "hy3": {"node": ""}}
    session = FakeSession(response=FakeResponse(payload=ECHO_PAYLOAD))
    checker = _checker(bindings, session)
    await checker.check_binding("muse")
    assert session.calls == [(IPAPI_URL, "http://127.0.0.1:7891")]
    session.calls.clear()
    await checker.check_binding("hy3")
    assert session.calls == [(IPAPI_URL, "http://127.0.0.1:7892")]



def test_check_binding_goes_through_listener_port() -> None:
    asyncio.run(_run_test_check_binding_goes_through_listener_port()
)
async def _run_test_check_binding_parses_result():
    """结果解析：ip/country/region/isp/latency_ms。"""
    session = FakeSession(response=FakeResponse(payload=ECHO_PAYLOAD))
    checker = _checker({"muse": {"node": ""}}, session)
    result = await checker.check_binding("muse")
    assert result["ip"] == "203.0.113.7"
    assert result["country"] == "United States"
    assert result["region"] == "California"
    assert result["isp"] == "AS15169 Google LLC"
    assert isinstance(result["latency_ms"], int)



def test_check_binding_parses_result() -> None:
    asyncio.run(_run_test_check_binding_parses_result()
)
async def _run_test_check_binding_unknown_binding_error():
    """未知 binding → {"error": ...} 不崩溃、不发请求。"""
    session = FakeSession()
    checker = _checker({"muse": {"node": ""}}, session)
    result = await checker.check_binding("nope")
    assert "error" in result
    assert session.calls == []



def test_check_binding_unknown_binding_error() -> None:
    asyncio.run(_run_test_check_binding_unknown_binding_error())
# --- 缓存 -------------------------------------------------------------------

async def _run_test_cache_hit_no_second_request():
    """缓存命中（TTL 内）→ 不重复请求。"""
    session = FakeSession(response=FakeResponse(payload=ECHO_PAYLOAD))
    checker = _checker({"muse": {"node": ""}}, session)
    await checker.check_binding("muse")
    await checker.check_binding("muse")
    assert len(session.calls) == 1



def test_cache_hit_no_second_request() -> None:
    asyncio.run(_run_test_cache_hit_no_second_request()
)
async def _run_test_cache_expiry_rechecks():
    """TTL 过期 → 重新请求。"""
    session = FakeSession(response=FakeResponse(payload=ECHO_PAYLOAD))
    checker = _checker({"muse": {"node": ""}}, session, ttl=0.05)
    await checker.check_binding("muse")
    await asyncio.sleep(0.1)
    await checker.check_binding("muse")
    assert len(session.calls) == 2



def test_cache_expiry_rechecks() -> None:
    asyncio.run(_run_test_cache_expiry_rechecks()
)
async def _run_test_failure_cached_short_ttl():
    """失败结果缓存 fail_ttl：失败后立即重查不请求；过期后重查。"""
    session = FakeSession(exc=asyncio.TimeoutError())
    checker = _checker({"muse": {"node": ""}}, session, fail_ttl=0.05)
    result = await checker.check_binding("muse")
    assert result == {"error": "timeout"}
    # 失败缓存内：不重复请求
    await checker.check_binding("muse")
    assert len(session.calls) == 1
    # 失败缓存过期：重新请求
    await asyncio.sleep(0.1)
    await checker.check_binding("muse")
    assert len(session.calls) == 2



def test_failure_cached_short_ttl() -> None:
    asyncio.run(_run_test_failure_cached_short_ttl()
)
async def _run_test_timeout_returns_error():
    """超时 → {"error": "timeout"} 不崩溃。"""
    session = FakeSession(exc=asyncio.TimeoutError())
    checker = _checker({"muse": {"node": ""}}, session)
    result = await checker.check_binding("muse")
    assert result == {"error": "timeout"}



def test_timeout_returns_error() -> None:
    asyncio.run(_run_test_timeout_returns_error()
)
async def _run_test_http_error_returns_error():
    """回显非 200 → {"error": ...}。"""
    session = FakeSession(response=FakeResponse(status=500))
    checker = _checker({"muse": {"node": ""}}, session)
    result = await checker.check_binding("muse")
    assert "error" in result



def test_http_error_returns_error() -> None:
    asyncio.run(_run_test_http_error_returns_error())
# --- check_all --------------------------------------------------------------

async def _run_test_check_all_returns_all_bindings():
    """check_all 遍历 bindings 并发检测 → {binding: result}。"""
    session = FakeSession(response=FakeResponse(payload=ECHO_PAYLOAD))
    checker = _checker({"muse": {"node": ""}, "hy3": {"node": ""}}, session)
    results = await checker.check_all()
    assert set(results) == {"muse", "hy3"}
    assert results["muse"]["ip"] == "203.0.113.7"
    assert results["hy3"]["ip"] == "203.0.113.7"
    assert len(session.calls) == 2



def test_check_all_returns_all_bindings() -> None:
    asyncio.run(_run_test_check_all_returns_all_bindings())
# --- 配置契约 ---------------------------------------------------------------

# 模块导入期钉住真实 HOME，fake_home 在用例内把 HOME 指向 tmp。
_REAL_HOME = Path(os.path.expanduser("~"))


@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    """把 HOME 指向 tmp，使 load_config() 落在临时目录，绝不触碰真实用户目录。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


def test_config_has_ip_ttl(fake_home):
    """config.health.ip_ttl 默认 600（可覆盖 TTL）。"""
    config = store.load_config()
    assert config["health"]["ip_ttl"] == 600


# --- check_ip（todo 9）：双 API + 归一化 + 缓存 ------------------------------

async def _run_test_check_ip_primary_success_normalized():
    """主端点成功 → 归一化字段齐全，仅请求主端点。"""
    session = FakeSession(routes={IPSB_URL: FakeResponse(payload=IPSB_PAYLOAD)})
    result = await check_ip(session=session, cache={})
    assert session.calls == [(IPSB_URL, None)]
    assert result["ip"] == "198.51.100.23"
    assert result["country"] == "Japan"
    assert result["country_code"] == "JP"
    assert result["region"] == "Tokyo"
    assert result["asn"] == 4713
    assert result["org"] == "NTT Communications Corporation"
    assert result["isp"] == "NTT Communications Corporation"



def test_check_ip_primary_success_normalized() -> None:
    asyncio.run(_run_test_check_ip_primary_success_normalized()
)
async def _run_test_check_ip_primary_5xx_falls_back():
    """主端点 5xx → 自动回退 ipapi.co，归一化字段来自回退端点。"""
    session = FakeSession(
        routes={
            IPSB_URL: FakeResponse(status=503),
            IPAPI_URL: FakeResponse(payload=ECHO_PAYLOAD),
        }
    )
    result = await check_ip(session=session, cache={})
    assert [url for url, _ in session.calls] == [IPSB_URL, IPAPI_URL]
    assert result["ip"] == "203.0.113.7"
    assert result["country"] == "United States"  # country_name 归一化为 country
    assert result["region"] == "California"
    assert result["org"] == "AS15169 Google LLC"
    assert result["isp"] == "AS15169 Google LLC"  # isp 回落取 org



def test_check_ip_primary_5xx_falls_back() -> None:
    asyncio.run(_run_test_check_ip_primary_5xx_falls_back()
)
async def _run_test_check_ip_primary_timeout_falls_back():
    """主端点超时 → 自动回退。"""
    session = FakeSession(
        routes={IPSB_URL: asyncio.TimeoutError(), IPAPI_URL: FakeResponse(payload=ECHO_PAYLOAD)}
    )
    result = await check_ip(session=session, cache={})
    assert [url for url, _ in session.calls] == [IPSB_URL, IPAPI_URL]
    assert result["ip"] == "203.0.113.7"
    assert result["country_code"] is None  # ipapi 载荷缺失该字段 → None



def test_check_ip_primary_timeout_falls_back() -> None:
    asyncio.run(_run_test_check_ip_primary_timeout_falls_back()
)
async def _run_test_check_ip_both_fail_raises():
    """双端点全失败 → IpCheckError（不缓存失败结果）。"""
    session = FakeSession(
        routes={
            IPSB_URL: FakeResponse(status=500),
            IPAPI_URL: FakeResponse(status=502),
        }
    )
    with pytest.raises(IpCheckError):
        await check_ip(session=session, cache={})
    # 失败不缓存：再次调用仍会发起请求
    with pytest.raises(IpCheckError):
        await check_ip(session=session, cache={})
    assert len(session.calls) == 4



def test_check_ip_both_fail_raises() -> None:
    asyncio.run(_run_test_check_ip_both_fail_raises()
)
async def _run_test_check_ip_no_fallback_when_disabled():
    """fallback_url=None → 仅请求主端点，失败直接抛。"""
    session = FakeSession(routes={IPSB_URL: FakeResponse(status=404)})
    with pytest.raises(IpCheckError):
        await check_ip(session=session, fallback_url=None, cache={})
    assert [url for url, _ in session.calls] == [IPSB_URL]



def test_check_ip_no_fallback_when_disabled() -> None:
    asyncio.run(_run_test_check_ip_no_fallback_when_disabled())
def test_normalize_geoip_missing_fields_none():
    """字段归一化：空载荷 → 全 None；ipapi 形态正确映射。"""
    assert normalize_geoip({}) == {
        "ip": None,
        "country": None,
        "country_code": None,
        "region": None,
        "asn": None,
        "org": None,
        "isp": None,
    }
    result = normalize_geoip(
        {"ip": "1.2.3.4", "country_name": "X", "asn": "AS1", "org": "AS1 Org"}
    )
    assert result["country"] == "X"
    assert result["org"] == "AS1 Org"
    assert result["isp"] == "AS1 Org"


async def _run_test_check_ip_cache_within_ttl_injectable_clock():
    """TTL 内命中缓存不重复请求；过期（可注入 clock）后重查。"""
    session = FakeSession(routes={IPSB_URL: FakeResponse(payload=IPSB_PAYLOAD)})
    now = [100.0]
    cache: dict = {}
    await check_ip(session=session, cache=cache, clock=lambda: now[0], ttl=600.0)
    now[0] = 699.0  # TTL 内（100+600=700）
    await check_ip(session=session, cache=cache, clock=lambda: now[0], ttl=600.0)
    assert len(session.calls) == 1
    now[0] = 701.0  # 过期
    result = await check_ip(session=session, cache=cache, clock=lambda: now[0], ttl=600.0)
    assert len(session.calls) == 2
    assert result["ip"] == "198.51.100.23"



def test_check_ip_cache_within_ttl_injectable_clock() -> None:
    asyncio.run(_run_test_check_ip_cache_within_ttl_injectable_clock())
# --- IpChecker 增强字段 -----------------------------------------------------

async def _run_test_check_binding_enhanced_fields():
    """check_binding 结果携带增强字段（载荷缺失 → None）。"""
    session = FakeSession(response=FakeResponse(payload=ECHO_PAYLOAD))
    checker = _checker({"muse": {"node": ""}}, session)
    result = await checker.check_binding("muse")
    assert result["org"] == "AS15169 Google LLC"
    assert result["country_code"] is None
    assert result["asn"] is None
    # 原有字段保持不变（向后兼容）
    assert result["isp"] == "AS15169 Google LLC"
    assert isinstance(result["latency_ms"], int)



def test_check_binding_enhanced_fields() -> None:
    asyncio.run(_run_test_check_binding_enhanced_fields())
# --- plan 验收新增：固定 JSON 解析 + _redact_ip 打码 ------------------------

async def _run_test_check_ip_parses_fixed_json_ip_country():
    """固定 JSON 载荷 → check_ip 解析出 ip 与 country（plan 验收）。"""
    session = FakeSession(routes={IPSB_URL: FakeResponse(payload=IPSB_PAYLOAD)})
    result = await check_ip(session=session, cache={})
    assert result["ip"] == "198.51.100.23"
    assert result["country"] == "Japan"



def test_check_ip_parses_fixed_json_ip_country() -> None:
    asyncio.run(_run_test_check_ip_parses_fixed_json_ip_country())
def test_redact_ip_masks_full_ip():
    """_redact_ip 打码：IPv4 仅留前两段，结果 != 原始 IP（日志红线）。"""
    redacted = _redact_ip("1.2.3.4")
    assert redacted != "1.2.3.4"
    assert redacted == "1.2.x.x"
    # IPv6 仅留前三组
    assert _redact_ip("2001:db8:85a3:0:0:8a2e:370:7334") == "2001:db8:85a3:…"
    # 空值
    assert _redact_ip("") == "<none>"
    assert _redact_ip(None) == "<none>"


# --- check_ip 惊群防护 / ttl 键 ----------------------------------------------

class SlowResponse(FakeResponse):
    """进入 async CM 时延迟返回，用于制造并发 in-flight 窗口。"""

    def __init__(self, delay: float, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._delay = delay

    async def __aenter__(self) -> FakeResponse:
        await asyncio.sleep(self._delay)
        return await super().__aenter__()


async def _run_test_check_ip_inflight_dedup():
    session = FakeSession(routes={IPSB_URL: SlowResponse(0.05, payload=IPSB_PAYLOAD)})
    cache: dict = {}
    results = await asyncio.gather(
        *(check_ip(session=session, cache=cache, ttl=600.0) for _ in range(5))
    )
    assert len(session.calls) == 1
    assert all(r["ip"] == "198.51.100.23" for r in results)


def test_check_ip_inflight_dedup() -> None:
    asyncio.run(_run_test_check_ip_inflight_dedup())


async def _run_test_check_ip_cache_key_includes_ttl():
    session = FakeSession(routes={IPSB_URL: FakeResponse(payload=IPSB_PAYLOAD)})
    cache: dict = {}
    await check_ip(session=session, cache=cache, ttl=600.0)
    await check_ip(session=session, cache=cache, ttl=120.0)
    assert len(session.calls) == 2


def test_check_ip_cache_key_includes_ttl() -> None:
    asyncio.run(_run_test_check_ip_cache_key_includes_ttl())
