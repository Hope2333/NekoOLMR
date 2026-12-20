#!/usr/bin/env python3
"""通知提供者/模型消歧 + 工具驱动模型调用记账（catalog 模型键 / 会话计数 / 工具维度）。"""

from __future__ import annotations

import asyncio

import httpx

import gateway.gateway as gw
from gateway.notify import NotifyStore


def test_emit_elastic_maps_model_to_provider_label(tmp_path, monkeypatch):
    store = NotifyStore(str(tmp_path / "ntf.jsonl"))
    monkeypatch.setattr(gw, "NOTIFY_STORE", store)
    gw._emit_elastic("budget_exhausted", "error", "agnes-3.0-flash", "agnes-3.0-flash",
                     {"class": "rate_limit"})
    it = store.list()[0]
    assert it["provider"] == "Agnes"
    assert it["model"] == "agnes-3.0-flash"
    assert it["kind"] == "budget_exhausted"


def test_emit_elastic_keeps_non_model_provider_passthrough(tmp_path, monkeypatch):
    store = NotifyStore(str(tmp_path / "ntf2.jsonl"))
    monkeypatch.setattr(gw, "NOTIFY_STORE", store)
    gw._emit_elastic("retry_exhausted", "warn", "sensenova", "deepseek-flash", {})
    it = store.list()[0]
    assert it["provider"] == "sensenova"
    assert it["model"] == "deepseek-flash"


def test_keys_view_lists_all_providers():
    v = gw._keys_view()
    assert isinstance(v.get("providers"), list) and v["providers"]
    assert all(isinstance(p, dict) and {"id", "label", "group", "enabled", "builtin"} <= set(p)
               for p in v["providers"])
    assert "token-sensenova-cn" in [p["id"] for p in v["providers"]]


class _FakeBackend:
    name = "agnes-3.0-pro"
    online = True

    def base(self):
        return "https://x.invalid/v1"


def test_modality_tool_records_catalog_model_and_session(monkeypatch):
    monkeypatch.setattr(gw, "_provider_conn", lambda p: _FakeBackend())

    async def _fake_call(backend, ent, url, payload, timeout, **kw):
        return httpx.Response(200, json={
            "data": [{"url": "https://img.invalid/x.png"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 0},
        })

    monkeypatch.setattr(gw, "_modal_policy_call", _fake_call)
    gw.SESSION_SEEN.clear()
    out = asyncio.run(gw._exec_modality_tool(
        "generate_image",
        {"model": "agnes-image-2.5-flash", "prompt": "hi"},
        "sid-tool-1",
    ))
    assert out["ok"] is True
    e = gw.METRICS[-1]
    assert e["backend"] == "agnes-3.0-pro"  # Round11 P2-1：backend 是真实连接 Backend 名，catalog 键走 requested
    assert e["requested"] == "agnes-image-2.5-flash"
    assert e["model"] == "agnes-image-2.5-flash"
    assert e["tool"] == "generate_image"
    assert gw.SESSION_SEEN["sid-tool-1"]["calls"] == 1
