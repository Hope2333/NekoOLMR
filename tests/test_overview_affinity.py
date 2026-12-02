"""总览页面对 SESSION_AFFINITY 三元组的兼容（回归：曾按二元组解包 500）。"""
import asyncio, json, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import gateway.gateway as gw


def test_overview_handles_three_tuple_affinity(monkeypatch):
    monkeypatch.setattr(gw, "SESSION_AFFINITY", {
        "sid-a": ("bonsai-9b", 1000.0, "t1"),
        "sid-b": ("bonsai-27b", 1001.0, "bonsai2-t1"),
    })
    async def _fake_probes():
        return {"local": [], "online": []}
    monkeypatch.setattr(gw, "_probe_all", _fake_probes)
    monkeypatch.setattr(gw, "_gpu_snapshot", lambda: {"available": False})
    monkeypatch.setattr(gw, "_running_local_count", lambda: 0)
    payload = asyncio.run(gw.ui_overview())
    sess = payload["sessions"]
    assert [s["sid"] for s in sess] == ["sid-b", "sid-a"]
    assert sess[0]["backend"] == "bonsai-27b"
    assert sess[0]["model"] == "bonsai2-t1"
    json.dumps(payload)  # 必须可序列化


def test_overview_handles_legacy_two_tuple(monkeypatch):
    monkeypatch.setattr(gw, "SESSION_AFFINITY", {"sid-c": ("agnes-3.0-flash", 1000.0)})
    async def _fake_probes():
        return {"local": [], "online": []}
    monkeypatch.setattr(gw, "_probe_all", _fake_probes)
    monkeypatch.setattr(gw, "_gpu_snapshot", lambda: {"available": False})
    monkeypatch.setattr(gw, "_running_local_count", lambda: 0)
    payload = asyncio.run(gw.ui_overview())
    assert payload["sessions"][0]["model"] is None
