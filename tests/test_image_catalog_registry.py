"""Round11 P2-3：registry.image_models 与静态 IMAGE_MODELS 双源合并。

目录助手 `_image_catalog()` / `_video_catalog()` 必须把 registry 条目并入
端点 / 工具目录，并在 provider 禁用时隐藏对应条目。
"""
from __future__ import annotations

import types

import httpx
import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw


def _reg(providers=None, image_models=None, video_models=None):
    return {
        "providers": providers or {},
        "image_models": image_models or {},
        "video_models": video_models or {},
    }


def _install(monkeypatch, providers=None, image_models=None, video_models=None):
    reg = _reg(providers, image_models, video_models)
    monkeypatch.setattr(gw, "REG", reg)
    return reg


GEMINI = {
    "gemini-2.5-flash-image": {
        "provider": "google-aistudio",
        "provider_id": "generativelanguage-googleapis-com",
        "upstream_model": "gemini-2.5-flash-image",
        "kind": "image",
    },
}


def test_catalog_merges_registry_and_registry_wins(monkeypatch):
    _install(
        monkeypatch,
        providers={"generativelanguage-googleapis-com": {"enabled": True}},
        image_models={
            **GEMINI,
            # 与静态项同名 → registry 胜出
            "agnes-image-2.5-flash": {
                "provider": "agnes",
                "upstream_model": "agnes-image-2.5-flash-v2",
            },
        },
    )
    cat = gw._image_catalog()
    assert cat["gemini-2.5-flash-image"]["provider"] == "google-aistudio"
    assert cat["gemini-2.5-flash-image"]["upstream_model"] == "gemini-2.5-flash-image"
    assert cat["agnes-image-2.5-flash"]["upstream_model"] == "agnes-image-2.5-flash-v2"
    # 静态项仍在
    assert cat["sensenova-u1.6-lite"]["provider"] == "sensenova"


def test_catalog_filters_disabled_provider(monkeypatch):
    _install(
        monkeypatch,
        providers={
            "generativelanguage-googleapis-com": {"enabled": False},
            "apihub-agnes-ai-com": {"enabled": False},
        },
        image_models=GEMINI,
    )
    cat = gw._image_catalog()
    assert "gemini-2.5-flash-image" not in cat
    assert not [n for n in cat if n.startswith("agnes-image-")]
    # sensenova 无对应 provider 记录 → 视为启用，保留
    assert "sensenova-u1.6-lite" in cat


def test_video_catalog_merges_registry(monkeypatch):
    _install(
        monkeypatch,
        video_models={
            "gemini-video-test": {"provider": "google-aistudio", "upstream_model": "gemini-video-up"},
        },
    )
    cat = gw._video_catalog()
    assert cat["gemini-video-test"] == {
        "provider": "google-aistudio",
        "upstream_model": "gemini-video-up",
    }
    assert "agnes-video-2.5" in cat


def test_modal_target_routes_registry_model(monkeypatch):
    _install(monkeypatch, image_models=GEMINI)
    sentinel = object()
    seen = []

    def fake_conn(provider):
        seen.append(provider)
        return sentinel

    monkeypatch.setattr(gw, "_provider_conn", fake_conn)
    backend, payload, ent = gw._modal_target(
        {"model": "gemini-2.5-flash-image", "prompt": "x"}, gw._image_catalog()
    )
    assert backend is sentinel
    assert seen == ["google-aistudio"]
    assert payload["model"] == "gemini-2.5-flash-image"
    assert ent["provider"] == "google-aistudio"


def test_images_endpoint_unknown_model_400(monkeypatch):
    _install(monkeypatch, image_models=GEMINI)
    client = TestClient(gw.app)
    r = client.post("/v1/images/generations", json={"model": "no-such-image", "prompt": "x"})
    assert r.status_code == 400
    body = r.json()["error"]
    assert body["message"] == "unknown model: no-such-image"
    assert "gemini-2.5-flash-image" in body["available"]


def test_images_endpoint_routes_registry_model(monkeypatch):
    _install(monkeypatch, image_models=GEMINI)

    class _Backend:
        name = "gemini-image"
        online = True
        cfg = {"provider": "google-aistudio"}

        def base(self):
            return "https://example.invalid/v1"

    captured = {}

    async def fake_call(backend, ent, url, payload, **kwargs):
        captured.update(backend=backend.name, url=url, payload=payload)
        return httpx.Response(200, json={"data": [{"url": "https://x/img.png"}]})

    monkeypatch.setattr(gw, "BACKENDS", {"gemini-image": _Backend()})
    monkeypatch.setattr(gw, "_modal_policy_call", fake_call)
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "_metrics_flush", lambda *a, **k: None)

    client = TestClient(gw.app)
    r = client.post("/v1/images/generations", json={"model": "gemini-2.5-flash-image", "prompt": "x"})
    assert r.status_code == 200
    assert r.json()["data"][0]["url"] == "https://x/img.png"
    assert captured["payload"]["model"] == "gemini-2.5-flash-image"
    assert captured["url"].endswith("/images/generations")
