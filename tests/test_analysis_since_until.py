"""ui_analysis 自定义区间（since/until）：过滤边界、时间维补桶与 30 天上限。"""
import asyncio
import time

import gateway.gateway as G


def _rows(monkeypatch, entries):
    monkeypatch.setattr(G, "METRICS", entries)
    monkeypatch.setattr(G, "METRICS_ROLLUP", {})


def test_custom_range_filters_both_bounds(monkeypatch):
    _rows(monkeypatch, [
        {"ts": 500.0, "backend": "b", "model": "m-old", "status": 200, "ms": 10},
        {"ts": 1000.0, "backend": "b", "model": "m-in1", "status": 200, "ms": 20},
        {"ts": 1500.0, "backend": "b", "model": "m-in2", "status": 500, "ms": 30},
        {"ts": 2000.0, "backend": "b", "model": "m-new", "status": 200, "ms": 40},
    ])
    d = asyncio.run(G.ui_analysis(dim="model", since="900", until="1600"))
    assert d["total"] == 2
    assert d["errors"] == 1
    keys = {r["key"] for r in d["rows"]}
    assert keys == {"m-in1", "m-in2"}
    assert d["since"] == 900 and d["until"] == 1600
    assert d["window"] == 700


def test_custom_range_reversed_bounds_normalized(monkeypatch):
    _rows(monkeypatch, [
        {"ts": 1000.0, "backend": "b", "model": "m", "status": 200, "ms": 10},
    ])
    d = asyncio.run(G.ui_analysis(dim="model", since="1600", until="900"))
    assert d["total"] == 1
    assert d["since"] == 900 and d["until"] == 1600


def test_custom_range_time_dim_fills_to_until_and_buckets_by_span(monkeypatch):
    _rows(monkeypatch, [
        {"ts": 1000.0, "backend": "b", "model": "m", "status": 200, "ms": 10},
        {"ts": 1500.0, "backend": "b", "model": "m", "status": 200, "ms": 20},
    ])
    d = asyncio.run(G.ui_analysis(dim="time", since="900", until="1600"))
    assert d["total"] == 2 and d["window"] == 700 and d["bucket"] == 900
    # 700s 跨度 → 900s 桶：只补 [900] 一个桶
    assert len(d["rows"]) == 1 and d["rows"][0]["n"] == 2


def test_custom_range_span_clamped_to_30_days_keeps_tail(monkeypatch):
    until = 40 * 86400.0
    _rows(monkeypatch, [
        {"ts": 1.0, "backend": "b", "model": "old", "status": 200},          # 早于 30 天尾窗口
        {"ts": until - 86400, "backend": "b", "model": "tail", "status": 200},  # 在尾部
    ])
    d = asyncio.run(G.ui_analysis(dim="model", since="0", until=str(int(until))))
    assert d["window"] == 30 * 86400
    assert d["since"] == int(until) - 30 * 86400 and d["until"] == int(until)
    keys = {r["key"] for r in d["rows"]}
    assert "tail" in keys and "old" not in keys


def test_custom_range_long_span_uses_large_buckets(monkeypatch):
    until = 10 * 86400.0
    _rows(monkeypatch, [
        {"ts": until - 100, "backend": "b", "model": "m", "status": 200},
    ])
    d = asyncio.run(G.ui_analysis(dim="time", since=str(int(until - 10 * 86400)), until=str(int(until))))
    assert d["bucket"] == 21600
    assert len(d["rows"]) <= 200  # 10 天 / 6h = 41 桶，不被 rows[:200] 截掉


def test_preset_window_still_works_without_since_until(monkeypatch):
    now = time.time()
    _rows(monkeypatch, [
        {"ts": now - 10, "backend": "b", "model": "recent", "status": 200},
        {"ts": now - 99999, "backend": "b", "model": "old", "status": 200},
    ])
    d = asyncio.run(G.ui_analysis(dim="model", window=3600))
    keys = {r["key"] for r in d["rows"]}
    assert keys == {"recent"}
    assert d["window"] == 3600
