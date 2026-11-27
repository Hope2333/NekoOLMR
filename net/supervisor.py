"""netd 进程守护（迁自 nekorouter net/supervisor.py + todo 13 自愈扩展）。

上游契约（S1–S5，原样保留）
--------
- :class:`Supervisor`：``watch(handle)`` 轮询 ``handle.alive``，False 即崩溃
  （**不靠 lifecycle 事件**——process.py 只 emit start/stop/restart，"crash" 永不 emit）。
- **窗口计数**：``restart_window`` 秒内连续崩溃超过 ``max_restarts`` 次即
  ``gave_up``——CRITICAL 日志 + 停止自动重启。
- 计数保留：重启成功（alive 恢复）后不清零，窗口内继续累计。
- 上限/窗口/轮询间隔经 ``config["health"]`` 覆盖，缺省 5 次 / 600s / 30s。

todo 13 自愈扩展（在本仓新增，上游无）
--------
- :func:`gateway_owned`：哨兵文件 ``STATE_DIR/.gateway-owned`` 存在 ⇒ 网关接管管理，
  systemd unit 不启（避免双方同时拉起 mihomo）。
- :func:`Supervisor.selfheal_loop`：每 ``liveness_interval``（缺省 30s）探活一次；
  进程死 ⇒ 经 ``restart_cb``（缺省 :func:`net.process.start_mihomo`）重建；
  **指数退避** ``BACKOFF_SCHEDULE = (3, 6, 12, 30)`` 秒封顶，不无限快速重启。
- **探活无节点强制刷新**：连续 ``max_probe_failures``（缺省 3）次 ``probe_cb``
  返回空存活节点 ⇒ 调一次 ``refresh_cb``（NodeGuard.refresh）拉订阅。
- 每次动作（重启/刷新/放弃）记 WARNING 日志 + :data:`METRICS` 台账，
  并累加 :data:`COUNTERS["net_restarts"]` 计数键（独立于 gateway ``_record_call``）。

偏差（相对上游）：import 改本仓 ``net.log`` / ``net.process``；新增哨兵判位、
指数退避、探活刷新、METRICS 计数。serve 外层接线归后续 cutover（gateway 侧）。
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from net.log import get_logger

__all__ = [
    "DEFAULT_MAX_RESTARTS",
    "DEFAULT_RESTART_WINDOW",
    "DEFAULT_LIVENESS_INTERVAL",
    "DEFAULT_MAX_PROBE_FAILURES",
    "BACKOFF_SCHEDULE",
    "GATEWAY_OWNED_SENTINEL",
    "COUNTERS",
    "METRICS",
    "METRICS_MAX",
    "Supervisor",
    "gateway_owned",
    "reset_counters",
]

DEFAULT_MAX_RESTARTS = 5
DEFAULT_RESTART_WINDOW = 600.0
DEFAULT_LIVENESS_INTERVAL = 30.0
DEFAULT_MAX_PROBE_FAILURES = 3

# todo 13：指数退避序列（秒），超出取末位封顶——防无限快速重启。
BACKOFF_SCHEDULE: tuple[float, ...] = (3.0, 6.0, 12.0, 30.0)

# todo 13：哨兵文件——存在 ⇒ 网关接管 mihomo 管理（systemd unit 不启）。
GATEWAY_OWNED_SENTINEL = Path.home() / ".local/share/neko-olmr/net/.gateway-owned"

# todo 13：自愈计数键（独立于 gateway._record_call 的调用台账）。
COUNTERS: dict[str, int] = {"net_restarts": 0, "net_force_refresh": 0}
# 自愈动作台账（与 gateway METRICS 同风格；cutover 时可并入 /api/ui/metrics）。
METRICS: list[dict[str, Any]] = []
METRICS_MAX = 500

log = get_logger("netd")


def gateway_owned(sentinel: Path | None = None) -> bool:
    """哨兵文件存在 ⇒ mihomo 由网关接管（systemd unit 不应启动）。

    独立成函数便于单测注入路径。
    """
    path = GATEWAY_OWNED_SENTINEL if sentinel is None else sentinel
    try:
        return path.exists()
    except OSError:
        return False


def _record_action(event: str, **fields: Any) -> None:
    """记一次自愈动作：WARNING 日志 + METRICS 台账 + 计数键累加。"""
    # 只有明确的 restart / force_refresh 事件计入对应指标；
    # restart_failed / gave_up 等是结果事件，不应污染 force_refresh 计数。
    counter_key = {"restart": "net_restarts", "force_refresh": "net_force_refresh"}.get(event)
    if counter_key:
        COUNTERS[counter_key] = COUNTERS.get(counter_key, 0) + 1
    entry: dict[str, Any] = {"ts": round(time.time(), 3), "event": event}
    entry.update(fields)
    METRICS.append(entry)
    if len(METRICS) > METRICS_MAX:
        del METRICS[: len(METRICS) - METRICS_MAX]
    log.warning("selfheal %s %s", event, fields)


def reset_counters() -> None:
    """测试辅助：清零计数与台账。"""
    COUNTERS["net_restarts"] = 0
    COUNTERS["net_force_refresh"] = 0
    METRICS.clear()


class Supervisor:
    """mihomo 进程守护：liveness 轮询 + 崩溃计数 + 重启上限（+ 自愈循环）。"""

    def __init__(
        self,
        config: dict[str, Any],
        *,
        liveness_interval: float | None = None,
        max_restarts: int | None = None,
        restart_window: float | None = None,
        max_probe_failures: int | None = None,
        sentinel: Path | None = None,
    ) -> None:
        health = config.get("health", {}) if isinstance(config, dict) else {}
        self.liveness_interval = float(
            liveness_interval
            if liveness_interval is not None
            else health.get("liveness_interval", DEFAULT_LIVENESS_INTERVAL)
        )
        self.max_restarts = int(
            max_restarts
            if max_restarts is not None
            else health.get("max_restarts", DEFAULT_MAX_RESTARTS)
        )
        self.restart_window = float(
            restart_window
            if restart_window is not None
            else health.get("restart_window", DEFAULT_RESTART_WINDOW)
        )
        self.max_probe_failures = int(
            max_probe_failures
            if max_probe_failures is not None
            else health.get("max_probe_failures", DEFAULT_MAX_PROBE_FAILURES)
        )
        self.sentinel = GATEWAY_OWNED_SENTINEL if sentinel is None else sentinel
        self.restart_count = 0
        self.gave_up = False
        self._crashes: list[float] = []

    # --- 上游契约 S1–S5 ------------------------------------------------------

    def _prune(self, now: float) -> None:
        """丢弃窗口外的崩溃时间戳。"""
        cutoff = now - self.restart_window
        self._crashes = [ts for ts in self._crashes if ts >= cutoff]

    def record_crash(self, now: float | None = None) -> bool:
        """记录一次崩溃；窗口内超限返回 False 并置 gave_up（不再重启）。"""
        now = time.monotonic() if now is None else now
        self._prune(now)
        if len(self._crashes) >= self.max_restarts:
            self.gave_up = True
            log.critical(
                "mihomo crashed %d times within %ss window; giving up auto-restart",
                len(self._crashes),
                self.restart_window,
            )
            return False
        self._crashes.append(now)
        self.restart_count += 1
        return True

    async def watch(self, handle: Any) -> str:
        """轮询 handle.alive；崩溃返回 "crashed"，超限返回 "gave_up"。

        先查 alive 再 sleep——alive 已翻 False 时立即返回，不依赖轮询周期。
        """
        while True:
            if not handle.alive:
                if self.record_crash():
                    return "crashed"
                return "gave_up"
            await asyncio.sleep(self.liveness_interval)

    # --- todo 13 自愈扩展 ----------------------------------------------------

    def _backoff(self, attempt: int) -> float:
        """第 attempt 次重启后的退避秒数（3/6/12/30 封顶）。"""
        if attempt <= 0:
            return 0.0
        idx = min(attempt - 1, len(BACKOFF_SCHEDULE) - 1)
        return BACKOFF_SCHEDULE[idx]

    async def selfheal_loop(
        self,
        handle: Any,
        *,
        restart_cb: Callable[[], Awaitable[Any]] | None = None,
        probe_cb: Callable[[], Awaitable[list[str]]] | None = None,
        refresh_cb: Callable[[], Awaitable[None]] | None = None,
        stop_event: asyncio.Event | None = None,
    ) -> str:
        """自愈守护循环（todo 13）：进程死重启（退避）+ 探活无节点强制刷新。

        每轮（间隔 ``liveness_interval``，缺省 30s）：
        1. **进程死**：``handle.alive`` 翻 False ⇒ ``record_crash`` 计数；窗口内
           超限返回 "gave_up"，否则指数退避 ``_backoff`` 后经 ``restart_cb`` 重建，
           并用返回的新 handle 继续守护（防无限快速重启）。
        2. **探活无节点**：进程活着但 ``probe_cb`` 连续 ``max_probe_failures``
           （缺省 3）次返回空存活列表 ⇒ 调一次 ``refresh_cb`` 拉订阅。
        - ``restart_cb`` 缺省 net.process.start_mihomo；probe/refresh 需调用方注入。
        - 哨兵不存在（systemd 接管）⇒ 只监测不动作，避免双方同时管理。
        - 返回 "gave_up" 或 "stopped"。
        """
        if restart_cb is None:
            from net.process import start_mihomo

            async def restart_cb() -> Any:  # type: ignore[misc]
                return start_mihomo()

        cur = handle
        probe_failures = 0
        attempt = 0  # 连续重启次数；探活恢复有存活节点后归零
        while True:
            if stop_event is not None and stop_event.is_set():
                return "stopped"
            if not gateway_owned(self.sentinel):
                # systemd 接管：不抢管理权，仅周期监测。
                await asyncio.sleep(self.liveness_interval)
                continue

            # --- 分支 1：进程死 ⇒ 退避重启 ---------------------------------
            if not cur.alive:
                if not self.record_crash():
                    _record_action("gave_up", restarts=self.restart_count)
                    return "gave_up"
                delay = self._backoff(attempt)
                if delay > 0:
                    await asyncio.sleep(delay)
                    if stop_event is not None and stop_event.is_set():
                        return "stopped"
                attempt += 1
                try:
                    cur = await restart_cb()
                    _record_action("restart", attempt=attempt, backoff=delay)
                except Exception as exc:
                    _record_action("restart_failed", attempt=attempt, error=repr(exc))
                await asyncio.sleep(self.liveness_interval)
                continue

            # --- 分支 2：进程活 ⇒ 探活节点，连续空则强制刷新 ----------------
            alive_nodes: list[str] = []
            try:
                if probe_cb is not None:
                    alive_nodes = list(await probe_cb() or [])
            except Exception as exc:  # 探活异常视为本轮无存活节点
                log.warning("selfheal probe error: %r", exc)
                alive_nodes = []

            if alive_nodes:
                attempt = 0
                probe_failures = 0
            else:
                probe_failures += 1
                if probe_failures >= self.max_probe_failures:
                    probe_failures = 0
                    if refresh_cb is not None:
                        try:
                            await refresh_cb()
                            _record_action("force_refresh", failures=self.max_probe_failures)
                        except Exception as exc:
                            _record_action("force_refresh_failed", error=repr(exc))

            await asyncio.sleep(self.liveness_interval)