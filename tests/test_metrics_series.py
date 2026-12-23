#!/usr/bin/env python3
"""整窗时间桶序列：修复 calls 裁剪(100条)导致图表/趋势只覆盖末尾一小段。"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw


def _rows(now: float, n: int = 48):
    rows = []
    for i in range(n):
        st = 200
        if i == 10:
            st = 500
        if i == 20:
            st = 429
        rows.append({
            "ts": now - (n - 1 - i) * 1800.0,  # 每 30 分钟一条，覆盖 24h 窗口
            "backend": "p", "model": "m", "status": st, "ms": 100.0 + i,
            "online": True, "tokens_in": 10, "tokens_out": 5,
            "tokens_cached": 0, "tokens_prompt": 10,
        })
    return rows


@pytest.fixture()
def client(monkeypatch):
    now = time.time()
    monkeypatch.setattr(gw, "METRICS", _rows(now))
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    return TestClient(gw.app)


def test_series_bucket_choices():
    assert gw._series_bucket(900) == 10
    assert gw._series_bucket(86400) == 900
    assert gw._series_bucket(604800) == 7200
    assert gw._series_bucket(30) == 1


def test_metrics_series_covers_whole_window(client):
    d = client.get("/api/ui/metrics?window=86400").json()
    series = d.get("series")
    assert isinstance(series, list) and 90 <= len(series) <= 100
    assert d["series_meta"]["bucket"] == 900
    # 总数/错误与 summary 对齐
    assert sum(p["n"] for p in series) == d["summary"]["total"] == 48
    assert sum(p["errors"] for p in series) == d["summary"]["errors"] == 2
    # 非零点铺满整窗（不是只在末尾）
    nz = [p for p in series if p["n"] > 0]
    assert len(nz) >= 40
    assert nz[0]["ts"] < time.time() - 20 * 3600
    assert nz[-1]["ts"] > time.time() - 3600
    # 形状字段齐全（前端 chart/spark 消费）
    for p in series[:3]:
        assert set(p) >= {"ts", "n", "errors", "avg_ms", "p95_ms"}


def test_series_small_window_bucket_10s(client):
    d = client.get("/api/ui/metrics?window=900").json()
    assert d["series_meta"]["bucket"] == 10
    assert sum(p["n"] for p in d["series"]) == d["summary"]["total"]


def test_overview_metrics24h_has_series(client):
    d = client.get("/api/ui/overview").json()
    m24 = d["metrics24h"]
    assert isinstance(m24.get("series"), list) and len(m24["series"]) >= 90
    assert m24["series_meta"]["bucket"] == 900


def test_analysis_time_dim_chronological_and_zero_filled(client):
    d = client.get("/api/ui/analysis?dim=time&window=3600").json()
    rows = d["rows"]
    assert len(rows) >= 4
    keys = [r["key"] for r in rows]
    assert keys == sorted(keys)  # 时间升序（不再按计数排序）
    # 窗口内补空桶：行数≈ 3600/900 + 1，n 总和等于 total
    assert sum(r["n"] for r in rows) == d["total"]
    assert any(r["n"] == 0 for r in rows) or d["total"] > 0
