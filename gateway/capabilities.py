"""平台能力探测与降级模块（P0.3 `platform-capabilities`）。

纯 stdlib；不 import fastapi/httpx/requests，不 import gateway.gateway；
模块顶层无 POSIX-only 常量求值（sys.platform 被改成 win32 时 import 不炸）。

契约见 docs/CAPABILITIES.md 与 contracts/capabilities/capabilities.schema.json：
- CAPABILITIES 固定常量表（11 个能力 id）
- probe(name) -> {available, reason, tool_path, version, detail}
- probe_all() -> {schema_version: "1", platform: {os, arch}, capabilities: {...}}
- run_cmd(name, args, timeout) -> CompletedProcess | None（永不抛）
- _which(binary) 是唯一调用 shutil.which 的内部 seam
- 进程内 TTL 缓存（默认 5s），clear_cache() 清空
"""
from __future__ import annotations

import copy
import json
import os
import pathlib
import platform
import shutil
import subprocess
import sys
import time
from typing import Any, Callable, Sequence

SCHEMA_VERSION = "1"
TTL_SECONDS = 5.0

# 固定常量表：与 docs/CAPABILITIES.md §1 的 11 个能力 id 一一对应。
CAPABILITIES: tuple[str, ...] = (
    "gpu",
    "fs_mounts",
    "compsize",
    "zfs",
    "ffmpeg",
    "ffprobe",
    "git",
    "chromium",
    "xz",
    "paddle_worker",
    "service_manager",
)

