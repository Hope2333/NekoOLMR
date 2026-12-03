"""分析端点：按维度聚合真实记账。"""
import asyncio
import time

import gateway.gateway as G


def test_analysis_groups_by_model_and_counts_errors(monkeypatch):
    now = time.time()
    monkeypatch.setattr(G, "METRICS", [
        {"ts": now - 10, "backend": "b1", "model": "m1", "status": 200, "ms": 100, "tokens_in": 5, "tokens_out": 7},
        {"ts": now - 20, "backend": "b1", "model": "m1", "status": 429, "ms": 300, "tokens_in": 0, "tokens_out": 0},
        {"ts": now - 30, "backend": "b2", "model": "m2", "status": 200, "ms": 50, "tokens_in": 1, "tokens_out": 2},
        {"ts": now - 99999, "backend": "b2", "model": "old", "status": 200, "ms": 10},
    ])
    d = asyncio.run(G.ui_analysis(dim="model", window=3600))
    assert d["total"] == 3            # 窗口外被排除
    assert d["errors"] == 1
    rows = {r["key"]: r for r in d["rows"]}
    assert rows["m1"]["n"] == 2 and rows["m1"]["errors"] == 1
    assert rows["m1"]["tokens_in"] == 5 and rows["m1"]["tokens_out"] == 7
    assert rows["m1"]["avg_ms"] == 200.0


def test_analysis_status_and_time_dims(monkeypatch):
    now = time.time()
    monkeypatch.setattr(G, "METRICS", [
        {"ts": now - 5, "backend": "b1", "model": "m", "status": 500, "ms": 10},
        {"ts": now - 6, "backend": "b1", "model": "m", "status": 200, "ms": 20},
    ])
    st = asyncio.run(G.ui_analysis(dim="status", window=3600))
    keys = {r["key"] for r in st["rows"]}
    assert {"2xx", "5xx"} <= keys
    tm = asyncio.run(G.ui_analysis(dim="time", window=900))
    assert tm["total"] == 2
    assert all(len(r["key"]) >= 5 for r in tm["rows"])  # "MM-DD HH:MM"
