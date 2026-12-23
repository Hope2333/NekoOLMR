#!/usr/bin/env python3
"""DeepSeek 平台用量快照端点（GET 读 / POST 刷新）测试。

快照路径用 NEKO_DEEPSEEK_USAGE_PATH 指到 tmp_path，绝不触碰真实快照；
刷新用 monkeypatch 替换 gw._refresh_deepseek_usage，不真跑 opencli。
"""

from __future__ import annotations

import json
import sys
import time

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw


def _snapshot(**over) -> dict:
    snap = {
        "provider": "deepseek",
        "source": "opencli",
        "fetched_at": int(time.time()) - 60,
        "window": {"start": 0, "end": 0, "days": 30, "tz": "Asia/Shanghai", "tz_offset_s": 28800},
        "balances": {"CNY": 1.0},
        "bonus_balances": {},
        "total_costs": {"CNY": 2.0},
        "currencies": ["CNY"],
        "models": ["deepseek-chat"],
        "by_model": {"deepseek-chat": {"requests": 3, "tokens": {"response": 10, "cache_hit": 1,
                                                                  "cache_miss": 2, "total": 13},
                                       "cost": {"CNY": 2.0}}},
        "by_api_key": [{"name": "k", "tracking_id": "t", "project": "p", "cost": {"CNY": 2.0},
                        "models": ["deepseek-chat"]}],
        "daily": [{"ts": int(time.time()), "requests": 3, "tokens": 13, "cost": {"CNY": 2.0}}],
    }
    snap.update(over)
    return snap


@pytest.fixture()
def env(tmp_path, monkeypatch):
    path = tmp_path / "deepseek-usage.json"
    monkeypatch.setenv("NEKO_DEEPSEEK_USAGE_PATH", str(path))
    return TestClient(gw.app), path


def _write(path, snap):
    path.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")


def test_get_with_snapshot(env):
    c, path = env
    _write(path, _snapshot())
    r = c.get("/api/ui/billing/deepseek")
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert isinstance(data["age_s"], int) and data["age_s"] >= 60
    assert data["stale"] is False
    assert data["snapshot"]["provider"] == "deepseek"
    assert data["snapshot"]["by_model"]["deepseek-chat"]["requests"] == 3
    assert data["refresh_hint"] == "python3 tools/deepseek_usage.py --session dsu --days 30"


def test_get_missing_file(env):
    c, _path = env
    r = c.get("/api/ui/billing/deepseek")
    assert r.status_code == 200
    assert r.json() == {"ok": False, "age_s": None, "stale": False, "snapshot": None,
                        "refresh_hint": "python3 tools/deepseek_usage.py --session dsu --days 30"}


def test_get_bad_json_is_none(env):
    c, path = env
    path.write_text("{not json", encoding="utf-8")
    data = c.get("/api/ui/billing/deepseek").json()
    assert data["ok"] is False and data["snapshot"] is None


def test_get_stale(env):
    c, path = env
    _write(path, _snapshot(fetched_at=int(time.time()) - 7 * 3600))
    data = c.get("/api/ui/billing/deepseek").json()
    assert data["stale"] is True and data["age_s"] > 6 * 3600


class _FakeProc:
    def __init__(self, returncode: int, stderr: str = "") -> None:
        self.returncode = returncode
        self.stderr = stderr
        self.stdout = ""


@pytest.fixture()
def refresh_state(monkeypatch):
    """替换 gw.asyncio.to_thread（既有 seam），驱动真实 _refresh_deepseek_usage 的 subprocess 编排。"""
    state: dict = {"rc": 0, "err": "", "exc": None, "calls": []}

    async def fake_to_thread(fn, *args, **kwargs):
        state["calls"].append((fn, args, kwargs))
        if state["exc"] is not None:
            raise state["exc"]
        return _FakeProc(state["rc"], state["err"])

    monkeypatch.setattr(gw.asyncio, "to_thread", fake_to_thread)
    return state


def test_post_refresh_success(env, refresh_state):
    c, path = env
    _write(path, _snapshot())
    r = c.post("/api/ui/billing/deepseek", json={"op": "refresh"})
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True and data["refreshed"] is True
    assert data["age_s"] == 0
    assert data["snapshot"]["provider"] == "deepseek"
    # 真实 helper 的 subprocess 编排：脚本 = <repo>/tools/deepseek_usage.py
    _fn, args, kwargs = refresh_state["calls"][0]
    cmd = args[0]
    assert cmd[0] == sys.executable
    assert cmd[1].endswith("tools/deepseek_usage.py")
    assert cmd[2:] == ["--session", "dsu", "--days", "30"]
    assert kwargs["capture_output"] is True and kwargs["text"] is True
    assert kwargs["timeout"] == 150

    r2 = c.post("/api/ui/billing/deepseek",
                json={"op": "refresh", "session": "dsu_2", "days": 7})
    assert r2.status_code == 200
    assert refresh_state["calls"][-1][1][0][2:] == ["--session", "dsu_2", "--days", "7"]


def test_post_refresh_failure_502(env, refresh_state):
    c, _path = env
    refresh_state.update(rc=1, err="opencli 失败：boom")
    r = c.post("/api/ui/billing/deepseek", json={"op": "refresh"})
    assert r.status_code == 502
    assert "刷新失败" in r.json()["detail"] and "boom" in r.json()["detail"]


def test_post_refresh_raises_502(env, refresh_state):
    c, _path = env
    refresh_state.update(exc=TimeoutError("超时"))
    r = c.post("/api/ui/billing/deepseek", json={"op": "refresh"})
    assert r.status_code == 502
    assert "刷新失败" in r.json()["detail"] and "TimeoutError" in r.json()["detail"]


@pytest.mark.parametrize("body", [
    {"op": "refresh", "session": "bad session!"},
    {"op": "refresh", "session": "x" * 33},
    {"op": "refresh", "days": 0},
    {"op": "refresh", "days": 366},
    {"op": "refresh", "days": "abc"},
    {"op": "refresh", "days": True},
    {"op": "unknown"},
    {},
])
def test_post_validation_400(env, refresh_state, body):
    c, _path = env
    r = c.post("/api/ui/billing/deepseek", json=body)
    assert r.status_code == 400
    assert refresh_state["calls"] == []  # 校验失败前不得触发刷新
