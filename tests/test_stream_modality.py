#!/usr/bin/env python3
"""流式 chat 模态工具循环测试：工具注入、代执行续流、客户端工具透传、无工具透传。"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

import gateway.gateway as gw

ONLINE = "test-online"


class FakeSSE:
    def __init__(self, lines: list[str]):
        self._lines = lines
        self.closed = False
        self._neko = None

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def aclose(self):
        self.closed = True


class FakeClient:
    def __init__(self):
        self.closed = False

    async def aclose(self):
        self.closed = True


def _sse_lines(*chunks: Any) -> list[str]:
    lines: list[str] = []
    for ch in chunks:
        if ch == "[DONE]":
            lines.append("data: [DONE]")
        else:
            lines.append("data: " + json.dumps(ch, ensure_ascii=False))
    return lines


def _drain(agen) -> list[bytes]:
    async def run() -> list[bytes]:
        out: list[bytes] = []
        async for c in agen:
            out.append(c)
        return out

    return asyncio.run(run())


def _parse_events(chunks: list[bytes]) -> tuple[list[dict[str, Any]], bool]:
    events: list[dict[str, Any]] = []
    done = False
    for raw in chunks:
        for line in raw.decode().splitlines():
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                done = True
                continue
            try:
                obj = json.loads(payload)
            except ValueError:
                continue
            if isinstance(obj, dict):
                events.append(obj)
    return events, done


def _tc_chunk(name: str, args: str, idx: int = 0, call_id: str = "call_1",
              fragment: bool = False) -> dict[str, Any]:
    fn: dict[str, Any] = {"arguments": args}
    if not fragment:
        fn["name"] = name
    delta_tc: dict[str, Any] = {"index": idx, "function": fn}
    if not fragment:
        delta_tc["id"] = call_id
        delta_tc["type"] = "function"
    return {"choices": [{"index": 0, "delta": {"tool_calls": [delta_tc]}, "finish_reason": None}]}


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(gw.REG, "tool_mode", "inject")
    monkeypatch.setitem(gw.MODELS, ONLINE, {"backend": "online", "base_url": "http://x"})
    monkeypatch.setattr("gateway.gateway.METRICS", [])
    monkeypatch.setattr("gateway.gateway._metrics_flush", lambda *a, **k: None)
    monkeypatch.setattr("gateway.gateway._note_session", lambda *a, **k: None)
    monkeypatch.setattr("gateway.gateway.BACKENDS", {})
    return None


def test_stream_injects_and_executes_modality_tool(monkeypatch: pytest.MonkeyPatch):
    executed: list[tuple[str, dict[str, Any], str | None]] = []

    async def fake_exec(name: str, args: dict[str, Any]) -> dict[str, Any]:
        executed.append((name, args, gw._TOOL_CALL_SID.get()))
        return {"ok": True, "files": ["/outputs/x.png"], "urls": []}

    monkeypatch.setattr("gateway.gateway._exec_modality_tool", fake_exec)

    second: list[tuple[str, dict[str, Any], Any, Any, Any]] = []

    async def fake_open(path: str, payload: dict[str, Any], sid, raw_model, ctx):
        second.append((path, payload, sid, raw_model, ctx))
        resp = FakeSSE(
            _sse_lines(
                {"choices": [{"index": 0, "delta": {"content": "here you go"}, "finish_reason": None}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                "[DONE]",
            )
        )
        return FakeClient(), resp, raw_model

    monkeypatch.setattr("gateway.gateway._open_stream_with_retry", fake_open)

    body = {"model": ONLINE, "stream": True, "messages": [{"role": "user", "content": "draw a cat"}]}
    payload, injected = gw._with_modality_tools(body)
    assert injected is True
    assert payload.get("stream") is True
    assert len(payload["tools"]) == 4

    first = FakeSSE(
        _sse_lines(
            {"choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {"content": "Drawing..."}, "finish_reason": None}]},
            _tc_chunk("generate_image", '{"prompt": "ca'),
            _tc_chunk("", 't"}', fragment=True),
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
            "[DONE]",
        )
    )
    client1 = FakeClient()
    chunks = _drain(
        gw._relay_sse_with_tools(
            first, client1, payload, "sid-1", gw.MODALITY_MAX_ROUNDS - 1, raw_model=ONLINE
        )
    )
    text = b"".join(chunks).decode()
    assert "Drawing..." in text
    assert "here you go" in text
    assert text.rstrip().endswith("data: [DONE]")
    assert text.count("data: [DONE]") == 1
    assert "generate_image" not in text
    assert '"prompt"' not in text
    assert executed == [("generate_image", {"prompt": "cat"}, "sid-1")]
    assert len(second) == 1
    assert first.closed and client1.closed
    msgs = second[0][1]["messages"]
    assert msgs[-2]["role"] == "assistant"
    assert msgs[-2]["content"] == "Drawing..."
    assert msgs[-2]["tool_calls"][0]["id"] == "call_1"
    assert msgs[-2]["tool_calls"][0]["function"]["arguments"] == '{"prompt": "cat"}'
    assert msgs[-1]["role"] == "tool"
    assert msgs[-1]["tool_call_id"] == "call_1"
    assert json.loads(msgs[-1]["content"])["files"] == ["/outputs/x.png"]


@pytest.mark.parametrize(
    "calls",
    [
        [("lookup", "{\"q\": \"hi\"}", 0, "c9")],
        [("generate_image", "{\"prompt\": \"cat\"}", 0, "c1"), ("lookup", "{\"q\": \"hi\"}", 1, "c2")],
    ],
    ids=["pure-client", "mixed"],
)
def test_stream_forwards_client_tool_calls_without_executing(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[str, str, int, str]]
):
    async def fake_exec(*args, **kwargs):
        raise AssertionError("must not execute client/mixed tool calls")

    async def fake_open(*args, **kwargs):
        raise AssertionError("must not open another round for client tools")

    monkeypatch.setattr("gateway.gateway._exec_modality_tool", fake_exec)
    monkeypatch.setattr("gateway.gateway._open_stream_with_retry", fake_open)

    tc_chunks = [_tc_chunk(name, args, idx, cid) for name, args, idx, cid in calls]
    first = FakeSSE(
        _sse_lines(
            *tc_chunks,
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
            "[DONE]",
        )
    )
    chunks = _drain(
        gw._relay_sse_with_tools(
            first, FakeClient(), {"model": ONLINE, "stream": True, "messages": []}, None, 3
        )
    )
    events, done = _parse_events(chunks)
    assert done is True
    got_calls = []
    for ev in events:
        for ch in ev.get("choices") or []:
            for tc in (ch.get("delta") or {}).get("tool_calls") or []:
                got_calls.append((tc["function"]["name"], json.loads(tc["function"]["arguments"])))
    assert got_calls == [(name, json.loads(args)) for name, args, _i, _c in calls]
    assert any(
        (ch.get("finish_reason") == "tool_calls")
        for ev in events
        for ch in (ev.get("choices") or [])
    )


def test_stream_no_tool_calls_passthrough(monkeypatch: pytest.MonkeyPatch):
    async def fake_open(*args, **kwargs):
        raise AssertionError("no tool loop expected")

    async def fake_exec(*args, **kwargs):
        raise AssertionError("no tool exec expected")

    monkeypatch.setattr("gateway.gateway._open_stream_with_retry", fake_open)
    monkeypatch.setattr("gateway.gateway._exec_modality_tool", fake_exec)

    first = FakeSSE(
        _sse_lines(
            {"choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {"content": "plain text"}, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            "[DONE]",
        )
    )
    chunks = _drain(
        gw._relay_sse_with_tools(
            first, FakeClient(), {"model": ONLINE, "stream": True, "messages": []}, None, 3
        )
    )
    text = b"".join(chunks).decode()
    assert "plain text" in text
    assert '"finish_reason": "stop"' in text
    assert text.rstrip().endswith("data: [DONE]")


def test_stream_tool_rounds_exhausted(monkeypatch: pytest.MonkeyPatch):
    async def fake_exec(*args, **kwargs):
        raise AssertionError("must not execute when rounds exhausted")

    monkeypatch.setattr("gateway.gateway._exec_modality_tool", fake_exec)

    first = FakeSSE(
        _sse_lines(
            _tc_chunk("generate_image", '{"prompt": "x"}'),
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
            "[DONE]",
        )
    )
    chunks = _drain(
        gw._relay_sse_with_tools(
            first, FakeClient(), {"model": ONLINE, "stream": True, "messages": []}, None, 0
        )
    )
    events, done = _parse_events(chunks)
    assert done is True
    assert any(ev.get("neko", {}).get("tool_rounds_exhausted") is True for ev in events)
