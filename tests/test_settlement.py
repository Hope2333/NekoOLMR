#!/usr/bin/env python3
"""费用币种结算系统：原生币种快照、by_currency 聚合、月度预算结算端点。

覆盖：
- estimate() 原生币种字段（theoretical_native/actual_native/saved_native）；
- aggregate() by_currency（多币种分桶：calls/actual_native/theoretical_native/...）；
- _record_call 记录时快照写入 cost_currency/cost_rate/cost_native/cost_theo_native；
- _rollup_add cost_by_cur 桶 + _rollup_model_rows 伪行原生币种字段 + compact 后聚合；
- /api/ui/settlement：月度区间、spend.display 换算、budget warn/over/disabled；
- /api/ui/analysis：行原生币种字段 + 顶层 settlement.by_currency + 混合币种置空；
- /api/ui/billing 的 base/defaults。
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway import costing

RATES_72 = {"USD": 1.0, "CNY": 7.2}
CNY_MODELS = {
    "m": {"cost": {"currency": "CNY", "input": 1, "output": 4, "cache_read": 0.1}},
}


def _resp(usage: dict) -> dict:
    return {"usage": usage}


@pytest.fixture()
def env(monkeypatch):
    reg = {"providers": {}, "settings": {}}
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "_registry_save", lambda: "backup-test")
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    monkeypatch.setattr(gw, "MODELS", {k: dict(v) for k, v in CNY_MODELS.items()})
    monkeypatch.setattr(gw, "_metrics_flush", lambda *a, **k: False)
    return TestClient(gw.app), reg


# --------------------------------------------------------------------------- #
# costing：estimate 原生币种字段
# --------------------------------------------------------------------------- #

def test_estimate_native_fields_cny():
    est = costing.estimate(CNY_MODELS, "m", prompt_tokens=1_000_000,
                           output_tokens=1_000_000, rates=RATES_72)
    assert est["priced"] is True
    assert est["currency"] == "CNY"
    assert est["theoretical_native"] == pytest.approx(5.0)   # ¥1 + ¥4
    assert est["actual_native"] == pytest.approx(5.0)
    assert est["saved_native"] == pytest.approx(0.0)
    assert est["theoretical_usd"] == pytest.approx(round(5 / 7.2, 6))


def test_estimate_native_fields_cache_hit():
    est = costing.estimate(CNY_MODELS, "m", prompt_tokens=1_000_000,
                           cached_tokens=1_000_000, rates=RATES_72)
    # 全部缓存命中：理论(无缓存) ¥1/M，实际(缓存价) ¥0.1/M
    assert est["theoretical_native"] == pytest.approx(1.0)
    assert est["actual_native"] == pytest.approx(0.1)
    assert est["theoretical_usd"] == pytest.approx(round(1 / 7.2, 6))
    assert est["actual_usd"] == pytest.approx(round(0.1 / 7.2, 6))


def test_estimate_native_unpriced_zero():
    est = costing.estimate({"x": {}}, "x", prompt_tokens=1000)
    assert est["priced"] is False
    assert est["theoretical_native"] == 0.0
    assert est["actual_native"] == 0.0
    assert est["saved_native"] == 0.0


# --------------------------------------------------------------------------- #
# costing：aggregate by_currency
# --------------------------------------------------------------------------- #

def test_aggregate_by_currency_snapshot_mixed():
    models = {
        "cny": {"cost": {"currency": "CNY", "input": 1, "output": 4}},
        "usd": {"cost": {"input": 2.0}},
    }
    rows = [
        {"model": "cny", "ts": 1, "tokens_prompt": 1_000_000,
         "cost_usd": 0.138889, "cost_theo_usd": 0.138889, "cost_priced": 1,
         "cost_currency": "CNY", "cost_rate": 7.2,
         "cost_native": 1.0, "cost_theo_native": 1.0},
        {"model": "usd", "ts": 1, "tokens_prompt": 1_000_000,
         "cost_usd": 2.0, "cost_theo_usd": 2.0, "cost_priced": 1,
         "cost_currency": "USD", "cost_rate": 1.0,
         "cost_native": 2.0, "cost_theo_native": 2.0},
    ]
    agg = costing.aggregate(models, rows, rates=RATES_72)
    byc = agg["by_currency"]
    assert set(byc) == {"CNY", "USD"}
    assert byc["CNY"]["calls"] == 1
    assert byc["CNY"]["priced_calls"] == 1
    assert byc["CNY"]["actual_native"] == pytest.approx(1.0)
    assert byc["CNY"]["actual_usd"] == pytest.approx(0.138889)
    assert byc["USD"]["actual_native"] == pytest.approx(2.0)
    assert byc["USD"]["theoretical_usd"] == pytest.approx(2.0)
    assert agg["by_currency"] is byc
    assert agg["actual_usd"] == pytest.approx(0.138889 + 2.0)


def test_aggregate_by_currency_backfill_native_from_usd_rate():
    # 快照缺 cost_native（旧行）→ 用 usd * cost_rate 回推
    models = {"cny": {"cost": {"currency": "CNY", "input": 1}}}
    rows = [{"model": "cny", "ts": 1, "tokens_prompt": 1_000_000,
             "cost_usd": 0.138889, "cost_theo_usd": 0.138889, "cost_priced": 1,
             "cost_currency": "CNY", "cost_rate": 7.2}]
    agg = costing.aggregate(models, rows, rates=RATES_72)
    assert agg["by_currency"]["CNY"]["actual_native"] == pytest.approx(1.0, abs=1e-5)


# --------------------------------------------------------------------------- #
# _record_call 快照 / rollup / 伪行
# --------------------------------------------------------------------------- #

def test_record_call_snapshot_currency_fields(env):
    c, _reg = env
    gw._record_call("p", "m", _resp({"prompt_tokens": 1_000_000,
                                     "completion_tokens": 1_000_000}), 0.0)
    assert len(gw.METRICS) == 1
    e = gw.METRICS[0]
    assert e["cost_currency"] == "CNY"
    assert e["cost_rate"] == pytest.approx(7.2)
    assert e["cost_native"] == pytest.approx(5.0)
    assert e["cost_theo_native"] == pytest.approx(5.0)
    assert e["cost_usd"] == pytest.approx(round(5 / 7.2, 6))


def test_rollup_cost_by_cur_and_pseudo_row(env):
    c, _reg = env
    now = time.time()
    row = {"ts": now - 5, "backend": "b", "model": "m", "status": 200, "ms": 10.0,
           "tokens_in": 1_000_000, "tokens_out": 1_000_000,
           "tokens_prompt": 1_000_000,
           "cost_usd": round(5 / 7.2, 6), "cost_theo_usd": round(5 / 7.2, 6),
           "cost_priced": 1, "cost_time_tier": "标准",
           "cost_currency": "CNY", "cost_rate": 7.2,
           "cost_native": 5.0, "cost_theo_native": 5.0}
    gw._rollup_add(row)
    bucket = next(iter(gw.METRICS_ROLLUP.values()))
    cbc = bucket["cost_by_cur"]
    assert cbc["CNY"]["calls"] == 1
    assert cbc["CNY"]["native"] == pytest.approx(5.0)
    assert cbc["CNY"]["theo_native"] == pytest.approx(5.0)
    assert cbc["CNY"]["usd"] == pytest.approx(round(5 / 7.2, 6))
    # 伪行带原生币种字段
    prow_rows = gw._rollup_model_rows([bucket])
    assert prow_rows, "应有伪行"
    pr = prow_rows[0]
    assert pr["cost_currency"] == "CNY"
    assert pr["cost_native"] == pytest.approx(5.0)
    assert pr["cost_theo_native"] == pytest.approx(5.0)
    assert pr["cost_rate"] == pytest.approx(7.2)
    # compact 后 metrics 聚合带回 by_currency
    cost = gw._metrics_agg(3600)["cost"]
    assert cost["by_currency"]["CNY"]["actual_native"] == pytest.approx(5.0)


# --------------------------------------------------------------------------- #
# /api/ui/settlement 与 /api/ui/analysis
# --------------------------------------------------------------------------- #

def _add_cny_call():
    now = time.time()
    gw.METRICS.append({
        "ts": now, "backend": "p", "model": "m", "status": 200, "ms": 50.0,
        "tokens_in": 1_000_000, "tokens_out": 1_000_000,
        "tokens_prompt": 1_000_000, "tokens_cached": 0,
    })


def test_settlement_budget_states(env):
    c, _reg = env
    c.post("/api/ui/settings", json={"changes": {
        "billing_currency": "CNY", "fx_usd_cny": 7.2,
        "billing_budget_monthly": 10}})
    _add_cny_call()
    d = c.get("/api/ui/settlement").json()
    assert d["period"]["label"] == time.strftime("%Y-%m")
    assert d["period"]["start"] <= time.time() < d["period"]["end"]
    assert d["spend"]["currency"] == "CNY"
    assert d["spend"]["display"] == pytest.approx(5.0)   # ¥5
    assert d["spend"]["usd"] == pytest.approx(round(5 / 7.2, 6))
    assert d["budget"]["enabled"] is True
    assert d["budget"]["limit"] == pytest.approx(10.0)
    assert d["budget"]["pct"] == pytest.approx(50.0)
    assert d["budget"]["over"] is False
    assert d["budget"]["warn"] is False
    assert d["cost"]["by_currency"]["CNY"]["actual_native"] == pytest.approx(5.0)
    # 预算 5 → 恰好 100%：warn + over
    c.post("/api/ui/settings", json={"changes": {"billing_budget_monthly": 5}})
    d2 = c.get("/api/ui/settlement").json()
    assert d2["budget"]["pct"] == pytest.approx(100.0)
    assert d2["budget"]["over"] is True and d2["budget"]["warn"] is True
    # 预算 0 → 关闭
    c.post("/api/ui/settings", json={"changes": {"billing_budget_monthly": 0}})
    d3 = c.get("/api/ui/settlement").json()
    assert d3["budget"]["enabled"] is False
    assert d3["budget"]["pct"] is None
    assert d3["budget"]["over"] is False


def test_analysis_native_currency_fields(env):
    c, _reg = env
    c.post("/api/ui/settings", json={"changes": {
        "billing_currency": "CNY", "fx_usd_cny": 7.2}})
    _add_cny_call()
    a = c.get("/api/ui/analysis?dim=model&window=3600").json()
    row = next(r for r in a["rows"] if r["key"] == "m")
    assert row["cost_currency"] == "CNY"
    assert row["cost_actual_native"] == pytest.approx(5.0)
    assert row["cost_theoretical_native"] == pytest.approx(5.0)
    assert a["settlement"]["by_currency"]["CNY"]["calls"] == 1
    assert a["cost"]["by_currency"]["CNY"]["actual_native"] == pytest.approx(5.0)


def test_analysis_mixed_currencies_row_blank(env):
    c, _reg = env
    c.post("/api/ui/settings", json={"changes": {
        "billing_currency": "CNY", "fx_usd_cny": 7.2}})
    _add_cny_call()
    gw.METRICS.append({
        "ts": time.time(), "backend": "p", "model": "m", "status": 200,
        "ms": 10.0, "tokens_prompt": 10, "tokens_in": 10, "tokens_out": 0,
        "cost_usd": 1.0, "cost_theo_usd": 1.0, "cost_priced": 1,
        "cost_currency": "USD", "cost_rate": 1.0,
        "cost_native": 1.0, "cost_theo_native": 1.0,
    })
    a = c.get("/api/ui/analysis?dim=model&window=3600").json()
    row = next(r for r in a["rows"] if r["key"] == "m")
    assert row["cost_currency"] == ""          # 混合币种不归属单一原生币种
    assert row["cost_actual_native"] is None
    assert set(a["settlement"]["by_currency"]) == {"CNY", "USD"}


def test_billing_base_and_defaults(env):
    c, _reg = env
    b = c.get("/api/ui/billing").json()
    assert b["base"] == "USD"
    assert b["defaults"]["CNY"] == 7.2
    assert b["symbol"] == "US$"
