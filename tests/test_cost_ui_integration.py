#!/usr/bin/env python3
"""估值器接线测试：/api/ui/metrics 与 /api/ui/analysis 暴露理论/实际费用。"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw


@pytest.fixture()
def client(monkeypatch):
    now = time.time()
    rows = [
        {"ts": now, "backend": "p", "model": "m", "status": 200, "ms": 100.0,
         "online": True, "tokens_in": 100, "tokens_out": 50, "tokens_cached": 60,
         "tokens_prompt": 100, "tokens_cache_write": 0, "tokens_reasoning": 0},
        {"ts": now, "backend": "p", "model": "m", "status": 200, "ms": 300.0,
         "online": True, "tokens_in": 200, "tokens_out": 150, "tokens_cached": 40,
         "tokens_prompt": 200, "tokens_cache_write": 0, "tokens_reasoning": 0},
    ]
    monkeypatch.setattr(gw, "METRICS", rows)
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    monkeypatch.setitem(gw.MODELS, "m", {"cost": {"input": 2.0, "output": 8.0, "cache_read": 0.5}})
    return TestClient(gw.app)


def test_metrics_cost_block(client):
    d = client.get("/api/ui/metrics?window=3600").json()
    c = d["cost"]
    assert c["priced_calls"] == 2
    # 理论 = (100+200)/1e6*2 + (50+150)/1e6*8 = 0.0022
    assert abs(c["theoretical_usd"] - 0.0022) < 1e-9
    # 实际 = uncached 200*2 + cached 100*0.5 + out 200*8 (per 1e6) = 0.00205
    assert abs(c["actual_usd"] - 0.00205) < 1e-9
    assert abs(c["saved_usd"] - 0.00015) < 1e-9
    assert d["cache"]["saved_usd_est"] > 0


def test_analysis_cost_fields(client):
    d = client.get("/api/ui/analysis?dim=model&window=3600").json()
    assert d["cost"]["priced_calls"] == 2
    assert abs(d["cost"]["theoretical_usd"] - 0.0022) < 1e-9
    row = d["rows"][0]
    assert row["cost_theoretical"] > row["cost_actual"] > 0
    assert abs(row["cost_saved"] - 0.00015) < 1e-9


def test_unpriced_model_zero(client, monkeypatch):
    monkeypatch.setitem(gw.MODELS, "m", {})
    d = client.get("/api/ui/metrics?window=3600").json()
    assert d["cost"]["priced_calls"] == 0
    assert d["cost"]["theoretical_usd"] == 0.0
