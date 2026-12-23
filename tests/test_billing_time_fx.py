#!/usr/bin/env python3
"""时段制计价 + 多结算汇率 + series/summary tokens。"""

from __future__ import annotations

import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway import costing

TZ = ZoneInfo("Asia/Shanghai")
# 固定日期：2026-06-01（星期一）
BASE = datetime(2026, 6, 1, 0, 0, tzinfo=TZ)


def _ts(hour: int, minute: int = 0, day_offset: int = 0) -> float:
    return BASE.replace(hour=hour, minute=minute).timestamp() + day_offset * 86400


NIGHT_MODELS = {
    "m": {
        "cost": {
            "input": 1.0, "output": 2.0, "cache_read": 0.1,
            "time_tiers": [{"name": "夜间优惠", "start": "00:30",
                            "end": "08:30", "tz": "Asia/Shanghai",
                            "multiplier": 0.5}],
        }
    }
}

CROSS_MODELS = {
    "m": {
        "cost": {
            "input": 1.0, "output": 2.0,
            "time_tiers": [{"name": "跨夜", "start": "22:00",
                            "end": "06:00", "tz": "Asia/Shanghai",
                            "multiplier": 0.5}],
        }
    }
}


def test_night_tier_multiplier_applies():
    inside = costing.lookup_cost(NIGHT_MODELS, "m", at_ts=_ts(2, 0))
    assert inside["time_tier"] == "夜间优惠"
    assert inside["discount"] == 0.5
    assert inside["input"] == 0.5
    assert inside["output"] == 1.0
    assert inside["cache_read"] == 0.05

    outside = costing.lookup_cost(NIGHT_MODELS, "m", at_ts=_ts(12, 0))
    assert outside["time_tier"] is None
    assert outside["discount"] == 1.0
    assert outside["input"] == 1.0

    # 窗口含 start 不含 end
    assert costing.lookup_cost(NIGHT_MODELS, "m", at_ts=_ts(0, 30))["discount"] == 0.5
    assert costing.lookup_cost(NIGHT_MODELS, "m", at_ts=_ts(8, 30))["discount"] == 1.0


def test_estimate_amounts_halved_at_night():
    night = costing.estimate(NIGHT_MODELS, "m", prompt_tokens=1_000_000,
                             at_ts=_ts(3, 0))
    assert night["theoretical_usd"] == 0.5
    assert night["time_tier"] == "夜间优惠"
    assert night["discount"] == 0.5
    day = costing.estimate(NIGHT_MODELS, "m", prompt_tokens=1_000_000,
                           at_ts=_ts(13, 0))
    assert day["theoretical_usd"] == 1.0
    assert day["time_tier"] is None


def test_cross_midnight_window():
    assert costing.lookup_cost(CROSS_MODELS, "m", at_ts=_ts(23, 0))["discount"] == 0.5
    assert costing.lookup_cost(CROSS_MODELS, "m", at_ts=_ts(5, 59))["discount"] == 0.5
    assert costing.lookup_cost(CROSS_MODELS, "m", at_ts=_ts(6, 0))["discount"] == 1.0
    assert costing.lookup_cost(CROSS_MODELS, "m", at_ts=_ts(12, 0))["discount"] == 1.0


def test_time_tier_prices_override():
    models = {"m": {"cost": {"input": 1.0, "output": 2.0,
                             "time_tiers": [{"name": "改价", "start": "00:00",
                                             "end": "23:59", "prices": {"input": 0.01}}]}}}
    hit = costing.lookup_cost(models, "m", at_ts=_ts(10, 0))
    assert hit["input"] == 0.01
    assert hit["output"] == 2.0  # 未给出的键保持基础价
    assert hit["time_tier"] == "改价"


def test_time_tier_days_filter():
    monday = BASE.weekday()
    models = {"m": {"cost": {"input": 1.0, "output": 2.0,
                             "time_tiers": [{"name": "周一", "start": "00:00",
                                             "end": "23:59", "days": [monday],
                                             "multiplier": 0.5}]}}}
    assert costing.lookup_cost(models, "m", at_ts=_ts(10, 0))["discount"] == 0.5
    # 周二同一时刻不命中
    assert costing.lookup_cost(models, "m", at_ts=_ts(10, 0, day_offset=1))["discount"] == 1.0


