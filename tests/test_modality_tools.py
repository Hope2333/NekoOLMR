#!/usr/bin/env python3
"""非文本模态工具注入层测试：注入策略、混合工具拒代执行、工具循环、参数容错。"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

import gateway.gateway as gw


class FakeResponse:
    def __init__(self, data: dict[str, Any], status: int = 200):
        self._data = data
        self.status_code = status

    def json(self) -> dict[str, Any]:
        return self._data


def tool_call(name: str, args: dict[str, Any], call_id: str = "call_1") -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    }


def completion(message: dict[str, Any]) -> dict[str, Any]:
    return {"choices": [{"index": 0, "message": message}]}


ONLINE = "test-online"


@pytest.fixture(autouse=True)
def inject_mode(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(gw.REG, "tool_mode", "inject")
    monkeypatch.setitem(gw.MODELS, ONLINE, {"backend": "online", "base_url": "http://x"})


def test_specs_cover_all_tool_names():
    specs = gw._modality_tool_specs()
    names = {s["function"]["name"] for s in specs}
    assert names == set(gw.MODALITY_TOOL_NAMES)
    for spec in specs:
        assert spec["type"] == "function"
        assert spec["function"]["parameters"]["type"] == "object"
        assert spec["function"]["description"]


def test_inject_adds_four_tools():
    body = {"model": ONLINE, "messages": []}
    payload, injected = gw._with_modality_tools(body)
    assert injected is True
    assert len(payload["tools"]) == 4
    assert "tools" not in body


def test_inject_does_not_mutate_input():
    body: dict[str, Any] = {"model": ONLINE, "messages": []}
    gw._with_modality_tools(body)
    assert "tools" not in body


def test_inject_includes_stream():
    payload, injected = gw._with_modality_tools({"stream": True, "model": ONLINE, "messages": []})
    assert injected is True
    assert payload.get("stream") is True
    assert len(payload["tools"]) == 4


@pytest.mark.parametrize("mode", ["passthrough", "none"])
def test_mode_off_disables_injection(monkeypatch: pytest.MonkeyPatch, mode: str):
    monkeypatch.setitem(gw.REG, "tool_mode", mode)
    payload, injected = gw._with_modality_tools({"model": ONLINE, "messages": []})
    assert injected is False
    assert "tools" not in payload


def test_inject_preserves_client_tools():
    client_tool = {"type": "function", "function": {"name": "my_lookup", "parameters": {}}}
    payload, injected = gw._with_modality_tools(
        {"model": ONLINE, "messages": [], "tools": [client_tool]}
    )
    names = [t["function"]["name"] for t in payload["tools"]]
    assert injected is True
    assert names[0] == "my_lookup"
    assert set(gw.MODALITY_TOOL_NAMES).issubset(names)
    assert len(names) == 5


def test_inject_no_duplicate_when_client_already_has_tool():
    client_tool = {"type": "function", "function": {"name": "generate_image", "parameters": {}}}
    payload, injected = gw._with_modality_tools(
        {"model": ONLINE, "messages": [], "tools": [client_tool]}
    )
    names = [t["function"]["name"] for t in payload["tools"]]
    assert injected is True
    assert names.count("generate_image") == 1
    assert len(names) == 4


def test_parse_tool_args_tolerates_garbage():
    assert gw._parse_tool_args('{"prompt": "x"}') == {"prompt": "x"}
    assert gw._parse_tool_args("") == {}
    assert gw._parse_tool_args(None) == {}
    assert gw._parse_tool_args("[1,2]") == {}
    assert gw._parse_tool_args("{not json") == {}
    assert gw._parse_tool_args({"a": 1}) == {"a": 1}


def test_loop_executes_modality_tool_then_returns_final(monkeypatch: pytest.MonkeyPatch):
    executed: list[tuple[str, dict[str, Any]]] = []

    async def fake_exec(name: str, args: dict[str, Any]) -> dict[str, Any]:
        executed.append((name, args))
        return {"ok": True, "files": ["/outputs/x.png"], "urls": []}

    seen: list[dict[str, Any]] = []

    async def fake_post(path: str, payload: dict[str, Any], sid, model, ctx):
        seen.append(payload)
        return FakeResponse(completion({"content": "here you go"}))

    monkeypatch.setattr(gw, "_exec_modality_tool", fake_exec)
    monkeypatch.setattr(gw, "_post_json_with_retry", fake_post)

    body = {"model": "m", "messages": [{"role": "user", "content": "draw a cat"}]}
    first = completion({"content": None, "tool_calls": [tool_call("generate_image", {"prompt": "cat"})]})
    data, status = asyncio.run(gw._modality_tool_loop(body, first, None, 200))

    assert status == 200
    assert data["choices"][0]["message"]["content"] == "here you go"
    assert executed == [("generate_image", {"prompt": "cat"})]
    assert len(seen) == 1
    messages = seen[0]["messages"]
    assert messages[-2]["role"] == "assistant"
    assert messages[-1]["role"] == "tool"
    assert messages[-1]["tool_call_id"] == "call_1"
    assert json.loads(messages[-1]["content"])["files"] == ["/outputs/x.png"]


def test_loop_skips_when_client_tool_mixed(monkeypatch: pytest.MonkeyPatch):
    async def fake_exec(name: str, args: dict[str, Any]) -> dict[str, Any]:
        raise AssertionError("must not execute when a client tool is mixed in")

    async def fake_post(*args, **kwargs):
        raise AssertionError("must not call upstream when mixed")

    monkeypatch.setattr(gw, "_exec_modality_tool", fake_exec)
    monkeypatch.setattr(gw, "_post_json_with_retry", fake_post)

    mixed = completion(
        {
            "content": None,
            "tool_calls": [
                tool_call("generate_image", {"prompt": "x"}, "c1"),
                tool_call("my_lookup", {"q": "y"}, "c2"),
            ],
        }
    )
    data, status = asyncio.run(gw._modality_tool_loop({"messages": []}, mixed, None, 200))
    assert status == 200
    assert data is mixed


def test_loop_returns_plain_text_without_tool_calls(monkeypatch: pytest.MonkeyPatch):
    async def fake_post(*args, **kwargs):
        raise AssertionError("no upstream round expected")

    monkeypatch.setattr(gw, "_post_json_with_retry", fake_post)
    plain = completion({"content": "hello"})
    data, status = asyncio.run(gw._modality_tool_loop({"messages": []}, plain, None, 200))
    assert data is plain and status == 200


def test_loop_marks_exhaustion(monkeypatch: pytest.MonkeyPatch):
    async def fake_exec(name: str, args: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True}

    async def fake_post(path: str, payload: dict[str, Any], sid, model, ctx):
        return FakeResponse(
            completion({"content": None, "tool_calls": [tool_call("generate_image", {"prompt": "loop"})]})
        )

    monkeypatch.setattr(gw, "_exec_modality_tool", fake_exec)
    monkeypatch.setattr(gw, "_post_json_with_retry", fake_post)

    first = completion({"content": None, "tool_calls": [tool_call("generate_image", {"prompt": "loop"})]})
    data, status = asyncio.run(gw._modality_tool_loop({"messages": []}, first, None, 200))
    assert status == 200
    assert data["neko"]["tool_rounds_exhausted"] is True


def test_exec_unknown_tool_returns_structured_error():
    result = asyncio.run(gw._exec_modality_tool("not_a_tool", {}))
    assert result["ok"] is False
    assert "unknown modality tool" in result["error"]


def test_exec_unknown_model_returns_available_list():
    result = asyncio.run(gw._exec_modality_tool("generate_image", {"prompt": "x", "model": "nope"}))
    assert result["ok"] is False
    assert "nope" in result["error"]
    assert result["available"] == sorted(gw._image_catalog())


def test_set_tool_mode_endpoint_validates_and_persists(monkeypatch: pytest.MonkeyPatch, tmp_path):
    reg_file = tmp_path / "registry.json"
    monkeypatch.setattr(gw, "REG_PATH", str(reg_file))
    monkeypatch.setattr(gw, "_registry_backup", lambda: "")

    from fastapi.testclient import TestClient

    client = TestClient(gw.app)
    bad = client.post("/api/ui/registry", json={"op": "set-tool-mode", "mode": "bogus"})
    assert bad.status_code == 400

    ok = client.post("/api/ui/registry", json={"op": "set-tool-mode", "mode": "passthrough"})
    assert ok.status_code == 200
    assert ok.json()["tool_mode"] == "passthrough"
    assert json.loads(reg_file.read_text(encoding="utf-8"))["tool_mode"] == "passthrough"
    assert gw._tool_mode() == "passthrough"


def test_local_model_is_not_injected(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(gw.MODELS, "test-local", {"backend": "llama", "path": "/x"})
    payload, injected = gw._with_modality_tools({"model": "test-local", "messages": []})
    assert injected is False
    assert "tools" not in payload


def test_router_model_is_not_injected(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(gw.MODELS, "test-router", {"backend": "router", "tiers": ["test-local"]})
    payload, injected = gw._with_modality_tools({"model": "test-router", "messages": []})
    assert injected is False


def test_strip_only_removes_own_tools():
    payload = {
        "tools": [
            {"type": "function", "function": {"name": "my_lookup"}},
            {"type": "function", "function": {"name": "generate_video"}},
        ]
    }
    out = gw._strip_modality_tools(payload)
    assert [t["function"]["name"] for t in out["tools"]] == ["my_lookup"]

    only_ours = {"tools": [{"type": "function", "function": {"name": "generate_image"}}]}
    assert "tools" not in gw._strip_modality_tools(only_ours)
