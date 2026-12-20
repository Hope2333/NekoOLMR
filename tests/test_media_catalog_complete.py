"""生成模型注册完整性（图像 + 视频）：Agnes 3 图 + 3 视频、SenseNova u1.6-lite 必须在目录里，
且 images/videos 生成端点经代理计划（``_with_proxy_fallback``）出网。

用真实 ``gateway/registry.json`` 校验注册（不 monkeypatch REG），
另用假 registry 校验 provider 禁用过滤。
"""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import httpx
import pytest

import gateway.gateway as gw

ROOT = Path(__file__).resolve().parent.parent
REG_PATH = ROOT / "gateway" / "registry.json"

AGNES_IMAGES = ("agnes-image-2.0-flash", "agnes-image-2.1-flash", "agnes-image-2.5-flash")
AGNES_VIDEOS = ("agnes-video-2.5", "agnes-video-2.5-flash", "agnes-video-3.0-preview")
SENSENOVA_IMAGES = ("sensenova-u1.6-lite", "sensenova-u1.5-lite", "sensenova-u1.5-fast")


@pytest.fixture(scope="module")
def real_reg() -> dict:
    return json.loads(REG_PATH.read_text(encoding="utf-8"))


def test_registry_file_declares_all_entries(real_reg):
    imgs = real_reg["image_models"]
    for name in AGNES_IMAGES:
        ent = imgs[name]
        assert ent["kind"] == "image"
        assert ent["provider"] == "agnes"
        assert ent["provider_id"] == "apihub-agnes-ai-com"
        assert ent["upstream_model"] == name
    for name in SENSENOVA_IMAGES:
        ent = imgs[name]
        assert ent["kind"] == "image", f"{name} 的 kind 必须是 image"
        assert ent["provider"] == "sensenova"
    videos = real_reg["video_models"]
    for name in AGNES_VIDEOS:
        ent = videos[name]
        assert ent["kind"] == "video"
        assert ent["provider"] == "agnes"
        assert ent["provider_id"] == "apihub-agnes-ai-com"
        assert ent["upstream_model"] == name


def test_image_catalog_complete(monkeypatch, real_reg):
    monkeypatch.setattr(gw, "REG", real_reg)
    cat = gw._image_catalog()
    for name in AGNES_IMAGES + SENSENOVA_IMAGES:
        assert name in cat, f"{name} 不在 _image_catalog()"
    for name in AGNES_IMAGES:
        assert cat[name] == {"provider": "agnes", "provider_id": "apihub-agnes-ai-com",
                             "upstream_model": name}
    # gemini 4 条静态/注册项仍在
    assert len([n for n in cat if n.startswith("gemini")]) == 4


def test_video_catalog_complete(monkeypatch, real_reg):
    monkeypatch.setattr(gw, "REG", real_reg)
    cat = gw._video_catalog()
    for name in AGNES_VIDEOS:
        assert name in cat, f"{name} 不在 _video_catalog()"
        assert cat[name]["provider"] == "agnes"
        assert cat[name]["upstream_model"] == name


class _FakeBackend:
    def __init__(self, provider="agnes", **cfg):
        self.name = f"fake-{provider}"
        self.online = True
        self.active = 0
        self.last_used = 0.0
        self.cfg = {"provider": provider, **cfg}
        self.proxy = cfg.get("proxy")

    def headers(self):
        return {"Authorization": "Bearer test"}

    def base(self):
        return "https://apihub.agnes-ai.com/v1"

    def rotate_key(self):
        return False


def test_modal_target_maps_registered_models(monkeypatch, real_reg):
    monkeypatch.setattr(gw, "REG", real_reg)
    backend = _FakeBackend("agnes")
    monkeypatch.setattr(gw, "BACKENDS", {backend.name: backend})

    be, payload, ent = gw._modal_target({"model": "agnes-video-3.0-preview"}, gw._video_catalog())
    assert be is backend
    assert payload["model"] == "agnes-video-3.0-preview"
    assert ent["upstream_model"] == "agnes-video-3.0-preview"

    be, payload, ent = gw._modal_target({"model": "agnes-image-2.5-flash"}, gw._image_catalog())
    assert be is backend
    assert payload["model"] == "agnes-image-2.5-flash"
    assert ent["provider"] == "agnes"


