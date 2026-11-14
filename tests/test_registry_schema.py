#!/usr/bin/env python3
"""registry schema 预留字段（todo 15）：只接受不实现。

- _validate_reserved_fields 单元测试：合法值通过、非法值报错；
- 启动校验：exposure:"bogus" 在 import 时给出明确 ValueError（子进程隔离，
  不污染真实 registry）。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import gateway.gateway as gw

_REPO = Path(__file__).resolve().parent.parent


def test_reserved_fields_happy():
    cfg = {
        "backend": "llama",
        "accounts": [{}, {}],
        "exposure": "group",
        "priority": 3,
        "canonical_model_id": "some/model",
    }
    assert gw._validate_reserved_fields(cfg, "m") is None


def test_reserved_fields_exposure_raw():
    assert gw._validate_reserved_fields({"exposure": "raw"}, "m") is None


def test_reserved_fields_defaults_absent():
    # 不写预留字段 = 通过（默认值仅语义，不注入）
    assert gw._validate_reserved_fields({"backend": "llama"}, "m") is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("accounts", "not-a-list"),
        ("accounts", {}),
        ("exposure", "bogus"),
        ("exposure", "RAW"),
        ("priority", "3"),
        ("priority", 3.5),
        ("priority", True),
        ("canonical_model_id", 123),
    ],
)
def test_reserved_fields_bad(field, value):
    err = gw._validate_reserved_fields({"backend": "llama", field: value}, "m")
    assert err is not None
    assert field in err


def test_startup_rejects_bogus_exposure(tmp_path):
    """exposure:"bogus" 启动即报错（不静默接受）。"""
    reg = {
        "default": "m",
        "idle_seconds": 180,
        "port_pool": [8310, 8399],
        "models": {"m": {"backend": "llama", "exposure": "bogus"}},
    }
    reg_path = tmp_path / "registry.json"
    reg_path.write_text(json.dumps(reg), encoding="utf-8")
    env = dict(os.environ)
    env["GATEWAY_REGISTRY"] = str(reg_path)
    proc = subprocess.run(
        [sys.executable, "-c", "import gateway.gateway"],
        cwd=str(_REPO),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "exposure" in (proc.stderr + proc.stdout)
    assert "校验失败" in (proc.stderr + proc.stdout)


def test_startup_accepts_reserved_fields(tmp_path):
    """合法预留字段启动通过（accounts/exposure/priority/canonical_model_id）。"""
    reg = {
        "default": "m",
        "idle_seconds": 180,
        "port_pool": [8310, 8399],
        "models": {
            "m": {
                "backend": "llama",
                "accounts": [{}, {}],
                "exposure": "group",
                "priority": 2,
                "canonical_model_id": "x/y",
            }
        },
    }
    reg_path = tmp_path / "registry.json"
    reg_path.write_text(json.dumps(reg), encoding="utf-8")
    env = dict(os.environ)
    env["GATEWAY_REGISTRY"] = str(reg_path)
    proc = subprocess.run(
        [sys.executable, "-c", "import gateway.gateway as gw; print('OK', len(gw.MODELS))"],
        cwd=str(_REPO),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "OK 1" in proc.stdout