def test_aggregate_by_time_tier():
    rows = [
        {"model": "m", "ts": _ts(2, 0), "tokens_prompt": 1_000_000},
        {"model": "m", "ts": _ts(12, 0), "tokens_prompt": 1_000_000},
    ]
    agg = costing.aggregate(NIGHT_MODELS, rows)
    assert agg["by_time_tier"]["夜间优惠"]["calls"] == 1
    assert agg["by_time_tier"]["夜间优惠"]["theoretical_usd"] == 0.5
    assert agg["by_time_tier"]["标准"]["calls"] == 1
    assert agg["by_time_tier"]["标准"]["theoretical_usd"] == 1.0
    assert agg["theoretical_usd"] == 1.5


# --- 汇率 / settings / API ---

@pytest.fixture()
def client(monkeypatch):
    reg = {"providers": {}, "idle_seconds": 300}
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "_registry_save", lambda: "backup-test")
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    return TestClient(gw.app), reg


def test_billing_settings_roundtrip(client):
    c, _ = client
    r = c.post("/api/ui/settings", json={"changes": {
        "billing_currency": "CNY", "fx_usd_cny": 7.0}})
    assert r.status_code == 200, r.text
    values = c.get("/api/ui/settings").json()["values"]
    assert values["billing_currency"] == "CNY"
    assert values["fx_usd_cny"] == 7.0

    b = c.get("/api/ui/billing").json()
    assert b["currency"] == "CNY" and b["rate"] == 7.0 and b["symbol"] == "¥"
    assert b["rates"]["CNY"] == 7.0 and b["rates"]["USD"] == 1.0


def test_billing_settings_validation(client):
    c, reg = client
    assert c.post("/api/ui/settings", json={
        "changes": {"billing_currency": "BTC"}}).status_code == 400
    assert c.post("/api/ui/settings", json={
        "changes": {"fx_usd_cny": 500}}).status_code == 400
    assert c.post("/api/ui/settings", json={
        "changes": {"fx_usd_cny": 0}}).status_code == 400
    assert "settings" not in reg


def test_metrics_and_analysis_expose_billing(client):
    c, _ = client
    c.post("/api/ui/settings", json={"changes": {"billing_currency": "JPY"}})
    m = c.get("/api/ui/metrics?window=3600").json()
    assert m["billing"]["currency"] == "JPY" and m["billing"]["symbol"] == "JP¥"
    a = c.get("/api/ui/analysis?dim=model&window=3600").json()
    assert a["billing"]["currency"] == "JPY"
    # cost 仍保留 USD 原值键
    assert "actual_usd" in a["cost"]


# --- series / summary tokens ---

@pytest.fixture()
def token_client(monkeypatch):
    now = time.time()
    rows = [
        {"ts": now, "backend": "p", "model": "m", "status": 200, "ms": 100.0,
         "tokens_in": 120, "tokens_out": 60, "tokens_cached": 20,
         "tokens_prompt": 120},
        {"ts": now, "backend": "p", "model": "m", "status": 200, "ms": 200.0,
         "tokens_in": 80, "tokens_out": 40, "tokens_cached": 0,
         "tokens_prompt": 80},
    ]
    monkeypatch.setattr(gw, "METRICS", rows)
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    return TestClient(gw.app)


def test_series_and_summary_tokens(token_client):
    d = token_client.get("/api/ui/metrics?window=3600").json()
    assert d["summary"]["tokens_in"] == 200
    assert d["summary"]["tokens_out"] == 100
    pts = d["series"]
    assert sum(p["tokens_in"] for p in pts) == 200
    assert sum(p["tokens_out"] for p in pts) == 100
    for p in pts:
        assert {"tokens_in", "tokens_out"} <= set(p)
