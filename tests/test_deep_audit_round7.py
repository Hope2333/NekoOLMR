"""第七轮回归：responses JSON 兜底 / Gemini 工具双向 / sid 亲和换模型+上限 / 高version / 数字越界。"""
import json
import math
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as G  # noqa: E402
from gateway.registry import Registry  # noqa: E402


def test_responses_nonjson_error_no_500(monkeypatch):
    """responses 非流：上游返回纯文本 401 → 结构化错误而非 500。"""
    from fastapi.testclient import TestClient
    import httpx

    async def fake_post(path, payload, sid, model, ctx_hint):
        return httpx.Response(401, text="upstream auth failed plain text")

    monkeypatch.setattr(G, "_post_json_with_retry", fake_post)
    c = TestClient(G.app)
    r = c.post("/v1/responses", json={"model": "x", "input": "hi"})
    assert r.status_code == 401, (r.status_code, r.text)
    assert isinstance(r.json(), dict)


def test_gemini_tools_request_conversion():
    """请求侧 functionDeclarations → OpenAI tools；functionResponse → tool 消息。"""
    body = {
        "contents": [
            {"role": "user", "parts": [{"text": "天气?"}]},
            {"role": "model", "parts": [{"functionCall": {"name": "get_weather", "args": {"city": "X"}}}]},
            {"role": "user", "parts": [{"functionResponse": {"name": "get_weather", "response": {"temp": 20}}}]},
        ],
        "tools": [{"functionDeclarations": [{"name": "get_weather", "description": "查天气", "parameters": {"type": "object"}}]}],
    }
    p = G.gemini_to_openai(body)
    assert p["tools"][0]["function"]["name"] == "get_weather"
    assert p["tools"][0]["function"]["parameters"]["type"] == "object"
    roles = [m["role"] for m in p["messages"]]
    assert "tool" in roles
    assert any(m.get("tool_calls") for m in p["messages"])


def test_gemini_tools_response_conversion():
    """响应侧 OpenAI tool_calls → Gemini functionCall parts。"""
    result = {"choices": [{"message": {"content": "", "tool_calls": [{
        "id": "c1", "type": "function", "function": {"name": "get_weather", "arguments": '{"city":"X"}'},
    }]}}], "usage": {}}
    g = G.openai_to_gemini(result, "gemini-x")
    parts = g["candidates"][0]["content"]["parts"]
    assert parts and "functionCall" in parts[0], parts
    assert parts[0]["functionCall"]["name"] == "get_weather"
    assert parts[0]["functionCall"]["args"] == {"city": "X"}


def test_session_affinity_model_change_invalidates(monkeypatch):
    now = time.monotonic()
    monkeypatch.setattr(G, "SESSION_AFFINITY", {"s1": ("be1", now, "m1")})
    monkeypatch.setattr(G, "BACKENDS", {"be1": type("B", (), {"alive": lambda self: True})()})
    assert G.session_affinity_get("s1", "m1") == "be1"
    assert G.session_affinity_get("s1", "m2") is None  # 换模型失效
    assert "s1" not in G.SESSION_AFFINITY


def test_session_affinity_hard_cap(monkeypatch):
    monkeypatch.setattr(G, "SESSION_AFFINITY", {})
    now = time.monotonic()
    for i in range(5000):
        G.session_affinity_set(f"s{i}", "be", "m")
    assert len(G.SESSION_AFFINITY) <= 4096


def test_high_version_registry_no_bump(tmp_path):
    p = tmp_path / "registry.json"
    p.write_text(json.dumps({"version": 99, "models": {}}), encoding="utf-8")
    r = Registry(p, {"version": 99, "models": {}})
    r.version = 99
    r.save()
    assert r.version == 99, r.version
    assert json.loads(p.read_text())["version"] == 99


def test_model_numeric_bounds_rejected():
    from fastapi.testclient import TestClient
    c = TestClient(G.app)
    r = c.post("/api/ui/registry", json={"op": "update", "name": "x-test-model",
                                          "cfg": {"ctx": -1, "max_output": 0}})
    assert r.status_code == 400, (r.status_code, r.text)
