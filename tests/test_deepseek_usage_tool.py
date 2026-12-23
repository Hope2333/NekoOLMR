"""tools/deepseek_usage.py 的归一化纯函数测试（不触网 / 不调 opencli）。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("deepseek_usage_tool", ROOT / "tools" / "deepseek_usage.py")
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)  # type: ignore[union-attr]


def _ak(name="PLC110", tid="t1"):
    return {"tracking_id": tid, "name": name, "sensitive_id": "sk-xxx", "valid": True,
            "project_name": "Default Project"}


def test_normalize_balances_and_total_costs():
    snap = mod.normalize(
        {"normal_wallets": [{"currency": "USD", "balance": "0E-16"}, {"currency": "CNY", "balance": "18.47"}],
         "bonus_wallets": [{"currency": "USD", "balance": "0"}],
         "total_costs": [{"currency": "USD", "amount": "0"}, {"currency": "CNY", "amount": "104.58"}]},
        {}, {}, {"start": 0, "end": 86400 * 30, "tz": 28800}, now=1000,
    )
    assert snap["balances"] == {"USD": 0.0, "CNY": 18.47}
    assert snap["total_costs"] == {"USD": 0.0, "CNY": 104.58}
    assert snap["window"]["days"] == 30
    assert snap["window"]["tz"] == "GMT+8"
    assert snap["fetched_at"] == 1000
    assert snap["provider"] == "deepseek"


def test_normalize_by_model_key_daily():
    cost = {"data": [{"currency": "CNY", "series": [
        {"api_key": _ak(), "model": "deepseek-flash",
         "buckets": [{"time": 86400, "cost": "0.5"}, {"time": 172800, "cost": "0.25"}]},
        {"api_key": _ak(), "model": "deepseek-v4-pro",
         "buckets": [{"time": 86400, "cost": "1.0"}]},
    ]}]}
    amount = {"series": [
        {"api_key": _ak(), "model": "deepseek-flash", "buckets": [
            {"time": 86400, "usage": {"REQUEST": 2, "RESPONSE_TOKEN": 10, "PROMPT_CACHE_HIT_TOKEN": 20, "PROMPT_CACHE_MISS_TOKEN": 30}}]},
        {"api_key": _ak(), "model": "deepseek-v4-pro", "buckets": [
            {"time": 86400, "usage": {"REQUEST": 1, "RESPONSE_TOKEN": 5, "PROMPT_CACHE_HIT_TOKEN": 0, "PROMPT_CACHE_MISS_TOKEN": 100}}]},
    ]}
    snap = mod.normalize({}, cost, amount, {"start": 0, "end": 86400 * 30}, now=1)
    assert snap["models"] == ["deepseek-flash", "deepseek-v4-pro"]
    f = snap["by_model"]["deepseek-flash"]
    assert f["requests"] == 2
    assert f["tokens"] == {"response": 10, "cache_hit": 20, "cache_miss": 30, "total": 60}
    assert abs(f["cost"]["CNY"] - 0.75) < 1e-9
    p = snap["by_model"]["deepseek-v4-pro"]
    assert p["requests"] == 1 and p["tokens"]["total"] == 105
    assert len(snap["by_api_key"]) == 1
    k = snap["by_api_key"][0]
    assert k["name"] == "PLC110" and k["models"]["deepseek-flash"]["requests"] == 2
    day = {d["ts"]: d for d in snap["daily"]}
    assert day[86400]["requests"] == 3 and day[86400]["tokens"] == 165
    assert abs(day[86400]["cost"]["CNY"] - 1.5) < 1e-9
    assert day[172800]["requests"] == 0 and abs(day[172800]["cost"]["CNY"] - 0.25) < 1e-9
    # 不输出敏感 id 字段（快照保留掩码的 sensitive_id 仅作显示）
    assert "userToken" not in str(snap)
