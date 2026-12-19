"""modelsync.write_json 原子写：tmp+os.replace、失败不破坏原文件、幂等。"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


@pytest.fixture(scope="module")
def ms():
    return importlib.import_module("modelsync")


def test_write_json_atomic_roundtrip_and_idempotent(ms, tmp_path):
    target = tmp_path / "sub" / "registry.json"
    data = {"models": {"m1": {"ctx": 1}}, "x": [1, 2]}
    ms.write_json(str(target), data)
    assert json.loads(target.read_text(encoding="utf-8")) == data
    # 临时文件已清理，无残留
    assert not list((tmp_path / "sub").glob(".*.tmp"))
    # 重写同一内容幂等
    ms.write_json(str(target), data)
    assert json.loads(target.read_text(encoding="utf-8")) == data
    assert not list((tmp_path / "sub").glob(".*.tmp"))


def test_write_json_failure_preserves_original(ms, tmp_path, monkeypatch):
    target = tmp_path / "registry.json"
    ms.write_json(str(target), {"a": 1})

    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(ms.json, "dump", boom)
    with pytest.raises(RuntimeError):
        ms.write_json(str(target), {"a": 2})
    # 原文件未被半写破坏，且无残留 tmp
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}
    assert not list(tmp_path.glob(".*.tmp"))
