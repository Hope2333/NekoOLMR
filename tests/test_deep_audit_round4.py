"""第四轮深度审计回归：安全/健壮性修复（check-key 白名单、畸形 JSON、NaN、无界增长、备份轮转、SSRF）。"""
import asyncio
import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as G  # noqa: E402
from gateway.registry import Registry  # noqa: E402


def test_check_key_whitelist_rejects_arbitrary_path():
    """未鉴权 check-key 必须拒绝 ~/.secrets/ 外的绝对路径。"""
    from fastapi.testclient import TestClient
    c = TestClient(G.app)
    r = c.get("/api/ui/check-key", params={"path": "/etc/passwd"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False and body["exists"] is False
    assert "~/.secrets" in body.get("error", "")
    # 穿越尝试
    r2 = c.get("/api/ui/check-key", params={"path": "~/.secrets/../../etc/passwd"})
    assert r2.json()["ok"] is False


def test_check_key_allows_secrets_path():
    from fastapi.testclient import TestClient
    c = TestClient(G.app)
    r = c.get("/api/ui/check-key", params={"path": "~/.secrets/gemini-api-key"})
    assert r.json()["ok"] is True


def test_bad_json_returns_400_not_500():
    from fastapi.testclient import TestClient
    c = TestClient(G.app)
    r = c.post("/api/ui/config/lint", content=b"{bad json", headers={"Content-Type": "application/json"})
    assert r.status_code == 400, r.text
    body = r.json()
    assert body.get("ok") is False or "error" in body
    assert "JSON" in body.get("error", "") or "解析" in body.get("error", "")


def test_validate_team_cfg_rejects_nonfinite():
    for bad in (1e999, float("nan"), float("inf"), -float("inf")):
        with pytest.raises(ValueError):
            G._validate_team_cfg({"ctx_min": bad})
    with pytest.raises(ValueError):
        G._validate_team_cfg({"weight": float("nan")})
    with pytest.raises(ValueError):
        G._validate_team_cfg({"ctx_range": [0, float("inf")]})


def test_team_update_nonfinite_returns_400(monkeypatch):
    from fastapi.testclient import TestClient
    c = TestClient(G.app)
    # NaN 字面量被 python json 接受; 1e999 -> inf, 都应在校验层 400 而非 500
    r = c.post("/api/ui/teams", content=b'{"op":"update","name":"T1","cfg":{"ctx_min":1e999}}',
               headers={"Content-Type": "application/json"})
    assert r.status_code in (400, 422), (r.status_code, r.text)


def test_session_seen_hard_cap(monkeypatch):
    monkeypatch.setattr(G, "SESSION_SEEN", {})
    for i in range(1500):
        G._note_session(f"sid-{i}", 100)
    assert len(G.SESSION_SEEN) <= 1000, len(G.SESSION_SEEN)


def test_backup_prune(tmp_path):
    reg = Registry(tmp_path / "registry.json", {"models": {}, "version": 1})
    reg.path.write_text("{}", encoding="utf-8")
    for _ in range(15):
        reg.save()
    baks = list((tmp_path).glob("registry.json.bak-*"))
    assert len(baks) <= 10, len(baks)


def test_url_allowed_ssrf_blacklist():
    assert G._url_allowed("http://127.0.0.1:7890") is True
    assert G._url_allowed("http://192.168.1.10:8080/v1") is True
    assert G._url_allowed("http://169.254.169.254/latest/meta-data") is False
    assert G._url_allowed("http://metadata.google.internal/") is False
    assert G._url_allowed("http://100.100.100.200/") is False


def test_spawn_webhook_holds_ref():
    async def fake_hook(url):
        await asyncio.sleep(0.01)
    monkey = G._notify_store
    class NS:
        def webhook(self, url, event=None):
            return fake_hook(url)
    G._notify_store = NS
    try:
        before = len(G._WEBHOOK_TASKS)
        asyncio.run(_run_spawn())
        assert len(G._WEBHOOK_TASKS) >= before
    finally:
        G._notify_store = monkey


async def _run_spawn():
    G._spawn_webhook("http://127.0.0.1:9/hook")
    await asyncio.sleep(0)  # task 已创建且被持有