# docs/CAPABILITIES.md §4 的 reason 固定词表。
REASONS: tuple[str, ...] = (
    "missing_binary",
    "not_supported_platform",
    "timeout",
    "nonzero_exit",
    "parse_error",
    "probe_failed",
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_OCR_CONFIG = os.path.join(REPO_ROOT, "ocr", "config.json")

_BINARIES: dict[str, str] = {
    "gpu": "nvidia-smi",
    "compsize": "compsize",
    "zfs": "zfs",
    "ffmpeg": "ffmpeg",
    "ffprobe": "ffprobe",
    "git": "git",
    "xz": "xz",
}

_SERVICE_MANAGERS: dict[str, tuple[str, str]] = {
    "linux": ("systemctl", "systemd"),
    "darwin": ("launchctl", "launchd"),
    "win32": ("schtasks", "schtasks"),
}

# 进程内 TTL 缓存：name -> (monotonic_ts, probe_result)
_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
# which 缓存：binary -> (monotonic_ts, path_or_None)
_WHICH: dict[str, tuple[float, str | None]] = {}
# run_cmd 最近一次降级原因：name -> reason | None
_REASONS: dict[str, str | None] = {}


# --------------------------------------------------------------------------- #
# 平台与通用工具
# --------------------------------------------------------------------------- #
def _norm_os() -> str:
    """把 sys.platform 归一为 linux / darwin / win32（契约 enum 三值）。"""
    p = sys.platform
    if p.startswith("linux"):
        return "linux"
    if p == "darwin":
        return "darwin"
    if p.startswith(("win", "cygwin", "msys")):
        return "win32"
    return p


def _first_line(text: str | None) -> str | None:
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line
    return None


def _probe_obj(
    available: bool,
    reason: str | None = None,
    tool_path: str | None = None,
    version: str | None = None,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if available:
        reason = None
    elif reason not in REASONS:
        reason = "probe_failed"
    return {
        "available": bool(available),
        "reason": reason,
        "tool_path": tool_path,
        "version": version,
        "detail": detail if isinstance(detail, dict) else {},
    }


def _unavail(
    reason: str,
    tool_path: str | None = None,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return _probe_obj(False, reason, tool_path=tool_path, detail=detail)


def _ok(
    tool_path: str | None = None,
    version: str | None = None,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return _probe_obj(True, None, tool_path=tool_path, version=version, detail=detail)


def _record(name: str, reason: str | None) -> None:
    _REASONS[name] = reason


def last_reason(name: str) -> str | None:
    """run_cmd 对某能力最近一次记录的降级原因（None = 成功）。"""
    return _REASONS.get(name)


def clear_cache() -> None:
    """清空探测缓存 / which 缓存 / 最近原因。"""
    _CACHE.clear()
    _WHICH.clear()
    _REASONS.clear()


def _which(binary: str) -> str | None:
    """唯一调用 shutil.which 的地方（供测试 monkeypatch 的内部 seam）。"""
    now = time.monotonic()
    ent = _WHICH.get(binary)
    if ent is not None and (now - ent[0]) < TTL_SECONDS:
        return ent[1]
    try:
        found = shutil.which(binary)
    except Exception:
        found = None
    _WHICH[binary] = (now, found)
    return found


def _exec(
    name: str, argv: Sequence[str], timeout: float
) -> tuple[subprocess.CompletedProcess | None, str | None]:
    """执行子进程；任何异常转为 reason，不抛出。"""
    try:
        proc = subprocess.run(
            list(argv), capture_output=True, text=True, timeout=timeout
        )
        return proc, None
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except FileNotFoundError:
        return None, "missing_binary"
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, "probe_failed"


def _precheck(name: str) -> str | None:
    """run_cmd 前的可用性检查；返回 None 表示可执行，否则返回 reason。"""
    os_name = _norm_os()
    if name == "fs_mounts":
        return None if os_name == "linux" else "not_supported_platform"
    if name == "compsize":
        if os_name != "linux":
            return "not_supported_platform"
    if name == "zfs":
        if os_name == "win32":
            return "not_supported_platform"
    if name == "chromium":
        if os.environ.get("CHROME_BIN"):
            return None
        if os_name == "linux" and _which("chromium"):
            return None
        return "missing_binary"
    if name == "service_manager":
        pair = _SERVICE_MANAGERS.get(os_name)
        if pair is None:
            return "not_supported_platform"
        return None if _which(pair[0]) else "missing_binary"
    if name == "paddle_worker":
        if os_name == "win32":
            return "not_supported_platform"
        return None
    binary = _BINARIES.get(name)
    if binary is None:
        return "probe_failed"
    return None if _which(binary) else "missing_binary"


def run_cmd(
    name: str, args: Sequence[str], timeout: float = 5.0
) -> subprocess.CompletedProcess | None:
    """先查能力再执行命令；任何失败记录 reason 并返回 None，永不抛。"""
    try:
        if name not in CAPABILITIES:
            _record(name, "probe_failed")
            return None
        pre = _precheck(name)
        if pre is not None:
            _record(name, pre)
            return None
        proc, err = _exec(name, args, timeout)
        if err is not None:
            _record(name, err)
            return None
        _record(name, "nonzero_exit" if proc.returncode != 0 else None)
        return proc
    except Exception:
        _record(name, "probe_failed")
        return None


# --------------------------------------------------------------------------- #
# 各能力探测（每个函数永不抛；probe() 外层还有兜底）
# --------------------------------------------------------------------------- #
def _probe_gpu() -> dict[str, Any]:
    path = _which("nvidia-smi")
    if not path:
        return _unavail("missing_binary")
    proc, err = _exec(
        "gpu",
        [
            path,
            "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu",
            "--format=csv,noheader,nounits",
        ],
        1.5,
    )
    if err is not None:
        return _unavail(err, tool_path=path)
    if proc.returncode != 0:
        return _unavail(
            "nonzero_exit",
            tool_path=path,
            detail={
                "returncode": proc.returncode,
                "stdout": (proc.stdout or "")[:500],
            },
        )
    line = _first_line(proc.stdout)
    if not line:
        return _unavail("parse_error", tool_path=path)
    parts = [p.strip() for p in line.split(",")]
    if len(parts) < 5:
        return _unavail("parse_error", tool_path=path)
    try:
        total = float(parts[1])
        used = float(parts[2])
        free = float(parts[3])
        util = float(parts[4])
    except (TypeError, ValueError):
        return _unavail("parse_error", tool_path=path)
    detail = {
        "name": parts[0],
        "total_mib": _num(total),
        "used_mib": _num(used),
        "free_mib": _num(free),
        "util_pct": _num(util),
    }
    version: str | None = None
    vproc, verr = _exec(
        "gpu",
        [path, "--query-gpu=driver_version", "--format=csv,noheader,nounits"],
        1.5,
    )
    if verr is None and vproc.returncode == 0:
        version = _first_line(vproc.stdout)
    return _ok(tool_path=path, version=version, detail=detail)


def _num(value: float) -> int | float:
    return int(value) if float(value).is_integer() else value


def _probe_fs_mounts() -> dict[str, Any]:
    if _norm_os() != "linux":
        return _unavail("not_supported_platform")
    try:
        with open("/proc/mounts", "r", encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return _unavail("probe_failed", tool_path="/proc/mounts")
    path = REPO_ROOT
    try:
        real = os.path.realpath(path)
    except OSError:
        real = path
    best: tuple[str, str] | None = None
    for line in text.splitlines():
        cols = line.split()
        if len(cols) < 3:
            continue
        mount, fstype = cols[1], cols[2]
        if mount == "/" or real == mount or real.startswith(mount.rstrip("/") + "/"):
            if best is None or len(mount) > len(best[0]):
                best = (mount, fstype)
    if best is None:
        return _unavail("parse_error", tool_path="/proc/mounts")
    try:
        du = shutil.disk_usage(path)
    except OSError:
        return _unavail("probe_failed", tool_path="/proc/mounts")
    detail = {
        "path": path,
        "fstype": best[1],
        "mount": best[0],
        "total_bytes": du.total,
        "free_bytes": du.free,
        "used_bytes": du.used,
    }
    return _ok(tool_path="/proc/mounts", detail=detail)


def _probe_compsize() -> dict[str, Any]:
    if _norm_os() != "linux":
        return _unavail("not_supported_platform")
    path = _which("compsize")
    if not path:
        return _unavail("missing_binary")
    proc, err = _exec("compsize", [path, "-b", REPO_ROOT], 5.0)
    if err is not None:
        return _unavail(err, tool_path=path)
    detail = {
        "stdout": (proc.stdout or "")[:2000],
        "returncode": proc.returncode,
        "applicable": proc.returncode == 0,
    }
    if proc.returncode != 0:
        return _unavail("nonzero_exit", tool_path=path, detail=detail)
    return _ok(tool_path=path, detail=detail)


def _probe_zfs() -> dict[str, Any]:
    if _norm_os() == "win32":
        return _unavail("not_supported_platform")
    path = _which("zfs")
    if not path:
        return _unavail("missing_binary")
    proc, err = _exec(
        "zfs",
        [
            path,
            "get",
            "-H",
            "-p",
            "-o",
            "value,property",
            "compressratio,used,logicalused",
            REPO_ROOT,
        ],
        5.0,
    )
    if err is not None:
        return _unavail(err, tool_path=path)
    detail = {
        "stdout": (proc.stdout or "")[:2000],
        "returncode": proc.returncode,
        "applicable": proc.returncode == 0,
    }
    if proc.returncode != 0:
        return _unavail("nonzero_exit", tool_path=path, detail=detail)
    return _ok(tool_path=path, detail=detail)


def _probe_versioned_binary(
    name: str, binary: str, detail_extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    path = _which(binary)
    if not path:
        return _unavail("missing_binary")
    proc, err = _exec(name, [path, "-version"], 5.0)
    if err is not None:
        return _unavail(err, tool_path=path)
    if proc.returncode != 0:
        return _unavail("nonzero_exit", tool_path=path)
    detail = dict(detail_extra or {})
    if name == "ffmpeg":
        detail["path"] = path
    return _ok(tool_path=path, version=_first_line(proc.stdout), detail=detail)


def _probe_ffmpeg() -> dict[str, Any]:
    return _probe_versioned_binary("ffmpeg", "ffmpeg")


def _probe_ffprobe() -> dict[str, Any]:
    return _probe_versioned_binary("ffprobe", "ffprobe", {"duration_s": None})


def _git_best_effort(path: str, args: list[str]) -> str | None:
    proc, err = _exec("git", [path, "-C", REPO_ROOT, *args], 3.0)
    if err is not None or proc.returncode != 0:
        return None
    return (proc.stdout or "").strip() or None


def _probe_git() -> dict[str, Any]:
    path = _which("git")
    if not path:
        return _unavail("missing_binary")
    proc, err = _exec("git", [path, "--version"], 3.0)
    if err is not None:
        return _unavail(err, tool_path=path)
    if proc.returncode != 0:
        return _unavail("nonzero_exit", tool_path=path)
    commit = _git_best_effort(path, ["rev-parse", "HEAD"])
    short = _git_best_effort(path, ["rev-parse", "--short", "HEAD"])
    branch = _git_best_effort(path, ["rev-parse", "--abbrev-ref", "HEAD"])
    describe = _git_best_effort(path, ["describe", "--tags", "--always"])
    date = _git_best_effort(path, ["log", "-1", "--format=%cI"])
    subject = _git_best_effort(path, ["log", "-1", "--format=%s"])
    porcelain = _git_best_effort(path, ["status", "--porcelain"])
    remote = _git_best_effort(path, ["remote", "get-url", "origin"])
    detail = {
        "commit": commit or "unknown",
        "short": short or "unknown",
        "branch": branch or "",
        "describe": describe or "",
        "date": date or "",
        "subject": subject or "",
        "dirty": bool(porcelain),
        "remote": remote or "",
    }
    return _ok(tool_path=path, version=_first_line(proc.stdout), detail=detail)


def _probe_chromium() -> dict[str, Any]:
    env = os.environ.get("CHROME_BIN")
    if env:
        resolved = _which(env)
        if resolved is None:
            try:
                if os.path.isfile(env):
                    resolved = env
            except OSError:
                resolved = None
        if resolved:
            return _ok(tool_path=resolved, detail={"source": "env:CHROME_BIN"})
        return _unavail("missing_binary", detail={"source": "env:CHROME_BIN"})
    if _norm_os() == "linux":
        resolved = _which("chromium")
        if resolved:
            return _ok(tool_path=resolved, detail={"source": "default_path"})
    return _unavail("missing_binary", detail={"source": None})


def _probe_xz() -> dict[str, Any]:
    path = _which("xz")
    if not path:
        return _unavail("missing_binary")
    proc, err = _exec("xz", [path, "--version"], 5.0)
    if err is not None:
        return _unavail(err, tool_path=path)
    if proc.returncode != 0:
        return _unavail("nonzero_exit", tool_path=path)
    return _ok(tool_path=path, version=_first_line(proc.stdout), detail={})


def _probe_paddle_worker() -> dict[str, Any]:
    if _norm_os() == "win32":
        return _unavail("not_supported_platform")
    detail: dict[str, Any] = {"paddle_python": None, "paddle_worker": None}
    try:
        with open(_OCR_CONFIG, "r", encoding="utf-8") as fh:
            cfg = json.load(fh)
    except FileNotFoundError:
        return _unavail("missing_binary", detail=detail)
    except (OSError, ValueError):
        return _unavail("probe_failed", detail=detail)
    if not isinstance(cfg, dict):
        return _unavail("parse_error", detail=detail)
    py = cfg.get("paddle_python")
    worker = cfg.get("paddle_worker")
    detail["paddle_python"] = py if isinstance(py, str) else None
    detail["paddle_worker"] = worker if isinstance(worker, str) else None
    if not isinstance(py, str) or not isinstance(worker, str) or not py or not worker:
        return _unavail("missing_binary", detail=detail)
    try:
        py_ok = pathlib.Path(py).is_file()
        worker_ok = pathlib.Path(worker).is_file()
    except OSError:
        return _unavail("probe_failed", detail=detail)
    if py_ok and worker_ok:
        return _ok(tool_path=py, detail=detail)
    return _unavail("missing_binary", detail=detail)


def _probe_service_manager() -> dict[str, Any]:
    pair = _SERVICE_MANAGERS.get(_norm_os())
    if pair is None:
        return _unavail("not_supported_platform")
    binary, manager = pair
    detail = {"manager": manager}
    path = _which(binary)
    if not path:
        return _unavail("missing_binary", detail=detail)
    proc, err = _exec("service_manager", [path, "--version"], 3.0)
    if err is not None:
        return _unavail(err, tool_path=path, detail=detail)
    if proc.returncode != 0:
        return _unavail("nonzero_exit", tool_path=path, detail=detail)
    return _ok(tool_path=path, version=_first_line(proc.stdout), detail=detail)


_PROBES: dict[str, Callable[[], dict[str, Any]]] = {
    "gpu": _probe_gpu,
    "fs_mounts": _probe_fs_mounts,
    "compsize": _probe_compsize,
    "zfs": _probe_zfs,
    "ffmpeg": _probe_ffmpeg,
    "ffprobe": _probe_ffprobe,
    "git": _probe_git,
    "chromium": _probe_chromium,
    "xz": _probe_xz,
    "paddle_worker": _probe_paddle_worker,
    "service_manager": _probe_service_manager,
}


# --------------------------------------------------------------------------- #
# 对外探测接口
# --------------------------------------------------------------------------- #
def probe(name: str) -> dict[str, Any]:
    """探测单个能力；未知 name / 任何异常都转为降级结果，永不抛。"""
    if name not in _PROBES:
        return _probe_obj(False, "probe_failed")
    now = time.monotonic()
    ent = _CACHE.get(name)
    if ent is not None and (now - ent[0]) < TTL_SECONDS:
        return copy.deepcopy(ent[1])
    try:
        result = _PROBES[name]()
        if not isinstance(result, dict):
            result = _probe_obj(False, "probe_failed")
    except Exception:
        result = _probe_obj(False, "probe_failed")
    if result.get("available"):
        result["reason"] = None
    elif result.get("reason") not in REASONS:
        result["reason"] = "probe_failed"
    _CACHE[name] = (now, result)
    return copy.deepcopy(result)


def probe_all() -> dict[str, Any]:
    """全量能力快照（键集合固定为 CAPABILITIES；单个探测失败也在）。"""
    try:
        arch = str(platform.machine() or "")
    except Exception:
        arch = ""
    return {
        "schema_version": SCHEMA_VERSION,
        "platform": {"os": _norm_os(), "arch": arch},
        "capabilities": {name: probe(name) for name in CAPABILITIES},
    }
