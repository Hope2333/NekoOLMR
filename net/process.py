"""netd 子进程生命周期管理（迁自 nekorouter net/process.py）。

- ``start_mihomo``：预检二进制 → 生成配置（缺省路径）→ 进程组启动 mihomo
- ``stop_mihomo``：SIGTERM → 5s 宽限 → SIGKILL（进程组）
- ``ProcessHandle``：pid / alive / stop / wait / wait_ready / restart / subscribe_lifecycle
- stdout/stderr 逐行经 ``log.sanitize_line`` 脱敏后写 ``logs/mihomo.log``
  （RotatingFileHandler 语义：max_bytes=5242880、backups=3）
- lifecycle 事件（start/stop/restart/crash）推入订阅队列（todo 10 forwarder 消费）

偏差（相对 nekorouter 上游）：运行时目录改用**本仓**状态目录
``constants.STATE_DIR``（``~/.local/share/neko-olmr/net``）下的 ``{mihomo,logs,run}``，
不再落在 nekorouter 的 ``~/.local/share/nekorouter``；``store.ensure_runtime_dirs`` 传
``base=STATE_DIR`` 复用同一 0700 建目录语义。缺省配置仍经 ``genconfig.write_config``，
但显式落在 ``STATE_DIR/run/mihomo.yaml``。
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import constants, genconfig, store
from .ctlclient import MihomoClient, MihomoError
from .preflight import find_mihomo_binary, missing_mihomo_hint
from net.log import LOG_FORMAT, RedactionFilter, get_logger, sanitize_line

__all__ = [
    "MIHOMO_LOG_FILENAME",
    "START_TIMEOUT",
    "STOP_GRACE",
    "LOG_MAX_BYTES",
    "LOG_BACKUPS",
    "ProcessError",
    "ProcessHandle",
    "MIHOMO_RESTART_LOCK",
    "start_mihomo",
    "stop_mihomo",
    "restart_mihomo",
]

MIHOMO_LOG_FILENAME = "mihomo.log"
START_TIMEOUT = 15.0  # 秒；轮询 GET /version 至 external-controller 就绪
STOP_GRACE = 5.0  # 秒；SIGTERM 后宽限，超时 SIGKILL
LOG_MAX_BYTES = 5242880  # mihomo.log 轮转阈值（与 net.log 同语义）
LOG_BACKUPS = 3

# 模块级重启锁（Round12 P1-1）：串行化 mihomo 的 stop/start 组合，杜绝订阅热刷回退
# （net.subscriptions）与网关 ensure_running（gateway.netctl）并发双起产生孤儿进程。
# 用 RLock 以便 ``restart_mihomo`` 内部调用同样持锁的 ``start_mihomo`` 时可重入。
MIHOMO_RESTART_LOCK = threading.RLock()


class ProcessError(RuntimeError):
    """mihomo 进程生命周期错误（缺二进制 / 启动失败 / 超时）。"""


class _MihomoLogWriter:
    """逐行读取子进程合并管道，sanitize_line 后写入轮转 mihomo.log。

    单线程 + 单 handler：避免多 handler 同文件轮转冲突。
    """

    def __init__(
        self,
        pipe: Any,
        path: Path,
        *,
        max_bytes: int = LOG_MAX_BYTES,
        backups: int = LOG_BACKUPS,
    ) -> None:
        self._pipe = pipe
        self._handler = logging.handlers.RotatingFileHandler(
            path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8"
        )
        self._handler.setFormatter(logging.Formatter(LOG_FORMAT))
        self._handler.addFilter(RedactionFilter())
        self._thread = threading.Thread(target=self._run, name="mihomo-log", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            for raw in self._pipe:
                line = sanitize_line(raw.decode("utf-8", errors="replace"))
                record = logging.LogRecord(
                    "netd.mihomo", logging.INFO, "", 0, line, None, None
                )
                self._handler.emit(record)
        except Exception:
            pass  # 日志写入失败不拖垮 netd
        finally:
            try:
                self._pipe.close()
            except Exception:
                pass

    def close(self) -> None:
        # 先等读管道线程排空（进程已退出 → 管道 EOF）再关 handler，避免丢最后日志行。
        self._thread.join(timeout=2.0)
        self._handler.close()


@dataclass
class ProcessHandle:
    """mihomo 子进程句柄：pid / alive / stop / wait / wait_ready / restart / subscribe_lifecycle。"""

    pid: int
    _proc: subprocess.Popen[bytes] = field(repr=False)
    _config_path: Path = field(repr=False)
    _log_writer: _MihomoLogWriter | None = field(default=None, repr=False)
    _lifecycle_queues: list[Any] = field(default_factory=list, repr=False)
    _stopped: bool = field(default=False, repr=False)

    @property
    def alive(self) -> bool:
        """进程是否存活（poll() is None）。"""
        return self._proc.poll() is None

    def wait(self, timeout: float = 30.0) -> int:
        """等待进程退出，返回退出码。"""
        return self._proc.wait(timeout=timeout)

    def stop(self) -> None:
        """优雅停止（SIGTERM → 5s 宽限 → SIGKILL）。"""
        stop_mihomo(self)

    def wait_ready(
        self,
        timeout: float = START_TIMEOUT,
        *,
        base_url: str | None = None,
        secret: str | None = None,
    ) -> None:
        """轮询 GET /version 至 external-controller 就绪（15s 上限）。

        ``base_url`` 缺省用默认 external-controller（genconfig.CONTROLLER_ADDR）；
        隔离实例（自定义端口）可显式传入。``secret`` 缺省读**当前** state 路径
        （``constants.STATE_DIR/run/state.json``，与 netctl 一致），不再读上游
        nekorouter 缺省路径。
        """
        if secret is None:
            state_file = Path(constants.STATE_DIR) / "run" / "state.json"
            secret = store.load_state(state_file)["secret"]
        client = MihomoClient(base_url=base_url, secret=secret)
        deadline = time.monotonic() + timeout
        last_error: MihomoError | None = None
        while time.monotonic() < deadline:
            if not self.alive:
                raise ProcessError(f"mihomo 进程已退出（pid={self.pid}），启动失败")
            try:
                client.get("/version")
                return
            except MihomoError as exc:
                last_error = exc
                time.sleep(0.2)
        raise ProcessError(f"mihomo 启动超时（{timeout:.0f}s）：{last_error}")

    def restart(
        self,
        path: Path | str | None = None,
        mihomo: Path | str | None = None,
        *extra_args: str,
    ) -> "ProcessHandle":
        """停止当前进程并以相同配置重启（lifecycle 事件 restart）。"""
        stop_mihomo(self)
        new = start_mihomo(
            path=self._config_path if path is None else path,
            mihomo=mihomo,
            *extra_args,
        )
        new._lifecycle_queues = self._lifecycle_queues
        new._emit("restart")
        return new

    def subscribe_lifecycle(self, queue: Any) -> None:
        """订阅 lifecycle 事件（'start'/'stop'/'restart'/'crash'；todo 10 forwarder 消费）。"""
        self._lifecycle_queues.append(queue)

    def _emit(self, event: str) -> None:
        for queue in self._lifecycle_queues:
            try:
                queue.put_nowait(event)
            except Exception:
                pass


def _run_dir() -> Path:
    """本仓运行目录 ``STATE_DIR/run``（放 state.json、生成的 mihomo.yaml）。"""
    return constants.STATE_DIR / "run"


def _logs_dir() -> Path:
    """本仓日志目录 ``STATE_DIR/logs``。"""
    return constants.STATE_DIR / "logs"


def _popen_session_kwargs() -> dict[str, Any]:
    """子进程独立会话/进程组的平台分支 kwargs。

    POSIX：``start_new_session=True``（setsid，独立进程组，便于按组发信号）；
    Windows：``creationflags=subprocess.CREATE_NEW_PROCESS_GROUP``（无 setsid 概念）。
    """
    if sys.platform.startswith("win"):
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


# Windows Python 无 signal.SIGKILL；用可移植占位值，_signal_group 在 Windows 侧映射为 proc.kill()
_SIGKILL = getattr(signal, "SIGKILL", -9)


def _signal_group(proc: subprocess.Popen[Any], sig: int) -> None:
    """向子进程（组）发送信号：POSIX 走 killpg，Windows 降级 terminate/kill。

    Windows 无进程组信号：SIGTERM → proc.terminate()，SIGKILL → proc.kill()。
    """
    if sys.platform.startswith("win"):
        if sig == _SIGKILL:
            proc.kill()
        else:
            try:
                proc.terminate()
            except OSError:
                proc.kill()
        return
    os.killpg(os.getpgid(proc.pid), sig)


def _start_mihomo_unlocked(
    path: Path | str | None = None,
    mihomo: Path | str | None = None,
    *extra_args: str,
) -> ProcessHandle:
    """启动 mihomo 子进程（进程组，cwd=run）——**调用方须持** :data:`MIHOMO_RESTART_LOCK`。

    - ``path`` 缺省时经 ``genconfig.write_config`` 自动生成 ``STATE_DIR/run/mihomo.yaml``
    - ``mihomo`` 缺省时经 ``preflight.find_mihomo_binary`` 查找
    - 元数据（PID / 配置路径 / extra_args）走 netd logger，绝不回显 secret
    """
    binary = find_mihomo_binary(mihomo)
    if binary is None:
        raise ProcessError(missing_mihomo_hint())
    store.ensure_runtime_dirs(constants.STATE_DIR)
    run_dir = _run_dir()
    if path is None:
        path = genconfig.write_config(path=run_dir / genconfig.CONFIG_FILENAME)
    config_path = Path(path)

    cmd = [str(binary), "-d", str(run_dir), "-f", str(config_path), *[str(a) for a in extra_args]]
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            **_popen_session_kwargs(),
            cwd=str(run_dir),
        )
    except OSError as exc:
        raise ProcessError(f"无法启动 mihomo（{binary}）：{exc}") from exc

    log_path = _logs_dir() / MIHOMO_LOG_FILENAME
    handle = ProcessHandle(
        pid=proc.pid,
        _proc=proc,
        _config_path=config_path,
        _log_writer=_MihomoLogWriter(proc.stdout, log_path),
    )
    get_logger("netd").info(
        "mihomo started pid=%d config=%s extra_args=%s",
        proc.pid,
        config_path,
        tuple(extra_args),
        extra={"event": "start"},
    )
    handle._emit("start")
    return handle


def start_mihomo(
    path: Path | str | None = None,
    mihomo: Path | str | None = None,
    *extra_args: str,
) -> ProcessHandle:
    """启动 mihomo 子进程（进程组，cwd=run）；全程持 :data:`MIHOMO_RESTART_LOCK`。

    锁保护使任意两条启动/重启路径串行：同一时刻不会有两个 mihomo 被同时拉起。
    """
    with MIHOMO_RESTART_LOCK:
        return _start_mihomo_unlocked(path, mihomo, *extra_args)


def restart_mihomo(
    handle: ProcessHandle | None,
    path: Path | str | None = None,
    mihomo: Path | str | None = None,
    *extra_args: str,
) -> ProcessHandle:
    """持 :data:`MIHOMO_RESTART_LOCK` 停止旧句柄并启动新实例（Round12 P1-1）。

    订阅热刷失败回退与 ``gateway.netctl`` 的启动/重启路径共用这把锁：stop/start
    序列在锁内完成，避免并发两次 ``start_mihomo`` 产生孤儿进程。``handle`` 为
    None 时只起新实例。
    """
    with MIHOMO_RESTART_LOCK:
        if handle is not None:
            stop_mihomo(handle)
        return start_mihomo(path=path, mihomo=mihomo, *extra_args)


def stop_mihomo(handle: ProcessHandle) -> None:
    """停止 mihomo：SIGTERM → 5s 宽限 → SIGKILL（进程组）。"""
    if handle._stopped:
        return
    handle._stopped = True
    proc = handle._proc
    if proc.poll() is None:
        try:
            _signal_group(proc, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=STOP_GRACE)
        except subprocess.TimeoutExpired:
            try:
                _signal_group(proc, _SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=STOP_GRACE)
    if handle._log_writer is not None:
        handle._log_writer.close()
        handle._log_writer = None
    get_logger("netd").info("mihomo stopped pid=%d", handle.pid, extra={"event": "stop"})
    handle._emit("stop")
