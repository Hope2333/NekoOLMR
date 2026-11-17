"""Task10 M1：差分回放 golden 工具（离线 / 确定性 / 5 类故障形状）。"""
from __future__ import annotations

import importlib
import json
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_tools = importlib.import_module("tools.replay_diff")


def test_golden_deterministic():
    a = json.dumps(_tools.build_golden(), sort_keys=True, ensure_ascii=False)
    b = json.dumps(_tools.build_golden(), sort_keys=True, ensure_ascii=False)
    assert a == b
    assert json.loads(a)["schema"] == "olmr-replay-golden-v1"


def test_five_fault_shapes():
    g = _tools.build_golden()
    assert len(g["samples"]) == 5
    by = {s["name"]: s for s in g["samples"]}
    assert by["persistent_429"]["class"] == "rate_limit"
    assert by["server_500"]["class"] == "server"
    for n in ("timeout", "mid_stream_cut", "slow_first_byte"):
        assert by[n]["class"] == "timeout"
    # accelerate=无限立即重试：固定上限内每类都持续重试，attempts=waves=MAX
    for s in g["samples"]:
        assert s["attempts"] == s["waves"] == _tools.MAX_ATTEMPTS
        assert s["error"]["type"] == "neko.upstream_error"
        assert s["error"]["status"] == 503
    # 半途断流的 SSE 不完整，其余完整
    assert by["mid_stream_cut"]["sse"]["complete"] is False
    assert all(s["sse"]["complete"] for n, s in by.items() if n != "mid_stream_cut")
    assert g["aux_error_types"]["local_rate_limit"]["type"] == "neko.local_rate_limit"
    assert g["aux_error_types"]["budget_exhausted"]["type"] == "neko.retry_budget_exhausted"


def test_offline_no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("replay 不得触网")

    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    g = _tools.build_golden()  # 纯构造函数，不触网
    assert g["samples"][0]["class"] == "rate_limit"
