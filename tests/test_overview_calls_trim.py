"""总览/指标载荷瘦身：metrics24h.calls 白名单 + 条数上限，聚合字段仍覆盖窗口全量。"""

from __future__ import annotations

import asyncio
import time

import gateway.gateway as gw

FIELDS = {"ts", "status", "ms", "model", "backend"}


def _mk_rows(n: int, now: float) -> list[dict]:
    rows = []
    for i in range(n):
        st = 200 if i % 10 else (429 if i % 20 else 500)
        rows.append({
            "ts": now - (n - i) * 0.1,
            "backend": "be-a" if i % 2 else "be-b",
            "model": "model-x",
            "requested": "model-x",
            "status": st,
            "ms": 10.0 + (i % 50),
            "online": False,
            "tokens_in": 7,
            "tokens_out": 3,
            "tokens_cached": 2,
            "tokens_prompt": 9,
            "tokens_cache_write": 0,
            "tokens_reasoning": 0,
        })
    return rows


def _fake_overview(monkeypatch, n: int = 4000):
    now = time.time()
    rows = _mk_rows(n, now)
    monkeypatch.setattr(gw, "METRICS", rows)
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    monkeypatch.setattr(gw, "SESSION_AFFINITY", {})
    gw._OVERVIEW_CACHE["ts"] = -1e9
    gw._OVERVIEW_CACHE["key"] = None

    async def _fake_probes():
        return {"local": [], "online": []}

    monkeypatch.setattr(gw, "_probe_all", _fake_probes)
    monkeypatch.setattr(gw, "_gpu_snapshot", lambda: {"available": False})
    monkeypatch.setattr(gw, "_running_local_count", lambda: 0)
    return rows


def test_overview_calls_trimmed_whitelist_and_capped(monkeypatch):
    rows = _fake_overview(monkeypatch, 4000)
    payload = asyncio.run(gw.ui_overview())
    m24 = payload["metrics24h"]
    calls = m24["calls"]

    assert len(calls) == gw._CALLS_LIMIT == 100  # 上限：raw 总响应 <60KB
    for c in calls:
        assert set(c.keys()) == FIELDS  # 严格白名单（无 tokens/online/requested）
        assert {"ts", "status", "ms", "model", "backend"} <= set(c.keys())  # 前端必需字段
    ts = [c["ts"] for c in calls]
    assert ts == sorted(ts)  # 保持时间升序（sparkBuckets / calls[-1].ts 依赖）
    assert ts[-1] == rows[-1]["ts"]  # 只保留最近 N 条
    assert ts[0] == rows[-100]["ts"]

    meta = m24["calls_meta"]
    assert meta["schema"] == "trimmed-v1"
    assert meta["fields"] == list(gw._CALLS_FIELDS)
    assert meta["limit"] == 100 and meta["returned"] == 100 and meta["truncated"] is True

    # 顶层形状不变，聚合覆盖窗口全量（不因 calls 裁剪失真）
    for k in ("summary", "rollup", "cost", "cache", "sessions", "retry", "usage"):
        assert k in m24
    assert m24["summary"]["total"] == 4000
    assert sum(u["calls"] for u in m24["usage"]) == 4000
    assert m24["cache"]["prompt_tokens"] == 4000 * 9

    # 原 METRICS 未被 costing 伪行/裁剪污染或就地修改
    assert len(gw.METRICS) == 4000
    assert "tokens_in" in gw.METRICS[-1]
    assert all(c.get("ts") is not None for c in calls)


def test_overview_calls_under_limit_keeps_all_fields_whitelisted(monkeypatch):
    _fake_overview(monkeypatch, 3)
    payload = asyncio.run(gw.ui_overview())
    calls = payload["metrics24h"]["calls"]
    assert len(calls) == 3
    assert payload["metrics24h"]["calls_meta"]["truncated"] is False
    assert all(set(c.keys()) == FIELDS for c in calls)


def test_metrics_endpoint_also_trimmed(monkeypatch):
    _fake_overview(monkeypatch, 800)
    d = gw._metrics_agg(3600)
    assert len(d["calls"]) == 100
    assert d["calls_meta"]["truncated"] is True
    assert d["summary"]["total"] == 800
    assert all(set(c.keys()) == FIELDS for c in d["calls"])
