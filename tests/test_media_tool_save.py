#!/usr/bin/env python3
"""模态工具落盘与轮询测试：URL 下载保存、video_status wait_s、规格字段。"""

from __future__ import annotations

import asyncio
import types
from typing import Any

import pytest

import gateway.gateway as gw


class FakeResp:
    def __init__(self, data: Any, status: int = 200):
        self._data = data
        self.status_code = status

    def json(self) -> Any:
        return self._data


class RawResp:
    def __init__(self, status: int, content: bytes):
        self.status_code = status
        self.content = content


class FakeGetClient:
    def __init__(self, resp: Any):
        self.resp = resp
        self.urls: list[str] = []

    async def get(self, url: str):
        self.urls.append(url)
        if isinstance(self.resp, Exception):
            raise self.resp
        return self.resp

    async def aclose(self):
        pass


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("gateway.gateway.METRICS", [])
    monkeypatch.setattr("gateway.gateway._metrics_flush", lambda *a, **k: None)
    monkeypatch.setattr("gateway.gateway._note_session", lambda *a, **k: None)
    monkeypatch.setattr("gateway.gateway.BACKENDS", {})
    backend = gw.Backend("test-b", {"backend": "online", "provider": "prov", "base_url": "http://up/v1"})
    monkeypatch.setattr("gateway.gateway.BACKENDS", {"test-b": backend})
    monkeypatch.setattr(
        "gateway.gateway._proxy_plan",
        lambda b: types.SimpleNamespace(mode="direct", proxy=None, fallback_proxy=None),
    )
    monkeypatch.setattr("gateway.gateway._image_catalog", lambda: {"test-img": {"provider": "prov", "upstream_model": "up-img"}})
    monkeypatch.setattr("gateway.gateway._video_catalog", lambda: {"test-vid": {"provider": "prov", "upstream_model": "up-vid"}})
    return None


def _patch_modal(monkeypatch: pytest.MonkeyPatch, responses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []
    seq = iter(responses)

    async def fake_policy(backend, ent, url, payload, **kwargs):
        seen.append({"url": url, "payload": payload, "kwargs": kwargs})
        return FakeResp(next(seq))

    monkeypatch.setattr("gateway.gateway._modal_policy_call", fake_policy)
    return seen


def test_generate_image_url_is_downloaded_and_saved(monkeypatch: pytest.MonkeyPatch, tmp_path):
    _patch_modal(monkeypatch, [{"data": [{"url": "http://img/ok.png"}]}])
    get_client = FakeGetClient(RawResp(200, PNG))
    monkeypatch.setattr("gateway.gateway._client_for", lambda backend, timeout=1800.0, stream=False: get_client)
    monkeypatch.setattr("gateway.gateway.MODALITY_OUTPUT_DIR", tmp_path)

    res = asyncio.run(gw._exec_modality_tool("generate_image", {"prompt": "cat", "model": "test-img"}))
    assert res["ok"] is True
    assert res["urls"] == ["http://img/ok.png"]
    assert get_client.urls == ["http://img/ok.png"]
    assert len(res["files"]) == 1
    saved = res["files"][0]
    assert saved.startswith("/outputs/")
    assert saved.endswith(".png")
    f = tmp_path / saved.split("/outputs/", 1)[1]
    assert f.exists() and f.read_bytes() == PNG


@pytest.mark.parametrize(
    "raw_resp",
    [RawResp(404, b"missing"), RawResp(200, b"not-an-image")],
    ids=["http-error", "non-image"],
)
def test_generate_image_url_failure_keeps_url_without_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path, raw_resp
):
    _patch_modal(monkeypatch, [{"data": [{"url": "http://img/bad.png"}]}])
    monkeypatch.setattr(
        "gateway.gateway._client_for",
        lambda backend, timeout=1800.0, stream=False: FakeGetClient(raw_resp),
    )
    monkeypatch.setattr("gateway.gateway.MODALITY_OUTPUT_DIR", tmp_path)

    res = asyncio.run(gw._exec_modality_tool("generate_image", {"prompt": "cat", "model": "test-img"}))
    assert res["ok"] is True
    assert res["files"] == []
    assert res["urls"] == ["http://img/bad.png"]


def test_video_status_wait_s_polls_until_success(monkeypatch: pytest.MonkeyPatch):
    seen = _patch_modal(
        monkeypatch,
        [
            {"status": "running"},
            {"status": "success", "url": "http://v/x.mp4"},
        ],
    )
    sleeps: list[float] = []

    async def fake_sleep(delay: float):
        sleeps.append(delay)

    monkeypatch.setattr(gw.asyncio, "sleep", fake_sleep)

    res = asyncio.run(
        gw._exec_modality_tool("video_status", {"video_id": "v1", "model": "test-vid", "wait_s": 10})
    )
    assert res["ok"] is True
    assert res["status"] == "success"
    assert res["polls"] == 2
    assert res["waited_s"] >= 0
    assert len(seen) == 2
    assert sleeps == [2.0]


def test_video_status_wait_zero_is_one_shot(monkeypatch: pytest.MonkeyPatch):
    seen = _patch_modal(monkeypatch, [{"status": "running"}, {"status": "success"}])
    monkeypatch.setattr(gw.asyncio, "sleep", lambda _d: (_ for _ in ()).throw(AssertionError("no sleep")))

    res = asyncio.run(
        gw._exec_modality_tool("video_status", {"video_id": "v1", "model": "test-vid", "wait_s": 0})
    )
    assert res["ok"] is True
    assert res["status"] == "running"
    assert res["polls"] == 1
    assert len(seen) == 1


def test_video_status_spec_has_wait_s():
    specs = {s["function"]["name"]: s for s in gw._modality_tool_specs()}
    props = specs["video_status"]["function"]["parameters"]["properties"]
    assert "wait_s" in props
    assert props["wait_s"]["type"] == "integer"
    assert props["wait_s"]["maximum"] == 600
    assert "wait_s" in specs["generate_video"]["function"]["description"]
