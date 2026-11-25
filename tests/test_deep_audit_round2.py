"""第二轮深度审查防回归：registry FROZEN re-split / bluegraph 坐标 / cooldown cap。"""
import json
import os
import tempfile

import pytest

from gateway import registry as R
from gateway import bluegraph as BG
from gateway import gateway as G


def test_frozen_field_direct_mirror_edit_survives_reload():
    """直改镜像里的 FROZEN 字段不应写回子条目，否则 save→load 崩溃。"""
    d = tempfile.mkdtemp()
    p = os.path.join(d, "reg.json")
    data = {"version": 1, "default": "m1",
            "models": {"m1": {"backend": "online", "base_url": "https://new/v1", "key_path": "k"}},
            "providers": {"p1": {"id": "p1", "base_url": "https://orig/v1", "key_path": "k", "models": {"m1": {}}}}}
    json.dump(data, open(p, "w"))
    r = R.load(p)
    r.save()
    r2 = R.load(p)  # 不应抛 ValueError
    child = r2.data["providers"]["p1"]["models"]["m1"]
    assert "base_url" not in child or child["base_url"] == "https://orig/v1"


def test_validate_graph_bad_xy_returns_error():
    g, err = BG.validate_graph({"nodes": [{"id": "t1", "type": "trigger", "x": "abc", "props": {}}], "edges": []})
    assert g is None and err and "坐标" in err


def test_validate_graph_good_xy_ok():
    g, err = BG.validate_graph({"nodes": [{"id": "t1", "type": "trigger", "x": 10, "y": 20, "props": {}}], "edges": []})
    assert g is not None and err == ""


def test_gemini_error_status_mapping():
    for status, expect in [(429, "RESOURCE_EXHAUSTED"), (503, "UNAVAILABLE"), (404, "NOT_FOUND"), (400, "INVALID_ARGUMENT")]:
        assert G.error_payload("gemini", "msg", status)["error"]["status"] == expect


def test_cooldown_cap_provider_level(monkeypatch):
    """provider/model 级 cooldown_cap_s 应被 _record_cooldown 采用（不再只看全局）。"""
    from types import SimpleNamespace
    monkeypatch.setattr(G, "REG", {"policy_global": {}})
    b = SimpleNamespace(cfg={"retry": {"cooldown_cap_s": 1}}, rps_cooldown_until=0, rps_last=0, name="m")
    before = __import__("time").time()
    G._record_cooldown(b, {"Retry-After": "60"}, 3)
    after = __import__("time").time()
    assert b.rps_cooldown_until - after <= 1.5, f"cap 未生效: {b.rps_cooldown_until - after}"
