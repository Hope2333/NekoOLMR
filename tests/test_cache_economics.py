"""Task 7：缓存经济学字段与成本加权计算。"""

from __future__ import annotations

import asyncio
import time

import gateway.gateway as gw


def _call(window=3600):
    return asyncio.run(gw.ui_metrics(window=window))


def test_cache_economics_with_cost(monkeypatch):
    """有 cost 的模型：saved_usd_est = 理论价 - 实际价（估值器口径），saved_tokens=定价 token 数。"""
    monkeypatch.setattr(gw, "MODELS", {
        "gemini-2.5-flash": {"cost": {"input": 0.3, "cache_read": 0.03}},
    })
    rows = [
        {"model": "gemini-2.5-flash", "tokens_cached": 1_000_000, "tokens_prompt": 1_000_000,
         "tokens_out": 100, "status": 200, "ms": 100.0, "backend": "x", "ts": time.time()},
        {"model": "gemini-2.5-flash", "tokens_cached": 500_000, "tokens_prompt": 500_000,
         "tokens_out": 50, "status": 200, "ms": 100.0, "backend": "x", "ts": time.time()},
    ]
    monkeypatch.setattr(gw, "METRICS", rows)
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    cache = _call()["cache"]
    # 理论 1.5M*0.3/1M=0.45；实际 1.5M*0.03/1M=0.045；省 0.405（输出无价按 0）
    assert cache["cached_tokens"] == 1_500_000
    assert cache["saved_tokens"] == 1_500_000
    assert abs(cache["saved_usd_est"] - 0.405) < 1e-6
    assert cache["priced_models"] == 1
    assert "hit_ratio" in cache


def test_cache_economics_without_cost(monkeypatch):
    """无 cost 字段：不计入、不崩，saved_usd_est=0。"""
    monkeypatch.setattr(gw, "MODELS", {})
    rows = [
        {"model": "no-cost-model", "tokens_cached": 1_000_000, "tokens_prompt": 1_000_000,
         "tokens_out": 10, "status": 200, "ms": 50.0, "backend": "x", "ts": time.time()},
    ]
    monkeypatch.setattr(gw, "METRICS", rows)
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    cache = _call()["cache"]
    assert cache["cached_tokens"] == 1_000_000
    assert cache["saved_tokens"] == 0
    assert cache["saved_usd_est"] == 0.0
