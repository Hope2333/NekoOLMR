#!/usr/bin/env python3
"""DeepSeek 官方价（CNY、高峰/空闲、法定节假日）在 registry + costing 中的行为。"""

from __future__ import annotations

import datetime
import json
import zoneinfo
from pathlib import Path

import pytest

from gateway import costing

REG_PATH = Path(__file__).resolve().parent.parent / "gateway" / "registry.json"
TZ = zoneinfo.ZoneInfo("Asia/Shanghai")
RATES = {"CNY": 7.2}


def _ts(y, mo, d, hh, mm=0):
    return datetime.datetime(y, mo, d, hh, mm, tzinfo=TZ).timestamp()


@pytest.fixture(scope="module")
def models():
    data = json.loads(REG_PATH.read_text(encoding="utf-8"))
    return data["models"]


def _cost_of(models):
    return models["deepseek-flash"]["cost"]


def test_registry_deepseek_official_cny_prices(models):
    c = _cost_of(models)
    assert c["currency"] == "CNY"
    assert c["input"] == 2.0 and c["output"] == 8.0 and c["reasoning"] == 8.0
    assert c["cache_read"] == 0.04
    assert c["time_tz"] == "Asia/Shanghai"
    names = [t.get("name") for t in c["time_tiers"]]
    assert "高峰" in names and "空闲" in names
    assert "2026-01-01" in c["holidays"] and "2026-10-01" in c["holidays"]
    assert "2026-12-25" not in c["holidays"]


def test_peak_and_offpeak_times(models):
    # 2026-12-28 是周一
    peak = costing.lookup_cost(models, "deepseek-flash", 1000, at_ts=_ts(2026, 12, 28, 10), rates=RATES)
    assert peak["time_tier"] == "高峰" and peak["discount"] == 1.0
    assert peak["input"] == pytest.approx(2.0 / 7.2, abs=1e-6)
    assert peak["output"] == pytest.approx(8.0 / 7.2, abs=1e-6)
    assert peak["cache_read"] == pytest.approx(0.04 / 7.2, abs=1e-6)
    off = costing.lookup_cost(models, "deepseek-flash", 1000, at_ts=_ts(2026, 12, 28, 12, 30), rates=RATES)
    assert off["time_tier"] == "空闲" and off["discount"] == 0.5
    assert off["input"] == pytest.approx(1.0 / 7.2, abs=1e-6)
    assert off["output"] == pytest.approx(4.0 / 7.2, abs=1e-6)
    assert off["cache_read"] == pytest.approx(0.02 / 7.2, abs=1e-6)


@pytest.mark.parametrize("label,ts,expected", [
    ("09:00 高峰起点", _ts(2026, 12, 28, 9), "高峰"),
    ("11:59 高峰", _ts(2026, 12, 28, 11, 59), "高峰"),
    ("12:00 午间空闲", _ts(2026, 12, 28, 12), "空闲"),
    ("14:00 下午高峰", _ts(2026, 12, 28, 14), "高峰"),
    ("17:59 高峰", _ts(2026, 12, 28, 17, 59), "高峰"),
    ("18:00 晚间空闲", _ts(2026, 12, 28, 18), "空闲"),
    ("周末周六 10:00 空闲", _ts(2026, 12, 26, 10), "空闲"),
    ("国庆 10-01 周四 10:00 空闲", _ts(2026, 10, 1, 10), "空闲"),
    ("元旦 01-01 周四 15:00 空闲", _ts(2026, 1, 1, 15), "空闲"),
    ("春节 02-17 周二 10:00 空闲", _ts(2026, 2, 17, 10), "空闲"),
    ("节后首个工作日 10-08 周四 10:00 高峰", _ts(2026, 10, 8, 10), "高峰"),
])
def test_time_tier_boundaries_and_holidays(models, label, ts, expected):
    c = costing.lookup_cost(models, "deepseek-flash", 1000, at_ts=ts, rates=RATES)
    assert c["time_tier"] == expected, label


def test_estimate_peak_vs_offpeak_and_cache_hit(models):
    peak_ts = _ts(2026, 12, 28, 10)
    off_ts = _ts(2026, 12, 28, 22)
    peak = costing.estimate(models, "deepseek-flash", 1_000_000, 1_000_000, at_ts=peak_ts, rates=RATES)
    assert peak["theoretical_usd"] == pytest.approx(10.0 / 7.2, abs=1e-6)  # (2 + 8) CNY
    assert peak["actual_usd"] == pytest.approx(10.0 / 7.2, abs=1e-6)
    off = costing.estimate(models, "deepseek-flash", 1_000_000, 1_000_000, at_ts=off_ts, rates=RATES)
    assert off["theoretical_usd"] == pytest.approx(5.0 / 7.2, abs=1e-6)
    assert off["actual_usd"] == pytest.approx(5.0 / 7.2, abs=1e-6)
    # 缓存命中 1M（无输出）：高峰理论 2 CNY、实际 0.04 CNY；空闲理论 1 CNY、实际 0.02 CNY
    hit = costing.estimate(models, "deepseek-flash", 1_000_000, 0, cached_tokens=1_000_000,
                           at_ts=peak_ts, rates=RATES)
    assert hit["theoretical_usd"] == pytest.approx(2.0 / 7.2, abs=1e-6)
    assert hit["actual_usd"] == pytest.approx(0.04 / 7.2, abs=1e-6)
    hit_off = costing.estimate(models, "deepseek-flash", 1_000_000, 0, cached_tokens=1_000_000,
                               at_ts=off_ts, rates=RATES)
    assert hit_off["theoretical_usd"] == pytest.approx(1.0 / 7.2, abs=1e-6)
    assert hit_off["actual_usd"] == pytest.approx(0.02 / 7.2, abs=1e-6)


def test_default_tier_requires_no_times_and_holidays_never_break_no_fallback(models):
    """没有 default 时段 + holidays 时，节假日不应命中任何普通时段（回落无时段=原价）。"""
    c = {"currency": "CNY", "input": 2.0, "output": 8.0, "cache_read": 0.04,
         "time_tiers": [{"name": "高峰", "start": "09:00", "end": "12:00", "days": [0, 1, 2, 3, 4]}],
         "holidays": ["2026-12-28"]}
    m = {"x": {"cost": c}}
    peak = costing.lookup_cost(m, "x", 10, at_ts=_ts(2026, 12, 28, 10), rates=RATES)
    assert peak["time_tier"] is None and peak["discount"] == 1.0
    normal = costing.lookup_cost(m, "x", 10, at_ts=_ts(2026, 12, 29, 10), rates=RATES)
    assert normal["time_tier"] == "高峰"
