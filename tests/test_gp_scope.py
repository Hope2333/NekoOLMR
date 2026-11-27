#!/usr/bin/env python3
"""/GP/ 镜像 API 作用域测试（t14）。

覆盖：前缀改写/307、GP 与整体面的模型列表隔离、canonical→成员解析、
同 canonical 两面解析到同一 (provider, model)、非 GP 路径零影响、
非法 GP 模型 404、四方言入口（chat/responses/messages/v1beta）。

上游 seam 走 fake（不触真实网络）；TestClient(gw.app) 不进入 with 上下文
（不触发 lifespan → 不 spawn llama 子进程）。
"""

from __future__ import annotations

import json
from typing import Any

import gateway.gateway as gw
from gateway import gp_scope


CANON = "gem"
M1, M2 = "gem-a", "gem-b"
SEEN: list[tuple[str, str]] = []


def _fake_response(data: dict, status: int = 200):
    class R:
        status_code = status
        headers = {}

        def __init__(self):
            self._data = data

        def json(self):
            return self._data

    return R()


def _fake_post(path, payload, sid, model, ctx_hint, *a, **k):
    async def _run():
        SEEN.append((str(model or ""), str(payload.get("model") or "")))
        return _fake_response({"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}]})

    return _run()


def _fake_route(raw, ctx_hint=0, sid=None, exclude=None, **kw):
    async def _run():
        return M1, str(raw or ""), sid

    return _run()


def test_gp_translate_prefixed_and_bare():
    reg = {
        "teams": {CANON: {"kind": "gp", "members": [
            {"ref": f"model:{M1}"}, {"ref": f"model:{M2}"}]}},
        "models": {M1: {"ctx": 32768}, M2: {"ctx": 65536}},
    }
    member, err = gp_scope.translate(reg, f"GP/{CANON}")
    assert err is None and member in (M1, M2)
    member2, err2 = gp_scope.translate(reg, CANON)
    assert err2 is None and member2 == member  # 裸名与 GP/ 前缀同解
    # 未知 GP/ 前缀 → 404 文案
    _, bad = gp_scope.translate(reg, "GP/nope")
    assert bad and "GP 模型不存在" in bad
    # 裸名非 gp 团队 → 放行（不报错）
    ok_m, ok_e = gp_scope.translate(reg, "some-local-model")
    assert ok_e is None


def test_gp_translate_no_members_reason():
    reg = {"teams": {CANON: {"kind": "gp", "members": []}}}
    _, err = gp_scope.translate(reg, f"GP/{CANON}")
    assert err and "无可用成员" in err


def test_model_cards_exclude_member_names():
    models = {M1: {"ctx": 32768}, M2: {"ctx": 65536}}
    reg = {"teams": {CANON: {"kind": "gp", "members": [
        {"ref": f"model:{M1}"}, {"ref": f"model:{M2}"}]}}}
    cards = gp_scope.model_cards(reg, models)
    assert len(cards) == 1
    assert cards[0]["id"] == f"GP/{CANON}"
    assert cards[0]["context_length"] == 65536  # 取成员最大 ctx
    blob = json.dumps(cards)
    assert M1 not in blob and M2 not in blob  # 成员名不外泄
    assert cards[0]["meta"]["kind"] == "gp"


def test_gp_models_listing_isolates_member_names(monkeypatch):
    monkeypatch.setattr(gw, "REG", {"teams": {CANON: {"kind": "gp", "members": [
        {"ref": f"model:{M1}"}, {"ref": f"model:{M2}"}]}}})
    monkeypatch.setattr(gw, "MODELS", {M1: {"ctx": 1}, M2: {"ctx": 2}})
    monkeypatch.setattr(gw, "BACKENDS", {})
    from fastapi.testclient import TestClient
    c = TestClient(gw.app)
    r = c.get("/GP/v1/models")
    assert r.status_code == 200
    ids = [d["id"] for d in r.json()["data"]]
    assert ids == [f"GP/{CANON}"]
    # 整体面不变
    r2 = c.get("/v1/models")
    assert sorted(d["id"] for d in r2.json()["data"]) == sorted([M1, M2])


def test_gp_root_307(monkeypatch):
    from fastapi.testclient import TestClient
    c = TestClient(gw.app)
    r = c.get("/GP", follow_redirects=False)
    assert r.status_code == 307
    assert r.headers["location"] == "/GP/v1/models"


def test_gp_chat_resolves_member(monkeypatch):
    monkeypatch.setattr(gw, "REG", {"teams": {CANON: {"kind": "gp", "members": [
        {"ref": f"model:{M1}"}, {"ref": f"model:{M2}"}]}},
        "models": {M1: {"ctx": 32768}, M2: {"ctx": 65536}}})
    monkeypatch.setattr(gw, "MODELS", {M1: {"backend": "online", "ctx": 1}, M2: {"backend": "online", "ctx": 2}})
    monkeypatch.setattr(gw, "BACKENDS", {})
    monkeypatch.setattr(gw, "route", _fake_route)
    monkeypatch.setattr(gw, "_post_json_with_retry", _fake_post)
    SEEN.clear()
    from fastapi.testclient import TestClient
    c = TestClient(gw.app)
    r = c.post("/GP/v1/chat/completions", json={"model": f"GP/{CANON}", "messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 200
    assert SEEN and SEEN[0][0] in (M1, M2) and SEEN[0][1] in (M1, M2)


def test_gp_chat_unknown_canonical_404(monkeypatch):
    monkeypatch.setattr(gw, "REG", {"teams": {}})
    monkeypatch.setattr(gw, "MODELS", {})
    monkeypatch.setattr(gw, "BACKENDS", {})
    from fastapi.testclient import TestClient
    c = TestClient(gw.app)
    r = c.post("/GP/v1/chat/completions", json={"model": "GP/ghost", "messages": []})
    assert r.status_code == 404
    assert "GP 模型不存在" in r.json()["error"]["message"]


def test_main_surface_unaffected_by_gp(monkeypatch):
    monkeypatch.setattr(gw, "REG", {"teams": {}})
    monkeypatch.setattr(gw, "MODELS", {M1: {"backend": "online"}})
    monkeypatch.setattr(gw, "BACKENDS", {})
    monkeypatch.setattr(gw, "_post_json_with_retry", _fake_post)
    SEEN.clear()
    from fastapi.testclient import TestClient
    c = TestClient(gw.app)
    r = c.post("/v1/chat/completions", json={"model": M1, "messages": []})
    assert r.status_code == 200
    assert SEEN and SEEN[0][0] == M1  # 非 GP 请求原样走整体解析


def test_gp_other_dialect_entrypoints(monkeypatch):
    monkeypatch.setattr(gw, "REG", {"teams": {CANON: {"kind": "gp", "members": [
        {"ref": f"model:{M1}"}, {"ref": f"model:{M2}"}]}},
        "models": {M1: {"ctx": 32768}, M2: {"ctx": 65536}}})
    monkeypatch.setattr(gw, "MODELS", {M1: {"backend": "online"}, M2: {"backend": "online"}})
    monkeypatch.setattr(gw, "BACKENDS", {})
    monkeypatch.setattr(gw, "route", _fake_route)
    monkeypatch.setattr(gw, "_post_json_with_retry", _fake_post)
    from fastapi.testclient import TestClient
    c = TestClient(gw.app)
    # /v1/messages（anthropic 方言）
    r = c.post("/GP/v1/messages", json={"model": CANON, "max_tokens": 8, "messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 200, r.text
    # /v1beta/models 列表（GP 面 canonical 卡，无成员名）
    r2 = c.get("/GP/v1beta/models")
    assert r2.status_code == 200
    blob = r2.text
    assert CANON in blob and M1 not in blob and M2 not in blob
    # /v1beta 生成入口
    r3 = c.post(f"/GP/v1beta/models/{CANON}:generateContent", json={})
    assert r3.status_code == 200, r3.text
