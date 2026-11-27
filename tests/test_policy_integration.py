"""todo 9：策略引擎 + 限流桶接入全部上游调用点的集成测试。

驱动 gateway.gateway 的三个调用点（_post_json_with_retry / _open_stream_with_retry /
_modal_policy_call）与 /v1/chat/completions 端点，用假上游验证不变量 #6：
429/5xx/timeout 永不原样透传；穷尽后网关自撰 503（error.type=neco.upstream_error 拼写
以实现为准：neko.upstream_error）；本地桶超限自撰 429（neko.local_rate_limit +
Retry-After）。全部 monkeypatch，不触真实上游 / mihomo / llama。
"""
from __future__ import annotations

import asyncio as _real_asyncio
import json
import time
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw


# ---------------------------------------------------------------- fakes


def resp(status: int, obj: Any) -> httpx.Response:
    return httpx.Response(status, json=obj, request=httpx.Request("POST", "http://fake"))


class FakeBackend:
    def __init__(self, name: str, online: bool = True, cfg: dict | None = None):
        self.name = name
        self.online = online
        self.cfg = cfg or {}
        self.proxy = self.cfg.get("proxy")
        self._base = "http://fake"
        self.active = 0
        self.last_used = 0.0
        self.rps_cooldown_until = 0.0
        self.rps_last = 0.0

    def base(self) -> str:
        return self._base

    def headers(self) -> dict:
        return {"Authorization": "fake"}

    @property
    def static(self) -> bool:
        return False


class Upstream:
    """脚本化假上游：per-backend 响应序列 + 调用记录 (name, path, payload)。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self._script: dict[str, list[httpx.Response]] = {}
        self._idx: dict[str, int] = {}

    def script_for(self, name: str, responses: list[httpx.Response]) -> None:
        self._script[name] = responses

    def _peek(self, name: str) -> httpx.Response:
        seq = self._script.get(name)
        if not seq:
            return resp(200, {"choices": [{"message": {"content": "ok"}}]})
        i = min(self._idx.get(name, 0), len(seq) - 1)
        return seq[i]

    async def post(self, backend: FakeBackend, path: str, p: dict, absolute: bool = False) -> httpx.Response:
        self.calls.append((backend.name, path, p))
        r = self._peek(backend.name)
        self._idx[backend.name] = self._idx.get(backend.name, 0) + 1
        return r

    def calls_on(self, name: str) -> int:
        return sum(1 for c in self.calls if c[0] == name)


class FakeClient:
    def __init__(self) -> None:
        self.aclose_count = 0

    async def aclose(self) -> None:
        self.aclose_count += 1


class FakeNotify:
    def __init__(self) -> None:
        self.events: list[tuple] = []
        self.webhooks: list[str] = []

    def emit(self, kind: str, severity: str, provider: str, model: str, message: str) -> dict:
        self.events.append((kind, severity, provider, model, message))
        return {"id": "ntf_test", "kind": kind}

    async def webhook(self, url: str) -> bool:
        self.webhooks.append(url)
        return True


class FakeBucket:
    def __init__(self, rpm: int = 0, tpm: int = 0, conc: int = 0) -> None:
        self.rpm, self.tpm, self.conc = rpm, tpm, conc
        self.n = 0
        self.records: list[int] = []

    def try_acquire(self, est: int = 0):
        self.n += 1
        if self.rpm and self.n > self.rpm:
            raise gw._RateLimited(5.0, "rpm")
        lease = {"bucket": self, "est": est}
        return lease

    def record(self, lease: Any, actual: int) -> None:
        if lease is not None and not getattr(lease, "_recorded", False):
            self.records.append(actual)


class FakeMgr:
    def __init__(self) -> None:
        self.buckets: dict[tuple, FakeBucket] = {}

    def bucket(self, provider: str, account: str, rpm: int, tpm: int, conc: int) -> FakeBucket:
        key = (provider, account)
        if key not in self.buckets:
            self.buckets[key] = FakeBucket(rpm, tpm, conc)
        return self.buckets[key]


class _AsyncioProxy:
    """委托真实 asyncio，仅拦截 sleep 记录等待（覆盖 gw 内所有 asyncio.X 引用）。"""

    def __init__(self) -> None:
        self._real = _real_asyncio
        self.sleeps: list[float] = []

    def __getattr__(self, item: str) -> Any:
        if item == "sleep":
            sleeps = self.sleeps
            real_sleep = _real_asyncio.sleep

            async def sleep(seconds: float):
                sleeps.append(seconds)
                return await real_sleep(0)

            return sleep
        return getattr(self._real, item)


def route_seq(names: list[str], exhaust_raise: bool = True):
    """按序返回未被 exclude 的 provider；全排除时按参数 raise 或回到第一个。"""
    state = {"i": 0}

    async def fake_route(raw_model, ctx_hint=0, sid=None, exclude=None, **kw):
        ex = set(exclude or ())
        i = state["i"]
        for k in range(len(names) * 2):
            cand = names[(i + k) % len(names)]
            if cand not in ex:
                state["i"] = (i + k + 1) % len(names)
                return cand, f"up-{cand}", None
        if exhaust_raise:
            raise RuntimeError("no available online backend (all excluded)")
        return names[0], f"up-{names[0]}", None

    return fake_route


class Rig:
    """一个测试的全部 fake 面；install() 后 gw 模块级引用全部指向 rig。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch):
        self.up = Upstream()
        self.notify = FakeNotify()
        self.limits = FakeMgr()
        self.asyncio_proxy = _AsyncioProxy()
        self.backends: list[FakeBackend] = []
        monkeypatch.setattr(gw, "NOTIFY_STORE", self.notify)
        monkeypatch.setattr(gw, "_limits_mgr", lambda: self.limits)
        monkeypatch.setattr(gw, "asyncio", self.asyncio_proxy)
        monkeypatch.setattr(gw, "_upstream_post", self.up.post)
        self._stream_client: FakeClient | None = None

    def open_stream(self, backend: FakeBackend, path: str, p: dict):
        async def _run():
            r = await self.up.post(backend, path, p)
            self._stream_client = FakeClient()
            return self._stream_client, r

        return _run()

    def add_backend(self, name: str, online: bool = True, cfg: dict | None = None) -> FakeBackend:
        b = FakeBackend(name, online=online, cfg=cfg)
        self.backends.append(b)
        return b

    def install(self, monkeypatch: pytest.MonkeyPatch, route_names: list[str],
                exhaust_raise: bool = True) -> None:
        monkeypatch.setattr(gw, "BACKENDS", {b.name: b for b in self.backends})

        async def _ensure(name: str, vision: bool = False):
            return gw.BACKENDS[name]

        monkeypatch.setattr(gw, "ensure", _ensure)
        monkeypatch.setattr(gw, "route", route_seq(route_names, exhaust_raise))
        monkeypatch.setattr(gw, "_upstream_open_stream", self.open_stream)

    def chat(self, rig_model: str = "m", **payload: Any) -> httpx.Response:
        body = {"model": rig_model, "messages": [{"role": "user", "content": "hi"}]}
        body.update(payload)
        return _run(gw._post_json_with_retry("/chat/completions", body, None, rig_model, 0))

    def stream(self, rig_model: str = "m") -> tuple[FakeClient, httpx.Response, str]:
        body = {"model": rig_model, "messages": [{"role": "user", "content": "hi"}], "stream": True}
        return _run(gw._open_stream_with_retry("/chat/completions", body, None, rig_model, 0))


