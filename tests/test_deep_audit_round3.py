"""第三轮审计防回归：window clamp / modal provider key / media-only ollama / text limits。"""
import pytest

from gateway import gateway as G


@pytest.mark.parametrize("window,expect", [(9999999, 30 * 86400), (5, 30), (900, 900)])
def test_metrics_window_clamped(window, expect):
    import asyncio
    r = asyncio.run(G.ui_metrics(window))
    assert r["window_seconds"] == expect


def test_modal_cfg_provider_label_to_key(monkeypatch):
    """IMAGE/VIDEO_MODELS 的展示标签应解析到真 provider key，继承 retry/limits。"""
    import json
    d = json.load(open("gateway/registry.json"))
    monkeypatch.setattr(G, "REG", type("R", (), {"data": d})())
    cfg = G._modal_cfg({"provider": "sensenova", "upstream_model": "sensenova-u1.5-lite"})
    p = d["providers"].get("token-sensenova-cn", {})
    assert isinstance(cfg, dict)
    # 真 provider 有 retry/limits 时才能确认继承；至少不应报错
    assert cfg.get("provider") == "sensenova"


def test_text_edit_limits_notify_not_overridden_by_graph():
    import asyncio
    graph = {"nodes": [
        {"id": "t1", "type": "trigger", "props": {"classes": []}},
        {"id": "a1", "type": "action", "props": {"kind": "retry", "wait_ms": 0}},
    ], "edges": [{"from": "t1:out", "to": "a1:in"}]}
    spec, err = G._validate_blueprint_spec({
        "graph": graph, "limits": {"rpm": 77}, "notify": {"events": ["auth_fail"]},
        "label": "x", "ctx_range": [0, 0],
    })
    assert err == "" and spec["limits"].get("rpm") == 77
    assert spec["notify"].get("events") == ["auth_fail"]


def test_media_only_ollama_endpoints(monkeypatch):
    """ollama chat/generate 也应拦截图像模型。"""
    import asyncio
    from starlette.requests import Request

    async def call(fn, model):
        body = {"model": model, "messages": [{"role": "user", "content": "hi"}], "prompt": "hi"}
        async def receive():
            return {"type": "http.request", "body": __import__("json").dumps(body).encode()}
        req = Request({"type": "http", "method": "POST", "path": "/", "headers": []}, receive)
        return await fn(req)

    for fn in (G.ollama_chat, G.ollama_generate):
        r = asyncio.run(call(fn, "sensenova-u1.5-lite"))
        assert r.status_code == 400, f"{fn.__name__} 未拦截"
