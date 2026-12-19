#!/usr/bin/env python3
"""Round6 审计 P1×4 回归测试：记账/估值口径一致化。"""

from __future__ import annotations

import asyncio
import time

import pytest

import gateway.costing as costing
import gateway.gateway as gw


def _isolate(monkeypatch):
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    monkeypatch.setattr(gw, "_metrics_flush", lambda *a, **k: None)


# ---------------------------------------------------------------------------
# P1-1 rollup by_model 保留 cache_write/reasoning
# ---------------------------------------------------------------------------

def test_rollup_by_model_keeps_cache_write_and_reasoning(monkeypatch):
    _isolate(monkeypatch)
    models = {"m": {"cost": {
        "input": 10.0, "output": 4.0, "cache_read": 1.0,
        "cache_write": 2.0, "reasoning": 3.0,
    }}}
    monkeypatch.setattr(gw, "MODELS", models)
    now = time.time()
    row = {
        "ts": now - 5, "backend": "b", "model": "m", "status": 200, "ms": 10.0,
        "tokens_in": 1_000_000, "tokens_out": 200_000, "tokens_cached": 100_000,
        "tokens_prompt": 1_000_000, "tokens_cache_write": 300_000,
        "tokens_reasoning": 120_000,
    }
    # raw 行路径
    gw.METRICS.append(dict(row))
    raw_cost = gw._metrics_agg(3600)["cost"]
    # compact 后只留 rollup 桶
    gw.METRICS.clear()
    gw._rollup_add(row)
    bucket = next(iter(gw.METRICS_ROLLUP.values()))
    bm = bucket["by_model"]["m"]
    assert bm["cw"] == 300_000 and bm["rs"] == 120_000
    compact_cost = gw._metrics_agg(3600)["cost"]
    assert raw_cost["actual_usd"] == compact_cost["actual_usd"]
    assert raw_cost["theoretical_usd"] == compact_cost["theoretical_usd"]
    assert raw_cost["actual_usd"] > 0


