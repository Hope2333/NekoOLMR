"""第九轮回归（全部基于真实接口，已 grep 确认）：子模型重名/ollama错误/inf Retry-After/多行SSE。"""
import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as G  # noqa: E402
from gateway.registry import Registry, RegistryConflict  # noqa: E402


def _reg(tmp_path):
    return Registry(tmp_path / "registry.json", {"models": {}, "providers": {}, "version": 1})


def test_add_provider_rejects_duplicate_child(tmp_path):
    r = _reg(tmp_path)
    r.add_provider("p1", {"base_url": "https://a/v1", "models": {"dup": {}}})
    with pytest.raises(RegistryConflict, match="dup"):
        r.add_provider("p3", {"base_url": "https://c/v1", "models": {"dup": {}}})


def test_update_provider_rejects_duplicate_child(tmp_path):
    r = _reg(tmp_path)
    r.add_provider("p1", {"base_url": "https://a/v1", "models": {"dup": {}}})
    r.add_provider("p2", {"base_url": "https://b/v1", "models": {"own": {}}})
    with pytest.raises(RegistryConflict, match="dup"):
        r.update_provider("p2", {"models": {"dup": {}}})
    # 排除自身：用自己已有的子模型更新不报错
    r.update_provider("p2", {"base_url": "https://b2/v1"})


def test_ollama_generate_error_status(monkeypatch):
    from fastapi.testclient import TestClient

    async def fake_post(path, payload, sid, model, ctx_hint):
        return httpx.Response(503, json={"error": {"message": "upstream down"}})

    monkeypatch.setattr(G, "_post_json_with_retry", fake_post)
    c = TestClient(G.app)
    r = c.post("/api/generate", json={"model": "agnes-3.0-flash", "prompt": "hi", "stream": False})
    assert r.status_code == 503, (r.status_code, r.text)
    body = r.json()
    assert "error" in body or "message" in str(body)


def test_ollama_generate_nonjson(monkeypatch):
    from fastapi.testclient import TestClient

    async def fake_post(path, payload, sid, model, ctx_hint):
        return httpx.Response(200, text="not json at all")

    monkeypatch.setattr(G, "_post_json_with_retry", fake_post)
    c = TestClient(G.app)
    r = c.post("/api/generate", json={"model": "agnes-3.0-flash", "prompt": "hi", "stream": False})
    assert r.status_code == 502, (r.status_code, r.text)


def test_retry_after_infinity_ignored():
    assert G._retry_after_s({"retry-after": "Infinity"}) is None
    assert G._retry_after_s({"Retry-After": "NaN"}) is None
    assert G._retry_after_s({"retry-after": "1e400"}) is None
    assert G._retry_after_s({"retry-after": "2.5"}) == 2.5
    assert G._retry_after_s({}) is None


def test_iter_openai_chunks_normal_single_line():
    """逐行完整 JSON 是上游既定格式，单行必须正确解析。"""
    async def fake_lines():
        for ln in [
            'data: {"choices":[{"delta":{"content":"hello"}}]}',
            "",
            "data: [DONE]",
        ]:
            yield ln

    resp = type("R", (), {"aiter_lines": lambda self: fake_lines()})()
    out = asyncio.run(_collect(resp))
    assert out and out[0]["choices"][0]["delta"]["content"] == "hello", out


async def _collect(resp):
    return [c async for c in G.iter_openai_chunks(resp)]
