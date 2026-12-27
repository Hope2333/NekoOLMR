"""遥测 rollup 历史块：时间分割 / 永久保留 / xz -9 压制 + 设置暴露。"""
from __future__ import annotations

import asyncio
import os

import pytest
from fastapi.testclient import TestClient

import gateway.telemetry as telemetry


def test_time_split_rotates_blocks(tmp_path):
    st = telemetry.BlockStore(str(tmp_path), "rollup", block_bytes=1 << 20, split_s=100)
    base = 1_700_000_000.0
    st.append({"ts": base, "i": 0}, now=base)
    st.append({"ts": base + 50, "i": 1}, now=base + 50)
    assert len(st.blocks()) == 1, "同一分割周期内不滚动"
    st.append({"ts": base + 150, "i": 2}, now=base + 150)
    st.close()
    assert len(st.blocks()) == 2, "跨分割周期应滚动出独立文件"
    got = [r["i"] for r in st.iter_rows(base - 1, base + 200)]
    assert got == [0, 1, 2]


def test_permanent_retention_never_prunes(tmp_path):
    st = telemetry.BlockStore(str(tmp_path), "rollup", block_bytes=256,
                              keep_s=0, max_bytes=256)
    base = 1_700_000_000.0
    for i in range(20):
        st.append({"ts": base + i, "pad": "x" * 50}, now=base + i)
    st.close()
    before = st.blocks()
    assert len(before) >= 2
    res = st.prune(now=base + 10 ** 8)
    assert res.get("permanent") is True
    assert res["removed"] == 0
    assert len(st.blocks()) == len(before), "永久保留：不按时间/容量删除"


def test_xz_compress_seals_and_reads_back(tmp_path):
    st = telemetry.BlockStore(str(tmp_path), "rollup", block_bytes=1 << 20,
                              keep_s=10000, xz_after_s=10)
    base = 1_700_000_000.0
    for i in range(3):
        st.append({"ts": base + i, "i": i}, now=base)
    st.close()
    res = st.compress(now=base + 100)
    assert res["compressed"] == 1
    files = os.listdir(tmp_path)
    assert any(f.endswith(".jsonl.xz") for f in files)
    assert not any(f.endswith(".jsonl") for f in files)
    rows = list(st.iter_rows(base - 1, base + 10))
    assert [r["i"] for r in rows] == [0, 1, 2], "压制的 .xz 块仍可透明读取"
    assert st.stats()["compressed"] == 1
    assert st.stats()["xz_after_s"] == 10.0


def test_compress_skips_current_and_disabled(tmp_path):
    base = 1_700_000_000.0
    # xz_after_s = 0 → 关闭压制
    off = telemetry.BlockStore(str(tmp_path / "off"), "rollup", xz_after_s=0)
    off.append({"ts": base, "i": 0}, now=base)
    off.close()
    assert off.compress(now=base + 99999)["compressed"] == 0
    # 当前正在写的块不压制
    cur = telemetry.BlockStore(str(tmp_path / "cur"), "rollup", xz_after_s=1)
    cur.append({"ts": base, "i": 0}, now=base)
    cur.flush()
    assert cur.compress(now=base + 100)["compressed"] == 0
    assert any(f.endswith(".jsonl") for f in os.listdir(tmp_path / "cur"))
    cur.close()


def test_rollup_settings_exposed_and_applied(tmp_path, monkeypatch):
    import gateway.gateway as gw

    spec = {i["key"]: i for i in gw._SETTINGS_SPEC}
    assert spec["rollup_keep_s"]["min"] == 0, "0 = 永久保存"
    for key in ("rollup_split_s", "rollup_xz_after_s"):
        assert key in spec and spec[key]["group"] == "telemetry"
        assert key in gw._telemetry.DEFAULTS

    reg = {"providers": {}, "idle_seconds": 300}
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "_registry_save", lambda: "backup-test")
    monkeypatch.setattr(gw, "_telemetry_flush", lambda force=False: None)
    monkeypatch.setattr(gw, "TELEM_RAW", telemetry.BlockStore(str(tmp_path / "r"), "raw"))
    monkeypatch.setattr(gw, "TELEM_ROLL", telemetry.BlockStore(str(tmp_path / "c"), "rollup"))

    view = asyncio.run(gw.ui_settings_view())
    tel = [g for g in view["groups"] if g["id"] == "telemetry"]
    assert tel, "设置页应暴露 telemetry 分组"
    keys = {i["key"] for i in tel[0]["items"]}
    assert {"rollup_keep_s", "rollup_split_s", "rollup_xz_after_s"} <= keys

    c = TestClient(gw.app)
    r = c.post("/api/ui/settings", json={"changes": {
        "rollup_keep_s": 0, "rollup_split_s": 3600, "rollup_xz_after_s": 0}})
    assert r.status_code == 200, r.text
    assert gw.TELEM_ROLL.keep_s == 0.0
    assert gw.TELEM_ROLL.split_s == 3600.0
    assert gw.TELEM_ROLL.xz_after_s == 0.0
