#!/usr/bin/env python3
"""币种感知 costing + 记录时费用快照 + Tokens 复合指标。

覆盖：
- CNY 价格按汇率折算成 USD（¥1/M ÷ 7.2 ≈ $0.138889/M 等）；
- 改汇率后结果随之变化；
- time_tiers 折扣/覆盖价在模型币种下计算后再折算；
- aggregate 优先使用行内记录时快照；
- _series_points / metrics summary 的复合 token 字段（含 rollup 与旧桶兼容）；
- 混合 USD/CNY 多模型聚合。
"""

from __future__ import annotations

import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway import costing

TZ = ZoneInfo("Asia/Shanghai")
BASE = datetime(2026, 6, 1, 0, 0, tzinfo=TZ)  # 2026-06-01 星期一


def _ts(hour: int, minute: int = 0, day_offset: int = 0) -> float:
    return BASE.replace(hour=hour, minute=minute).timestamp() + day_offset * 86400


# 7.2 CNY = 1 USD（_billing_cfg 默认 fx_usd_cny）
RATES_72 = {"USD": 1.0, "CNY": 7.2}
CNY_MODELS = {
    "sensenova": {"cost": {"currency": "CNY", "input": 1, "output": 4,
                           "cache_read": 0.1}},
}


# --------------------------------------------------------------------------- #
# lookup_cost / estimate：币种折算
# --------------------------------------------------------------------------- #

def test_cny_lookup_converts_to_usd():
    hit = costing.lookup_cost(CNY_MODELS, "sensenova", rates=RATES_72)
    assert hit["currency"] == "CNY"
    assert hit["currency_rate"] == 7.2
    # ¥1/M → $0.138889/M；¥4/M → $0.555556/M；¥0.1/M → $0.013889/M
    assert hit["input"] == pytest.approx(1 / 7.2, abs=1e-9)
    assert hit["output"] == pytest.approx(4 / 7.2, abs=1e-9)
    assert hit["cache_read"] == pytest.approx(0.1 / 7.2, abs=1e-9)


def test_cny_estimate_one_million_input():
    est = costing.estimate(CNY_MODELS, "sensenova",
                           prompt_tokens=1_000_000, rates=RATES_72)
    assert est["priced"] is True
    assert est["currency"] == "CNY"
    assert est["theoretical_usd"] == pytest.approx(round(1 / 7.2, 6))
    assert est["actual_usd"] == pytest.approx(round(1 / 7.2, 6))


def test_rate_change_changes_result():
    est72 = costing.estimate(CNY_MODELS, "sensenova",
                             prompt_tokens=1_000_000, rates={"CNY": 7.2})
    est80 = costing.estimate(CNY_MODELS, "sensenova",
                             prompt_tokens=1_000_000, rates={"CNY": 8.0})
    assert est72["theoretical_usd"] == pytest.approx(round(1 / 7.2, 6))
    assert est80["theoretical_usd"] == pytest.approx(round(1 / 8.0, 6))
    assert est80["theoretical_usd"] < est72["theoretical_usd"]


def test_usd_currency_no_rates_unchanged():
    models = {"m": {"cost": {"input": 1.0, "output": 2.0}}}
    est = costing.estimate(models, "m", prompt_tokens=1_000_000)
    assert est["theoretical_usd"] == pytest.approx(1.0)
    assert est["currency"] == "USD"
    assert est["currency_rate"] == 1.0


def test_missing_currency_defaults_usd_even_with_rates():
    models = {"m": {"cost": {"input": 1.0}}}
    hit = costing.lookup_cost(models, "m", rates=RATES_72)
    assert hit["currency"] == "USD"
    assert hit["currency_rate"] == 1.0
    assert hit["input"] == pytest.approx(1.0)


# --------------------------------------------------------------------------- #
# time_tiers × CNY：折扣先按模型币种算，再整体除汇率
# --------------------------------------------------------------------------- #

def test_time_tier_multiplier_in_cny_then_converted():
    models = {"m": {"cost": {
        "currency": "CNY", "input": 2.0,
        "time_tiers": [{"name": "夜间", "start": "00:00", "end": "23:59",
                        "tz": "Asia/Shanghai", "multiplier": 0.5}],
    }}}
    hit = costing.lookup_cost(models, "m", at_ts=_ts(10, 0), rates={"CNY": 7.2})
    # ¥2 × 0.5 = ¥1，再 ÷7.2 → $0.138889/M
    assert hit["time_tier"] == "夜间"
    assert hit["discount"] == 0.5
    assert hit["input"] == pytest.approx(1 / 7.2, abs=1e-9)


