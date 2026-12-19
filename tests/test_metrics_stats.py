#!/usr/bin/env python3
"""统计补全测试：缓存命中、会话上下文、重试计数、吞吐与状态分布。"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw


@pytest.fixture()
def client(monkeypatch):
    now = time.time()
    monkeypatch.setattr(gw, "METRICS", [
        {"ts": now, "backend": "p", "model": "m", "status": 200, "ms": 100.0,
         "online": True, "tokens_in": 100, "tokens_out": 50, "tokens_cached": 60, "tokens_prompt": 100},
        {"ts": now, "backend": "p", "model": "m", "status": 200, "ms": 300.0,
         "online": True, "tokens_in": 200, "tokens_out": 150, "tokens_cached": 40, "tokens_prompt": 200},
        {"ts": now, "backend": "p", "model": "m", "status": 429, "ms": 20.0,
         "online": True, "tokens_in": 0, "tokens_out": 0, "tokens_cached": 0, "tokens_prompt": 0},
        {"ts": now, "backend": "p", "model": "m", "status": 503, "ms": 10.0,
         "online": True, "tokens_in": 0, "tokens_out": 0, "tokens_cached": 0, "tokens_prompt": 0},
    ])
    monkeypatch.setattr(gw, "SESSION_SEEN", {
        "s1": {"first": now - 10, "last": now, "calls": 5, "max_ctx": 32000},
        "s2": {"first": now - 4000, "last": now - 4000, "calls": 2, "max_ctx": 8000},
    })
    monkeypatch.setattr(gw, "RETRY_STATS", {
        "retries": 7, "by_class": {"rate_limit": 5, "server": 2},
        "hedge_wins": 1, "hedge_waves": 3, "cooldown_disabled": 4, "exhausted": 1, "local_limited": 0,
    })
    return TestClient(gw.app)


def test_metrics_cache_sessions_retry(client):
    r = client.get("/api/ui/metrics?window=900")
    assert r.status_code == 200
    d = r.json()
    # 缓存：cached 100 / prompt 300
    assert d["cache"]["cached_tokens"] == 100
    assert d["cache"]["prompt_tokens"] == 300
    assert abs(d["cache"]["hit_ratio"] - 0.3333) < 1e-3
    # 会话：1 活跃 / 2 总量
    assert d["sessions"]["tracked"] == 2
    assert d["sessions"]["active"] == 1
    assert d["sessions"]["max_ctx"] == 32000
    assert d["sessions"]["top"][0]["sid"] == "s1"
    # 重试
    assert d["retry"]["retries"] == 7
    assert d["retry"]["by_class"]["rate_limit"] == 5
    assert d["retry"]["hedge_wins"] == 1
    # 状态分布 + 吞吐
    assert d["summary"]["status_buckets"] == {"ok": 2, "rate_limited": 1, "client_error": 0, "server_error": 1}
    assert d["summary"]["tokens_per_sec"] == pytest.approx(200 / 0.43, rel=0.01)


def test_usage_extract_three_dialects():
    assert gw._extract_usage({"usage": {"prompt_tokens": 10, "completion_tokens": 5,
                                        "prompt_tokens_details": {"cached_tokens": 4}}}) == {
        "prompt": 10, "completion": 5, "cached": 4, "cache_write": 0, "reasoning": 0}
    # Anthropic：input_tokens 不含缓存读写，prompt 总数需相加（8+6+0=14）
    assert gw._extract_usage({"usage": {"input_tokens": 8, "output_tokens": 2,
                                        "cache_read_input_tokens": 6}}) == {
        "prompt": 14, "completion": 2, "cached": 6, "cache_write": 0, "reasoning": 0}
    assert gw._extract_usage({"usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 3,
                                                "cachedContentTokenCount": 7}}) == {
        "prompt": 9, "completion": 3, "cached": 7, "cache_write": 0, "reasoning": 0}
    assert gw._extract_usage({}) == {"prompt": 0, "completion": 0, "cached": 0,
                                     "cache_write": 0, "reasoning": 0}