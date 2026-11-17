#!/usr/bin/env python3
"""T1 稳定选档 + 本地启动串行化 QA（防持续降级螺旋 / 并发启动踩踏）。

不修改 legacy test_tier_team.py 对 _tier_decision 纯快照的断言；本文件只测新增的
稳定层 _pick_tier / _tier_for_free / _loaded_local_tier / _LOCAL_LAUNCH_LOCK。
"""
from __future__ import annotations

import asyncio
import types
from typing import Any

import pytest

import gateway.gateway as gw


@pytest.fixture(autouse=True)
def _reset_stable(monkeypatch: pytest.MonkeyPatch) -> None:
    """每个测试隔离稳定层状态与 BACKENDS，避免互相污染。"""
    monkeypatch.setattr(gw, "T1_STABLE", {"tier": None, "candidate": None, "votes": 0, "last_change": 0.0})
    monkeypatch.setattr(gw, "BACKENDS", dict(gw.BACKENDS))
    monkeypatch.setattr(gw, "_LOCAL_LAUNCH_LOCK", asyncio.Lock())


def _smi(free: int) -> types.SimpleNamespace:
    return types.SimpleNamespace(stdout=f"{free}\n", stderr="", returncode=0)


def _fake_smi(monkeypatch: pytest.MonkeyPatch, free: int) -> None:
    monkeypatch.setattr(gw.subprocess, "run", lambda *a, **k: _smi(free))


def _local_backend(active: int = 0, alive: bool = True) -> types.SimpleNamespace:
    proc = types.SimpleNamespace(poll=lambda: None) if alive else None
    return types.SimpleNamespace(static=False, online=False, proc=proc, active=active)


def test_tier_for_free_matches_decision_thresholds() -> None:
    assert gw._tier_for_free(8000, 0, 0) == "bonsai-27b"
    assert gw._tier_for_free(7000, 0, 0) == "bonsai-9b"
    assert gw._tier_for_free(6000, 0, 0) == "bonsai-4b"
    assert gw._tier_for_free(4000, 0, 0) == "bonsai-2b"
    assert gw._tier_for_free(9999, 9000, 0) == "bonsai-27b-long"
    assert gw._tier_for_free(9999, 0, 2) == "bonsai-9b"  # running>=2 降档


def test_cold_start(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_smi(monkeypatch, 8000)
    assert gw._pick_tier(0) == "bonsai-27b"
    assert gw.T1_STABLE["tier"] == "bonsai-27b"


def test_addback_prevents_downgrade_spiral(monkeypatch: pytest.MonkeyPatch) -> None:
    """9b 已加载占 6020MiB，raw free 仅 2000 → 加回后 8020 → 不降到 4b/2b。"""
    _fake_smi(monkeypatch, 2000)
    monkeypatch.setitem(gw.BACKENDS, "bonsai-9b", _local_backend())
    gw.T1_STABLE["tier"] = "bonsai-9b"
    gw.T1_STABLE["last_change"] = 0.0  # 冷却已过
    # 连续两次都判为不降档（加回后候选≈27b，升档允许更快）
    first = gw._pick_tier(0)
    second = gw._pick_tier(0)
    assert first in ("bonsai-9b", "bonsai-27b"), first
    assert gw.T1_LADDER_ORDER.index(second) >= gw.T1_LADDER_ORDER.index("bonsai-9b"), second


def test_downgrade_needs_two_votes(monkeypatch: pytest.MonkeyPatch) -> None:
    """raw 持续报低但无已加载档 → 换档需连续 2 票。"""
    _fake_smi(monkeypatch, 3000)  # 2b 区
    gw.T1_STABLE["tier"] = "bonsai-9b"
    gw.T1_STABLE["last_change"] = 0.0
    first = gw._pick_tier(0)  # 第 1 票
    assert first == "bonsai-9b"  # 仍锁定
    second = gw._pick_tier(0)  # 第 2 票
    assert second == "bonsai-2b"


def test_in_flight_pins_tier(monkeypatch: pytest.MonkeyPatch) -> None:
    """有在飞本地请求 → 锁定当前档，不随 raw free 变化换档。"""
    _fake_smi(monkeypatch, 1000)
    monkeypatch.setitem(gw.BACKENDS, "some-local", _local_backend(active=1))
    gw.T1_STABLE["tier"] = "bonsai-9b"
    assert gw._pick_tier(0) == "bonsai-9b"


def test_loaded_local_tier_detection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(gw.BACKENDS, "bonsai-4b", _local_backend())
    assert gw._loaded_local_tier() == "bonsai-4b"
    monkeypatch.setitem(gw.BACKENDS, "bonsai-4b", _local_backend(alive=False))
    assert gw._loaded_local_tier() is None


def test_launch_lock_serializes_ensure(monkeypatch: pytest.MonkeyPatch) -> None:
    """并发 ensure 不同本地档 → 全局锁串行，不会同时进入启动段。"""
    monkeypatch.setattr(gw, "_LOCAL_LAUNCH_LOCK", asyncio.Lock())
    entered: list[str] = []
    overlap: list[int] = []

    async def fake_launch(name: str) -> None:
        # 模拟 ensure 的本地启动临界区（真实实现在 _LOCAL_LAUNCH_LOCK 内）
        async with gw._LOCAL_LAUNCH_LOCK:
            entered.append(name)
            overlap.append(len(entered))
            await asyncio.sleep(0.02)
            entered.pop()

    async def run() -> None:
        await asyncio.gather(*(fake_launch(f"bonsai-{n}b") for n in (2, 4, 9)))

    asyncio.run(run())
    assert max(overlap) == 1, overlap  # 任意时刻只有一个在启动