def test_time_tier_override_price_in_cny_then_converted():
    models = {"m": {"cost": {
        "currency": "CNY", "input": 2.0,
        "time_tiers": [{"name": "特价", "start": "00:00", "end": "23:59",
                        "tz": "Asia/Shanghai", "prices": {"input": 0.72}}],
    }}}
    hit = costing.lookup_cost(models, "m", at_ts=_ts(10, 0), rates={"CNY": 7.2})
    # 覆盖价 ¥0.72 ÷7.2 = $0.1/M
    assert hit["input"] == pytest.approx(0.1, abs=1e-9)


def test_time_tier_changes_with_rate():
    models = {"m": {"cost": {
        "currency": "CNY", "input": 1.0,
        "time_tiers": [{"name": "折扣", "start": "00:00", "end": "23:59",
                        "tz": "Asia/Shanghai", "multiplier": 0.5}],
    }}}
    a = costing.lookup_cost(models, "m", at_ts=_ts(10, 0), rates={"CNY": 7.2})
    b = costing.lookup_cost(models, "m", at_ts=_ts(10, 0), rates={"CNY": 8.0})
    assert a["input"] == pytest.approx(0.5 / 7.2, abs=1e-9)
    assert b["input"] == pytest.approx(0.5 / 8.0, abs=1e-9)


# --------------------------------------------------------------------------- #
# aggregate：行内快照优先，缺失回退 estimate；混合币种
# --------------------------------------------------------------------------- #

def test_aggregate_prefers_row_snapshot():
    # 行带 cost_usd 快照；模型 cost 故意设成会算出不同值的价格，验证用快照而非现算
    models = {"m": {"cost": {"input": 100.0, "output": 100.0}}}
    rows = [{
        "model": "m", "ts": _ts(12, 0),
        "tokens_prompt": 1_000_000, "tokens_out": 1_000_000,
        "cost_usd": 0.5, "cost_theo_usd": 1.0, "cost_priced": 1,
        "cost_time_tier": "夜间优惠",
    }]
    agg = costing.aggregate(models, rows)
    assert agg["theoretical_usd"] == pytest.approx(1.0)
    assert agg["actual_usd"] == pytest.approx(0.5)
    assert agg["saved_usd"] == pytest.approx(0.5)
    assert agg["priced"] is True
    assert agg["by_model"]["m"]["theoretical_usd"] == pytest.approx(1.0)
    assert agg["by_time_tier"]["夜间优惠"]["calls"] == 1


def test_aggregate_snapshot_priced_false():
    models = {"m": {"cost": {"input": 1.0}}}
    rows = [{"model": "m", "ts": _ts(12, 0), "tokens_prompt": 1_000_000,
             "cost_usd": 0.0, "cost_theo_usd": 0.0, "cost_priced": 0}]
    agg = costing.aggregate(models, rows)
    assert agg["priced"] is False
    assert agg["priced_calls"] == 0
    assert agg["by_time_tier"]["标准"]["calls"] == 1


def test_aggregate_falls_back_to_estimate_for_old_rows():
    models = {"m": {"cost": {"input": 1.0, "output": 2.0}}}
    rows = [{"model": "m", "ts": _ts(12, 0), "tokens_prompt": 1_000_000}]
    agg = costing.aggregate(models, rows)
    assert agg["theoretical_usd"] == pytest.approx(1.0)
    assert agg["priced"] is True


def test_aggregate_mixed_usd_cny_models():
    models = {
        "usd": {"cost": {"input": 1.0, "output": 1.0}},
        "cny": {"cost": {"currency": "CNY", "input": 7.2, "output": 7.2}},
    }
    rows = [
        {"model": "usd", "ts": _ts(12, 0), "tokens_prompt": 1_000_000},
        {"model": "cny", "ts": _ts(12, 0), "tokens_prompt": 1_000_000},
    ]
    agg = costing.aggregate(models, rows, rates={"CNY": 7.2})
    # usd: $1.0；cny: ¥7.2 ÷7.2 = $1.0 → 合计 $2.0
    assert agg["theoretical_usd"] == pytest.approx(2.0)
    assert agg["by_model"]["usd"]["currency"] == "USD"
    assert agg["by_model"]["cny"]["currency"] == "CNY"
    assert agg["by_model"]["cny"]["currency_rate"] == 7.2
    # 混合币种时总桶保持 USD
    assert agg["currency"] == "USD"


