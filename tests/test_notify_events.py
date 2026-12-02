"""Task 8：弹性事件入库——事件形状 / ring 上限 / 筛选字段。"""

from __future__ import annotations

import json
from pathlib import Path

import gateway.gateway as gw
from gateway.notify import NotifyStore, RING_SIZE


def test_emit_elastic_event_shape(tmp_path, monkeypatch):
    """_emit_elastic 把事件 kind/severity/结构化详情写进通知。"""
    store = NotifyStore(str(tmp_path / "ntf.jsonl"))
    monkeypatch.setattr(gw, "NOTIFY_STORE", store)
    gw._emit_elastic("retry_exhausted", "warn", "sensenova", "deepseek-flash",
                     {"class": "rate_limit", "attempts": 3, "reason": "chain_cap"})
    items = store.list()
    assert len(items) == 1
    it = items[0]
    assert it["kind"] == "retry_exhausted"
    assert it["severity"] == "warn"
    assert it["provider"] == "sensenova"
    assert "attempts=3" in it["message"]
    assert "class=rate_limit" in it["message"]
    assert it["read"] is False


def test_ring_cap(tmp_path):
    """ring 溢出只保留最新 RING_SIZE 条。"""
    store = NotifyStore(str(tmp_path / "ntf.jsonl"))
    for i in range(RING_SIZE + 25):
        store.emit("ev", "info", "p", "m", f"n={i}")
    items = store.list(limit=RING_SIZE + 10)
    assert len(items) == RING_SIZE
    # 最新在前
    assert "n=%d" % (RING_SIZE + 24) in items[0]["message"]
    # 最旧的已丢弃
    assert all("n=0" not in i["message"] for i in items)


def test_filter_fields_and_persistence(tmp_path):
    """不同 event kind 落盘后可按 kind 字段筛选（通知中心筛选依据）。"""
    store = NotifyStore(str(tmp_path / "ntf.jsonl"))
    for kind in ["budget_exhausted", "hedge_win", "cooldown", "retry_exhausted", "auth_fail"]:
        store.emit(kind, "warn", "p", "m", "detail=1")
    all_items = store.list(limit=50)
    kinds = {i["kind"] for i in all_items}
    assert kinds == {"budget_exhausted", "hedge_win", "cooldown", "retry_exhausted", "auth_fail"}
    # 落盘文件合法 JSONL
    lines = [json.loads(l) for l in (tmp_path / "ntf.jsonl").read_text().splitlines() if l.strip()]
    assert len(lines) == 5


def test_legacy_hedge_win_entries_dropped_on_load(tmp_path):
    """历史 hedge_win（每次对冲胜利一条）在加载时丢弃，避免挤满 ring。"""
    p = tmp_path / "ntf.jsonl"
    rows = [
        {"id": f"h{i}", "kind": "hedge_win", "severity": "info",
         "provider": "p", "model": "m", "message": "waves=1", "read": False}
        for i in range(3)
    ]
    rows.append({"id": "c1", "kind": "cooldown", "severity": "warn",
                 "provider": "p", "model": "m", "message": "429", "read": False})
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    store = NotifyStore(str(p))
    items = store.list(limit=10)
    assert [i["kind"] for i in items] == ["cooldown"]
