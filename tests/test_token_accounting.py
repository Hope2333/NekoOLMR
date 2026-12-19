#!/usr/bin/env python3
"""token 记录器修复测试：四方言归一 / _record_call 字段 / 去重键 / 流式 usage / rollup by_model。

覆盖 gateway/gateway.py 的 _extract_usage（唯一归一化器）、_extract_tokens（委托）、
_record_call（同源 + 新字段）、_metric_key（防碰撞）、_rollup_add（by_model）、
_relay_sse 与 _anthropic_stream 的流式 usage 捕获。
"""

from __future__ import annotations

import asyncio

import pytest

import gateway.gateway as gw


# ---------------------------------------------------------------------------
# _extract_usage：四种上游方言归一
# ---------------------------------------------------------------------------

def test_extract_usage_openai_chat():
    u = gw._extract_usage({"usage": {
        "prompt_tokens": 10, "completion_tokens": 5,
        "prompt_tokens_details": {"cached_tokens": 4},
        "completion_tokens_details": {"reasoning_tokens": 3},
    }})
    assert u == {"prompt": 10, "completion": 5, "cached": 4,
                 "cache_write": 0, "reasoning": 3}


def test_extract_usage_openai_responses():
    u = gw._extract_usage({"usage": {
        "input_tokens": 20, "output_tokens": 7,
        "input_tokens_details": {"cached_tokens": 12},
        "output_tokens_details": {"reasoning_tokens": 2},
    }})
    assert u == {"prompt": 20, "completion": 7, "cached": 12,
                 "cache_write": 0, "reasoning": 2}


def test_extract_usage_anthropic_includes_cache_read_and_write():
    # input_tokens 不含缓存部分：prompt 总数 = 8 + 6(读) + 4(写) = 18
    u = gw._extract_usage({"usage": {
        "input_tokens": 8, "output_tokens": 2,
        "cache_read_input_tokens": 6, "cache_creation_input_tokens": 4,
    }})
    assert u == {"prompt": 18, "completion": 2, "cached": 6,
                 "cache_write": 4, "reasoning": 0}


def test_extract_usage_gemini_usage_metadata():
    u = gw._extract_usage({"usageMetadata": {
        "promptTokenCount": 9, "candidatesTokenCount": 3,
        "cachedContentTokenCount": 7, "thoughtsTokenCount": 5,
    }})
    # Round6 P1-2：thoughts 并入 completion（Gemini 按 output 价计 thoughts）
    assert u == {"prompt": 9, "completion": 8, "cached": 7,
                 "cache_write": 0, "reasoning": 5}


def test_extract_usage_empty_and_exception_returns_zero_dict():
    zero = {"prompt": 0, "completion": 0, "cached": 0,
            "cache_write": 0, "reasoning": 0}
    assert gw._extract_usage({}) == zero
    assert gw._extract_usage(object()) == zero


# ---------------------------------------------------------------------------
# _extract_tokens：兼容旧调用，委托归一化器
# ---------------------------------------------------------------------------

def test_extract_tokens_delegates_to_extract_usage():
    resp = {"usage": {"prompt_tokens": 12, "completion_tokens": 34}}
    assert gw._extract_tokens(resp) == (12, 34)
    gem = {"usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 7}}
    assert gw._extract_tokens(gem) == (5, 7)
    assert gw._extract_tokens({}) == (0, 0)


# ---------------------------------------------------------------------------
# _record_call：同源 + 新字段（cache_write / reasoning / requested）
# ---------------------------------------------------------------------------

@pytest.fixture()
def fresh_metrics(monkeypatch):
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "_metrics_flush", lambda *a, **k: False)
    return gw.METRICS


def test_record_call_fields_same_source(fresh_metrics):
    resp = {"usage": {
        "prompt_tokens": 100, "completion_tokens": 40,
        "prompt_tokens_details": {"cached_tokens": 60},
        "completion_tokens_details": {"reasoning_tokens": 8},
    }}
    gw._record_call("p", "up-model", resp, 0.0, requested="alias-model")
    assert len(fresh_metrics) == 1
    e = fresh_metrics[0]
    assert e["tokens_in"] == 100 and e["tokens_prompt"] == 100  # 同源，不再分歧
    assert e["tokens_out"] == 40
    assert e["tokens_cached"] == 60
    assert e["tokens_cache_write"] == 0
    assert e["tokens_reasoning"] == 8
    assert e["model"] == "up-model"      # 计费真值=上游模型
    assert e["requested"] == "alias-model"  # 客户端请求 ID
    assert e["backend"] == "p"


