"""第十二轮回归：流式 usage 记账 / notify 截断 / net 边界 / 模态策略链。"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as G  # noqa: E402
from gateway.notify import NotifyStore  # noqa: E402


def test_notify_truncated_line_keeps_history():
    """单行截断不应清空全部历史（旧实现 return []）。"""
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "n.jsonl")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"id": "a", "kind": "x", "ts": "t", "severity": "info",
                                 "provider": "p", "model": "m", "message": "ok"}) + "\n")
            fh.write('{"id":"b"')  # 截断行
        s = NotifyStore(p)
        items = s.list()
        assert len(items) == 1 and items[0]["id"] == "a"


def test_subscriptions_priority_mixed_types():
    """priority 混合 int/str 不应 TypeError，按数值升序。"""
    from net.subscriptions import _priority_key  # type: ignore
    for m in ({"priority": 2}, {"priority": "1"}, {"priority": None}, {}):
        v = _priority_key(m)
        assert isinstance(v, float)
    assert sorted([{"priority": 2}, {"priority": "1"}], key=_priority_key)[0]["priority"] == "1"


def test_subscriptions_manual_wins_dedup():
    """同 server:port 时 manual 覆盖订阅条目（无论顺序）。"""
    from net.subscriptions import MANUAL, _entry_coarse, merge_nodes  # type: ignore
    try:
        from net.subscriptions import _node_entry  # type: ignore
    except ImportError:
        pytest.skip("no _node_entry")
    proxy = {"type": "http", "server": "1.2.3.4", "port": 8080, "name": "x"}
    nodes = [
        _node_entry(proxy, "s1"),
        {**_node_entry(proxy, MANUAL)},
    ]
    merged = merge_nodes(nodes, {"s1": [proxy]})
    manual_like = [n for n in merged if n.get("source") == MANUAL]
    assert manual_like, merged


def test_supervisor_counters_only_restart_and_force():
    from net.supervisor import COUNTERS, _record_action  # type: ignore
    before = dict(COUNTERS)
    _record_action("restart_failed")
    _record_action("gave_up")
    assert COUNTERS.get("net_force_refresh", 0) == before.get("net_force_refresh", 0)
    _record_action("restart")
    assert COUNTERS.get("net_restarts", 0) == before.get("net_restarts", 0) + 1


def test_modal_non_object_json_400():
    from fastapi.testclient import TestClient
    c = TestClient(G.app)
    for path in ("/v1/images/generations", "/v1/images/edits", "/v1/videos"):
        r = c.post(path, content=b"[]", headers={"Content-Type": "application/json"})
        assert r.status_code == 400, (path, r.status_code, r.text)
        assert "JSON" in r.json()["error"]["message"]


def test_anthropic_stream_records_usage(monkeypatch):
    """Anthropic 流式结束时必须 _record_call 一次。"""
    import httpx

    calls = []

    def fake_record(name, upstream, response, t0, requested=None):
        calls.append((name, upstream, response))
        return response

    monkeypatch.setattr(G, "_record_call", fake_record)

    sse = '\n'.join([
        'data: {"choices":[{"delta":{"content":"hi"}}]}',
        'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"completion_tokens":7}}',
        "data: [DONE]",
        "",
    ])

    async def lines():
        for ln in sse.split("\n"):
            yield ln

    resp = httpx.Response(200, content=b"")
    resp.aiter_lines = lambda: lines()  # type: ignore
    resp._neko = {"backend": "be", "upstream": "up", "t0": 1.0}
    client = type("C", (), {"aclose": staticmethod(lambda: asyncio.sleep(0))})()

    async def run():
        out = []
        async for ev in G._anthropic_stream(resp, client, "be", "alias-model"):
            out.append(ev)
        return out

    out = asyncio.run(run())
    blob = b"".join(out).decode()
    assert '"model": "alias-model"' in blob
    assert calls, "流式未记账"


def test_anthropic_model_alias_nonstream(monkeypatch):
    """非流式返回的 model 应为请求别名而非内部 backend 名。"""
    import httpx

    async def fake_post(path, payload, sid, model, ctx_hint):
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 2},
        })

    async def fake_route(model, ctx_hint=0, sid=None, exclude=None, **kw):
        return "internal-be", "upstream-model", sid

    monkeypatch.setattr(G, "_post_json_with_retry", fake_post)
    monkeypatch.setattr(G, "route", fake_route)
    monkeypatch.setattr(G, "_gp_translate", lambda m, c: (None, None))

    from fastapi.testclient import TestClient
    c = TestClient(G.app)
    r = c.post("/v1/messages", json={"model": "my-alias", "max_tokens": 8,
                                     "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200, r.text
    assert r.json()["model"] == "my-alias"
