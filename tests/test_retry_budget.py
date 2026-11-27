#!/usr/bin/env python3
"""加量提速（自适应对冲 + 重试预算）测试。

覆盖：预算解析/默认、hedge 计划（固定/自适应/升档/并行上限）、
预算耗尽返回结构化 503（neko.retry_budget_exhausted）。
"""

from __future__ import annotations

import asyncio

import httpx

import gateway.gateway as gw


UNLIMITED = {
    "max": -1,
    "ignore_retry_after": True,
    "no_cooldown": True,
    "on": {c: [{"kind": "retry", "wait_ms": 0}] for c in ("rate_limit", "server", "timeout")},
}


def _resp(status: int, body: str = "{}"):
    return httpx.Response(status, text=body)


class _Backend:
    name = "accel-test"
    online = True
    static = False
    proxy = None
    active = 0
    last_used = 0.0
    rps_cooldown_until = 0.0
    rps_last = 0.0

    def __init__(self, retry):
        self.cfg = {"backend": "online", "base_url": "http://fake", "retry": retry}

    def base(self):
        return "http://fake/v1"

    def headers(self):
        return {}

    @property
    def _api_key(self):
        return None


# ---------------------------------------------------------------- 预算解析


def test_budget_defaults_and_parsing():
    assert gw._retry_budget({}) == {"max_wall_s": 0, "max_waves": 0, "max_parallel": 3}
    cfg = {"retry": {"budget": {"max_wall_s": 30, "max_waves": 5, "max_parallel": 2}}}
    assert gw._retry_budget(cfg) == {"max_wall_s": 30, "max_waves": 5, "max_parallel": 2}
    # 非法值回落默认（0/0/3）
    bad = {"retry": {"budget": {"max_wall_s": "x", "max_waves": -3, "max_parallel": 99}}}
    assert gw._retry_budget(bad) == {"max_wall_s": 0, "max_waves": 0, "max_parallel": 99}


# ---------------------------------------------------------------- hedge 计划


def test_hedge_plan_fixed():
    cfg = {"retry": {"hedge": {"n": 3, "delay_ms": 250, "max_parallel": 3}}}
    assert gw._hedge_plan(cfg) == (3, 0.25, 3)
    # n 被并行上限夹住
    cfg2 = {"retry": {"hedge": {"n": 6, "delay_ms": 100, "max_parallel": 2}}}
    assert gw._hedge_plan(cfg2) == (2, 0.1, 2)


def test_hedge_plan_adaptive_uses_p50(monkeypatch):
    monkeypatch.setattr(gw, "_recent_p50_ms", lambda window=40: 400.0)
    monkeypatch.setitem(gw.RETRY_STATS, "by_class", {})
    cfg = {"retry": {"hedge": {
        "n": 2, "adaptive": True, "min_delay_ms": 150, "max_delay_ms": 1200,
        "max_parallel": 3, "escalate_after": 2}}}
    n, delay, cap = gw._hedge_plan(cfg)
    assert n == 2 and cap == 3
    assert abs(delay - 0.24) < 1e-6  # 0.6 × 400ms


def test_hedge_plan_escalates_on_rate_limit(monkeypatch):
    monkeypatch.setattr(gw, "_recent_p50_ms", lambda window=40: 0.0)
    monkeypatch.setitem(gw.RETRY_STATS, "by_class", {"rate_limit": 9})
    cfg = {"retry": {"hedge": {
        "n": 2, "adaptive": True, "min_delay_ms": 150, "max_delay_ms": 1200,
        "max_parallel": 3, "escalate_after": 2}}}
    n, delay, _ = gw._hedge_plan(cfg)
    assert n == 3  # 429 密集 → 升到 3 路
    assert delay == 0.15  # 无样本 → 取下限


# ---------------------------------------------------------------- 预算耗尽


