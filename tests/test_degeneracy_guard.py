"""退化生成保护（隐藏内置全局规则）：非流式清理+单次接续、流式截断、规则校验。"""
import asyncio
import json

import httpx

import gateway.gateway as G
from gateway.registry import Registry

REPEAT = "这是重复的循环内容，应该被检测并在第一次接续后停止。" * 40


def _resp(payload, status=200):
    return httpx.Response(status, json=payload)


def _cfg(**kw):
    base = {"enabled": True, "sensitivity": 1.0, "max_retries": 1}
    base.update(kw)
    return base


def test_nonstream_cleans_and_continues_once(monkeypatch):
    calls = []

    async def fake_post(path, payload, sid, raw_model, ctx_hint=0, **kw):
        calls.append({"path": path, "payload": payload, "kw": kw})
        return _resp({"choices": [{"message": {"content": "新的推进内容"}}]})

    monkeypatch.setattr(G, "_post_json_with_retry", fake_post)
    monkeypatch.setattr(G, "_emit_elastic", lambda *a, **k: None)
    monkeypatch.setattr(G, "_degeneracy_cfg", lambda: _cfg())

    src = _resp({"choices": [{"message": {"content": REPEAT}}]})
    p0 = {"messages": [{"role": "user", "content": "写吧"}]}
    out = asyncio.run(G._maybe_continue_degenerate(
        src, "/chat/completions", p0, "sid-1", "m", 0, "fake", "up", 0.0))

    body = out.json()["choices"][0]["message"]["content"]
    assert "新的推进内容" in body
    assert REPEAT[:20] in body            # 保留一个周期
    assert body.count("这是重复的循环内容") < REPEAT.count("这是重复的循环内容")
    assert len(calls) == 1
    assert calls[0]["kw"].get("_degeneracy_guard") is False
    assert calls[0]["payload"]["messages"][-1]["role"] == "user"


def test_nonstream_without_messages_only_cleans(monkeypatch):
    calls = []

    async def fake_post(*a, **k):
        calls.append(a)
        return _resp({"choices": [{"message": {"content": "x"}}]})

    monkeypatch.setattr(G, "_post_json_with_retry", fake_post)
    monkeypatch.setattr(G, "_emit_elastic", lambda *a, **k: None)
    monkeypatch.setattr(G, "_degeneracy_cfg", lambda: _cfg())

    src = _resp({"candidates": [{"content": {"parts": [{"text": REPEAT}]}}]})
    out = asyncio.run(G._maybe_continue_degenerate(
        src, "/v1beta/models/x:generateContent", {"contents": []}, None, None, 0, "fake", "up", 0.0))

    text = out.json()["candidates"][0]["content"]["parts"][0]["text"]
    assert 0 < len(text) < len(REPEAT)
    assert calls == []


def test_nonstream_healthy_text_untouched(monkeypatch):
    monkeypatch.setattr(G, "_emit_elastic", lambda *a, **k: None)
    monkeypatch.setattr(G, "_degeneracy_cfg", lambda: _cfg())
    body = "正常的回答，没有重复。" * 5
    src = _resp({"choices": [{"message": {"content": body}}]})
    out = asyncio.run(G._maybe_continue_degenerate(
        src, "/chat/completions", {"messages": []}, None, None, 0, "fake", "up", 0.0))
    assert out.json()["choices"][0]["message"]["content"] == body


def test_stream_cuts_early_and_finishes(monkeypatch):
    lines = []
    for _ in range(60):
        lines.append("data: " + json.dumps(
            {"choices": [{"index": 0, "delta": {"content": "这是一段重复的循环内容。"}}]}))
    lines.append("data: [DONE]")
    seen = []

    class FakeResp:
        _neko = {"backend": "fake", "upstream": "up", "t0": 0.0,
                 "payload": {"messages": [{"role": "user", "content": "x"}]},
                 "path": "/chat/completions", "sid": None,
                 "raw_model": None, "ctx_hint": 0}

        async def aiter_lines(self):
            for line in lines:
                seen.append(line)
                yield line

        async def aclose(self):
            return None

    class FakeClient:
        async def aclose(self):
            return None

    async def fake_post(*a, **k):
        return _resp({"choices": [{"message": {"content": "续写内容"}}]})

    monkeypatch.setattr(G, "_post_json_with_retry", fake_post)
    monkeypatch.setattr(G, "_emit_elastic", lambda *a, **k: None)
    monkeypatch.setattr(G, "_degeneracy_cfg", lambda: _cfg())
    monkeypatch.setattr(G, "_record_call", lambda *a, **k: a[2])

    async def run():
        out = []
        async for chunk in G._relay_sse(FakeResp(), FakeClient()):
            out.append(chunk.decode())
        return "".join(out)

    text = asyncio.run(run())
    payloads = []
    for line in text.splitlines():
        if line.startswith("data:") and "[DONE]" not in line:
            payloads.append(json.loads(line[5:].strip()))
    contents = "".join(
        (p.get("choices") or [{}])[0].get("delta", {}).get("content") or ""
        for p in payloads)
    assert "续写内容" in contents
    assert text.rstrip().endswith("data: [DONE]")
    assert len(seen) < len(lines)          # 提前停止转发


def test_policy_validates_degeneracy(monkeypatch, tmp_path):
    path = tmp_path / "registry.json"
    reg = Registry(path, {"default": "", "models": {}, "providers": {}, "teams": {}})
    reg.save()
    monkeypatch.setattr(G, "REG", reg)
    monkeypatch.setattr(G, "REG_PATH", path)

    class Req:
        def __init__(self, body):
            self.body = body

        async def json(self):
            return self.body

    ok = asyncio.run(G.ui_policy_edit(Req(
        {"op": "set-global", "global": {"degeneracy": {"sensitivity": 0.5}}})))
    assert isinstance(ok, dict)
    assert ok["policy_global"]["degeneracy"]["sensitivity"] == 0.5

    bad = asyncio.run(G.ui_policy_edit(Req(
        {"op": "set-global", "global": {"degeneracy": {"sensitivity": 2}}})))
    assert getattr(bad, "status_code", 200) == 400

    got = asyncio.run(G.ui_policy_edit(Req({"op": "get-global"})))
    assert "degeneracy_defaults" in got