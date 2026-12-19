#!/usr/bin/env python3
"""multi-tool 六模态设置 schema：读取、热应用+持久化、越界/枚举非法拒绝（plan D1/D2/P1）。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw

MT_GROUPS = {"mt_img", "mt_video", "mt_gen", "mt_net"}
MT_KEYS = (
    "img_mode", "img_format", "img_container", "img_encoder", "img_size_mode",
    "img_bitrate_kbps", "img_ratio_pct", "img_original_max_mib", "img_max_side",
    "vid_fps", "vid_frames", "vid_container", "vid_encoder", "vid_size_mode",
    "vid_bitrate_kbps", "vid_ratio_pct", "vid_source_max_mib", "vid_process_timeout_s",
    "gen_img_size", "gen_img_n", "gen_img_model", "gen_edit_model",
    "gen_vid_duration", "gen_vid_fps", "gen_vid_resolution", "net_proxy_mode",
)


@pytest.fixture()
def client(monkeypatch):
    reg = {
        "providers": {},
        "idle_seconds": 300,
        "image_models": {
            "agnes-image-2.5-flash": {"kind": "image"},
            "sensenova-u1.5-lite": {"kind": "image"},
        },
    }
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "_registry_save", lambda: "backup-test")
    for name, val in (
        ("METRICS_MAX", 4000), ("METRICS_FLUSH_MIN_S", 30.0),
        ("SESSION_SEEN_TTL", 1800.0), ("TEAM_PROBE_COOLDOWN", 300.0),
        ("MODEL_HIDE_AFTER", 3), ("MODEL_HIDE_TTL_S", 600.0),
        ("T1_RESERVE_MIB", 384), ("IDLE", 300.0),
    ):
        monkeypatch.setattr(gw, name, val)
    return TestClient(gw.app), reg


def _items(data):
    return {i["key"]: i for g in data["groups"] for i in g["items"]}


def test_groups_and_keys_present(client):
    c, _ = client
    r = c.get("/api/ui/settings")
    assert r.status_code == 200
    data = r.json()
    assert MT_GROUPS <= {g["id"] for g in data["groups"]}
    items = _items(data)
    for key in MT_KEYS:
        assert key in items, key
    # P1：枚举项必须是 select + options，禁止自由文本
    for key in ("img_mode", "img_format", "vid_container", "vid_encoder", "gen_vid_resolution", "net_proxy_mode"):
        assert items[key]["type"] == "select" and items[key]["options"], key
    assert items["img_original_max_mib"]["type"] == "int"
    assert (items["img_original_max_mib"]["min"], items["img_original_max_mib"]["max"]) == (4, 64)
    assert items["img_original_max_mib"]["value"] == 20
    assert items["gen_edit_model"]["type"] == "model"
    assert set(items["gen_edit_model"]["options"]) == {"inherit", "agnes-image-2.5-flash", "sensenova-u1.5-lite"}


def test_defaults_when_unset(client):
    c, _ = client
    vals = c.get("/api/ui/settings").json()["values"]
    assert vals["img_mode"] == "compressed"
    assert vals["img_original_max_mib"] == 20
    assert vals["vid_source_max_mib"] == 256
    assert vals["gen_edit_model"] == "inherit"
    assert vals["net_proxy_mode"] == "inherit"


def test_apply_persists_and_returns_values(client):
    c, reg = client
    r = c.post("/api/ui/settings", json={"changes": {
        "img_mode": "original", "img_format": "WEBP", "img_original_max_mib": 32,
        "vid_encoder": "h265", "gen_edit_model": "sensenova-u1.5-lite", "net_proxy_mode": "always",
    }})
    assert r.status_code == 200, r.text
    assert reg["settings"]["img_mode"] == "original"
    assert reg["settings"]["img_original_max_mib"] == 32
    assert reg["settings"]["gen_edit_model"] == "sensenova-u1.5-lite"
    vals = r.json()["values"]
    assert vals["img_mode"] == "original" and vals["net_proxy_mode"] == "always"


def test_apply_does_not_touch_existing_keys(client):
    c, reg = client
    r = c.post("/api/ui/settings", json={"changes": {"metrics_max": 5000, "img_ratio_pct": 60}})
    assert r.status_code == 200, r.text
    assert gw.METRICS_MAX == 5000
    assert reg["settings"]["img_ratio_pct"] == 60


def test_reject_out_of_range_and_bad_enum(client):
    c, reg = client
    assert c.post("/api/ui/settings", json={"changes": {"img_original_max_mib": 2}}).status_code == 400
    assert c.post("/api/ui/settings", json={"changes": {"img_original_max_mib": 65}}).status_code == 400
    assert c.post("/api/ui/settings", json={"changes": {"vid_process_timeout_s": 5}}).status_code == 400
    assert c.post("/api/ui/settings", json={"changes": {"img_format": "GIF"}}).status_code == 400
    assert c.post("/api/ui/settings", json={"changes": {"vid_container": "avi"}}).status_code == 400
    assert c.post("/api/ui/settings", json={"changes": {"gen_edit_model": "no-such-model"}}).status_code == 400
    assert reg.get("settings") is None


def test_persisted_mt_settings_applied_on_startup(client):
    c, reg = client
    reg["settings"] = {"img_mode": "original", "vid_encoder": "av1", "gen_vid_resolution": "1080p"}
    gw._apply_persisted_settings()
    vals = c.get("/api/ui/settings").json()["values"]
    assert vals["img_mode"] == "original"
    assert vals["vid_encoder"] == "av1"
    assert vals["gen_vid_resolution"] == "1080p"
