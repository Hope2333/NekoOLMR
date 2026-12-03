"""遥测块存储与历史查询端点。"""
from __future__ import annotations

import json
import time

import pytest

import gateway.telemetry as telemetry


@pytest.fixture()
def store(tmp_path):
    return telemetry.BlockStore(str(tmp_path), "raw", block_bytes=1024, keep_s=3600,
                                max_bytes=4096)


def test_block_rotates_at_size_limit(store):
    now = time.time()
    for i in range(120):
        store.append({"ts": now, "i": i, "pad": "x" * 40}, now=now)
    store.flush()
    blocks = store.blocks()
    assert len(blocks) >= 2, "超过块大小应滚动新块"
    for _, path, size in blocks[:-1]:
        assert size <= 1024 + 200  # 单块不显著超出上限


def test_iter_rows_filters_time_range(store):
    base = 1_700_000_000.0
    store.append({"ts": base + 1, "v": 1}, now=base)
    store.append({"ts": base + 100, "v": 2}, now=base)
    store.append({"ts": base + 500, "v": 3}, now=base)
    store.flush()
    got = [r["v"] for r in store.iter_rows(base + 50, base + 200)]
    assert got == [2]


def test_prune_by_age_and_size(tmp_path):
    now = 1_700_000_000.0
    old = telemetry.BlockStore(str(tmp_path), "raw", block_bytes=512, keep_s=10,
                               max_bytes=10_000)
    for i in range(20):  # 写满一块，确保滚动出“旧块”
        old.append({"ts": now - 1000, "i": i, "pad": "x" * 40}, now=now - 1000)
    old.flush()
    old.append({"ts": now}, now=now)
    old.flush()
    old.close()  # 关闭后当前块也可被裁剪
    removed = old.prune(now)
    assert removed["removed"] >= 1
    assert all(start >= now - 10 for start, _, _ in old.blocks())

    small = telemetry.BlockStore(str(tmp_path), "rollup", block_bytes=256, keep_s=10_000,
                                 max_bytes=600)
    for i in range(20):
        small.append({"ts": now + i}, now=now + i)
    small.flush()
    st = small.prune(now + 30)
    assert st["bytes"] <= 600 or st["blocks"] == 1


def test_stats_shape(store):
    store.append({"ts": time.time()}, now=time.time())
    store.flush()
    st = store.stats()
    assert st["blocks"] >= 1 and st["bytes"] > 0
    assert st["oldest"] is not None and st["newest"] is not None


def test_history_endpoint_reads_blocks(tmp_path, monkeypatch):
    import asyncio
    import gateway.gateway as gw

    raw = telemetry.BlockStore(str(tmp_path), "raw", block_bytes=1 << 20)
    base = time.time() - 600
    for i in range(5):
        raw.append({"ts": base + i * 60, "status": 200, "ms": 100 + i,
                    "tokens_in": 1, "tokens_out": 1, "tokens_cached": 0,
                    "tokens_prompt": 1}, now=base)
    raw.flush()
    monkeypatch.setattr(gw, "TELEM_RAW", raw)
    monkeypatch.setattr(gw, "TELEM_ROLL", telemetry.BlockStore(str(tmp_path), "rollup"))
    res = asyncio.run(gw.ui_metrics_history(since=base - 10, until=base + 400,
                                            kind="raw", bucket=60))
    assert res["kind"] == "raw" and res["n"] >= 4
    assert all("p95_ms" in row for row in res["series"])
    assert "stats" in res and "raw" in res["stats"]