def test_record_call_anthropic_counts_cache_write(fresh_metrics):
    resp = {"usage": {"input_tokens": 5, "output_tokens": 3,
                      "cache_read_input_tokens": 10,
                      "cache_creation_input_tokens": 2}}
    gw._record_call("p", "up", resp, 0.0)
    e = fresh_metrics[0]
    assert e["tokens_in"] == 17 == e["tokens_prompt"]  # 5+10+2
    assert e["tokens_cached"] == 10
    assert e["tokens_cache_write"] == 2
    assert e["requested"] is None


# ---------------------------------------------------------------------------
# _metric_key：新 token 字段参与去重键，防同毫秒碰撞丢行
# ---------------------------------------------------------------------------

def test_metric_key_distinguishes_new_token_fields():
    base = {"ts": 1000.0, "backend": "p", "model": "m", "ms": 1.0,
            "status": 200, "tokens_in": 1, "tokens_out": 1,
            "tokens_cached": 0, "tokens_cache_write": 0, "tokens_reasoning": 0}
    k0 = gw._metric_key(base)
    # 仅 cached / cache_write / reasoning 不同 → 键必须不同（否则去重会丢行）
    for field in ("tokens_cached", "tokens_cache_write", "tokens_reasoning"):
        other = dict(base, **{field: 9})
        assert gw._metric_key(other) != k0
    assert gw._metric_key(dict(base)) == k0


# ---------------------------------------------------------------------------
# _rollup_add：per-model token 累计
# ---------------------------------------------------------------------------

def test_rollup_add_by_model_accumulates(monkeypatch):
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    rows = [
        {"ts": 120.0, "backend": "p", "model": "m1", "status": 200, "ms": 10.0,
         "tokens_in": 100, "tokens_out": 50, "tokens_cached": 30, "tokens_prompt": 100},
        {"ts": 125.0, "backend": "p", "model": "m1", "status": 200, "ms": 20.0,
         "tokens_in": 20, "tokens_out": 10, "tokens_cached": 5, "tokens_prompt": 20},
        {"ts": 130.0, "backend": "q", "model": "m2", "status": 200, "ms": 5.0,
         "tokens_in": 7, "tokens_out": 3, "tokens_cached": 0, "tokens_prompt": 7},
    ]
    for r in rows:
        gw._rollup_add(r)
    assert len(gw.METRICS_ROLLUP) == 1  # 同一分钟桶
    bucket = next(iter(gw.METRICS_ROLLUP.values()))
    bm = bucket["by_model"]
    assert bm["m1"] == {"n": 2, "in": 120, "out": 60, "cached": 35, "prompt": 120,
                        "cw": 0, "rs": 0}
    assert bm["m2"] == {"n": 1, "in": 7, "out": 3, "cached": 0, "prompt": 7,
                        "cw": 0, "rs": 0}


def test_rollup_add_old_bucket_without_by_model_is_upgraded(monkeypatch):
    # 旧 rollup 桶没有 by_model 键：setdefault 兜底后仍可累加
    old = {"ts": 120, "n": 1, "errors": 0, "ms_sum": 1.0, "ms_max": 1.0, "ms": [1.0],
           "tokens_in": 1, "tokens_out": 1, "tokens_cached": 0, "tokens_prompt": 1,
           "status": {"ok": 1, "rate_limited": 0, "client_error": 0, "server_error": 0},
           "by_backend": {"p": 1}, "cache_by_model": {}}
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {"120": old})
    gw._rollup_add({"ts": 121.0, "backend": "p", "model": "m", "status": 200, "ms": 1.0,
                    "tokens_in": 2, "tokens_out": 2, "tokens_cached": 0, "tokens_prompt": 2})
    bm = gw.METRICS_ROLLUP["120"]["by_model"]
    assert bm["m"] == {"n": 1, "in": 2, "out": 2, "cached": 0, "prompt": 2,
                       "cw": 0, "rs": 0}


