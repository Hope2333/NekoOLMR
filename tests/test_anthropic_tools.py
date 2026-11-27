#!/usr/bin/env python3
"""Anthropic tools 方言翻译：tools / tool_use / tool_result 与流式 input_json_delta。"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw


def test_tools_and_tool_choice_auto() -> None:
    body = {
        "messages": [{"role": "user", "content": "hi"}],
        "tools": [
            {
                "name": "get_weather",
                "description": "weather lookup",
                "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}},
            }
        ],
        "tool_choice": {"type": "auto"},
    }
    payload = gw.anthropic_to_openai(body)
    assert payload["tools"] == [{
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "weather lookup",
            "parameters": {"type": "object", "properties": {"city": {"type": "string"}}},
        },
    }]
    assert payload["tool_choice"] == "auto"


@pytest.mark.parametrize(
    ("choice", "expected"),
    [
        ({"type": "any"}, "required"),
        ({"type": "none"}, "none"),
        ({"type": "tool", "name": "x"}, {"type": "function", "function": {"name": "x"}}),
        ({"type": "weird"}, None),
        (None, None),
    ],
)
def test_tool_choice_mapping(choice: Any, expected: Any) -> None:
    assert gw._anthropic_tool_choice(choice) == expected


def test_tools_absent_keeps_payload_minimal() -> None:
    payload = gw.anthropic_to_openai({"messages": [{"role": "user", "content": "hi"}]})
    assert "tools" not in payload
    assert "tool_choice" not in payload


def test_assistant_tool_use_becomes_tool_calls() -> None:
    body = {
        "messages": [
            {"role": "user", "content": "weather?"},
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "checking"},
                    {"type": "tool_use", "id": "toolu_1", "name": "get_weather", "input": {"city": "Tokyo"}},
                ],
            },
        ]
    }
    payload = gw.anthropic_to_openai(body)
    assistant = payload["messages"][1]
    assert assistant["role"] == "assistant"
    assert assistant["content"] == [{"type": "text", "text": "checking"}]
    call = assistant["tool_calls"][0]
    assert call["id"] == "toolu_1"
    assert call["function"]["name"] == "get_weather"
    assert json.loads(call["function"]["arguments"]) == {"city": "Tokyo"}


def test_tool_result_becomes_tool_role_before_user_text() -> None:
    body = {
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "and then?"},
                    {"type": "tool_result", "tool_use_id": "toolu_1", "content": [{"type": "text", "text": "sunny"}]},
                ],
            }
        ]
    }
    payload = gw.anthropic_to_openai(body)
    roles = [m["role"] for m in payload["messages"]]
    assert roles == ["tool", "user"]
    tool_msg = payload["messages"][0]
    assert tool_msg["tool_call_id"] == "toolu_1"
    assert tool_msg["content"] == "sunny"
    assert payload["messages"][1]["content"] == [{"type": "text", "text": "and then?"}]


def test_openai_message_blocks_parse_arguments() -> None:
    blocks = gw._openai_message_to_anthropic_blocks({
        "content": "ok",
        "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": "f", "arguments": '{"a": 1}'}},
            {"id": "call_2", "type": "function", "function": {"name": "g", "arguments": "not-json"}},
        ],
    })
    assert blocks[0] == {"type": "text", "text": "ok"}
    assert blocks[1] == {"type": "tool_use", "id": "call_1", "name": "f", "input": {"a": 1}}
    assert blocks[2]["input"] == {"_raw": "not-json"}


class _FakeResponse:
    status_code = 200
    text = ""

    def json(self) -> dict[str, Any]:
        return {
            "choices": [{
                "finish_reason": "tool_calls",
                "message": {
                    "content": None,
                    "tool_calls": [{
                        "id": "call_9",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": '{"city":"Osaka"}'},
                    }],
                },
            }],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7},
        }


def test_messages_endpoint_returns_tool_use(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_route(model, ctx_hint=0, sid=None, **kw):
        return "test-backend", "upstream-model", "sid"

    async def fake_post(path, payload, sid, model, ctx_hint=0):
        assert payload["tools"][0]["function"]["name"] == "get_weather"
        return _FakeResponse()

    monkeypatch.setattr(gw, "route", fake_route)
    monkeypatch.setattr(gw, "_post_json_with_retry", fake_post)
    client = TestClient(gw.app)
    resp = client.post("/v1/messages", json={
        "model": "m",
        "max_tokens": 64,
        "messages": [{"role": "user", "content": "weather?"}],
        "tools": [{"name": "get_weather", "input_schema": {"type": "object"}}],
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["stop_reason"] == "tool_use"
    assert body["content"] == [{
        "type": "tool_use", "id": "call_9", "name": "get_weather", "input": {"city": "Osaka"},
    }]
    assert body["usage"] == {"input_tokens": 11, "output_tokens": 7}


def test_stream_emits_tool_use_deltas(monkeypatch: pytest.MonkeyPatch) -> None:
    chunks = [
        {"choices": [{"delta": {"content": "let me check"}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "get_weather", "arguments": ""}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '{"city":'}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '"Kyoto"}'}}]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}], "usage": {"completion_tokens": 5}},
    ]

    async def fake_chunks(_response):
        for chunk in chunks:
            yield chunk

    monkeypatch.setattr(gw, "iter_openai_chunks", fake_chunks)

    class FakeResp:
        async def aclose(self):
            return None

    class FakeClient:
        async def aclose(self):
            return None

    async def collect():
        out = []
        async for raw in gw._anthropic_stream(FakeResp(), FakeClient(), "test-backend"):
            kind, _, data = raw.decode().partition("\ndata: ")
            out.append((kind.removeprefix("event: "), json.loads(data)))
        return out

    import asyncio

    out = asyncio.run(collect())
    kinds = [k for k, _ in out]
    assert kinds[0] == "message_start"
    assert kinds[-1] == "message_stop"

    tool_start = next(d for k, d in out if k == "content_block_start" and d["content_block"]["type"] == "tool_use")
    assert tool_start["content_block"]["id"] == "call_1"
    assert tool_start["content_block"]["name"] == "get_weather"

    partials = [d["delta"]["partial_json"] for k, d in out if k == "content_block_delta" and d["delta"]["type"] == "input_json_delta"]
    assert "".join(partials) == '{"city":"Kyoto"}'

    delta = next(d for k, d in out if k == "message_delta")
    assert delta["delta"]["stop_reason"] == "tool_use"
    assert delta["usage"]["output_tokens"] == 5
