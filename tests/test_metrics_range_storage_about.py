#!/usr/bin/env python3
"""/api/ui/metrics 自定义区间 + /api/ui/storage 存储/压缩探测 + /api/ui/about 版本信息。"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway.telemetry import BlockStore


def _row(ts: float, status: int = 200, ms: float = 100.0) -> dict:
    return {
        "ts": ts, "backend": "p", "model": "m", "status": status, "ms": ms,
        "online": True, "tokens_in": 10, "tokens_out": 5,
        "tokens_cached": 0, "tokens_prompt": 10,
    }


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    return TestClient(gw.app)


# --------------------------- metrics 自定义区间 --------------------------- #
def test_metrics_custom_range(client, monkeypatch):
    now = time.time()
    since = now - 2 * 86400
    until = now
    inside = [
        _row(since + 60),
        _row(since + 0.5 * 86400),
        _row(since + 86400, status=500),
        _row(since + 1.5 * 86400),
        _row(now - 10),
    ]
    outside = [_row(since - 3 * 86400)]  # 区间外
    monkeypatch.setattr(gw, "METRICS", inside + outside)

    d = client.get(f"/api/ui/metrics?since={since}&until={until}").json()
    # 区间长度 → window_seconds
    assert abs(d["window_seconds"] - int(until - since)) <= 1
    # 只统计区间内行
    assert d["summary"]["total"] == len(inside)
    assert d["summary"]["errors"] == 1
    # range 字段回传
    assert d["range"]["since"] == pytest.approx(since, abs=1e-6)
    assert d["range"]["until"] == pytest.approx(until, abs=1e-6)
    # series 首尾覆盖区间内数据
    series = d["series"]
    assert isinstance(series, list) and series
    assert series[0]["ts"] <= inside[0]["ts"]
    assert series[-1]["ts"] >= inside[-1]["ts"]
    for p in series:
        assert set(p) >= {"ts", "n", "errors", "avg_ms", "p95_ms"}


def test_metrics_window_only_range_null(client, monkeypatch):
    now = time.time()
    monkeypatch.setattr(gw, "METRICS", [_row(now - 30), _row(now - 5)])
    d = client.get("/api/ui/metrics?window=900").json()
    assert d["range"]["since"] is None
    assert d["range"]["until"] is None
    assert d["summary"]["total"] == 2
    assert d["window_seconds"] == 900


def test_metrics_invalid_ts_400(client):
    r = client.get("/api/ui/metrics?since=not-a-time&until=2020-01-01")
    assert r.status_code == 400


# ------------------------------- storage --------------------------------- #
def test_storage_get_shape(client):
    r = client.get("/api/ui/storage")
    assert r.status_code == 200
    d = r.json()
    assert isinstance(d["fs"]["fstype"], str) and d["fs"]["fstype"]
    ids = {t["id"] for t in d["targets"]}
    for need in ("outputs", "backups", "notifications", "telemetry_raw", "telemetry_rollup"):
        assert need in ids
    for t in d["targets"]:
        assert isinstance(t["bytes"], (int, float))
    exp = d["experimental"]
    assert "note" in exp and isinstance(exp["note"], str)
    assert isinstance(exp["available"], bool)


def test_storage_prune_telemetry_empty(client, monkeypatch, tmp_path):
    monkeypatch.setattr(gw, "TELEM_RAW", BlockStore(str(tmp_path / "tel"), "raw"))
    r = client.post("/api/ui/storage", json={"op": "prune", "target": "telemetry_raw"})
    assert r.status_code == 200
    d = r.json()
    assert "removed" in d and "freed_bytes" in d and "storage" in d
    assert "telemetry_raw" in d["removed"]
    assert isinstance(d["freed_bytes"], (int, float))


def test_storage_prune_unknown_target_400(client):
    r = client.post("/api/ui/storage", json={"op": "prune", "target": "nope"})
    assert r.status_code == 400


def test_storage_prune_unknown_op_400(client):
    r = client.post("/api/ui/storage", json={"op": "wipe", "target": "outputs"})
    assert r.status_code == 400


# -------------------------------- about ---------------------------------- #
def test_about_shape(client):
    r = client.get("/api/ui/about")
    assert r.status_code == 200
    d = r.json()
    assert d["name"] == "NekoOLMR"
    assert isinstance(d["git"]["commit"], str) and d["git"]["commit"]
    assert isinstance(d["patches"]["recent"], list)
    assert "runtime" in d and "python" in d["runtime"]
    assert "uncommitted" in d and isinstance(d["uncommitted"]["count"], int)
