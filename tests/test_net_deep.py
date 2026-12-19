"""网络层深度能力（探测/分组/订阅/绑定/日志/动作）单元测试。

不拉起真实 mihomo：NetLayer 的进程态与 EC 客户端全部注入 fake。
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from gateway import netctl as nc
from net import store


def make_layer(tmp_path: Path) -> nc.NetLayer:
    layer = nc.NetLayer(disabled=False)
    layer._state_dir = tmp_path
    layer._run_dir = tmp_path / "run"
    layer._run_dir.mkdir(parents=True, exist_ok=True)
    layer._config_path = tmp_path / "config.yaml"
    layer._state_path = tmp_path / "run" / "state.json"
    layer._mihomo_yaml = tmp_path / "run" / "mihomo.yaml"
    return layer


def test_groups_lists_selectors_and_current(tmp_path: Path) -> None:
    layer = make_layer(tmp_path)
    layer._available = True
    layer.nodes = lambda: {  # type: ignore[assignment]
        "proxies": {
            "G": {"type": "Selector", "now": "n1", "all": ["n1", "n2"]},
            "T": {"type": "URLTest", "now": "n2", "all": ["n1", "n2"]},
            "n1": {"type": "Shadowsocks"},
        }
    }
    rows = layer.groups()["groups"]
    assert [r["name"] for r in rows] == ["G", "T"]
    assert rows[0]["now"] == "n1" and rows[0]["options"] == ["n1", "n2"]


def test_probe_marks_ok_and_error(tmp_path: Path) -> None:
    layer = make_layer(tmp_path)
    layer._available = True
    layer.nodes = lambda: {"proxies": {"ok-node": {}, "bad-node": {}}}  # type: ignore[assignment]

    class FakeClient:
        def get(self, path: str) -> dict[str, Any]:
            if "ok-node" in path:
                return {"delay": 88}
            raise RuntimeError("boom")

    layer._client = lambda: FakeClient()  # type: ignore[assignment]
    res = asyncio.run(layer.probe())
    assert res["ok"] is True and res["count"] == 2
    assert res["results"]["ok-node"] == {"ok": True, "ms": 88}
    assert res["results"]["bad-node"]["ok"] is False
    assert "RuntimeError" in res["results"]["bad-node"]["error"]


def test_bindings_ports_follow_sorted_names(tmp_path: Path) -> None:
    layer = make_layer(tmp_path)
    cfg = store.load_config(layer._config_path)
    cfg["bindings"]["alt"] = {"node": ""}
    store.save_config(cfg, layer._config_path)
    rows = layer.bindings()["bindings"]
    assert [r["name"] for r in rows] == ["alt", "muse"]
    assert [r["port"] for r in rows] == [7891, 7892]


def test_set_binding_persists_node(tmp_path: Path) -> None:
    layer = make_layer(tmp_path)
    store.save_config(store.load_config(layer._config_path), layer._config_path)
    layer._available = False
    out = layer.set_binding("muse", "node-x")
    assert out["ok"] is True
    assert store.load_config(layer._config_path)["bindings"]["muse"]["node"] == "node-x"


def test_logs_tail(tmp_path: Path) -> None:
    layer = make_layer(tmp_path)
    log = tmp_path / "logs" / "mihomo.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("\n".join(f"line-{i}" for i in range(1, 6)), encoding="utf-8")
    out = layer.logs(tail=2)
    assert out["lines"] == ["line-4", "line-5"]
    assert out["size"] > 0


def test_subscriptions_view_sources_and_history(tmp_path: Path) -> None:
    layer = make_layer(tmp_path)
    net_json = tmp_path / "net.json"
    net_json.write_text(json.dumps({
        "subscription_sources": [{"id": "s1", "kind": "file", "path": "/x"}],
        "refresh": {"interval_s": 900},
    }), encoding="utf-8")
    layer._net_config_path = lambda: net_json  # type: ignore[assignment]
    (tmp_path / "run" / "subscription-history.jsonl").write_text(
        '{"source":"s1","total":3}\n{"source":"s1","total":4}\n', encoding="utf-8")
    out = layer.subscriptions_view()
    assert out["sources"][0]["id"] == "s1"
    assert out["interval_s"] == 900
    assert [h["total"] for h in out["history"]] == [3, 4]


def test_refresh_subscriptions_filters_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    layer = make_layer(tmp_path)
    store.save_state(store.new_state(), layer._state_path)
    layer._net_config = lambda: {  # type: ignore[assignment]
        "subscription_sources": [{"id": "a"}, {"id": "b"}],
    }
    seen: dict[str, Any] = {}

    async def fake_refresh(cfg, **kw):  # type: ignore[no-untyped-def]
        seen["ids"] = [s["id"] for s in cfg["subscription_sources"]]
        seen["state"] = kw.get("state") is not None
        return {"ok": True, "source": "a", "total": 1, "alive": 1}

    monkeypatch.setattr("net.subscriptions.refresh_subscriptions", fake_refresh)
    out = asyncio.run(layer.refresh_subscriptions_now("a"))
    assert out["ok"] is True and out["source"] == "a"
    assert seen["ids"] == ["a"] and seen["state"] is True


def test_action_rejects_unknown_op(tmp_path: Path) -> None:
    layer = make_layer(tmp_path)
    out = asyncio.run(layer.action("bogus"))
    assert out["ok"] is False and "unknown action" in out["error"]

def test_refresh_subscriptions_now_writes_back_restarted_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round4 P0-1：回退重启后的新句柄必须写回 NetLayer._handle。"""
    layer = make_layer(tmp_path)
    store.save_state(store.new_state(), layer._state_path)
    layer._net_config = lambda: {"subscription_sources": [{"id": "a"}]}  # type: ignore[assignment]
    old_handle = object()
    new_handle = object()
    layer._handle = old_handle  # type: ignore[assignment]
    seen: dict[str, Any] = {}

    async def fake_refresh(cfg, **kw):  # type: ignore[no-untyped-def]
        seen["process_handle"] = kw.get("process_handle")
        seen["on_restart"] = kw.get("on_restart")
        kw["on_restart"](new_handle)
        return {"ok": False, "error": "x（已回退重启）", "restarted": True}

    monkeypatch.setattr("net.subscriptions.refresh_subscriptions", fake_refresh)
    out = asyncio.run(layer.refresh_subscriptions_now("a"))
    assert seen["process_handle"] is old_handle
    assert callable(seen["on_restart"])
    assert layer._handle is new_handle
    assert layer.available is True
    assert out["restarted"] is True