def test_rollup_old_bucket_without_cw_rs_treated_as_zero(monkeypatch):
    _isolate(monkeypatch)
    now = time.time()
    ts = int((now - 300) // 60 * 60)
    gw.METRICS_ROLLUP[str(ts)] = {
        "ts": ts, "n": 2, "errors": 0, "ms_sum": 20.0, "ms_max": 10.0, "ms": [10.0],
        "tokens_in": 200, "tokens_out": 100, "tokens_cached": 0, "tokens_prompt": 200,
        "status": {"ok": 2, "rate_limited": 0, "client_error": 0, "server_error": 0},
        "by_backend": {"b": 2},
        # 旧桶：by_model 无 cw/rs
        "by_model": {"m": {"n": 2, "in": 200, "out": 100, "cached": 0, "prompt": 200}},
    }
    rows = gw._rollup_model_rows(list(gw.METRICS_ROLLUP.values()))
    assert len(rows) == 1
    assert rows[0]["tokens_cache_write"] == 0 and rows[0]["tokens_reasoning"] == 0
    assert rows[0]["_weight"] == 2


# ---------------------------------------------------------------------------
# P1-2 Gemini thoughts 计费
# ---------------------------------------------------------------------------

def test_gemini_thoughts_billed_at_output_price():
    models = {"gemini-x": {"cost": {"input": 0.0, "output": 2.5}}}
    resp = {"usageMetadata": {
        "promptTokenCount": 0, "candidatesTokenCount": 2000, "thoughtsTokenCount": 8000,
    }}
    u = gw._extract_usage(resp)
    assert u["completion"] == 10000  # candidates + thoughts
    assert u["reasoning"] == 8000
    assert gw._extract_tokens(resp) == (0, 10000)
    est = costing.estimate(models, "gemini-x", prompt_tokens=u["prompt"],
                           output_tokens=u["completion"],
                           reasoning_tokens=u["reasoning"])
    assert est["actual_usd"] == pytest.approx(0.025, abs=1e-6)  # 而非 0.008


def test_gemini_thoughts_with_reasoning_price_no_double_deduction():
    # 若将来给 gemini 配 reasoning 价：thoughts 单独计，candidates 仍按 output 价
    models = {"gemini-x": {"cost": {"input": 0.0, "output": 2.5, "reasoning": 1.0}}}
    resp = {"usageMetadata": {
        "promptTokenCount": 0, "candidatesTokenCount": 2000, "thoughtsTokenCount": 8000,
    }}
    u = gw._extract_usage(resp)
    est = costing.estimate(models, "gemini-x", prompt_tokens=u["prompt"],
                           output_tokens=u["completion"],
                           reasoning_tokens=u["reasoning"])
    # 8000*1.0 + 2000*2.5 = 13000 / 1M = 0.013
    assert est["actual_usd"] == pytest.approx(0.013, abs=1e-6)


# ---------------------------------------------------------------------------
# P1-3 usage 与 summary 同源（含 rollup）
# ---------------------------------------------------------------------------

def test_usage_calls_matches_summary_total_with_rollup(monkeypatch):
    _isolate(monkeypatch)
    now = time.time()
    gw.METRICS.append({
        "ts": now - 1, "backend": "b", "model": "m", "status": 200, "ms": 10.0,
        "tokens_in": 5, "tokens_out": 2, "tokens_prompt": 5,
    })
    ts = int((now - 300) // 60 * 60)
    gw.METRICS_ROLLUP[str(ts)] = {
        "ts": ts, "n": 4, "errors": 1, "ms_sum": 40.0, "ms_max": 20.0, "ms": [10.0],
        "tokens_in": 40, "tokens_out": 20, "tokens_cached": 0, "tokens_prompt": 40,
        "status": {"ok": 3, "rate_limited": 1, "client_error": 0, "server_error": 0},
        "by_backend": {"b": 4},
        "by_model": {"m": {"n": 4, "in": 40, "out": 20, "cached": 0, "prompt": 40,
                           "cw": 0, "rs": 0}},
    }
    d = gw._metrics_agg(3600)
    assert d["summary"]["total"] == 5
    assert sum(u["calls"] for u in d["usage"]) == d["summary"]["total"]
    assert sum(u["tokens_in"] for u in d["usage"]) == 45


# ---------------------------------------------------------------------------
# P1-4 ui_analysis 含 rollup 桶
# ---------------------------------------------------------------------------

def test_analysis_total_and_cost_match_metrics_with_rollup(monkeypatch):
    _isolate(monkeypatch)
    now = time.time()
    raw = {
        "ts": now - 5, "backend": "b", "model": "glm-5.3", "status": 200, "ms": 10.0,
        "tokens_in": 1000, "tokens_out": 500, "tokens_cached": 200,
        "tokens_prompt": 1000, "tokens_cache_write": 0, "tokens_reasoning": 0,
    }
    gw.METRICS.append(raw)
    ts = int((now - 600) // 60 * 60)
    gw.METRICS_ROLLUP[str(ts)] = {
        "ts": ts, "n": 3, "errors": 0, "ms_sum": 30.0, "ms_max": 10.0, "ms": [10.0],
        "tokens_in": 3000, "tokens_out": 1500, "tokens_cached": 600, "tokens_prompt": 3000,
        "status": {"ok": 3, "rate_limited": 0, "client_error": 0, "server_error": 0},
        "by_backend": {"b": 3},
        "by_model": {"glm-5.3": {"n": 3, "in": 3000, "out": 1500, "cached": 600,
                                 "prompt": 3000, "cw": 0, "rs": 0}},
    }
    metrics = gw._metrics_agg(3600)
    analysis = asyncio.run(gw.ui_analysis(dim="model", window=3600))
    assert metrics["summary"]["total"] == 4
    assert analysis["total"] == metrics["summary"]["total"]
    assert analysis["rows"][0]["n"] == 4
    assert analysis["cost"]["actual_usd"] == pytest.approx(
        metrics["cost"]["actual_usd"], abs=1e-6)
    assert analysis["cost"]["theoretical_usd"] == pytest.approx(
        metrics["cost"]["theoretical_usd"], abs=1e-6)
