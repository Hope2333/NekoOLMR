"""模态端点继承提供者规则：retry 链、准入桶、预算上限。

不跨 provider、不对冲（避免双倍计费），但次数/限流/预算与聊天一致。
"""
import asyncio
import json

import httpx
import pytest

import gateway.gateway as gw


def _run(coro):
    return asyncio.run(coro)


class FakeMgr:
    def __init__(self, rpm=0):
        self.rpm = rpm
        self.calls = 0
        self.records = []

    def bucket(self, provider, account, rpm, tpm, conc):
        outer = self
        outer.rpm = rpm

        class B:
            def try_acquire(self, est=0):
                outer.calls += 1
                if outer.rpm and outer.calls > outer.rpm:
                    raise gw._RateLimited(1.0, "rpm")
                return object()

            def record(self, lease, actual):
                outer.records.append(actual)

        return B()


def _resp(status, payload):
    return httpx.Response(status, json=payload, request=httpx.Request("POST", "http://up/x"))


@pytest.fixture()
def modal(monkeypatch):
    """脚本化上游 + 可控 provider 规则。"""
    state = {"script": [], "calls": 0, "payloads": []}

    async def fake_post(backend, path, payload, absolute=False):
        state["calls"] += 1
        state["payloads"].append(payload)
        idx = min(state["calls"] - 1, len(state["script"]) - 1)
        return state["script"][idx]

    monkeypatch.setattr(gw, "_upstream_post", fake_post)
    monkeypatch.setattr(gw, "NOTIFY_STORE", type("N", (), {"emit": staticmethod(lambda *a, **k: {})})())
    mgr = FakeMgr()
    monkeypatch.setattr(gw, "_limits_mgr", lambda: mgr)

    class FakeBackend:
        name = "pA"
        online = True
        active = 0
        last_used = 0.0
        proxy = None
        cfg = {"backend": "online"}
        rps_cooldown_until = 0.0
        rps_last = 0.0

        def base(self):
            return "http://up"

        def headers(self):
            return {}

    monkeypatch.setattr(gw, "REG", {"providers": {}}, raising=False)
    return state, mgr, FakeBackend()


def test_provider_retry_chain_used(modal, monkeypatch):
    state, mgr, backend = modal
    monkeypatch.setattr(gw, "REG", {"providers": {"pid": {"retry": {"max": -1, "on": {
        "rate_limit": [{"kind": "retry", "wait_ms": 0}]}}}}}, raising=False)
    state["script"] = [_resp(429, {"error": "rps"}), _resp(429, {"error": "rps"}), _resp(200, {"ok": 1})]
    out = _run(gw._modal_policy_call(
        backend, {"provider_id": "pid", "upstream_model": "img-x"},
        "http://up/images/generations", {"model": "img-x"}, timeout=5))
    assert out.status_code == 200
    assert state["calls"] == 3  # 提供了 retry 规则才会重试到第 3 次


def test_without_provider_rules_no_retry(modal, monkeypatch):
    state, mgr, backend = modal
    monkeypatch.setattr(gw, "REG", {"providers": {}}, raising=False)
    state["script"] = [_resp(429, {"error": "rps"})]
    out = _run(gw._modal_policy_call(
        backend, {"provider_id": "nope", "upstream_model": "img-x"},
        "http://up/images/generations", {"model": "img-x"}, timeout=5))
    assert out.status_code == 503
    assert out.json()["error"]["type"] == "neko.upstream_error"


def test_provider_limits_rpm(modal, monkeypatch):
    state, mgr, backend = modal
    monkeypatch.setattr(gw, "REG", {"providers": {"pid": {"limits": {"rpm": 1}}}}, raising=False)
    state["script"] = [_resp(200, {"ok": 1})]
    ent = {"provider_id": "pid", "upstream_model": "img-x"}
    first = _run(gw._modal_policy_call(backend, ent, "http://up/images/generations", {"model": "img-x"}, timeout=5))
    second = _run(gw._modal_policy_call(backend, ent, "http://up/images/generations", {"model": "img-x"}, timeout=5))
    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json()["error"]["type"] == "neko.local_rate_limit"
    assert state["calls"] == 1


def test_provider_budget_exhausted(modal, monkeypatch):
    state, mgr, backend = modal
    monkeypatch.setattr(gw, "REG", {"providers": {"pid": {"retry": {
        "max": -1, "budget": {"max_waves": 1},
        "on": {"rate_limit": [{"kind": "retry", "wait_ms": 0}]}}}}}, raising=False)
    state["script"] = [_resp(429, {"error": "rps"})]
    out = _run(gw._modal_policy_call(
        backend, {"provider_id": "pid", "upstream_model": "img-x"},
        "http://up/images/generations", {"model": "img-x"}, timeout=5))
    assert out.status_code == 503
    assert out.json()["error"]["type"] == "neko.retry_budget_exhausted"
