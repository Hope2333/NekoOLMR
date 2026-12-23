#!/usr/bin/env python3
"""analysis 端点：复合 token（cached/prompt/cache_write/reasoning）与费用快照。

覆盖：
- rows/top-level 新 token 字段值正确；
- rollup 伪行缺复合字段按 0 兼容；
- 费用快照（t980 cost_usd/cost_theo_usd/cost_priced）优先，缺失回退 estimate；
- dim=model 与 dim=time 都带新字段；
- /api/ui/billing/deepseek 路由已删除（GET/POST 均 404）。
"""
from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw


def _isolate(monkeypatch):
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})


def test_analysis_composite_tokens_dim_model(monkeypatch):
    _isolate(monkeypatch)
    now = time.time()
    monkeypatch.setattr(gw, "METRICS", [
        {"ts": now - 10, "backend": "p", "model": "m", "status": 200, "ms": 100,
         "tokens_in": 5, "tokens_out": 7, "tokens_cached": 3,
         "tokens_prompt": 9, "tokens_cache_write": 2, "tokens_reasoning": 1},
        {"ts": now - 20, "backend": "p", "model": "m", "status": 200, "ms": 50,
         "tokens_in": 1, "tokens_out": 2, "tokens_cached": 0,
         "tokens_prompt": 3, "tokens_cache_write": 0, "tokens_reasoning": 4},
    ])
    d = asyncio.run(gw.ui_analysis(dim="model", window=3600))
    row = {r["key"]: r for r in d["rows"]}["m"]
    # 行级
    assert row["tokens_in"] == 6 and row["tokens_out"] == 9
    assert row["tokens_total"] == 15
    assert row["tokens_cached"] == 3
    assert row["tokens_cache_write"] == 2
    assert row["tokens_reasoning"] == 5
    # 顶层合计
    assert d["tokens_total"] == 15
    assert d["tokens_cached"] == 3
    assert d["tokens_prompt"] == 12          # 9 + 3
    assert d["tokens_cache_write"] == 2
    assert d["tokens_reasoning"] == 5


def test_analysis_rollup_pseudo_row_missing_fields_zero(monkeypatch):
    _isolate(monkeypatch)
    now = time.time()
    # rollup 桶：by_model 只带 in/out，缺 cached/prompt/cw/rs → 伪行按 0 兼容
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {
        str(int(now - 10)): {
            "ts": now - 10, "n": 3, "errors": 0, "ms_sum": 30.0, "ms": [],
            "tokens_in": 0, "tokens_out": 0,
            "by_backend": {"p": 3},
            "by_model": {"m": {"n": 3, "in": 40, "out": 10}},
        },
    })
    d = asyncio.run(gw.ui_analysis(dim="model", window=3600))
    row = {r["key"]: r for r in d["rows"]}["m"]
    assert row["n"] == 3
    assert row["tokens_in"] == 40 and row["tokens_out"] == 10
    assert row["tokens_total"] == 50
    assert row["tokens_cached"] == 0
    assert row["tokens_cache_write"] == 0
    assert row["tokens_reasoning"] == 0
    assert d["tokens_total"] == 50
    assert d["tokens_cache_write"] == 0
    assert d["tokens_reasoning"] == 0


def test_analysis_snapshot_cost_priority(monkeypatch):
    _isolate(monkeypatch)
    now = time.time()
    # 模型价格设置成与快照显著不同，验证优先用快照而非现算
    monkeypatch.setitem(gw.MODELS, "m", {"cost": {"input": 100.0, "output": 200.0}})
    monkeypatch.setattr(gw, "METRICS", [
        {"ts": now - 10, "backend": "p", "model": "m", "status": 200, "ms": 10,
         "tokens_in": 1000, "tokens_out": 1000,
         "tokens_cached": 0, "tokens_prompt": 1000,
         "tokens_cache_write": 0, "tokens_reasoning": 0,
         "cost_usd": 0.5, "cost_theo_usd": 0.8, "cost_priced": 1},
    ])
    d = asyncio.run(gw.ui_analysis(dim="model", window=3600))
    row = {r["key"]: r for r in d["rows"]}["m"]
    assert abs(row["cost_actual"] - 0.5) < 1e-9
    assert abs(row["cost_theoretical"] - 0.8) < 1e-9
    assert abs(row["cost_saved"] - 0.3) < 1e-9
    assert row["priced_calls"] == 1


def test_analysis_missing_snapshot_falls_back_to_estimate(monkeypatch):
    _isolate(monkeypatch)
    now = time.time()
    monkeypatch.setitem(gw.MODELS, "m", {"cost": {"input": 2.0, "output": 8.0}})
    monkeypatch.setattr(gw, "METRICS", [
        {"ts": now - 10, "backend": "p", "model": "m", "status": 200, "ms": 10,
         "tokens_in": 100, "tokens_out": 50, "tokens_cached": 0,
         "tokens_prompt": 100, "tokens_cache_write": 0, "tokens_reasoning": 0},
    ])
    d = asyncio.run(gw.ui_analysis(dim="model", window=3600))
    row = {r["key"]: r for r in d["rows"]}["m"]
    # (100*2 + 50*8) / 1e6 = 0.0006
    assert abs(row["cost_actual"] - 0.0006) < 1e-9
    assert abs(row["cost_theoretical"] - 0.0006) < 1e-9
    assert row["priced_calls"] == 1


def test_analysis_time_dim_has_composite_tokens(monkeypatch):
    _isolate(monkeypatch)
    now = time.time()
    monkeypatch.setattr(gw, "METRICS", [
        {"ts": now - 30, "backend": "p", "model": "m", "status": 200, "ms": 10,
         "tokens_in": 4, "tokens_out": 6, "tokens_cached": 2,
         "tokens_prompt": 5, "tokens_cache_write": 1, "tokens_reasoning": 3},
    ])
    d = asyncio.run(gw.ui_analysis(dim="time", window=900))
    assert d["tokens_total"] == 10
    assert d["tokens_cached"] == 2
    assert d["tokens_prompt"] == 5
    assert d["tokens_cache_write"] == 1
    assert d["tokens_reasoning"] == 3
    # 每个时间桶行都带新键（空桶为 0）
    for r in d["rows"]:
        for k in ("tokens_total", "tokens_cached", "tokens_cache_write", "tokens_reasoning"):
            assert k in r


def test_billing_deepseek_route_removed(monkeypatch):
    _isolate(monkeypatch)
    c = TestClient(gw.app)
    assert c.get("/api/ui/billing/deepseek").status_code == 404
    assert c.post("/api/ui/billing/deepseek", json={"op": "refresh"}).status_code == 404
