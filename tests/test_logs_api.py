"""日志与存储端点：查看 / 手动清理 / 自动策略。"""
from __future__ import annotations

import json
import os
import time

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway.notify import NotifyStore
from gateway.registry import Registry


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    reg = Registry(tmp_path / "registry.json", {"models": {"m": {"backend": "static"}}})
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "REG_PATH", str(tmp_path / "registry.json"))
    monkeypatch.setattr(gw, "_registry_save", lambda: None)
    monkeypatch.setattr(gw, "METRICS_STATE", str(tmp_path / "metrics.json"))

    out_dir = tmp_path / "outputs"
    out_dir.mkdir()
    monkeypatch.setattr(gw, "MODALITY_OUTPUT_DIR", out_dir)

    store = NotifyStore(str(tmp_path / "notifications.jsonl"))
    monkeypatch.setattr(gw, "NOTIFY_STORE", store)

    now = time.time()
    old = now - 10 * 86400
    (tmp_path / "notifications.jsonl").write_text(
        "\n".join(
            [
                json.dumps({"id": "a", "ts": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(old))}),
                json.dumps(
                    {"id": "b", "ts": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now))}
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (tmp_path / "metrics.json").write_text(
        json.dumps({"version": 1, "metrics": [{"ts": old, "ms": 1}, {"ts": now, "ms": 2}]}),
        encoding="utf-8",
    )
    (out_dir / "old.png").write_bytes(b"x")
    os.utime(out_dir / "old.png", (old, old))
    (out_dir / "new.png").write_bytes(b"y")
    (tmp_path / "registry.json.bak-old").write_bytes(b"{}")
    os.utime(tmp_path / "registry.json.bak-old", (old, old))
    (tmp_path / "registry.json").write_text("{}", encoding="utf-8")

    return TestClient(gw.app), tmp_path


def test_view_reports_sizes(rig):
    client, tmp = rig
    r = client.get("/api/ui/logs")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["targets"]["notifications"]["lines"] == 2
    assert data["targets"]["metrics"]["entries"] == 2
    assert data["targets"]["outputs"]["files"] == 2
    assert data["targets"]["backups"]["files"] == 1
    assert data["policy"]["keep_days"] >= 1


def test_prune_notifications_keeps_fresh(rig):
    client, tmp = rig
    r = client.post("/api/ui/logs", json={"op": "prune", "target": "notifications", "keep_days": 1})
    assert r.status_code == 200, r.text
    assert r.json()["removed"]["notifications"]["dropped"] == 1
    lines = (tmp / "notifications.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["id"] == "b"


def test_prune_metrics_filters_old(rig):
    client, tmp = rig
    r = client.post("/api/ui/logs", json={"op": "prune", "target": "metrics", "keep_days": 1})
    assert r.status_code == 200, r.text
    data = json.loads((tmp / "metrics.json").read_text(encoding="utf-8"))
    assert [row["ms"] for row in data["metrics"]] == [2]


def test_prune_all_removes_outputs_and_backups_but_not_registry(rig):
    client, tmp = rig
    r = client.post("/api/ui/logs", json={"op": "prune", "target": "all", "keep_days": 1})
    assert r.status_code == 200, r.text
    removed = r.json()["removed"]
    assert removed["outputs"]["dropped"] == 1
    assert removed["backups"]["dropped"] == 1
    assert (tmp / "registry.json").exists()
    assert (tmp / "outputs" / "new.png").exists()


def test_policy_saved_to_registry(rig):
    client, tmp = rig
    r = client.post("/api/ui/logs", json={"op": "policy", "auto": True, "keep_days": 3})
    assert r.status_code == 200, r.text
    assert r.json()["policy"] == {"auto": True, "keep_days": 3}
    assert gw.REG["log_policy"] == {"auto": True, "keep_days": 3}


def test_validation_errors(rig):
    client, _ = rig
    assert client.post("/api/ui/logs", json={"op": "prune", "target": "nope"}).status_code == 400
    assert client.post("/api/ui/logs", json={"op": "policy", "keep_days": 0}).status_code == 400
    assert client.post("/api/ui/logs", json={"op": "???"}).status_code == 400


def test_auto_prune_runs_when_enabled(rig, monkeypatch):
    client, tmp = rig
    monkeypatch.setattr(gw, "LOG_POLICY_DEFAULT", {"auto": False, "keep_days": 7})
    gw.REG["log_policy"] = {"auto": True, "keep_days": 1}
    monkeypatch.setattr(gw, "_LOG_PRUNE_LAST", 0.0)
    gw._maybe_auto_prune(time.monotonic() + 99999)
    lines = (tmp / "notifications.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1

def test_auto_prune_default_enabled_and_conservative(rig, monkeypatch):
    """Round4 P1-4：未配置 log_policy 时缺省 auto=True 且保守保留 30 天。"""
    _, tmp = rig
    assert "log_policy" not in gw.REG
    assert gw._log_policy() == {"auto": True, "keep_days": 30}

    ancient = tmp / "outputs" / "ancient.png"
    ancient.write_bytes(b"z")
    far = time.time() - 40 * 86400
    os.utime(ancient, (far, far))
    monkeypatch.setattr(gw, "_LOG_PRUNE_LAST", 0.0)
    gw._maybe_auto_prune(time.time())
    assert not ancient.exists()  # 40 天前超龄 → 被清理
    assert (tmp / "outputs" / "old.png").exists()  # 10 天前 → 30 天保留期内，不误删


def test_auto_policy_explicit_false_still_respected(rig):
    _, _ = rig
    gw.REG["log_policy"] = {"auto": False, "keep_days": 30}
    policy = gw._log_policy()
    assert policy["auto"] is False and policy["keep_days"] == 30
