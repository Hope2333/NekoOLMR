#!/usr/bin/env python3
"""t18 全局规则（registry.policy_global）测试。

覆盖：默认值合并、三级优先级（全局 < provider < model）、429→stop 验收
（不重试 + 自撰 503）、reset + 备份、热应用、全局限流默认、notify webhook 回落与事件白名单。
不触真实网络；TestClient(gw.app) 不进入 with（不触发 lifespan → 不 spawn llama）。
"""

from __future__ import annotations

import asyncio
import json

import httpx

import gateway.gateway as gw
import gateway.policy as pol
from gateway.gateway import _global_retry_cfg
from gateway.registry import load as _load
from tests.test_policy_integration import _AsyncioProxy


def _reg(tmp_path, monkeypatch):
    p = tmp_path / "registry.json"
    p.write_text(json.dumps({"models": {}, "teams": {}}, ensure_ascii=False))
    reg = _load(str(p))
    monkeypatch.setattr(gw, "REG_PATH", p)  # _registry_save 写盘目标同步到 tmp（防污染真实 registry）
    return reg


def _fake_backend():
    class FB:
        online = True
        name = "p1"
        proc = None

        def __init__(self):
            self.cfg = {"name": "p1"}
            self.active = 0
            self.last_used = 0.0
            self.rps_cooldown_until = 0.0

        @property
        def static(self):
            return False

        def base(self):
            return "http://fake"

        def headers(self):
            return {}

    return FB()


def _patch_route(monkeypatch, calls=None):
    async def fake_route(raw, ctx_hint=0, sid=None, exclude=None, **kw):
        return "p1", "p1", sid

    monkeypatch.setattr(gw, "route", fake_route)


def _patch_post(monkeypatch, resp_factory, calls):
    async def fake_post(backend_, path, p, absolute=False):
        calls["n"] += 1
        return resp_factory()

    monkeypatch.setattr(gw, "_upstream_post", fake_post)


# ---- 合并语义 ----------------------------------------------------------------

def test_default_merge_returns_empty_when_unset(tmp_path, monkeypatch):
    monkeypatch.setattr(gw, "REG", _reg(tmp_path, monkeypatch))
    assert _global_retry_cfg({}) == {}
    assert _global_retry_cfg({"max": 5}) == {"max": 5}  # provider 值原样保留


def test_three_level_priority(tmp_path, monkeypatch):
    """全局 < provider < model：on 逐类整体替换，标量 provider 缺省回落全局。"""
    reg = _reg(tmp_path, monkeypatch)
    monkeypatch.setattr(gw, "REG", reg)
    reg.data["policy_global"] = {"retry": {"max": 1, "on": {"server": [{"kind": "stop"}]}}}
    merged = _global_retry_cfg({})
    assert merged["on"] == {"server": [{"kind": "stop"}]}
    assert merged["max"] == 1
    # provider 有 on.server → 整体替换该类；max 缺省回落全局
    merged2 = _global_retry_cfg({"on": {"server": [{"kind": "retry", "backoff_ms": [100]}]}})
    assert merged2["on"]["server"] == [{"kind": "retry", "backoff_ms": [100]}]
    assert merged2["max"] == 1
    # provider 自定 max → 覆盖全局
    assert _global_retry_cfg({"max": 9})["max"] == 9
    # 引擎行为
    eng = pol.PolicyEngine({"retry": merged2, "model": "m"})
    assert [a["kind"] for a in eng.actions_for("server", attempt=0)] == ["retry"]
    eng_g = pol.PolicyEngine({"retry": merged, "model": "m"})
    assert [a["kind"] for a in eng_g.actions_for("server", attempt=0)] == ["stop"]


# ---- 429 → stop 验收（不变量 #6）----------------------------------------------

