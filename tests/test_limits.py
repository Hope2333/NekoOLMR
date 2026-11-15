#!/usr/bin/env python3
"""gateway/limits.py（todo 7）：tpm/rpm/并发三重滑动窗口桶 + 冷却 + 持久化。

纯 stdlib + pytest；不 import gateway.gateway（无 fastapi/httpx/aiohttp
依赖），系统 python3 亦可通过（PYTEST_DISABLE_PLUGIN_AUTOLOAD=1）。
"""

from __future__ import annotations

import asyncio
import json

import pytest

from gateway.limits import Bucket, Lease, LimitManager, RateLimited


class Clock:
    """可推进的假时钟（now_fn 注入用）。"""

    def __init__(self, t: float = 0.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


# 1. rpm ------------------------------------------------------------------------


def test_rpm_60_in_window_ok_61st_blocked():
    b = Bucket(rpm=60)
    for _ in range(60):
        b.try_acquire(now=0.0)
    with pytest.raises(RateLimited) as ei:
        b.try_acquire(now=0.0)
    assert ei.value.reason == "rpm"
    assert ei.value.wait_s > 0.0


# 2. 窗口滑动 -------------------------------------------------------------------


def test_window_slide_decays_old_requests():
    b = Bucket(rpm=2)
    b.try_acquire(now=0.0)
    b.try_acquire(now=5.0)
    with pytest.raises(RateLimited):
        b.try_acquire(now=59.0)  # 窗口 (-1, 59]：两条都在
    b.try_acquire(now=60.5)  # ts=0 衰减出窗，剩 1 条 → 可准入
    with pytest.raises(RateLimited):
        b.try_acquire(now=60.5)  # 刚准的 1 条 + ts=5 → 满


# 3. tpm 边界 --------------------------------------------------------------------


def test_tpm_boundary_61st_over_limit():
    b = Bucket(tpm=6000)
    for _ in range(60):
        b.try_acquire(100, now=0.0)  # 60×100 = 6000，恰 = 限额
    with pytest.raises(RateLimited) as ei:
        b.try_acquire(100, now=0.0)
    assert ei.value.reason == "tpm"
    assert ei.value.wait_s > 0.0


# 4. record est→actual ------------------------------------------------------------


def test_record_corrects_est_to_actual():
    b = Bucket(tpm=105)
    lease = b.try_acquire(100, now=0.0)
    b.record(lease, 5, now=0.0)  # est 100 → actual 5
    l2 = b.try_acquire(100, now=0.0)  # 5 + 100 = 105 恰 = 限额（未修正则 200 超限）
    assert b.in_flight() == 1
    b.record(l2, 0, now=0.0)
    assert b.in_flight() == 0


# 5. concurrency ------------------------------------------------------------------


def test_concurrency_cap_blocks_fourth():
    b = Bucket(concurrency=3)
    l1 = b.try_acquire(now=0.0)
    b.try_acquire(now=0.0)
    b.try_acquire(now=0.0)
    assert b.in_flight() == 3
    with pytest.raises(RateLimited) as ei:
        b.try_acquire(now=0.0)
    assert ei.value.wait_s == 0.0
    assert ei.value.reason == "concurrency"
    b.record(l1, 0, now=0.0)
    assert b.in_flight() == 2
    b.try_acquire(now=0.0)  # 第 4 个通过
    assert b.in_flight() == 3


# 6. 无限额 -----------------------------------------------------------------------


def test_unlimited_never_raises():
    b = Bucket()
    for _ in range(500):
        b.try_acquire(10**9, now=0.0)
    assert b.in_flight() == 500


# 7. 冷却 --------------------------------------------------------------------------


def test_cooldown(tmp_path):
    clock = Clock(0.0)
    mgr = LimitManager(str(tmp_path / "state.json"), now_fn=clock)
    assert not mgr.in_cooldown("p")
    assert mgr.pending_cooldown_s("p") == 0.0
    mgr.cooldown("p", 30)
    assert mgr.in_cooldown("p")
    p = mgr.pending_cooldown_s("p")
    assert 0.0 < p <= 30.0
    clock.advance(29.0)
    assert mgr.in_cooldown("p")
    assert 0.0 < mgr.pending_cooldown_s("p") < 30.0
    clock.advance(1.5)  # t=30.5 → 冷却过期
    assert not mgr.in_cooldown("p")
    assert mgr.pending_cooldown_s("p") == 0.0


# 8. 持久化 round-trip ---------------------------------------------------------------


def test_persist_load_roundtrip(tmp_path, monkeypatch):
    state = tmp_path / "limits.json"
    monkeypatch.setenv("GATEWAY_LIMITS_STATE", str(state))
    clock = Clock(1000.0)
    mgr = LimitManager(now_fn=clock)  # state_path=None → 取 env GATEWAY_LIMITS_STATE
    assert mgr.state_path() == str(state)
    b = mgr.bucket("prov", "acct", rpm=100)
    for _ in range(5):
        b.try_acquire(now=1000.0)
    b2 = mgr.bucket("prov", "", tpm=100)
    b2.try_acquire(50, now=1000.0)
    mgr.flush()  # persist() 有 5s 节流，强制落盘用 flush()
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert len(payload["buckets"]["prov"]["acct"]["entries"]) == 5

    # 重建：构造即 load()。rpm 计数保留（5 + 95 = 100 满），tokens 降级为 0
    mgr_a = LimitManager(now_fn=Clock(1000.0))
    ba = mgr_a.bucket("prov", "acct", rpm=100)
    for _ in range(95):
        ba.try_acquire(now=1000.0)
    with pytest.raises(RateLimited):
        ba.try_acquire(now=1000.0)
    ta = mgr_a.bucket("prov", "", tpm=100)
    ta.try_acquire(100, now=1000.0)  # 0+100 ≤ 100（若 tokens 未降级 50+100 超限会 raise）


def test_corrupt_state_starts_clean(tmp_path, monkeypatch, capsys):
    state = tmp_path / "limits.json"
    monkeypatch.setenv("GATEWAY_LIMITS_STATE", str(state))
    state.write_text("{not json", encoding="utf-8")
    mgr = LimitManager(now_fn=Clock(0.0))  # 损坏文件：干净启动，永不 raise
    assert "clean" in capsys.readouterr().err
    b = mgr.bucket("p", rpm=100)
    for _ in range(100):  # 干净启动：额度全满可用
        b.try_acquire(now=0.0)
    with pytest.raises(RateLimited):
        b.try_acquire(now=0.0)


# 9. decay_from_persisted -----------------------------------------------------------


def test_decay_expired_and_partial_window():
    b = Bucket(rpm=100)
    b.decay_from_persisted({"entries": [[0.0, 50], [10.0, 30]]}, now=71.0)
    # 窗口 (11, 71]：两条都过期 → 请求数 0
    for _ in range(100):
        b.try_acquire(now=71.0)
    with pytest.raises(RateLimited):
        b.try_acquire(now=71.0)

    c = Bucket(rpm=100)
    c.decay_from_persisted({"entries": [[0.0, 50], [20.0, 30]]}, now=70.0)
    # 窗口 (10, 70]：ts=20 保留 → 请求数 1（tokens 降级 0）
    for _ in range(99):
        c.try_acquire(0, now=70.0)
    with pytest.raises(RateLimited):
        c.try_acquire(0, now=70.0)

    # limits 由 data 原地恢复；in-flight 不恢复（在途请求不跨重启）
    d = Bucket()
    d.decay_from_persisted({"rpm": 7, "in_flight": 3, "entries": [[20.0, 5]]}, now=70.0)
    assert d.rpm == 7
    assert d.in_flight() == 0
    for _ in range(6):  # 1 + 6 = 7 满
        d.try_acquire(0, now=70.0)
    with pytest.raises(RateLimited):
        d.try_acquire(0, now=70.0)


# 10. async 薄包装 --------------------------------------------------------------------


def test_async_aquire_wrapper():
    b = Bucket(rpm=10, concurrency=2)

    async def scenario() -> int:
        l1 = await b.aquire(10)
        l2 = await b.aquire(10)
        assert isinstance(l1, Lease) and isinstance(l2, Lease)
        assert l1.provider == "" and l1.est_tokens == 10
        try:
            await b.aquire(10)  # concurrency=2 → 第 3 个被拦
            raise AssertionError("expected RateLimited")
        except RateLimited as e:
            assert e.wait_s == 0.0 and e.reason == "concurrency"
        b.record(l1, 4)
        l3 = await b.aquire(10)
        assert isinstance(l3, Lease)
        return b.in_flight()

    assert asyncio.run(scenario()) == 2  # l1 已 record，l2+l3 在途
