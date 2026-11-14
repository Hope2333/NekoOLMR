#!/usr/bin/env python3
"""usage 聚合视图并入 METRICS（todo 17）单元测试。

- _extract_tokens：OpenAI usage 形状（prompt/completion_tokens）、别名（input/output_tokens）、
  缺失/异常 → (0, 0)（验收 3：上游不返回 usage 不抛、记 0）；
- _record_call：token 落入同一 METRICS 环形缓冲 entry（不建第二缓冲区）；
- _usage_rollup：按 {backend, model} 汇总 calls/tokens_in/tokens_out/errors/p50_ms/p95_ms/last_ts；
- ui_metrics 响应新增 usage 键，且 entries/max 语义不变。
"""

from __future__ import annotations

import time

import pytest

import gateway.gateway as gw


class _FakeResp:
    """最小 httpx.Response 替身：只暴露 _record_call/_extract_tokens 用到的面。"""

    def __init__(self, payload=None, status_code=200, raise_on_json=False):
        self._payload = payload
        self.status_code = status_code
        self._raise = raise_on_json

    def json(self):
        if self._raise:
            raise ValueError("no json body")
        return self._payload


@pytest.fixture(autouse=True)
def _clean_metrics():
    gw.METRICS.clear()
    yield
    gw.METRICS.clear()


def test_extract_tokens_openai_shape():
    resp = _FakeResp({"usage": {"prompt_tokens": 12, "completion_tokens": 34}})
    assert gw._extract_tokens(resp) == (12, 34)


def test_extract_tokens_alias_shape():
    # Anthropic/Gemini 风格别名 input/output_tokens
    resp = _FakeResp({"usage": {"input_tokens": 5, "output_tokens": 7}})
    assert gw._extract_tokens(resp) == (5, 7)


def test_extract_tokens_missing_usage_returns_zero():
    # 验收 3：无 usage 字段 → (0, 0)，不抛
    resp = _FakeResp({"choices": [{"message": {"content": "hi"}}]})
    assert gw._extract_tokens(resp) == (0, 0)


def test_extract_tokens_no_json_body_returns_zero():
    # 验收 3：.json() 抛异常（流式/空体）→ (0, 0)，不抛
    resp = _FakeResp(raise_on_json=True)
    assert gw._extract_tokens(resp) == (0, 0)


def test_extract_tokens_non_dict_usage_returns_zero():
    resp = _FakeResp({"usage": "garbage"})
    assert gw._extract_tokens(resp) == (0, 0)


def test_record_call_stores_tokens_in_same_buffer():
    resp = _FakeResp({"usage": {"prompt_tokens": 100, "completion_tokens": 20}})
    gw.BACKENDS  # 触发 import 侧确认存在
    gw._record_call("be", "model-x", resp, time.monotonic() - 0.05)
    assert len(gw.METRICS) == 1
    entry = gw.METRICS[0]
    assert entry["tokens_in"] == 100
    assert entry["tokens_out"] == 20
    # 不新建第二缓冲区：token 直接落在 METRICS entry 上
    assert "usage" not in gw.REG  # 不写入 registry


def test_usage_rollup_aggregates_by_backend_model():
    now = time.time()
    for i in range(3):
        gw.METRICS.append({
            "ts": now - i, "backend": "beA", "model": "mA", "status": 200,
            "ms": 100.0 + i * 10, "online": False,
            "tokens_in": 10, "tokens_out": 5,
        })
    # 一个 error 计入同组
    gw.METRICS.append({
        "ts": now, "backend": "beA", "model": "mA", "status": 500,
        "ms": 50.0, "online": False, "tokens_in": 0, "tokens_out": 0,
    })
    rows = [m for m in gw.METRICS if m["ts"] >= now - 3600]
    usage = gw._usage_rollup(rows)
    assert len(usage) == 1
    u = usage[0]
    assert u["backend"] == "beA" and u["model"] == "mA"
    assert u["calls"] == 4
    assert u["tokens_in"] == 30
    assert u["tokens_out"] == 15
    assert u["errors"] == 1
    assert u["p50_ms"] > 0 and u["p95_ms"] >= u["p50_ms"]
    assert u["last_ts"] == max(m["ts"] for m in rows)


def test_usage_rollup_separates_distinct_models():
    now = time.time()
    gw.METRICS.append({"ts": now, "backend": "be", "model": "m1", "status": 200,
                       "ms": 10.0, "online": False, "tokens_in": 1, "tokens_out": 2})
    gw.METRICS.append({"ts": now, "backend": "be", "model": "m2", "status": 200,
                       "ms": 20.0, "online": False, "tokens_in": 3, "tokens_out": 4})
    usage = gw._usage_rollup(list(gw.METRICS))
    assert {u["model"] for u in usage} == {"m1", "m2"}


def test_ui_metrics_exposes_usage_key_and_entries_semantics():
    now = time.time()
    gw.METRICS.append({"ts": now, "backend": "be", "model": "m", "status": 200,
                       "ms": 42.0, "online": False, "tokens_in": 7, "tokens_out": 9})
    from fastapi.testclient import TestClient
    client = TestClient(gw.app)
    r = client.get("/api/ui/metrics?window=3600")
    assert r.status_code == 200
    data = r.json()
    assert "usage" in data
    assert data["usage"][0]["tokens_in"] == 7
    assert data["usage"][0]["tokens_out"] == 9
    # entries/max 语义不变（overview 由 len(METRICS)/METRICS_MAX 派生）
    ov = client.get("/api/ui/overview").json()
    assert ov["metrics"]["max"] == gw.METRICS_MAX
    assert ov["metrics"]["entries"] == len(gw.METRICS)
