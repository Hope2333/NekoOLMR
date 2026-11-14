#!/usr/bin/env python3
"""gateway/netctl.py 编排层测试（todo 8）。

不依赖 fastapi——只 import ``gateway.netctl``（net.* + stdlib）。覆盖：
1. import 期零副作用（子进程内：Popen 桩 + HOME 目录快照对比）。
2. ``NEKO_NET_DISABLED=1`` 语义（NetLayer(disabled=True) 构造 + 模块常量）。
3. 缺二进制：NEKO_MIHOMO_BIN=/no/such → ensure_running 不抛、available=False、status 报 reason。
4. switch 失败（ctlclient 401/连不上）→ 返回错误描述不外抛。

注：NetLayer 路径收敛依赖 ``net.constants.STATE_DIR``；测试用 monkeypatch 把它指向
tmp_path，确保缺二进制启动尝试的所有文件写入都落在临时目录，绝不触碰真实
``~/.local/share``。
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

import gateway.netctl as nc
from net import constants as net_constants
from net import store as net_store

_REPO = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------- #
# 1. import 期零副作用
# --------------------------------------------------------------------------- #


def test_import_has_no_side_effects() -> None:
    """在干净子进程里 import gateway.netctl：不起进程、不在 HOME 下建 neko-olmr 目录。"""
    code = (
        "import os, subprocess, sys\n"
        "share = os.path.join(os.path.expanduser('~'), '.local', 'share')\n"
        "before = set(os.listdir(share)) if os.path.isdir(share) else set()\n"
        "def _boom(*a, **k):\n"
        "    raise AssertionError('subprocess.Popen called during import')\n"
        "subprocess.Popen = _boom\n"
        "subprocess.run = _boom\n"
        "import gateway.netctl  # noqa\n"
        "after = set(os.listdir(share)) if os.path.isdir(share) else set()\n"
        "new = sorted(after - before)\n"
        "assert 'neko-olmr' not in new, f'import created neko-olmr dir: {new}'\n"
        "assert 'gateway.gateway' not in sys.modules, 'netctl must not import gateway.gateway'\n"
        "assert 'fastapi' not in sys.modules, 'netctl must not import fastapi'\n"
        "print('OK', new)\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(_REPO) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(_REPO),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert proc.stdout.strip().startswith("OK"), proc.stdout


def test_module_constants_and_singleton_shape() -> None:
    """模块常量 + 单例形状（不触发任何 IO）。"""
    assert nc.NET_READY_TIMEOUT == 8.0
    assert isinstance(nc.NET_DISABLED, bool)
    layer = nc.NetLayer()
    st = layer.status()
    assert st["available"] is False
    assert "reason" in st and "restarts" in st and "disabled" in st
    assert st["state_dir"] == str(net_constants.STATE_DIR)
    assert layer.available is False


# --------------------------------------------------------------------------- #
# 2. NEKO_NET_DISABLED 语义
# --------------------------------------------------------------------------- #


def test_disabled_layer_is_full_noop() -> None:
    """disabled=True：available False、所有方法 no-op 返回 disabled 状态、不起进程。"""
    layer = nc.NetLayer(disabled=True)
    assert layer.disabled is True
    assert layer.available is False

    st = asyncio.run(layer.ensure_running())
    assert st["disabled"] is True
    assert st["available"] is False

    assert layer.status()["disabled"] is True
    assert "disabled" in layer.nodes().get("error", "")
    assert layer.switch("组", "节点")["ok"] is False
    assert layer.refresh()["ok"] is False
    assert "disabled" in layer.egress_ip().get("error", "")
    # shutdown 在 disabled 下直接返回，不抛
    asyncio.run(layer.shutdown())


def test_disabled_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """模块常量 NET_DISABLED 在 import 时读 NEKO_NET_DISABLED；reload 后生效。"""
    import importlib

    monkeypatch.setenv("NEKO_NET_DISABLED", "1")
    reloaded = importlib.reload(nc)
    assert reloaded.NET_DISABLED is True
    assert reloaded.netlayer.disabled is True
    # 还原（移除 env + reload），避免污染其它测试
    monkeypatch.delenv("NEKO_NET_DISABLED", raising=False)
    importlib.reload(nc)
    assert nc.NET_DISABLED is False


# --------------------------------------------------------------------------- #
# 3. 缺二进制：ensure_running 降级
# --------------------------------------------------------------------------- #


def test_missing_binary_degrades_gracefully(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """NEKO_MIHOMO_BIN=/no/such → ensure_running 不抛、available=False、status 报 reason。

    STATE_DIR 重定向到 tmp_path，证明配置落本仓路径（收敛），且绝不启动进程。
    """
    monkeypatch.setattr(net_constants, "STATE_DIR", tmp_path)
    monkeypatch.setenv("NEKO_MIHOMO_BIN", "/no/such/mihomo")

    layer = nc.NetLayer()  # __init__ 读 monkeypatched STATE_DIR
    st = asyncio.run(layer.ensure_running())
    assert layer.available is False
    assert st["available"] is False
    assert st["reason"], "缺二进制失败必须在 status() 留下 reason"
    assert "ProcessError" in st["reason"] or "mihomo" in st["reason"] or st["reason"]
    assert st["pid"] is None

    # 路径收敛证明：config.yaml 落在 monkeypatched STATE_DIR（本仓路径），非上游 nekorouter
    assert (tmp_path / "config.yaml").exists(), "应在本仓 STATE_DIR 生成 config.yaml"


# --------------------------------------------------------------------------- #
# 4. switch 失败不外抛
# --------------------------------------------------------------------------- #


class _FakeClient401:
    """模拟 ctlclient 401/连不上：所有网络调用抛 MihomoError。"""

    def __init__(self, *a, **k):
        pass

    def put_proxy(self, group: str, node: str):
        raise nc.MihomoError("PUT /proxies/组 失败（HTTP 401）：unauthorized")

    def get_proxies(self):
        raise nc.MihomoError("GET /proxies 失败（HTTP 401）：unauthorized")


def test_switch_failure_returns_error_not_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """switch 在 ctlclient 401/连不上时返回 {ok:False,error}，绝不外抛。"""
    monkeypatch.setattr(net_constants, "STATE_DIR", tmp_path)
    monkeypatch.setattr(nc, "MihomoClient", _FakeClient401)

    layer = nc.NetLayer()
    result = layer.switch("组", "节点")
    assert result["ok"] is False
    assert "401" in result["error"] or "unauthorized" in result["error"]
    assert result["group"] == "组" and result["node"] == "节点"

    # nodes() 在 get_proxies 失败时回落本仓配置（不抛）
    nodes_result = layer.nodes()
    assert "nodes" in nodes_result
    assert nodes_result.get("source") == "config"


def test_switch_failure_connection_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """连不上（无 external-controller）时 switch 同样返回错误不外抛。"""

    class _Refused:
        def __init__(self, *a, **k):
            pass

        def put_proxy(self, group, node):
            raise nc.MihomoError("连不上 external-controller")

    monkeypatch.setattr(net_constants, "STATE_DIR", tmp_path)
    monkeypatch.setattr(nc, "MihomoClient", _Refused)

    layer = nc.NetLayer()
    result = layer.switch("g", "n")
    assert result["ok"] is False
    assert result["error"]
