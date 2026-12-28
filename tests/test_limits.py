#!/usr/bin/env python3
"""gateway/limits.py（todo 7）：tpm/rpm/并发三重滑动窗口桶 + 冷却 + 持久化。

纯 stdlib + pytest；不 import gateway.gateway（无 fastapi/httpx/aiohttp
依赖），系统 python3 亦可通过（PYTEST_DISABLE_PLUGIN_AUTOLOAD=1）。
"""

from __future__ import annotations

import asyncio
import json
import time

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


# 11. P2-3：est > tpm 单条宽限 -------------------------------------------------------


def test_over_tpm_single_request_grace():
    b = Bucket(tpm=100)
    lease = b.try_acquire(200, now=0.0)  # 空桶 + est>tpm → 放行（单条宽限）
    assert isinstance(lease, Lease)
    assert b.in_flight() == 1
    b.record(lease, 200, now=0.0)
    # 窗口内已有 200 > tpm：再来一条 est>tpm 须等待（不是永久 429）
    with pytest.raises(RateLimited) as ei:
        b.try_acquire(200, now=1.0)
    assert ei.value.reason == "tpm"
    assert ei.value.wait_s > 0.0
    # 等满窗口排空后可再次走宽限
    lease2 = b.try_acquire(200, now=61.0)
    assert isinstance(lease2, Lease)
    assert b.in_flight() == 1
    b.record(lease2, 0, now=61.0)


def test_over_tpm_grace_not_applied_to_nonempty_bucket():
    b = Bucket(tpm=100)
    b.try_acquire(50, now=0.0)  # 桶非空（50 tokens）
    with pytest.raises(RateLimited) as ei:
        b.try_acquire(200, now=0.0)  # est>tpm 但桶非空 → 等待
    assert ei.value.reason == "tpm"
    assert ei.value.wait_s > 0.0
    lease = b.try_acquire(200, now=60.5)  # ts=0 出窗 → 桶空 → 宽限放行
    assert isinstance(lease, Lease)


# 12. P2-3：慢请求 record 不丢 actual ------------------------------------------------


def test_slow_request_record_after_purge_keeps_actual():
    b = Bucket(tpm=1000)
    lease = b.try_acquire(100, now=0.0)
    # 其它请求在 t=70 触发 purge：慢请求条目（done=False）已被清掉
    b.try_acquire(10, now=70.0)
    assert not any(e[1] is lease for e in b._entries)
    b.record(lease, 1500, now=70.0)  # record 找不到 lease → 补回 actual 记录
    assert any(e[1] is lease and e[2] == 1500 and e[3] is True for e in b._entries)
    assert b.in_flight() == 1  # 只剩 t=70 那条
    with pytest.raises(RateLimited):  # 10 + 1500 > 1000 → tpm 生效
        b.try_acquire(100, now=70.0)


def test_slow_request_record_without_purge_keeps_actual():
    b = Bucket(tpm=1000)
    lease = b.try_acquire(100, now=0.0)
    b.record(lease, 1500, now=70.0)  # 无其它准入触发 purge，但条目已滑出窗口
    entry = [e for e in b._entries if e[1] is lease]
    assert len(entry) == 1 and entry[0][2] == 1500 and entry[0][3] is True
    assert entry[0][0] == 70.0  # 锚点移到完成时刻
    with pytest.raises(RateLimited):
        b.try_acquire(100, now=70.0)


def test_slow_request_record_idempotent():
    b = Bucket(tpm=1000)
    lease = b.try_acquire(100, now=0.0)
    b.record(lease, 500, now=70.0)
    b.record(lease, 9999, now=80.0)  # 幂等：第二次不覆写
    assert any(e[1] is lease and e[2] == 500 for e in b._entries)


# 13. 时钟注入 / 单调时钟 -------------------------------------------------------------


def test_default_clocks_are_monotonic(tmp_path):
    assert Bucket()._now_fn is time.monotonic
    mgr = LimitManager(state_path=str(tmp_path / "s.json"))
    assert mgr._now_fn is time.monotonic


def test_bucket_uses_injected_clock():
    clock = Clock(500.0)
    b = Bucket(tpm=100)
    b._now_fn = clock
    lease = b.try_acquire(50)
    assert isinstance(lease, Lease)
    with pytest.raises(RateLimited) as ei:
        b.try_acquire(60)
    assert ei.value.wait_s == pytest.approx(60.0)
    clock.advance(60.0)
    assert isinstance(b.try_acquire(60), Lease)  # 无需真实等待


def test_cooldown_persist_roundtrip_wall_clock(tmp_path, monkeypatch):
    state = tmp_path / "limits.json"
    monkeypatch.setenv("GATEWAY_LIMITS_STATE", str(state))
    clock = Clock(1000.0)
    mgr = LimitManager(now_fn=clock)
    mgr.cooldown("p", 30.0)
    mgr.flush()
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert abs(payload["cooldowns"]["p"] - (time.time() + 30.0)) < 5.0  # 文件里是墙钟
    c2 = Clock(1000.0)
    mgr2 = LimitManager(now_fn=c2)
    assert mgr2.in_cooldown("p")
    assert 20.0 < mgr2.pending_cooldown_s("p") <= 30.0
    c2.advance(31.0)  # 推进注入钟：无需真实等待
    assert not mgr2.in_cooldown("p")
