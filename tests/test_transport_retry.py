#!/usr/bin/env python3
"""连接层瞬时失败有限重试（代理抖动/握手）回归测试。

背景：agnes 后端经本地 mihomo 代理时，并发 CONNECT 偶发 ConnectError('')，
被钉死的模型（resolve(model)==name）原先直接 503，不重试 → 用户侧「不可达」。
修复：仅对「请求确定未发出」的异常类型（ConnectError/ConnectTimeout/ProxyError）
同后端有限重试（≤3 次、≤20s 墙）；ReadTimeout 不重试（请求可能已达上游/已计费）。
"""

from __future__ import annotations

import httpx
import pytest

import gateway.gateway as gw
from test_policy_integration import Rig, resp


@pytest.fixture
def rig(monkeypatch):
    r = Rig(monkeypatch)
    yield r


# ---------------------------------------------------------------- 契约矩阵


def test_retryable_types_and_bounds():
    assert gw._transport_retryable(httpx.ConnectError(""), 1, 0.0)
    assert gw._transport_retryable(httpx.ConnectTimeout(""), 3, 1.0)
    assert gw._transport_retryable(httpx.ProxyError(""), 2, 1.0)
    # 次数闸 / 墙闸
    assert not gw._transport_retryable(httpx.ConnectError(""), gw._TRANSPORT_RETRY_MAX + 1, 0.0)
    assert not gw._transport_retryable(httpx.ConnectError(""), 1, gw._TRANSPORT_RETRY_WALL_S + 1)


def test_read_timeout_is_never_retried():
    """ReadTimeout 可能已到达上游（可能计费）→ 绝不重试。"""
    assert not gw._transport_retryable(httpx.ReadTimeout("slow body"), 1, 0.0)
    assert not gw._transport_retryable(RuntimeError("other"), 1, 0.0)


# ---------------------------------------------------------------- 集成（假上游）


def test_connect_error_twice_then_success(rig, monkeypatch):
    """代理抖动两次 → 第三次 200；真实调用 3 次。"""
    rig.add_backend("pA")
    calls = {"n": 0}

    async def flaky(backend, path, p, absolute=False):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise httpx.ConnectError("")
        return resp(200, {"choices": [{"message": {"content": "ok"}}]})

    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    monkeypatch.setattr(gw, "_upstream_post", flaky)
    monkeypatch.setattr(gw, "_pinned_model", lambda raw, name: True)
    out = rig.chat()
    assert out.status_code == 200
    assert calls["n"] == 3


def test_connect_error_exhausts_cap_then_raises(rig, monkeypatch):
    """持续 ConnectError → 到次数闸后不再重试（调用 = 1 + MAX），抛 RuntimeError。"""
    rig.add_backend("pA")
    calls = {"n": 0}

    async def always_fail(backend, path, p, absolute=False):
        calls["n"] += 1
        raise httpx.ConnectError("")

    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    monkeypatch.setattr(gw, "_upstream_post", always_fail)
    monkeypatch.setattr(gw, "_pinned_model", lambda raw, name: True)
    monkeypatch.setattr(gw, "FAILOVER_ENABLED", False)  # 关 failover：验「重试封顶即终止」
    with pytest.raises(RuntimeError):
        rig.chat()
    assert calls["n"] == 1 + gw._TRANSPORT_RETRY_MAX


def test_read_timeout_fails_fast(rig, monkeypatch):
    """ReadTimeout → 1 次调用即失败，不重试。"""
    rig.add_backend("pA")
    calls = {"n": 0}

    async def slow(backend, path, p, absolute=False):
        calls["n"] += 1
        raise httpx.ReadTimeout("body stalled")

    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    monkeypatch.setattr(gw, "_upstream_post", slow)
    monkeypatch.setattr(gw, "_pinned_model", lambda raw, name: True)
    monkeypatch.setattr(gw, "FAILOVER_ENABLED", False)
    with pytest.raises(RuntimeError):
        rig.chat()
    assert calls["n"] == 1
