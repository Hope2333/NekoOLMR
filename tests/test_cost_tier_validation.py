#!/usr/bin/env python3
"""cost / 时段分价（time_tiers, holidays, time_tz）结构校验。"""

from __future__ import annotations

import gateway.gateway as gw


def _tier(**kw):
    return dict(kw)


def test_valid_deepseek_shape_passes():
    cost = {
        "currency": "CNY", "input": 2.0, "output": 8.0, "reasoning": 8.0, "cache_read": 0.04,
        "time_tz": "Asia/Shanghai",
        "time_tiers": [
            {"name": "高峰", "start": "09:00", "end": "12:00", "days": [0, 1, 2, 3, 4]},
            {"name": "高峰", "start": "14:00", "end": "18:00", "days": [0, 1, 2, 3, 4]},
            {"name": "空闲", "default": True, "multiplier": 0.5},
        ],
        "holidays": ["2026-01-01", "2026-10-01"],
    }
    assert gw._validate_cost_cfg(cost) is None
    assert gw._validate_cost_cfg(None) is None
    assert gw._validate_cost_cfg({}) is None


def test_default_tier_with_start_end_rejected():
    err = gw._validate_cost_cfg({"time_tiers": [{"default": True, "start": "00:00", "end": "08:00"}]})
    assert err and "兜底" in err


def test_non_default_without_start_end_rejected():
    err = gw._validate_cost_cfg({"time_tiers": [{"name": "x"}]})
    assert err and "start/end" in err


def test_two_defaults_rejected():
    err = gw._validate_cost_cfg({"time_tiers": [
        {"default": True, "multiplier": 0.5}, {"default": True, "multiplier": 0.4}]})
    assert err and "最多一个" in err


def test_bad_hhmm_rejected():
    assert gw._validate_cost_cfg({"time_tiers": [{"start": "9:00", "end": "12:00"}]})
    assert gw._validate_cost_cfg({"time_tiers": [{"start": "25:00", "end": "12:00"}]})
    assert gw._validate_cost_cfg({"time_tiers": [{"start": "09:00", "end": "09:00"}]})


def test_bad_days_rejected():
    assert gw._validate_cost_cfg({"time_tiers": [{"start": "09:00", "end": "12:00", "days": [7]}]})
    assert gw._validate_cost_cfg({"time_tiers": [{"start": "09:00", "end": "12:00", "days": ["0"]}]})
    assert gw._validate_cost_cfg({"time_tiers": [{"start": "09:00", "end": "12:00", "days": [True]}]})
    assert gw._validate_cost_cfg({"time_tiers": [{"start": "09:00", "end": "12:00", "days": [0, 1, 2, 3, 4, 5, 6]}]}) is None


def test_bad_multiplier_rejected():
    assert gw._validate_cost_cfg({"time_tiers": [{"default": True, "multiplier": 0}]})
    assert gw._validate_cost_cfg({"time_tiers": [{"default": True, "multiplier": -1}]})
    assert gw._validate_cost_cfg({"time_tiers": [{"default": True, "multiplier": "abc"}]})
    assert gw._validate_cost_cfg({"time_tiers": [{"default": True, "multiplier": 0.5}]}) is None


def test_prices_overrides_validation():
    assert gw._validate_cost_cfg({"time_tiers": [
        {"start": "09:00", "end": "12:00", "prices": {"input": 1.0, "output": 4.0}}]}) is None
    assert gw._validate_cost_cfg({"time_tiers": [
        {"start": "09:00", "end": "12:00", "prices": {"input": -1}}]})
    assert gw._validate_cost_cfg({"time_tiers": [{"start": "09:00", "end": "12:00", "prices": "bad"}]})


def test_bad_holidays_rejected():
    assert gw._validate_cost_cfg({"holidays": ["2026-1-1"]})
    assert gw._validate_cost_cfg({"holidays": ["2026-01-01", "bad"]})
    assert gw._validate_cost_cfg({"holidays": "2026-01-01"})
    assert gw._validate_cost_cfg({"holidays": ["2026-01-01"]}) is None


def test_bad_currency_and_tz_rejected():
    assert gw._validate_cost_cfg({"currency": "CN"})
    assert gw._validate_cost_cfg({"currency": "CNY"}) is None
    assert gw._validate_cost_cfg({"time_tz": "Not/AZone"})
    assert gw._validate_cost_cfg({"time_tz": "Asia/Shanghai"}) is None


def test_bad_numbers_rejected():
    assert gw._validate_cost_cfg({"input": -1})
    assert gw._validate_cost_cfg({"output": "abc"})
    assert gw._validate_cost_cfg({"cache_read": 0}) is None
    assert gw._validate_cost_cfg({"tiers": [{"input": 2.5, "tier": {"type": "context", "size": 200000}}],
                                  "context_over_200k": {"input": 2.5}}) is None
    assert gw._validate_cost_cfg("nope")
    assert gw._validate_cost_cfg([])


def test_model_op_rejects_bad_cost():
    # add/update 端点共用校验：坏 cost 在进入写盘前被 400 拒绝
    cfg = {"backend": "local", "model": "x", "file": "/tmp/x.gguf", "ctx": 1024,
           "cost": {"time_tiers": [{"default": True, "start": "00:00", "end": "01:00"}]}}
    resp = gw._validate_model_op("update", "__bad_cost_test__", cfg, is_image=True)
    assert resp is not None and getattr(resp, "status_code", None) == 400
    # 合法 cost 不被拦（后续字段校验可能因缺 file 等通过，这里只要求不是 cost 错误）
    ok_cfg = dict(cfg, cost={"time_tiers": [{"default": True, "multiplier": 0.5}]})
    resp2 = gw._validate_model_op("update", "__ok_cost_test__", ok_cfg, is_image=True)
    if resp2 is not None:
        import json as _json
        assert "cost" not in _json.dumps(resp2.body, ensure_ascii=False).lower()