# ---------------------------------------------------------------------------
# 流式 usage 捕获
# ---------------------------------------------------------------------------

class _FakeResponse:
    """最小 httpx.Response 替身：aiter_lines + _neko + aclose。"""

    def __init__(self, lines, neko=None):
        self._lines = lines
        self._neko = neko or {}
        self.aclose_called = False

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def aclose(self):
        self.aclose_called = True


class _FakeClient:
    def __init__(self):
        self.aclose_called = False

    async def aclose(self):
        self.aclose_called = True


def _drain(agen):
    async def _run():
        out = []
        async for chunk in agen:
            out.append(chunk)
        return out
    return asyncio.run(_run())


def test_relay_sse_captures_usage_metadata_only(fresh_metrics, monkeypatch):
    # 只有 usageMetadata、且没有正文的 chunk 也要被捕获（旧条件会漏掉）
    lines = [
        'data: {"usageMetadata": {"promptTokenCount": 40, "candidatesTokenCount": 12}}',
        "data: [DONE]",
    ]
    resp = _FakeResponse(lines, neko={"backend": "g", "upstream": "gem", "t0": 0.0,
                                      "raw_model": "gem-alias"})
    client = _FakeClient()
    _drain(gw._relay_sse(resp, client))
    assert len(fresh_metrics) == 1
    e = fresh_metrics[0]
    assert e["tokens_in"] == 40 and e["tokens_prompt"] == 40
    assert e["tokens_out"] == 12
    assert e["model"] == "gem"
    assert e["requested"] == "gem-alias"


def test_relay_sse_captures_completion_only_usage(fresh_metrics):
    # usage 只带 completion（无 prompt/total）也要捕获
    lines = [
        'data: {"choices": [{"delta": {"content": "hi"}}]}',
        'data: {"usage": {"completion_tokens": 9}}',
        "data: [DONE]",
    ]
    resp = _FakeResponse(lines, neko={"backend": "p", "upstream": "u", "t0": 0.0})
    _drain(gw._relay_sse(resp, _FakeClient()))
    assert len(fresh_metrics) == 1
    e = fresh_metrics[0]
    assert e["tokens_out"] == 9
    assert e["tokens_in"] == 0


def test_anthropic_stream_captures_full_usage(fresh_metrics):
    # OpenAI 兼容流：末块带完整 usage（prompt/completion/cached），finally 用完整 usage 记账
    lines = [
        'data: {"choices": [{"delta": {"content": "hello"}}]}',
        'data: {"usage": {"prompt_tokens": 50, "completion_tokens": 12,'
        ' "prompt_tokens_details": {"cached_tokens": 8}}}',
        "data: [DONE]",
    ]
    resp = _FakeResponse(lines, neko={"backend": "a", "upstream": "claude", "t0": 0.0,
                                      "raw_model": "claude-alias"})
    client = _FakeClient()
    _drain(gw._anthropic_stream(resp, client, "a", "claude-alias"))
    assert len(fresh_metrics) == 1
    e = fresh_metrics[0]
    assert e["tokens_in"] == 50 and e["tokens_prompt"] == 50
    assert e["tokens_out"] == 12
    assert e["tokens_cached"] == 8
    assert e["requested"] == "claude-alias"


def test_anthropic_stream_falls_back_to_output_tokens(fresh_metrics):
    # 流里没有 usage 块：只能用累加到的 output_tokens 兜底（prompt 为 0）
    lines = [
        'data: {"choices": [{"delta": {"content": "abc"}}]}',
        'data: {"choices": [{"delta": {"content": "def"}}]}',
        "data: [DONE]",
    ]
    resp = _FakeResponse(lines, neko={"backend": "a", "upstream": "claude", "t0": 0.0})
    _drain(gw._anthropic_stream(resp, _FakeClient(), "a", "claude"))
    assert len(fresh_metrics) == 1
    e = fresh_metrics[0]
    assert e["tokens_in"] == 0
    assert e["tokens_out"] >= 0  # 无 usage 时以本地累加为准，不抛
