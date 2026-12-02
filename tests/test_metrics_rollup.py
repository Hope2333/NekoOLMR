"""调用趋势 > METRICS_MAX 后不丢历史：溢出压进分钟桶，24h 汇总仍连续。"""

from __future__ import annotations

import asyncio
import time

import httpx

import gateway.gateway as gw


def _resp(code: int = 200, usage: dict | None = None) -> httpx.Response:
    return httpx.Response(code, json=({"usage": usage} if usage else {}))


def _isolate(monkeypatch):
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    monkeypatch.setattr(gw, "METRICS_MAX", 5)
    monkeypatch.setattr(gw, "_metrics_flush", lambda *a, **k: None)


def test_overflow_compacts_into_rollup(monkeypatch):
    _isolate(monkeypatch)
    for _ in range(12):
        gw._record_call("p", "m", _resp(200, {"total_tokens": 10}), time.monotonic())
    assert len(gw.METRICS) == 5
    rolled = sum(int(r["n"]) for r in gw.METRICS_ROLLUP.values())
    assert rolled == 7
    d = asyncio.run(gw.ui_metrics(3600))
    assert d["summary"]["total"] == 12
    assert d["summary"]["errors"] == 0
    assert sum(int(r["n"]) for r in d["rollup"]) == 7


def test_overflow_keeps_status_buckets_weighted(monkeypatch):
    _isolate(monkeypatch)
    for _ in range(8):
        gw._record_call("p", "m", _resp(429), time.monotonic())
    d = asyncio.run(gw.ui_metrics(3600))
    assert d["summary"]["total"] == 8
    assert d["summary"]["errors"] == 8
    assert d["summary"]["status_buckets"]["rate_limited"] == 8


def test_snapshot_restore_keeps_rollup(monkeypatch, tmp_path):
    real_flush = gw._metrics_flush
    _isolate(monkeypatch)
    state = tmp_path / "metrics.json"
    monkeypatch.setattr(gw, "METRICS_STATE", str(state))
    monkeypatch.setattr(gw, "_metrics_flush", real_flush)  # 还原真实实现
    for _ in range(9):
        gw._record_call("p", "m", _resp(200), time.monotonic())
    assert gw._metrics_flush(force=True) is True
    gw.METRICS.clear()
    gw.METRICS_ROLLUP.clear()
    assert gw._metrics_restore(str(state)) is True
    assert sum(int(r["n"]) for r in gw.METRICS_ROLLUP.values()) == 4
    assert len(gw.METRICS) == 5
