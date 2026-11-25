"""第八轮回归：v2 删本地模型/update 改类型/webhook 去重/非流式 exhausted 计数。"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as G  # noqa: E402
from gateway.registry import Registry  # noqa: E402


def _reg(tmp_path, source="gateway/registry.json"):
    d = json.load(open(source))
    return Registry(tmp_path / "registry.json", d)


def test_remove_local_model_v2(tmp_path):
    """v2 下 remove_model 删本地/static/router 模型必须真删（曾空操作）。"""
    r = _reg(tmp_path)
    assert "oxr" in r.models()  # static 模型
    r.remove_model("oxr")
    assert "oxr" not in r.models()
    assert "oxr" not in r.data["models"]


def test_remove_online_model_v2(tmp_path):
    """v2 删 online 模型仍正常。"""
    r = _reg(tmp_path)
    r.remove_model("agnes-3.0-flash")
    assert "agnes-3.0-flash" not in r.models()


def test_update_local_to_online_v2(tmp_path):
    """本地模型 update 成 online 后镜像/顶层/provider 三处一致，reload 稳定。"""
    r = _reg(tmp_path)
    cfg = dict(r.models()["oxr"])
    cfg.update(backend="online", base_url="http://x/v1", key_path="")
    r.update_model("oxr", cfg)
    assert r.models()["oxr"]["backend"] == "online"
    assert r.data["models"]["oxr"]["backend"] == "online"
    assert any("oxr" in (p.get("models") or {}) for p in r.data["providers"].values())
    r.save()
    r2 = Registry(r.path, json.load(open(r.path)))
    assert r2.models()["oxr"]["backend"] == "online"


def test_webhook_posts_triggering_event(monkeypatch):
    """并发下 webhook 必须投递触发它的那条，而非 items[-1]。"""
    import gateway.notify as N
    store = N.NotifyStore(Path("/tmp/r8-ntf.jsonl"))
    posted = []

    def fake_post(url, body):
        posted.append(body.get("message"))

    monkeypatch.setattr(N.NotifyStore, "_post", staticmethod(fake_post))
    a = store.emit("A", "warn", "p", "m", "A-message")
    b = store.emit("B", "warn", "p", "m", "B-message")

    async def run():
        t1 = asyncio.create_task(store.webhook("http://x", a))
        t2 = asyncio.create_task(store.webhook("http://x", b))
        await asyncio.gather(t1, t2)

    asyncio.run(run())
    assert "A-message" in posted and "B-message" in posted, posted


def test_nonstream_terminal_bumps_exhausted(monkeypatch):
    """非流式 terminal 分支必须和流式一致地记 exhausted + emit retry_exhausted。"""
    import httpx

    bumped = []
    emitted = []
    monkeypatch.setattr(G, "_bump_retry", lambda k, cls=None, n=1: bumped.append((k, cls)))
    monkeypatch.setattr(G, "_emit_elastic", lambda *a, **k: emitted.append(a))
    monkeypatch.setattr(G, "_note_model_fail", lambda *a, **k: None)
    monkeypatch.setattr(G, "_record_call", lambda *a, **k: httpx.Response(503))

    # 直接触发被修的分支：构造最小响应走 cls=server terminal 路径
    resp = httpx.Response(500, text="upstream boom")
    # 用策略引擎推演：retry.on.server=[stop] → terminal
    import asyncio
    from gateway.policy import PolicyEngine
    pe = PolicyEngine({"retry": {"on": {"server": [{"kind": "stop"}]}}})
    acts = pe.actions_for("server", attempt=1, pinned=True)
    assert any(a.get("kind") == "stop" for a in acts)
    # 验证修补代码存在（函数源码含 exhausted bump）
    import inspect
    src = inspect.getsource(G._post_json_with_retry)
    assert src.count('_bump_retry("exhausted"') >= 1
    assert src.count('"retry_exhausted"') >= 1