def _run(coro):
    return _real_asyncio.run(coro)


@pytest.fixture
def rig(monkeypatch):
    r = Rig(monkeypatch)
    yield r


# ---------------------------------------------------------------- scenarios


def test_a_single_provider_429_retry_then_success(rig, monkeypatch):
    """A：单 provider 429,429,200 → 200；上游 3 次；两次退避入 sleep spy。"""
    rig.add_backend("pA", cfg={"retry": {}})
    rig.up.script_for("pA", [resp(429, {"error": "rps"}), resp(429, {"error": "rps"}),
                             resp(200, {"choices": [{"message": {"content": "ok"}}]})])
    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    out = rig.chat()
    assert out.status_code == 200
    assert rig.up.calls_on("pA") == 3
    assert len(rig.asyncio_proxy.sleeps) == 2
    assert all(s > 0 for s in rig.asyncio_proxy.sleeps)


def test_b_two_providers_all_429_synth_503(rig, monkeypatch):
    """B：双 provider 全 429 → 网关自撰 503 neko.upstream_error（429 原文只进 neko 字段）。"""
    rig.add_backend("pA")
    rig.add_backend("pB")
    rig.up.script_for("pA", [resp(429, {"error": {"message": "upstream rate limit 429 pA"}})])
    rig.up.script_for("pB", [resp(429, {"error": {"message": "upstream rate limit 429 pB"}})])
    rig.install(monkeypatch, ["pA", "pB"], exhaust_raise=True)
    out = rig.chat()
    assert out.status_code == 503
    body = out.json()
    assert body["error"]["type"] == "neko.upstream_error"
    assert body["error"]["neko"]["class"] == "rate_limit"
    assert "upstream rate limit 429" in body["error"]["neko"]["upstream_error"]
    assert rig.notify.events, "rate_exhausted 通知应入收件箱"


def test_c_pinned_provider_429_terminal_synth_503(rig, monkeypatch):
    """C：pinned 恒 429 → cap 后 stop+notify → 自撰 503，attempts==3（3 次真实调用）。"""
    rig.add_backend("pA")
    rig.up.script_for("pA", [resp(429, {"error": "rps"})])
    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    monkeypatch.setattr(gw, "_pinned_model", lambda raw, name: True)
    out = rig.chat()
    assert out.status_code == 503
    body = out.json()
    assert body["error"]["type"] == "neko.upstream_error"
    assert body["error"]["neko"]["attempts"] == 3
    assert rig.up.calls_on("pA") == 3
    assert any(k == "rate_exhausted" for k, *_ in rig.notify.events)