def test_aggregate_by_model_currency_single():
    models = {"cny": {"cost": {"currency": "CNY", "input": 7.2}}}
    rows = [{"model": "cny", "ts": _ts(12, 0), "tokens_prompt": 1_000_000}]
    agg = costing.aggregate(models, rows, rates={"CNY": 7.2})
    assert agg["by_model"]["cny"]["currency"] == "CNY"
    assert agg["by_model"]["cny"]["theoretical_usd"] == pytest.approx(1.0)


# --------------------------------------------------------------------------- #
# 网关：series / summary 复合 token 字段（含 rollup + 旧桶兼容）
# --------------------------------------------------------------------------- #

@pytest.fixture()
def client(monkeypatch):
    reg = {"providers": {}, "idle_seconds": 300}
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "_registry_save", lambda: "backup-test")
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    return TestClient(gw.app), reg


def _metrics_rows():
    now = time.time()
    return [
        {"ts": now, "backend": "p", "model": "m", "status": 200, "ms": 100.0,
         "tokens_in": 120, "tokens_out": 60, "tokens_cached": 20,
         "tokens_cache_write": 5, "tokens_reasoning": 7, "tokens_prompt": 145},
        {"ts": now, "backend": "p", "model": "m", "status": 200, "ms": 200.0,
         "tokens_in": 80, "tokens_out": 40, "tokens_cached": 0,
         "tokens_cache_write": 0, "tokens_reasoning": 0, "tokens_prompt": 80},
    ]


def test_series_composite_token_fields(monkeypatch):
    rows = _metrics_rows()
    monkeypatch.setattr(gw, "METRICS", rows)
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    c = TestClient(gw.app)
    data = c.get("/api/ui/metrics?window=3600").json()
    pts = data["series"]
    assert pts, "series 不应为空"
    # 行落在当前桶，不一定是最末点 → 全序列求和
    tot = lambda k: sum(p[k] for p in pts)
    assert tot("tokens_in") == 200
    assert tot("tokens_out") == 100
    assert tot("tokens_total") == 300
    assert tot("tokens_cached") == 20
    assert tot("tokens_cache_write") == 5
    assert tot("tokens_reasoning") == 7


def test_summary_composite_token_fields(monkeypatch):
    rows = _metrics_rows()
    monkeypatch.setattr(gw, "METRICS", rows)
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    c = TestClient(gw.app)
    summary = c.get("/api/ui/metrics?window=3600").json()["summary"]
    assert summary["tokens_in"] == 200
    assert summary["tokens_out"] == 100
    assert summary["tokens_total"] == 300
    assert summary["tokens_prompt"] == 225  # 145 + 80
    assert summary["tokens_cached"] == 20
    assert summary["tokens_cache_write"] == 5
    assert summary["tokens_reasoning"] == 7


def test_rollup_old_bucket_missing_fields_treated_as_zero(monkeypatch):
    # 旧桶：只有 tokens_in/tokens_out/tokens_cached，无 cache_write/reasoning
    now = time.time()
    old_bucket = {
        "ts": now, "n": 3, "errors": 0, "ms_sum": 300.0, "ms": [100.0],
        "tokens_in": 300, "tokens_out": 150, "tokens_cached": 30,
        "tokens_prompt": 330, "by_backend": {"p": 3},
    }
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {"bucket": old_bucket})
    c = TestClient(gw.app)
    summary = c.get("/api/ui/metrics?window=3600").json()["summary"]
    assert summary["tokens_in"] == 300
    assert summary["tokens_out"] == 150
    assert summary["tokens_total"] == 450
    assert summary["tokens_cache_write"] == 0  # 旧桶缺 → 0
    assert summary["tokens_reasoning"] == 0


def test_series_includes_rollup_tokens(monkeypatch):
    now = time.time()
    bucket = {
        "ts": now, "n": 2, "errors": 0, "ms_sum": 200.0, "ms": [100.0],
        "tokens_in": 100, "tokens_out": 50, "tokens_cached": 10,
        "tokens_cache_write": 3, "tokens_reasoning": 4, "tokens_prompt": 113,
        "by_backend": {"p": 2},
    }
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {"b": bucket})
    c = TestClient(gw.app)
    pts = c.get("/api/ui/metrics?window=3600").json()["series"]
    tot = lambda k: sum(p[k] for p in pts)
    assert tot("tokens_in") == 100
    assert tot("tokens_out") == 50
    assert tot("tokens_total") == 150
    assert tot("tokens_cached") == 10
    assert tot("tokens_cache_write") == 3
    assert tot("tokens_reasoning") == 4


