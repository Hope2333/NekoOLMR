"""t886：gzip 响应压缩 + 高频 GET 端点 ETag/304。

覆盖：
- GZipMiddleware 已挂载（minimum_size=1024），且沿用默认排除表（text/event-stream）。
- /api/ui/overview 在 Accept-Encoding: gzip 下返回 content-encoding: gzip，解压后 JSON 正确。
- 真实 app 上的 SSE 路由不被压缩（流式不被缓冲）。
- /api/ui/overview、/api/ui/registry、/v1/models：首次 200 + ETag；带 If-None-Match 返回 304 空体。
"""

from __future__ import annotations

import copy

import pytest
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from starlette.middleware.gzip import GZipMiddleware

import gateway.gateway as gw

import fastapi

MODELS = {
    "m-ok": {"backend": "online", "provider": "p", "ctx": 8192},
    "m-default": {"backend": "online", "provider": "p", "ctx": 8192},
}

SSE_PATH = "/__t886_sse"


class _FakeReg(dict):
    """最小 Registry 替身：ui_registry 读 REG.data，overview 读 REG["default"]。"""

    def __init__(self, doc: dict) -> None:
        super().__init__(doc)
        self.data = doc


def _fastapi_app() -> fastapi.FastAPI:
    """gw.app 已被 gp_scope.install 包成裸 ASGI 函数；取回内层 FastAPI 实例。"""
    for cell in gw.app.__closure__ or ():
        val = cell.cell_contents
        if isinstance(val, fastapi.FastAPI):
            return val
    raise AssertionError("未在 gw.app 闭包中找到 FastAPI 实例")


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(gw, "MODELS", copy.deepcopy(MODELS))
    monkeypatch.setattr(gw, "REG", _FakeReg({"default": "m-default", "models": copy.deepcopy(MODELS),
                                             "providers": {}, "teams": {}}))
    monkeypatch.setattr(gw, "BACKENDS", {})
    monkeypatch.setattr(gw, "MODEL_HEALTH", {})

    async def _probe_all():
        return {}

    monkeypatch.setattr(gw, "_probe_all", _probe_all)
    monkeypatch.setattr(gw, "_gpu_snapshot", lambda: {"available": False})
    gw._OVERVIEW_CACHE.update(ts=-1e9, key=None, value=None)

    async def _sse():
        async def gen():
            for _ in range(50):
                yield ("data: " + "x" * 100 + "\n\n").encode()

        return StreamingResponse(gen(), media_type="text/event-stream")

    inner = _fastapi_app()
    inner.router.add_api_route(SSE_PATH, _sse, methods=["GET"])
    try:
        yield TestClient(gw.app)
    finally:
        inner.router.routes[:] = [r for r in inner.router.routes if getattr(r, "path", None) != SSE_PATH]


def test_gzip_middleware_installed():
    entries = [m for m in _fastapi_app().user_middleware if m.cls is GZipMiddleware]
    assert entries, "gateway.app 未挂载 GZipMiddleware"
    opts = entries[0].kwargs
    assert opts.get("minimum_size") == 1024
    # 未覆盖排除表 → 沿用 Starlette 默认（含 text/event-stream）
    assert "exclude_content_types" not in opts


def test_overview_gzip(client):
    r = client.get("/api/ui/overview", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers.get("content-encoding") == "gzip"
    assert r.json()["service"] == gw.GATEWAY_NAME


def test_sse_not_gzipped(client):
    r = client.get(SSE_PATH, headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert "content-encoding" not in r.headers
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.text.startswith("data: ")


@pytest.mark.parametrize("path", ["/api/ui/overview", "/api/ui/registry", "/v1/models"])
def test_etag_and_304(client, path):
    r1 = client.get(path)
    assert r1.status_code == 200
    etag = r1.headers.get("etag")
    assert etag and etag.startswith('W/"')
    payload = r1.json()

    r2 = client.get(path, headers={"If-None-Match": etag})
    assert r2.status_code == 304
    assert r2.content == b""
    assert r2.headers.get("etag") == etag

    # 内容变化 → ETag 变化（overview 依赖运行时长，registry 依赖 registry 快照）
    if path == "/api/ui/registry":
        gw.REG["default"] = "m-ok"
        gw.REG.data["default"] = "m-ok"
        r3 = client.get(path)
        assert r3.status_code == 200
        assert r3.headers.get("etag") != etag
        assert r3.json()["registry"]["default"] == "m-ok"
    else:
        assert isinstance(payload, dict)