def test_disabled_provider_hides_new_entries(monkeypatch, real_reg):
    reg = copy.deepcopy(real_reg)
    for pid in ("apihub-agnes-ai-com", "api-agnes-ai-cn"):
        reg["providers"][pid]["enabled"] = False
    monkeypatch.setattr(gw, "REG", reg)
    imgs = gw._image_catalog()
    vids = gw._video_catalog()
    assert not [n for n in imgs if n.startswith("agnes-image-")]
    assert not [n for n in vids if n.startswith("agnes-video-")]
    # sensenova 不受影响
    assert "sensenova-u1.6-lite" in imgs


class _FakeResponse:
    status_code = 200
    text = ""

    def json(self):
        return {"data": [{"url": "https://example.test/out"}]}


class _FakeClient:
    def __init__(self, resp, exc=None):
        self.resp = resp
        self.exc = exc
        self.calls = []

    async def post(self, url, **kw):
        self.calls.append(("post", url, kw))
        if self.exc is not None:
            raise self.exc
        return self.resp

    async def get(self, url, **kw):
        self.calls.append(("get", url, kw))
        return self.resp


def test_images_post_goes_through_upstream_post(monkeypatch, real_reg):
    """images 生成 POST 必须走 ``_upstream_post``（其内部 ``_with_proxy_fallback``）。"""
    monkeypatch.setattr(gw, "REG", real_reg)
    backend = _FakeBackend("agnes", proxy_mode="always", proxy="http://127.0.0.1:7890")
    calls = []

    async def _fake_post(be, url, p, absolute=False):
        calls.append((be, url, p, absolute))
        return _FakeResponse()

    monkeypatch.setattr(gw, "_upstream_post", _fake_post)
    ent = gw._image_catalog()["agnes-image-2.0-flash"]
    resp = asyncio.run(gw._modal_policy_call(
        backend, ent, "https://apihub.agnes-ai.com/v1/images/generations",
        {"model": ent["upstream_model"]}, timeout=5.0,
    ))
    assert resp.status_code == 200
    assert len(calls) == 1
    be, url, payload, absolute = calls[0]
    assert be is backend and absolute is True
    assert url.endswith("/v1/images/generations")
    assert payload["model"] == "agnes-image-2.0-flash"


def test_video_get_uses_proxy_helper(monkeypatch, real_reg):
    """videos 轮询 GET 走 ``_with_proxy_fallback``（源码契约 + 该 helper 的行为）。"""
    import inspect

    src = inspect.getsource(gw._modal_policy_call)
    assert "if get:" in src and "_with_proxy_fallback(backend, _send, timeout=timeout)" in src
    assert "_upstream_post(backend, url, p0, absolute=True)" in src


def test_proxy_helper_always_and_on_error(monkeypatch, real_reg):
    """``_with_proxy_fallback``：always 计划走代理 client；on_error 直连失败后代理重试一次。"""
    import httpx

    monkeypatch.setattr(gw, "REG", real_reg)
    seen = []

    async def _fn_ok(client):
        seen.append(client)
        return _FakeResponse()

    async def _run(backend):
        return await gw._with_proxy_fallback(backend, _fn_ok, timeout=5.0)

    always = _FakeBackend("agnes", proxy_mode="always", proxy="http://127.0.0.1:7890")
    assert gw._proxy_plan(always).mode == "always"
    assert gw._proxy_plan(always).proxy == "http://127.0.0.1:7890"
    resp = asyncio.run(_run(always))
    assert resp.status_code == 200 and len(seen) == 1

    on_err = _FakeBackend("agnes", proxy_mode="on_error", proxy="http://127.0.0.1:7890")
    assert gw._proxy_plan(on_err).mode == "on_error"
    assert gw._proxy_plan(on_err).fallback_proxy == "http://127.0.0.1:7890"
    attempts = []

    async def _fn_flaky(client):
        attempts.append(client)
        if len(attempts) == 1:
            raise httpx.ConnectError("boom")
        return _FakeResponse()

    async def _run_flaky():
        return await gw._with_proxy_fallback(on_err, _fn_flaky, timeout=5.0)

    resp = asyncio.run(_run_flaky())
    assert resp.status_code == 200
    assert len(attempts) == 2  # 直连失败 → 代理兜底一次
