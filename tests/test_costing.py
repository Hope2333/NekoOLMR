"""gateway/costing.py：理论费用 vs 实际花费估值器单元测试。"""

from __future__ import annotations

import pytest

from gateway import costing

MODELS = {
    "parent": {
        "cost": {"input": 1.0, "output": 2.0, "cache_read": 0.1,
                 "cache_write": 0.5, "reasoning": 4.0},
        "aliases": [{"id": "parent-alias", "name": "Parent Alias"}],
    },
    "tiered": {
        "cost": {
            "input": 1.0, "output": 2.0, "cache_read": 0.1,
            "tiers": [{"input": 2.0, "output": 4.0, "cache_read": 0.2,
                       "tier": {"type": "context", "size": 200000}}],
            "context_over_200k": {"input": 2.0, "output": 4.0, "cache_read": 0.2},
        },
    },
    "tiered-no-over-key": {
        "cost": {
            "input": 1.0, "output": 2.0,
            "tiers": [{"input": 3.0, "output": 6.0,
                       "tier": {"type": "context", "size": 100}}],
        },
    },
    "input-output-only": {"cost": {"input": 1.0, "output": 2.0}},
    "free": {"cost": {"input": 0, "output": 0}},
    "no-cost": {"backend": "x"},
    "bad-cost": {"cost": "oops"},
}


def test_lookup_alias_resolves_parent():
    cost = costing.lookup_cost(MODELS, "parent-alias")
    assert cost is not None
    assert cost["input"] == 1.0
    assert cost["output"] == 2.0
    assert cost["cache_read"] == 0.1
    assert cost["tier"] is None


def test_lookup_unknown_and_missing_cost_return_none():
    assert costing.lookup_cost(MODELS, "does-not-exist") is None
    assert costing.lookup_cost(MODELS, "no-cost") is None
    assert costing.lookup_cost(MODELS, "bad-cost") is None


def test_lookup_tier_switch_over_context_size():
    at_limit = costing.lookup_cost(MODELS, "tiered", prompt_tokens=200000)
    assert at_limit is not None
    assert at_limit["input"] == 1.0 and at_limit["tier"] is None

    over = costing.lookup_cost(MODELS, "tiered", prompt_tokens=200001)
    assert over is not None
    assert over["input"] == 2.0
    assert over["output"] == 4.0
    assert over["cache_read"] == 0.2
    assert over["tier"] == "context"

    under = costing.lookup_cost(MODELS, "tiered", prompt_tokens=100)
    assert under is not None
    assert under["input"] == 1.0


def test_tier_applies_without_context_over_200k_key():
    over = costing.lookup_cost(MODELS, "tiered-no-over-key", prompt_tokens=101)
    assert over is not None
    assert over["input"] == 3.0
    assert over["output"] == 6.0
    assert over["tier"] == "context"


def test_cached_tokens_discount():
    est = costing.estimate(MODELS, "parent", prompt_tokens=1_000_000,
                           cached_tokens=600_000)
    assert est["theoretical_usd"] == 1.0
    assert est["actual_usd"] == 0.46  # 400k*1.0 + 600k*0.1
    assert est["saved_usd"] == 0.54
    assert est["priced"] is True


def test_cache_write_billing_and_uncached_remainder():
    est = costing.estimate(MODELS, "parent", prompt_tokens=1_000_000,
                           cached_tokens=200_000, cache_write_tokens=300_000)
    # 500k*1.0 + 200k*0.1 + 300k*0.5
    assert est["actual_usd"] == 0.67
    assert est["saved_usd"] == 0.33


def test_cache_read_missing_falls_back_to_input_price():
    est = costing.estimate(MODELS, "input-output-only", prompt_tokens=1_000_000,
                           cache_write_tokens=1_000_000)
    assert est["actual_usd"] == 1.0
    assert est["saved_usd"] == 0.0


def test_reasoning_tokens_use_reasoning_price():
    est = costing.estimate(MODELS, "parent", output_tokens=1000, reasoning_tokens=400)
    # 400*4 + 600*2 = 2800 per 1M
    assert est["theoretical_usd"] == 0.0028
    assert est["actual_usd"] == 0.0028
    assert est["saved_usd"] == 0.0


def test_reasoning_without_price_folds_into_output():
    est = costing.estimate(MODELS, "input-output-only", output_tokens=1000,
                           reasoning_tokens=400)
    assert est["theoretical_usd"] == 0.002


def test_free_model_is_priced_with_zero_cost():
    est = costing.estimate(MODELS, "free", prompt_tokens=1_000_000,
                           output_tokens=1_000_000, cached_tokens=500_000)
    assert est == {"theoretical_usd": 0.0, "actual_usd": 0.0,
                   "saved_usd": 0.0, "priced": True,
                   "time_tier": None, "discount": 1.0,
                   "currency": "USD", "currency_rate": 1.0,
                   "theoretical_native": 0.0, "actual_native": 0.0,
                   "saved_native": 0.0}


def test_unpriced_model_reports_priced_false():
    for model in ("no-cost", "bad-cost", "does-not-exist"):
        est = costing.estimate(MODELS, model, prompt_tokens=1_000_000)
        assert est == {"theoretical_usd": 0.0, "actual_usd": 0.0,
                       "saved_usd": 0.0, "priced": False,
                       "time_tier": None, "discount": 1.0,
                       "currency": "USD", "currency_rate": 1.0,
                       "theoretical_native": 0.0, "actual_native": 0.0,
                       "saved_native": 0.0}