def test_429_stop_no_retry_authored_503(tmp_path, monkeypatch):
    """验收：全局把 429(rate_limit) 改 stop → 下次 429 不重试，返回网关自撰 503。"""
    from fastapi.testclient import TestClient

    reg = _reg(tmp_path, monkeypatch)
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "MODELS", {"m1": {"backend": "online", "ctx": 4096}})
    monkeypatch.setattr(gw, "BACKENDS", {"p1": _fake_backend()})
    _patch_route(monkeypatch)
    calls = {"n": 0}
    _patch_post(monkeypatch, lambda: httpx.Response(
        429, headers={"retry-after": "1"}, json={"error": "upstream tpm exhausted"}), calls)
    reg.data["policy_global"] = {"retry": {"max": 5, "on": {"rate_limit": [{"kind": "stop"}]}}}
    client = TestClient(gw.app)
    r = client.post("/v1/chat/completions",
                    json={"model": "m1", "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 503, r.text
    assert calls["n"] == 1  # 不再重试
    body = r.json()
    assert body["error"]["type"] == "neko.upstream_error"
    assert "tpm exhausted" in body["error"]["neko"]["upstream_error"]


# ---- API 校验 / reset / 备份 / 热应用 ------------------------------------------

def test_reset_global_removes_key_and_backs_up(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    reg = _reg(tmp_path, monkeypatch)
    monkeypatch.setattr(gw, "REG", reg)
    reg.data["policy_global"] = {"retry": {"max": 1}}
    client = TestClient(gw.app)
    r = client.post("/api/ui/policy", json={"op": "reset-global"})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert "policy_global" not in reg.data
    assert list(tmp_path.glob("registry.json.bak-*"))  # 写前备份
    r2 = client.post("/api/ui/policy", json={"op": "get-global"})
    assert r2.json()["policy_global"] == {}


def test_set_global_validation(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setattr(gw, "REG", _reg(tmp_path, monkeypatch))
    client = TestClient(gw.app)
    r = client.post("/api/ui/policy", json={"op": "set-global",
                                            "global": {"retry": {"on": {"nope": [{"kind": "stop"}]}}}})
    assert r.status_code == 400 and "未知错误类" in r.json()["error"]
    r = client.post("/api/ui/policy", json={"op": "set-global",
                                            "global": {"retry": {"on": {"server": [{"kind": "dance"}]}}}})
    assert r.status_code == 400 and "未知动作" in r.json()["error"]
    r = client.post("/api/ui/policy", json={"op": "set-global", "global": {}})
    assert r.status_code == 400
    # 合法写入 + 热应用（引擎下次调用即读新值，不重启）
    r = client.post("/api/ui/policy", json={"op": "set-global",
                                            "global": {"retry": {"max": 3, "on": {"server": [{"kind": "stop"}]}}}})
    assert r.status_code == 200
    assert gw.REG.get("policy_global")["retry"]["max"] == 3
    eng = gw._PolicyEngine({"retry": gw._global_retry_cfg({})})
    assert [a["kind"] for a in eng.actions_for("server", attempt=0)] == ["stop"]


def test_set_global_wait_ms_single_to_backoff_ladder(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setattr(gw, "REG", _reg(tmp_path, monkeypatch))
    client = TestClient(gw.app)
    r = client.post("/api/ui/policy", json={"op": "set-global", "global": {
        "retry": {"on": {"rate_limit": [{"kind": "retry", "wait_ms": 777}]}}}})
    assert r.status_code == 200
    on = gw.REG.get("policy_global")["retry"]["on"]
    assert on["rate_limit"][0]["backoff_ms"] == [777]


# ---- 全局限流默认 -------------------------------------------------------------

def test_global_limits_default_applies(tmp_path, monkeypatch):
    """provider 无限流时全局限流生效：rpm=1 → 第二请求本地 429 自撰（未打上游）。"""
    from fastapi.testclient import TestClient
    from gateway.limits import LimitManager

    reg = _reg(tmp_path, monkeypatch)
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "MODELS", {"m1": {"backend": "online", "ctx": 4096}})
    monkeypatch.setattr(gw, "BACKENDS", {"p1": _fake_backend()})
    _patch_route(monkeypatch)
    calls = {"n": 0}
    _patch_post(monkeypatch, lambda: httpx.Response(200, json={"choices": []}), calls)
    shared_mgr = LimitManager(state_path=None)
    monkeypatch.setattr(gw, "_limits_mgr", lambda: shared_mgr)
    reg.data["policy_global"] = {"limits": {"rpm": 1}}
    client = TestClient(gw.app)
    r1 = client.post("/v1/chat/completions", json={"model": "m1", "messages": [{"role": "user", "content": "a"}]})
    assert r1.status_code == 200 and calls["n"] == 1
    r2 = client.post("/v1/chat/completions", json={"model": "m1", "messages": [{"role": "user", "content": "b"}]})
    assert r2.status_code == 429
    assert calls["n"] == 1
    assert "local_rate_limit" in json.dumps(r2.json())


# ---- notify 全局默认 -----------------------------------------------------------

class _TaskRecordingAsyncio(_AsyncioProxy):
    """额外记录 create_task（不真调度）。"""

    def __init__(self):
        super().__init__()
        self.tasks: list = []

    def create_task(self, coro):
        self.tasks.append(coro)
        coro.close()

        class _T:
            def result(self):
                return None

        return _T()


def test_notify_webhook_global_fallback(tmp_path, monkeypatch):
    emitted, webhooks = [], []

    class FakeStore:
        def emit(self, event, sev, name, upstream, msg):
            emitted.append(event)
            return {"event": event}

        def webhook(self, url, event=None):
            async def _run():
                webhooks.append(url)

            return _run()

    proxy = _TaskRecordingAsyncio()
    monkeypatch.setattr(gw, "asyncio", proxy)
    monkeypatch.setattr(gw, "NOTIFY_STORE", FakeStore())
    monkeypatch.setattr(gw, "_notify_store", lambda: FakeStore())

    class FakeEngine:
        model = "m"
        provider = "p"

        def actions_for(self, cls, **kw):
            return [{"kind": "notify", "event": "upstream_error"}]

    # 场景 1：provider 无 webhook → 全局回落
    monkeypatch.setattr(gw, "REG", _reg(tmp_path, monkeypatch))
    gw.REG.data["policy_global"] = {"notify": {"webhook": "http://hook"}}
    decision, *_ = asyncio.run(gw._run_policy_actions(
        FakeEngine(), "server", attempt=3, pinned=True, stripped=False,
        payload={}, name="n1", upstream="u1", cfg={}, response_headers={}))
    assert "upstream_error" in emitted and len(proxy.tasks) == 1

    # 场景 2：事件白名单排除 → 不 emit 也不 webhook
    emitted.clear()
    proxy.tasks.clear()
    gw.REG.data["policy_global"] = {"notify": {"events": ["only_this"], "webhook": "http://hook"}}
    asyncio.run(gw._run_policy_actions(
        FakeEngine(), "server", attempt=3, pinned=True, stripped=False,
        payload={}, name="n2", upstream="u2", cfg={}, response_headers={}))
    assert emitted == [] and proxy.tasks == []