def test_budget_exhausted_returns_authored_503(monkeypatch):
    retry = dict(UNLIMITED, budget={"max_waves": 2, "max_wall_s": 0, "max_parallel": 3})
    calls = {"n": 0}

    async def fake_post(backend, path, p, absolute=False):
        calls["n"] += 1
        return _resp(429)

    async def fake_route(raw, ctx_hint=0, sid=None, exclude=None, **kw):
        return "accel-test", raw or "m", sid

    class _Asyncio:
        def __getattr__(self, k):
            return getattr(asyncio, k)

        async def sleep(self, s):
            await asyncio.sleep(0)

    monkeypatch.setattr(gw, "_upstream_post", fake_post)
    monkeypatch.setattr(gw, "route", fake_route)
    monkeypatch.setattr(gw, "ensure", lambda name, *a, **k: asyncio.sleep(0))
    monkeypatch.setattr(gw, "BACKENDS", {"accel-test": _Backend(retry)})
    monkeypatch.setattr(gw, "asyncio", _Asyncio())
    monkeypatch.setattr(gw, "NOTIFY_STORE", type("S", (), {"emit": staticmethod(lambda *a, **k: None)})())
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "_hedge_plan", lambda cfg: (0, 0.0, 3))

    out = asyncio.run(
        gw._post_json_with_retry("/chat/completions", {"model": "m", "messages": []}, None, "m", 0)
    )
    assert out.status_code == 503, out.text
    body = out.json()
    assert body["error"]["type"] == "neko.retry_budget_exhausted"
    assert body["error"]["neko"]["class"] == "rate_limit"
    assert body["error"]["neko"]["waves"] == 3  # 第 3 波越过 max_waves=2
    assert calls["n"] == 3  # 不无限连打


def test_authored_budget_body_shape():
    resp = gw._authored_budget_exhausted("server", "p1", "m1", 4, 12.34, 45, 2)
    assert resp.status_code == 503
    assert resp.headers["Retry-After"] == "2"
    err = resp.json()["error"]
    assert err["type"] == "neko.retry_budget_exhausted"
    assert err["neko"]["provider"] == "p1" and err["neko"]["upstream_model"] == "m1"
    assert err["neko"]["attempts"] == 4

def test_plan_retry_waves_and_wall(monkeypatch):
    cfg = {"retry": {**UNLIMITED, "budget": {"max_wall_s": 5, "max_waves": 2}}}
    t0 = 1000.0
    monkeypatch.setattr(gw.time, "monotonic", lambda: t0 + 0.1)
    budget, waves, wall, exhausted, hn, hdelay = gw._plan_retry(cfg, 1, t0)
    assert waves == 2 and exhausted is False and budget["max_waves"] == 2
    _, waves2, _, exhausted2, _, _ = gw._plan_retry(cfg, 2, t0)
    assert waves2 == 3 and exhausted2 is True


def test_plan_retry_wall_clock_exhaustion(monkeypatch):
    cfg = {"retry": {**UNLIMITED, "budget": {"max_wall_s": 1, "max_waves": 0}}}
    monkeypatch.setattr(gw.time, "monotonic", lambda: 100.0)
    budget, waves, wall, exhausted, _, _ = gw._plan_retry(cfg, 0, 50.0)
    assert budget["max_wall_s"] == 1
    assert wall == 50.0 and exhausted is True


def test_plan_retry_no_hedge_for_modality(monkeypatch):
    cfg = {"retry": {**UNLIMITED, "hedge": {"n": 4, "delay_ms": 50}}}
    monkeypatch.setattr(gw.time, "monotonic", lambda: 1000.5)
    budget, waves, wall, exhausted, hn, hdelay = gw._plan_retry(cfg, 0, 1000.0, hedge=False)
    assert (hn, hdelay) == (1, 0.0) and exhausted is False
    # hedge=True 时才读 hedge 配置
    _, _, _, _, hn2, hdelay2 = gw._plan_retry(cfg, 0, 1000.0)
    assert hn2 == 3 and hdelay2 > 0  # n 被默认并行上限 3 截断