def test_aggregate_sums_totals_and_by_model():
    rows = [
        {"model": "parent", "tokens_prompt": 1_000_000},
        {"model": "parent-alias", "tokens_prompt": 1_000_000,
         "tokens_cached": 500_000},
        {"model": "free", "tokens_prompt": 1_000_000, "tokens_out": 1_000_000},
        {"model": "no-cost", "tokens_prompt": 1_000_000},
    ]
    agg = costing.aggregate(MODELS, rows)

    assert agg["theoretical_usd"] == 2.0
    assert agg["actual_usd"] == 1.55
    assert agg["saved_usd"] == 0.45
    assert agg["priced"] is True
    assert agg["priced_calls"] == 3

    parent = agg["by_model"]["parent"]
    assert parent["theoretical_usd"] == 1.0
    assert parent["actual_usd"] == 1.0
    assert parent["saved_usd"] == 0.0
    assert parent["priced_calls"] == 1

    alias = agg["by_model"]["parent-alias"]
    assert alias["theoretical_usd"] == 1.0
    assert alias["actual_usd"] == 0.55
    assert alias["saved_usd"] == 0.45
    assert alias["priced_calls"] == 1

    free = agg["by_model"]["free"]
    assert free["priced"] is True and free["priced_calls"] == 1
    assert free["actual_usd"] == 0.0

    nocost = agg["by_model"]["no-cost"]
    assert nocost["priced"] is False and nocost["priced_calls"] == 0


def test_aggregate_missing_keys_are_zero():
    agg = costing.aggregate(MODELS, [{"model": "parent"}])
    assert agg["theoretical_usd"] == 0.0
    assert agg["actual_usd"] == 0.0
    assert agg["saved_usd"] == 0.0
    assert agg["by_model"]["parent"]["priced_calls"] == 1

    empty = costing.aggregate(MODELS, [])
    assert empty["priced"] is False
    assert empty["priced_calls"] == 0
    assert empty["by_model"] == {}


def test_aggregate_weighted_rollup_rows_snapshot():
    # rollup 伪行：_weight 为原始调用数；金额是整桶汇总值（不再乘权重），计数要加权
    rows = [
        {"model": "parent", "ts": 1, "_weight": 10,
         "cost_usd": 10.0, "cost_theo_usd": 20.0, "cost_priced": 1,
         "cost_time_tier": "夜间优惠"},
        {"model": "parent", "ts": 2,
         "cost_usd": 1.0, "cost_theo_usd": 2.0, "cost_priced": 1,
         "cost_time_tier": "标准"},
    ]
    agg = costing.aggregate(MODELS, rows)
    assert agg["priced_calls"] == 11
    assert agg["by_model"]["parent"]["priced_calls"] == 11
    assert agg["by_time_tier"]["夜间优惠"]["calls"] == 10
    assert agg["by_time_tier"]["夜间优惠"]["theoretical_usd"] == pytest.approx(20.0)
    assert agg["by_time_tier"]["标准"]["calls"] == 1
    # 金额保持汇总值，不因权重翻倍
    assert agg["theoretical_usd"] == pytest.approx(22.0)
    assert agg["actual_usd"] == pytest.approx(11.0)
    assert agg["saved_usd"] == pytest.approx(11.0)
    cur = agg["by_currency"]["USD"]
    assert cur["calls"] == 11 and cur["priced_calls"] == 11
    assert cur["theoretical_usd"] == pytest.approx(22.0)


def test_aggregate_weighted_rollup_estimate_fallback():
    # 无快照的伪行走 estimate 现算：token 字段已是整桶汇总，金额不乘权重
    rows = [{"model": "parent", "ts": 1, "_weight": 10,
             "tokens_prompt": 1_000_000}]
    agg = costing.aggregate(MODELS, rows)
    assert agg["theoretical_usd"] == pytest.approx(1.0)
    assert agg["priced_calls"] == 10
    assert agg["by_model"]["parent"]["priced_calls"] == 10
    assert sum(t["calls"] for t in agg["by_time_tier"].values()) == 10
    assert agg["by_currency"]["USD"]["calls"] == 10
    assert agg["by_currency"]["USD"]["priced_calls"] == 10


def test_aggregate_weighted_unpriced_row_counts_only_calls():
    rows = [{"model": "no-cost", "ts": 1, "_weight": 5,
             "tokens_prompt": 1_000_000}]
    agg = costing.aggregate(MODELS, rows)
    assert agg["priced"] is False
    assert agg["priced_calls"] == 0
    assert agg["by_model"]["no-cost"]["priced_calls"] == 0
    assert sum(t["calls"] for t in agg["by_time_tier"].values()) == 5
    assert agg["by_currency"]["USD"]["calls"] == 5
    assert agg["by_currency"]["USD"]["priced_calls"] == 0


def test_aggregate_without_weight_unchanged():
    rows = [{"model": "parent", "ts": 1,
             "cost_usd": 1.0, "cost_theo_usd": 2.0, "cost_priced": 1,
             "cost_time_tier": "标准"}]
    agg = costing.aggregate(MODELS, rows)
    assert agg["priced_calls"] == 1
    assert agg["by_time_tier"]["标准"]["calls"] == 1
    assert agg["by_currency"]["USD"]["calls"] == 1
