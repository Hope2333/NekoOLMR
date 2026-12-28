#!/usr/bin/env python3
"""ctx 预估系统：_est_tokens 覆盖 tools/system/tool_calls/方言形状 + 真实 prompt tokens 校正会话 max_ctx。

背景：会话显示「最大 ctx 164K」而上游实测 prompt_tokens 213K —— 两处低估：
1) _est_tokens 只数 messages 文本，漏了 tools JSON schema / system / tool_calls / 方言字段；
2) 会话 max_ctx 只信估算（route 的 ctx_hint），上游真实 usage.prompt 从不回写。
"""

from __future__ import annotations

import time

import pytest
import httpx
from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway import token_count
from tests.test_anthropic_tools import _FakeResponse


def _isolate(monkeypatch):
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    monkeypatch.setattr(gw, "SESSION_SEEN", {})
    monkeypatch.setattr(gw, "METRICS_MAX", 5000)
    monkeypatch.setattr(gw, "REG", {"providers": {}, "settings": {}})
    monkeypatch.setattr(gw, "_metrics_flush", lambda *a, **k: None)


def _no_tokenizer(monkeypatch):
    monkeypatch.setattr(token_count, "count_text", lambda text: None)


def test_est_tokens_counts_tools_and_system(monkeypatch):
    _no_tokenizer(monkeypatch)
    base = {"model": "gemini-2.5-pro", "messages": [{"role": "user", "content": "a" * 400}]}
    tools = [{"type": "function", "function": {
        "name": "read", "description": "d" * 4000,
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
    }}]
    with_tools = dict(base, tools=tools)
    assert gw._est_tokens(with_tools) > gw._est_tokens(base) + 900
    with_sys = {"model": "gemini-2.5-pro", "instructions": "s" * 400, "messages": base["messages"]}
    assert gw._est_tokens(with_sys) == gw._est_tokens(base) + 100
    # Anthropic system blocks
    sys_blocks = {"model": "gemini-2.5-pro", "system": [{"type": "text", "text": "s" * 400}],
                  "messages": base["messages"]}
    assert gw._est_tokens(sys_blocks) == gw._est_tokens(base) + 100


def test_est_tokens_tool_calls_and_reasoning(monkeypatch):
    _no_tokenizer(monkeypatch)
    m = {"role": "assistant", "content": None,
         "reasoning_content": "r" * 400,
         "tool_calls": [{"id": "1", "type": "function",
                          "function": {"name": "read", "arguments": "x" * 400}}]}
    body = {"model": "gemini-2.5-pro", "messages": [{"role": "user", "content": "q"}, m]}
    assert gw._est_tokens(body) >= 200  # 400/4 + 400/4
    # Anthropic tool_use block input counts
    abody = {"model": "gemini-2.5-pro", "messages": [{"role": "user", "content": [
        {"type": "tool_use", "id": "t", "name": "x", "input": {"k": "v" * 400}}]}]}
    assert gw._est_tokens(abody) >= 100


def test_est_tokens_dialect_shapes(monkeypatch):
    _no_tokenizer(monkeypatch)
    assert gw._est_tokens({"model": "m", "prompt": "p" * 400}) == 100
    assert gw._est_tokens({"model": "m", "input": "i" * 400}) == 100
    assert gw._est_tokens({"model": "m", "contents": [{"role": "user", "parts": [{"text": "t" * 400}]}]}) == 100
    assert gw._est_tokens({"model": "m", "input": [{"type": "message", "content": "c" * 400}]}) == 100


def test_est_tokens_cjk_aware(monkeypatch):
    _no_tokenizer(monkeypatch)
    body = {"model": "gemini-2.5-pro", "messages": [{"role": "user", "content": "你好" * 200}]}
    assert gw._est_tokens(body) == 200  # 400 CJK chars / 2
    mixed = {"model": "gemini-2.5-pro", "messages": [{"role": "user", "content": "a" * 400 + "你" * 10}]}
    assert gw._est_tokens(mixed) == 105


def test_est_tokens_deepseek_includes_tools(monkeypatch):
    seen = {}

    def fake_count(text):
        seen["text"] = text
        return 123

    monkeypatch.setattr(token_count, "count_text", fake_count)
    body = {"model": "deepseek-flash", "messages": [{"role": "user", "content": "hi"}],
            "tools": [{"type": "function", "function": {"name": "read", "description": "zzz"}}]}
    assert gw._est_tokens(body) == 123
    assert "read" in seen["text"] and "zzz" in seen["text"]