# --------------------------------------------------------------------------- #
# 网关：记录时快照进入 rollup 桶并在 compact 后仍被 aggregate 优先使用
# --------------------------------------------------------------------------- #

def test_rollup_snapshot_preserved_after_compact(monkeypatch):
    # MODELS 价格与快照故意不一致：若走 estimate 会得到不同值 → 证明用的是桶快照
    models = {"m": {"cost": {"input": 100.0, "output": 100.0}}}
    monkeypatch.setattr(gw, "MODELS", models)
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    monkeypatch.setattr(gw, "_metrics_flush", lambda *a, **k: None)
    now = time.time()
    row = {
        "ts": now - 5, "backend": "b", "model": "m", "status": 200, "ms": 10.0,
        "tokens_in": 1_000_000, "tokens_out": 0, "tokens_cached": 0,
        "tokens_prompt": 1_000_000,
        # 快照：theo $2.0 / actual $1.5 / priced，明显区别于 estimate(1M*100=100)
        "cost_usd": 1.5, "cost_theo_usd": 2.0, "cost_priced": 1,
        "cost_time_tier": "夜间",
    }
    gw.METRICS.append(dict(row))
    raw_cost = gw._metrics_agg(3600)["cost"]
    assert raw_cost["theoretical_usd"] == pytest.approx(2.0)
    assert raw_cost["actual_usd"] == pytest.approx(1.5)
    # 压进分钟桶，清空原始行
    gw.METRICS.clear()
    gw._rollup_add(row)
    bucket = next(iter(gw.METRICS_ROLLUP.values()))
    assert bucket["cost_n"] == 1
    compact_cost = gw._metrics_agg(3600)["cost"]
    assert compact_cost["theoretical_usd"] == pytest.approx(2.0)
    assert compact_cost["actual_usd"] == pytest.approx(1.5)
    assert compact_cost["priced"] is True


def test_rollup_without_snapshot_falls_back_to_estimate(monkeypatch):
    # 无快照的桶（旧数据）→ cost_n 缺省 0 → aggregate 回退 estimate
    models = {"m": {"cost": {"input": 1.0, "output": 1.0}}}
    monkeypatch.setattr(gw, "MODELS", models)
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    monkeypatch.setattr(gw, "_metrics_flush", lambda *a, **k: None)
    now = time.time()
    row = {"ts": now - 5, "backend": "b", "model": "m", "status": 200, "ms": 10.0,
           "tokens_in": 1_000_000, "tokens_out": 0, "tokens_prompt": 1_000_000}
    gw._rollup_add(row)
    bucket = next(iter(gw.METRICS_ROLLUP.values()))
    assert bucket.get("cost_n", 0) == 0
    compact_cost = gw._metrics_agg(3600)["cost"]
    assert compact_cost["theoretical_usd"] == pytest.approx(1.0)  # estimate 现算
    assert compact_cost["priced"] is True


def test_metrics_cost_uses_current_rates(client):
    c, _ = client
    # 记录一条 CNY 模型、无快照的旧行 → aggregate 回退 estimate 用当前汇率
    now = time.time()
    gw.METRICS.append({
        "ts": now, "backend": "p", "model": "sensenova-6.9-flash", "status": 200,
        "ms": 100.0, "tokens_prompt": 1_000_000, "tokens_out": 0,
        "tokens_in": 1_000_000, "tokens_cached": 0,
    })
    c.post("/api/ui/settings", json={"changes": {
        "billing_currency": "CNY", "fx_usd_cny": 7.2}})
    cost1 = c.get("/api/ui/metrics?window=3600").json()["cost"]
    assert cost1["theoretical_usd"] == pytest.approx(round(1 / 7.2, 6))
    # 改汇率 → 结果随之变化
    c.post("/api/ui/settings", json={"changes": {"fx_usd_cny": 8.0}})
    cost2 = c.get("/api/ui/metrics?window=3600").json()["cost"]
    assert cost2["theoretical_usd"] == pytest.approx(round(1 / 8.0, 6))
    assert cost2["theoretical_usd"] < cost1["theoretical_usd"]