def test_d_local_backend_429_also_intercepted(rig, monkeypatch):
    """D：本地（非 online）后端 429 同样不透传 → 自撰 503。"""
    rig.add_backend("local-x", online=False)
    rig.up.script_for("local-x", [resp(429, {"error": "local busy"})])
    rig.install(monkeypatch, ["local-x"], exhaust_raise=False)
    out = rig.chat()
    assert out.status_code == 503
    assert out.json()["error"]["type"] == "neko.upstream_error"


def test_e_auth_401_passthrough_once_plus_notify(rig, monkeypatch):
    """E：401 → 1 次调用即原样返回 + auth_fail 通知（不重试、不自撰）。"""
    rig.add_backend("pA")
    rig.up.script_for("pA", [resp(401, {"error": {"message": "bad key"}})])
    rig.install(monkeypatch, ["pA"])
    out = rig.chat()
    assert out.status_code == 401
    assert out.json() == {"error": {"message": "bad key"}}
    assert rig.up.calls_on("pA") == 1
    assert any(k == "auth_fail" for k, *_ in rig.notify.events)


def test_f_400_with_tools_stripped_then_success(rig, monkeypatch):
    """F：400 带 tools → 剥离一次后 200（第 2 次调用 payload 无 tools/tool_choice）。"""
    rig.add_backend("pA")
    rig.up.script_for("pA", [resp(400, {"error": "unsupported tools"}),
                             resp(200, {"choices": [{"message": {"content": "ok"}}]})])
    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    out = _run(gw._post_json_with_retry("/chat/completions",
                                        {"model": "m", "tools": [{"type": "function"}],
                                         "messages": []}, None, "m", 0))
    assert out.status_code == 200
    assert len(rig.up.calls) == 2
    assert "tools" not in rig.up.calls[1][2]


def test_g_stream_pre_first_byte_429_retry_then_relay(rig, monkeypatch):
    """G：流式首字节前 429 → 退避换档后 relay；返回 (client, 200, upstream)。"""
    rig.add_backend("pA")
    rig.up.script_for("pA", [resp(429, {"error": "rps"}),
                             resp(200, {"choices": []})])
    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    client, out, upstream = rig.stream()
    assert out.status_code == 200
    assert upstream == "up-pA"
    assert rig.up.calls_on("pA") == 2
    assert client.aclose_count == 0, "relay 路径 client 归调用方收尾"


def test_h_rpm_limit_local_429_synthesis(rig, monkeypatch):
    """H+I：rpm=1 → 第 2 请求本地自撰 429（neko.local_rate_limit+Retry-After）；
    上游只 1 次；usage 计量 record(actual)。"""
    rig.add_backend("pA", cfg={"limits": {"rpm": 1}})
    rig.up.script_for("pA", [resp(200, {"choices": [{"message": {"content": "ok"}}],
                                     "usage": {"prompt_tokens": 10, "completion_tokens": 5}})])
    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    out1 = rig.chat()
    assert out1.status_code == 200
    out2 = rig.chat()
    assert out2.status_code == 429
    body2 = out2.json()
    assert body2["error"]["type"] == "neko.local_rate_limit"
    assert body2["error"]["neko"]["local_rate_limit"]["provider"] == "pA"
    assert out2.headers.get("retry-after") in {"5", "6"}
    assert rig.up.calls_on("pA") == 1
    bucket = rig.limits.buckets[("pA", "")]
    assert bucket.records == [15]


def test_j_endpoint_429_exhaustion_synth_503(rig, monkeypatch):
    """J：/v1/chat/completions 端点级 —— 全 429 穷尽 → 503 neko.upstream_error。"""
    rig.add_backend("pA")
    rig.up.script_for("pA", [resp(429, {"error": "rps"})])
    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    client = TestClient(gw.app)
    r = client.post("/v1/chat/completions",
                    json={"model": "agnes-3.0-flash",
                          "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 503
    assert r.json()["error"]["type"] == "neko.upstream_error"
    assert rig.up.calls_on("pA") >= 1


def test_k_modal_endpoint_429_intercepted(rig, monkeypatch):
    """K：图像端点经 _modal_policy_call（POST 走 seam）→ 恒 429 单 provider → 自撰 503。"""
    rig.add_backend("pA")
    rig.up.script_for("pA", [resp(429, {"error": "rps"})])
    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    backend = rig.backends[0]
    out = _run(gw._modal_policy_call(backend, {"name": "img-x"}, backend.base() + "/images/generations",
                                     {"model": "img-x", "prompt": "cat"}, timeout=30))
    assert out.status_code == 503
    assert out.json()["error"]["type"] == "neko.upstream_error"
