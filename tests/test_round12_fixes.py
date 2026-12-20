"""Round12 审计修复的回归测试（事件循环阻塞 / reaper 存活 / hedge 墙钟 / 流式 TPM）。

覆盖：
- P0-1 `_tier_decision` 在 ContextVar 有预取时不再调 subprocess；`route()` 在 to_thread 预取
- P1-1 `_reaper` 对 BACKENDS 迭代用快照（迭代中 mutate 不炸）
- P2-2 `_hedge_post_json` 的 `max_wall_s` 约束 asyncio.wait（不会等完慢请求）
- P2-1 `_registry_model_write` 为协程（内部 stop 走 to_thread）
"""

from __future__ import annotations

import asyncio
import contextvars
import threading
import time
import types

import pytest

from gateway import gateway as gw


# ---- P0-1 ----------------------------------------------------------------


def test_tier_decision_uses_contextvar_without_subprocess(monkeypatch: pytest.MonkeyPatch) -> None:
    called = {"n": 0}

    def fake_run(*a, **k):
        called["n"] += 1
        return types.SimpleNamespace(stdout="0\n", stderr="", returncode=0)

    monkeypatch.setattr(gw.subprocess, "run", fake_run)
    pre = {"tier": "bonsai-4b", "free_mib": 4321, "running": 0, "ctx_hint": 0, "reasons": ["pre"]}
    tok = gw._T1_DECISION_CTX.set(pre)
    try:
        assert gw._tier_decision(0, True) is pre
        assert called["n"] == 0  # 预取命中：不 spawn nvidia-smi
    finally:
        gw._T1_DECISION_CTX.reset(tok)
    # 无预取时仍走真路径
    gw._tier_decision(0, True)
    assert called["n"] == 1


def test_route_prefetches_t1_in_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    pre = {"tier": "bonsai-9b", "free_mib": 6500, "running": 0, "ctx_hint": 0, "reasons": []}
    main_tid = threading.get_ident()
    called = {}

    def fake_decision(ctx_hint=0, quiet=False):
        called["thread"] = threading.get_ident()
        called["quiet"] = quiet
        return pre

    seen = {}

    def fake_resolve(name, ctx_hint=0, vision=False):
        seen["ctx"] = gw._T1_DECISION_CTX.get()
        return None

    monkeypatch.setattr(gw, "_tier_decision", fake_decision)
    monkeypatch.setattr(gw, "resolve", fake_resolve)
    monkeypatch.setattr(gw, "pick_online_backend", lambda **k: None)
    monkeypatch.setattr(gw, "_online_fallback_name", lambda: "google-aistudio")
    out = asyncio.run(gw.route("bonsai2-t1", 0))
    assert called and called["thread"] != main_tid  # 在工作线程跑（to_thread）
    assert seen["ctx"] is pre  # resolve 期间 ContextVar 已就绪
    assert gw._T1_DECISION_CTX.get() is None  # 退出后已 reset
    assert out[0] == "google-aistudio"


# ---- P1-1 ----------------------------------------------------------------


def test_reaper_survives_backends_mutation(monkeypatch: pytest.MonkeyPatch) -> None:
    class MutatingProc:
        def __init__(self, name: str):
            self.name = name

        def poll(self):
            # 模拟 UI 热重载：迭代 BACKENDS 期间 pop 另一个后端
            if "rb-other" in gw.BACKENDS:
                gw.BACKENDS.pop("rb-other", None)
            return None  # 存活

    class FakeBackend:
        def __init__(self, name: str):
            self.name = name
            self.static = False
            self.online = False
            self.proc = MutatingProc(name)
            self.active = 1  # 不触发 terminate 分支
            self.last_used = 0.0

    monkeypatch.setitem(gw.BACKENDS, "rb-a", FakeBackend("rb-a"))
    monkeypatch.setitem(gw.BACKENDS, "rb-other", FakeBackend("rb-other"))
    monkeypatch.setattr(gw, "_maybe_auto_prune", lambda now: None)

    ticks = {"n": 0}

    async def fake_sleep(_s):
        ticks["n"] += 1
        if ticks["n"] > 1:
            raise asyncio.CancelledError

    monkeypatch.setattr(gw.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(gw._reaper())
    assert ticks["n"] >= 2  # 跑过一轮且没因 dict 变更崩溃


# ---- P2-2 ----------------------------------------------------------------


def test_hedge_max_wall_bounds_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow(*a, **k):
        await asyncio.sleep(5)
        return None

    monkeypatch.setattr(gw, "_upstream_post", slow)
    t0 = time.monotonic()
    resp, launches = asyncio.run(
        gw._hedge_post_json(None, "/v1/chat/completions", {}, 2, 0.0, max_wall_s=0.2, max_launches=2)
    )
    dt = time.monotonic() - t0
    assert resp is None
    assert dt < 1.5, f"max_wall_s 未约束 wait：耗时 {dt:.2f}s"


# ---- P2-1 / P2-3 ---------------------------------------------------------


def test_registry_model_write_is_coroutine() -> None:
    import inspect

    assert inspect.iscoroutinefunction(gw._registry_model_write)


def test_lease_record_keeps_est_for_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    """流式释放传 est（lease.est_tokens）时 TPM 条目不被覆写成 0。"""
    from gateway import limits

    b = limits.Bucket(rpm=0, tpm=10000, concurrency=0)
    lease = b.try_acquire(est_tokens=123)
    assert not isinstance(lease, limits.RateLimited)
    est = int(getattr(lease, "est_tokens", 0) or 0)
    b.record(lease, est)
    assert b._entries and b._entries[-1][2] == 123
