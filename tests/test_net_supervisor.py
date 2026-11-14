"""Supervisor（netd 崩溃自愈 + todo 13 指数退避）测试。

迁自 nekorouter tests/test_supervisor.py（S1–S5）。S6（serve 外层守护循环）
依赖 ``__main__.serve``——本仓 cutover 前尚未迁入，故**本文件不迁 S6**，
改以 MIHOMO_BIN=/bin/false 场景断言退避生效（见 ``test_backoff_caps_restarts``）。

钉死的契约（绿测实现须逐条满足）
--------------------------------
S1  ``Supervisor(config)`` 存在；``watch(handle)`` 轮询 ``handle.alive``，
    False 即视为崩溃（不靠 lifecycle 事件）。
S2  alive 翻 False → ``watch`` 返回 ``"crashed"`` 且 ``restart_count`` +1。
S3  窗口内连续崩溃超限（max_restarts）→ 返回 ``"gave_up"``、``gave_up`` 置位、
    netd CRITICAL 日志含 "giving up"。
S4  重启成功（alive 恢复 True）→ 计数保留，后续崩溃继续计数。
S5  上限/窗口/轮询间隔可经 ``config['health']`` 覆盖，缺省 5 次 / 600s / 30s。
T13 自愈扩展：``gateway_owned`` 哨兵判位；``selfheal_loop`` 进程死经退避重启、
    连续探活无节点强制 refresh；MIHOMO_BIN=/bin/false 下 10s 内重启 ≤3 次。

运行标准：``PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m
pytest tests/test_net_supervisor.py -q``（无 pytest-asyncio 插件 → async 用例
统一包装 ``def test_x(): asyncio.run(_run_x())``）。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import pytest

from net.supervisor import (
    BACKOFF_SCHEDULE,
    DEFAULT_LIVENESS_INTERVAL,
    DEFAULT_MAX_RESTARTS,
    DEFAULT_RESTART_WINDOW,
    COUNTERS,
    Supervisor,
    gateway_owned,
    reset_counters,
)


class FakeHandle:
    """最小 ProcessHandle 替身：alive 可翻转（不依赖 lifecycle 事件）。"""

    def __init__(self, alive: bool = True, pid: int = 4242) -> None:
        self._alive = alive
        self.pid = pid

    @property
    def alive(self) -> bool:
        return self._alive

    def set_alive(self, alive: bool) -> None:
        self._alive = alive


def _config(**health: object) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "health": {"probe_interval": 600, "pool_size": 5, "muse_probe": "on-demand"}
    }
    cfg["health"].update(health)
    return cfg


async def _watch_once(sup: Supervisor, handle: FakeHandle) -> str:
    """跑一轮 watch（alive=False 时立即返回，不依赖真实轮询周期）。"""
    return await asyncio.wait_for(asyncio.create_task(sup.watch(handle)), timeout=1.0)


# --- S1/S2：liveness 轮询崩溃检测（alive 翻 False，非 crash 事件） ------------


def test_watch_detects_crash_via_alive():
    async def _run() -> None:
        sup = Supervisor(_config(), liveness_interval=0.01)
        handle = FakeHandle()
        handle.set_alive(False)
        outcome = await _watch_once(sup, handle)
        assert outcome == "crashed"
        assert sup.restart_count == 1
        assert not sup.gave_up

    asyncio.run(_run())


# --- S3：窗口内超限 → gave_up + CRITICAL -------------------------------------


def test_gives_up_after_limit_within_window(caplog):
    async def _run() -> None:
        sup = Supervisor(_config(), liveness_interval=0.01, max_restarts=3, restart_window=60.0)
        handle = FakeHandle()
        with caplog.at_level(logging.CRITICAL, logger="netd"):
            for _ in range(3):
                handle.set_alive(False)
                outcome = await _watch_once(sup, handle)
                assert outcome == "crashed"
                handle.set_alive(True)  # 模拟重启成功
            # 第 4 次窗口内崩溃 → 超限
            handle.set_alive(False)
            outcome = await _watch_once(sup, handle)
        assert outcome == "gave_up"
        assert sup.gave_up
        assert sup.restart_count == 3
        assert any(
            rec.levelno == logging.CRITICAL and "giving up" in rec.getMessage()
            for rec in caplog.records
        ), "超限应输出 CRITICAL 'giving up' 日志"

    asyncio.run(_run())


# --- S4：重启成功 → 计数保留继续计数 -----------------------------------------


def test_count_retained_across_restarts():
    async def _run() -> None:
        sup = Supervisor(_config(), liveness_interval=0.01, max_restarts=5)
        handle = FakeHandle()
        handle.set_alive(False)
        assert await _watch_once(sup, handle) == "crashed"
        assert sup.restart_count == 1
        handle.set_alive(True)  # 重启成功
        handle.set_alive(False)  # 再次崩溃
        assert await _watch_once(sup, handle) == "crashed"
        assert sup.restart_count == 2, "重启成功后计数应保留并继续计数"

    asyncio.run(_run())


# --- S5：config 覆盖与缺省 ---------------------------------------------------


def test_defaults_without_health_config():
    sup = Supervisor({})
    assert sup.max_restarts == DEFAULT_MAX_RESTARTS
    assert sup.restart_window == DEFAULT_RESTART_WINDOW
    assert sup.liveness_interval == DEFAULT_LIVENESS_INTERVAL


def test_config_overrides():
    sup = Supervisor(_config(max_restarts=7, restart_window=120, liveness_interval=5))
    assert sup.max_restarts == 7
    assert sup.restart_window == 120.0
    assert sup.liveness_interval == 5.0


# --- T13：哨兵判位 + 退避序列 + 自愈循环 -------------------------------------


def test_gateway_owned_sentinel(tmp_path):
    assert gateway_owned(tmp_path / "absent") is False
    sentinel = tmp_path / ".gateway-owned"
    sentinel.write_text("1")
    assert gateway_owned(sentinel) is True


def test_backoff_schedule_values():
    assert BACKOFF_SCHEDULE == (3.0, 6.0, 12.0, 30.0)


def _owned_sup(tmp_path, **kw: object) -> Supervisor:
    """构造「网关接管」态的 Supervisor：注入已存在的哨兵文件，绕过 systemd 分支。"""
    sentinel = tmp_path / ".gateway-owned"
    sentinel.write_text("1")
    return Supervisor(_config(), sentinel=sentinel, **kw)


def test_selfheal_restarts_with_backoff_and_gives_up(tmp_path):
    """进程持续死 ⇒ 经退避重启；窗口内超限 → gave_up 且计数台账累加。"""

    async def _run() -> None:
        reset_counters()
        # liveness_interval=0.01 加速；max_restarts=2 → 第 3 次崩溃 gave_up。
        sup = _owned_sup(tmp_path, liveness_interval=0.01, max_restarts=2)
        handle = FakeHandle(alive=False)  # 一直死

        async def restart_cb() -> Any:
            return handle  # 重启后依旧死（模拟无法恢复）

        outcome = await asyncio.wait_for(
            sup.selfheal_loop(handle, restart_cb=restart_cb), timeout=5.0
        )
        assert outcome == "gave_up"
        assert sup.gave_up
        assert COUNTERS["net_restarts"] >= 1, "崩溃重启应累加 net_restarts 计数键"

    asyncio.run(_run())


def test_selfheal_force_refresh_after_probe_failures(tmp_path):
    """进程活但连续 max_probe_failures 次探活无存活节点 ⇒ 强制 refresh 一次。"""

    async def _run() -> None:
        reset_counters()
        sup = _owned_sup(tmp_path, liveness_interval=0.01, max_probe_failures=3)
        handle = FakeHandle(alive=True)
        refresh_calls = {"n": 0}

        async def probe_cb() -> list[str]:
            return []  # 始终无存活节点

        async def refresh_cb() -> None:
            refresh_calls["n"] += 1

        task = asyncio.create_task(
            sup.selfheal_loop(handle, probe_cb=probe_cb, refresh_cb=refresh_cb)
        )
        await asyncio.sleep(0.2)  # 让循环跑若干轮触发强制刷新
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert refresh_calls["n"] >= 1, "连续探活无节点应强制 refresh"
        assert COUNTERS["net_force_refresh"] >= 1

    asyncio.run(_run())


def test_selfheal_stops_on_stop_event():
    async def _run() -> None:
        sup = Supervisor(_config(), liveness_interval=0.01)
        handle = FakeHandle(alive=True)
        stop_event = asyncio.Event()
        task = asyncio.create_task(sup.selfheal_loop(handle, stop_event=stop_event))
        await asyncio.sleep(0.05)
        stop_event.set()
        outcome = await asyncio.wait_for(task, timeout=2.0)
        assert outcome == "stopped"

    asyncio.run(_run())


def test_backoff_caps_restarts_within_window(tmp_path):
    """MIHOMO_BIN=/bin/false 语义：重启恒失败，退避 3/6/12/30 封顶 → 10s 内 ≤3 次。

    用可控 restart_cb 统计尝试次数；liveness_interval=0（不额外等待），退避由
    BACKOFF_SCHEDULE 主导——3s+6s 已超 10s，故 10s 窗口内最多 3 次尝试。
    """

    async def _run() -> None:
        reset_counters()
        # max_restarts 很大 ⇒ 不会 gave_up，纯靠退避限速。
        sup = _owned_sup(tmp_path, liveness_interval=0.0, max_restarts=10_000)
        handle = FakeHandle(alive=False)

        async def restart_cb() -> Any:
            return handle  # 恒失败（/bin/false 语义）

        task = asyncio.create_task(sup.selfheal_loop(handle, restart_cb=restart_cb))
        await asyncio.sleep(10.0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        attempts = COUNTERS["net_restarts"]
        assert attempts <= 3, f"10s 内重启尝试应 ≤3（退避限速），实际 {attempts}"
        assert attempts >= 2, f"10s 内应至少完成首次即时 + 退避后重启，实际 {attempts}"

    asyncio.run(_run())