#!/usr/bin/env python3
"""P0.3 T3：网关外部探测走能力层（gpu / fs_mounts / compsize / zfs / git）集成测试。

能力全缺失（monkeypatch `gateway.capabilities._which` -> None，并让 /proc/mounts
不可读）时，三个只读 UI 端点仍 200 且按契约降级：
- /api/ui/overview 200 且 gpu["available"] is False
- /api/ui/storage 200 且 fs["fstype"] == "unknown"、experimental["available"] is False
- /api/ui/about 200 且 git["commit"] == "unknown"
"""

from __future__ import annotations

import builtins
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import gateway.capabilities as capabilities
import gateway.gateway as gw

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def client(monkeypatch):
    # 能力全缺失：所有二进制 which 不到；/proc/mounts 读取失败。
    monkeypatch.setattr(capabilities, "_which", lambda binary: None)
    real_open = builtins.open

    def fake_open(file, *args, **kwargs):
        if str(file) == "/proc/mounts":
            raise OSError("/proc/mounts unavailable")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", fake_open)
    capabilities.clear_cache()

    async def _no_probes():
        return {}

    monkeypatch.setattr(gw, "_probe_all", _no_probes)
    gw.GPU_CACHE.clear()
    gw._OVERVIEW_CACHE.update(ts=-1e9, key=None, value=None)
    gw._ABOUT_CACHE.update(ts=0.0, data=None)
    try:
        yield TestClient(gw.app)
    finally:
        capabilities.clear_cache()


# ----------------------------- 端点降级契约 ----------------------------- #
def test_overview_degrades_without_gpu_capability(client):
    r = client.get("/api/ui/overview")
    assert r.status_code == 200
    d = r.json()
    assert d["gpu"]["available"] is False


def test_storage_degrades_without_capabilities(client):
    r = client.get("/api/ui/storage")
    assert r.status_code == 200
    d = r.json()
    assert d["fs"]["fstype"] == "unknown"
    assert d["fs"]["mount"] == gw._REPO
    assert d["experimental"]["available"] is False
    assert d["experimental"]["transparent_compression"] in ("unsupported", "unknown")


def test_about_degrades_without_git_capability(client):
    r = client.get("/api/ui/about")
    assert r.status_code == 200
    d = r.json()
    assert d["git"]["commit"] == "unknown"
    assert d["git"]["short"] == "unknown"
    assert d["git"]["dirty"] is False


# ----------------------------- 直接行为锚点 ----------------------------- #
def test_compression_probe_missing_binary_keeps_chinese_note(monkeypatch):
    monkeypatch.setattr(capabilities, "_which", lambda binary: None)
    capabilities.clear_cache()
    try:
        btrfs = gw._compression_probe("btrfs")
        assert btrfs["available"] is False
        assert btrfs["transparent_compression"] == "unsupported"
        assert btrfs["tool"] == "compsize"
        assert btrfs["note"] == "btrfs 透明压缩需 compsize 统计；当前未安装 compsize。"
        zfs = gw._compression_probe("zfs")
        assert zfs["available"] is False
        assert zfs["transparent_compression"] == "unsupported"
        assert zfs["tool"] == "zfs"
        assert zfs["note"] == "zfs 透明压缩需 zfs 工具；当前未安装 zfs。"
    finally:
        capabilities.clear_cache()


def test_tier_decision_free_zero_without_gpu(monkeypatch):
    monkeypatch.setattr(capabilities, "_which", lambda binary: None)
    capabilities.clear_cache()
    prev_tier = gw._T1_STATE["tier"]
    try:
        d = gw._tier_decision(0, True)
        assert d["free_mib"] == 0
        assert d["tier"] == "bonsai-2b"
    finally:
        gw._T1_STATE["tier"] = prev_tier
        capabilities.clear_cache()


# ----------------------------- 脚本模式导入回归 ----------------------------- #
def test_script_mode_import_does_not_shadow_gateway():
    """脚本模式（python gateway/gateway.py）下 sys.path 里 gateway 目录的 gateway.py 遮蔽命名空间，
    `from gateway import capabilities` 必须包 try/except 回落顶层模块，否则网关重启即 ImportError crash-loop。"""
    code = (
        "import sys, runpy; "
        "sys.path.insert(0, 'gateway'); sys.path.insert(0, '.'); "
        "ns = runpy.run_path('gateway/gateway.py', run_name='gateway_script_mode_probe'); "
        "assert '_capabilities' in ns; print('ok')"
    )
    p = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert p.returncode == 0, p.stderr
    assert p.stdout.strip() == "ok"


# ----------------------------- gpu 快照契约（available/error 双分支） ----------------------------- #
def test_gpu_snapshot_always_has_error_key(monkeypatch):
    """overview.schema 要求 gpu.required=[available,error]：无论 GPU 可用与否都必须带 error 键
    （可用时 error=null）。此前 nvidia-smi 故障走异常分支才带 error，GPU 恢复后暴露缺键。"""
    import subprocess as _sp

    class _Done:
        stdout = "RTX 4060, 8188, 47, 7811, 0\n"

    gw.GPU_CACHE.clear()
    monkeypatch.setattr(gw._capabilities, "run_cmd", lambda *a, **k: _Done())
    snap = gw._gpu_snapshot()
    assert snap["available"] is True and snap["error"] is None and snap["free_mib"] == 7811

    gw.GPU_CACHE.clear()
    monkeypatch.setattr(gw._capabilities, "run_cmd", lambda *a, **k: None)
    snap = gw._gpu_snapshot()
    assert snap["available"] is False and isinstance(snap["error"], str)
    gw.GPU_CACHE.clear()
