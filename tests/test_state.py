"""Task 4：state.py 可变状态聚合的契约测试。

核心不变量：把分散的模块级可变全局集中到 state.py 后，历史 monkeypatch 缝
（`monkeypatch.setattr(gw, "METRICS", ...)` 等 166 处）必须零改动继续生效——
即业务函数读的是 gateway 模块的模块级名字，而不是直接读 _state 字段。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import gateway.gateway as gw
from gateway.state import GatewayState, create_state


def test_create_state_fields_complete_and_isolated():
    """12 个可变容器字段齐全；两次调用互不共享实例。"""
    a = create_state()
    b = create_state()
    assert isinstance(a, GatewayState)
    expected = {
        "session_affinity", "team_health", "metrics", "retry_stats",
        "session_seen", "model_health", "policy_singleton", "cfg_cache",
        "http_pool", "gpu_cache", "online_probe", "registry_write_lock",
    }
    assert expected <= {f.name for f in __import__("dataclasses").fields(a)}
    # 每次调用返回隔离容器
    assert a.metrics is not b.metrics
    assert a.retry_stats is not b.retry_stats
    assert a.registry_write_lock is not b.registry_write_lock
    # 初始值逐字一致
    assert a.retry_stats == {
        "retries": 0, "by_class": {}, "hedge_wins": 0, "hedge_waves": 0,
        "cooldown_disabled": 0, "exhausted": 0, "local_limited": 0,
    }
    assert a.policy_singleton == {"limits": None}
    assert a.gpu_cache == {"ts": 0.0, "value": None}


def test_fresh_import_no_side_effect(tmp_path):
    """fresh HOME 下 import gateway.gateway 不建目录/不写文件。"""
    env = os.environ.copy()
    env["HOME"] = str(tmp_path)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    code = "import gateway.gateway as gw; print('OK', type(gw.METRICS).__name__)"
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr
    assert "OK list" in out.stdout
    # fresh HOME 顶层不得出现应用数据目录（遥测/通知是 lazy flush，不在 import 期建）
    leftovers = [p.name for p in tmp_path.iterdir()] if tmp_path.exists() else []
    assert ".local" not in leftovers, leftovers


def test_patch_retry_stats_seam(monkeypatch):
    """patch gw.RETRY_STATS 后 _bump_retry 必须写到 patch 对象（缝零改）。"""
    sentinel: dict = {}
    monkeypatch.setattr(gw, "RETRY_STATS", sentinel)
    gw._bump_retry("retries", "rate_limit", 2)
    assert sentinel["retries"] == 2
    assert sentinel["by_class"]["rate_limit"] == 2


def test_patch_session_and_health_seams(monkeypatch):
    """patch gw.SESSION_SEEN / MODEL_HEALTH 后对应函数写到 patch 对象。"""
    seen: dict = {}
    health: dict = {"m1": {"fails": 3}}
    monkeypatch.setattr(gw, "SESSION_SEEN", seen)
    monkeypatch.setattr(gw, "MODEL_HEALTH", health)
    gw._note_session("sid-x", 4096)
    assert seen["sid-x"]["calls"] == 1
    assert seen["sid-x"]["max_ctx"] == 4096
    gw._note_model_ok("m1")
    assert "fails" not in health["m1"]  # 读到的是 patch 的 health，不是 _state 原始容器


def test_dual_mode_import():
    """脚本模式（无 gateway 包前缀，gateway/ 在 sys.path）也能导入 state 工厂。"""
    gw_dir = str(Path(__file__).resolve().parents[1] / "gateway")
    code = (
        "import sys; sys.path.insert(0, %r); "
        "import state; s = state.create_state(); print('OK', len(s.retry_stats))" % gw_dir
    )
    env = os.environ.copy()
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr
    assert "OK 7" in out.stdout