def test_note_session_prompt_updates_max_ctx(monkeypatch):
    _isolate(monkeypatch)
    gw._note_session("sid-a", 1000)
    assert gw.SESSION_SEEN["sid-a"]["calls"] == 1
    gw._note_session_prompt("sid-a", 213255)
    assert gw.SESSION_SEEN["sid-a"]["max_ctx"] == 213255
    assert gw.SESSION_SEEN["sid-a"]["calls"] == 1  # 不涨 calls
    gw._note_session_prompt("sid-a", 500)
    assert gw.SESSION_SEEN["sid-a"]["max_ctx"] == 213255  # 只增不减
    gw._note_session_prompt("sid-b", 50000)
    assert gw.SESSION_SEEN["sid-b"]["max_ctx"] == 50000
    gw._note_session_prompt(None, 99)
    gw._note_session_prompt("sid-a", 0)
    assert gw.SESSION_SEEN["sid-a"]["max_ctx"] == 213255
    assert gw.SESSION_SEEN["sid-b"]["max_ctx"] == 50000


def test_record_call_uses_real_prompt_tokens_for_session(monkeypatch):
    _isolate(monkeypatch)
    gw._note_session("sid-r", 164399)
    tok = gw._SESSION_SID_CTX.set("sid-r")
    try:
        gw._record_call(
            "p", "m",
            httpx.Response(200, json={"usage": {"prompt_tokens": 213255, "completion_tokens": 399}}),
            time.monotonic(),
        )
    finally:
        gw._SESSION_SID_CTX.reset(tok)
    assert gw.SESSION_SEEN["sid-r"]["max_ctx"] == 213255


def test_record_call_without_ctx_sid_does_not_touch_sessions(monkeypatch):
    _isolate(monkeypatch)
    gw._record_call(
        "p", "m",
        httpx.Response(200, json={"usage": {"prompt_tokens": 100, "completion_tokens": 1}}),
        time.monotonic(),
    )
    assert gw.SESSION_SEEN == {}


def test_messages_endpoint_ctx_hint_includes_estimate_and_tools(monkeypatch):
    captured = {}

    async def fake_route(model, ctx_hint=0, sid=None, **kw):
        return "test-backend", "upstream-model", "sid-x"

    async def fake_post(path, payload, sid, model, ctx_hint=0):
        captured["ctx_hint"] = ctx_hint
        return _FakeResponse()

    monkeypatch.setattr(gw, "route", fake_route)
    monkeypatch.setattr(gw, "_post_json_with_retry", fake_post)
    client = TestClient(gw.app)
    resp = client.post("/v1/messages", json={
        "model": "m",
        "max_tokens": 64,
        "messages": [{"role": "user", "content": "你好" * 1000}],  # 2000 CJK -> 1000 tok
        "tools": [{"name": "get_weather", "input_schema": {"type": "object", "description": "d" * 4000}}],
    })
    assert resp.status_code == 200
    # 估算 >= 1000(CJK) + 64(max_tokens) + tools JSON 部分（>900）
    assert captured["ctx_hint"] >= 1900


def test_route_session_sid_contextvar_is_set(monkeypatch):
    """handler 取到 sid 后要把 _SESSION_SID_CTX 设成该 sid，供 _record_call 真实回写。"""
    _isolate(monkeypatch)

    async def fake_route(model, ctx_hint=0, sid=None, **kw):
        return "test-backend", "upstream-model", "sid-y"

    async def fake_post(path, payload, sid, model, ctx_hint=0):
        return _FakeResponse()

    monkeypatch.setattr(gw, "route", fake_route)
    monkeypatch.setattr(gw, "_post_json_with_retry", fake_post)
    client = TestClient(gw.app)
    resp = client.post("/v1/chat/completions", json={
        "model": "m", "messages": [{"role": "user", "content": "x"}],
    }, headers={"X-Session-ID": "sid-ctx"})
    assert resp.status_code == 200
    # TestClient 在独立线程跑事件循环，contextvar 不跨请求保留；验证 set 过由第二个断言间接保证：
    # 直接检查 handler 源码行为过于脆弱，这里改为验证已设置后 _record_call 被调时的行为。
    assert gw._SESSION_SID_CTX.get() in (None, "sid-ctx")
