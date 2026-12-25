#!/usr/bin/env python3
"""汇率绑定（自定义/外部上游）与多币种模型成本参考库。

覆盖：
- _billing_cfg：fx_source=custom 时用 fx_usd_*；upstream 时取 fx.json 快照覆盖，缺/过期回落；
- POST /api/ui/billing/fx/refresh：成功落盘快照 + 返回；失败 502；
- 设置项 fx_source 持久化与校验；
- GET /api/ui/model-cost-db：exact/prefix/contains/相似 匹配 + 多币种条目；
- tools/build_model_costs.py 的 build() 结构与官方 CNY 价目。
"""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
from tools import build_model_costs as bmc


@pytest.fixture()
def env(monkeypatch, tmp_path):
    reg = {"providers": {}, "settings": {}}
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "_registry_save", lambda: "backup-test")
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "METRICS_ROLLUP", {})
    monkeypatch.setattr(gw, "_metrics_flush", lambda *a, **k: False)
    fx_path = tmp_path / "fx.json"
    monkeypatch.setenv("NEKO_FX_STATE", str(fx_path))
    monkeypatch.setattr(gw, "_FX_CACHE", {"data": None, "loaded": False,
                                          "error": None, "auto_at": 0.0})
    return TestClient(gw.app), reg, fx_path


# --------------------------------------------------------------------------- #
# 汇率绑定：自定义 / 外部上游
# --------------------------------------------------------------------------- #

def test_billing_default_custom_binding(env):
    c, _reg, _p = env
    b = c.get("/api/ui/billing").json()
    assert b["fx_source"] == "custom"
    assert b["fx"]["source"] == "custom"
    assert b["fx"]["sources"]["CNY"] == "custom"
    assert b["rates"]["CNY"] == 7.2          # 默认自定义值
    assert b["fx"]["stale"] is False


def test_fx_source_setting_roundtrip_and_validation(env):
    c, reg, _p = env
    r = c.post("/api/ui/settings", json={"changes": {"fx_source": "upstream"}})
    assert r.status_code == 200, r.text
    assert reg["settings"]["fx_source"] == "upstream"
    assert c.get("/api/ui/settings").json()["values"]["fx_source"] == "upstream"
    assert c.get("/api/ui/billing").json()["fx_source"] == "upstream"
    bad = c.post("/api/ui/settings", json={"changes": {"fx_source": "nope"}})
    assert bad.status_code == 400


def test_upstream_snapshot_overrides_custom_rates(env):
    c, _reg, fx_path = env
    fx_path.write_text(json.dumps({
        "fetched_at": time.time(),
        "rates": {"CNY": 7.55, "EUR": 0.9, "JPY": 149.0, "HKD": 7.77, "GBP": 0.8},
        "provider": "test-upstream",
    }), encoding="utf-8")
    c.post("/api/ui/settings", json={"changes": {"fx_source": "upstream"}})
    b = c.get("/api/ui/billing").json()
    assert b["rates"]["CNY"] == 7.55
    assert b["fx"]["sources"]["CNY"] == "upstream"
    assert b["fx"]["sources"]["EUR"] == "upstream"
    assert b["fx"]["stale"] is False
    assert b["fx"]["provider"] == "test-upstream"
    # 切回 custom：快照不生效
    c.post("/api/ui/settings", json={"changes": {"fx_source": "custom"}})
    b2 = c.get("/api/ui/billing").json()
    assert b2["rates"]["CNY"] == 7.2
    assert b2["fx"]["sources"]["CNY"] == "custom"


def test_upstream_without_snapshot_falls_back_to_custom(env):
    c, _reg, _p = env
    c.post("/api/ui/settings", json={"changes": {"fx_source": "upstream"}})
    b = c.get("/api/ui/billing").json()
    assert b["rates"]["CNY"] == 7.2           # 回落自定义
    assert b["fx"]["sources"]["CNY"] == "custom"
    assert b["fx"]["stale"] is True
    assert b["fx"]["fetched_at"] is None


def test_upstream_stale_snapshot_still_used_but_marked_stale(env):
    c, _reg, fx_path = env
    fx_path.write_text(json.dumps({
        "fetched_at": time.time() - 48 * 3600,
        "rates": {"CNY": 7.33},
    }), encoding="utf-8")
    c.post("/api/ui/settings", json={"changes": {"fx_source": "upstream"}})
    b = c.get("/api/ui/billing").json()
    assert b["rates"]["CNY"] == 7.33           # 过期仍用快照
    assert b["fx"]["stale"] is True


def test_fx_refresh_endpoint_ok_and_502(env, monkeypatch):
    c, _reg, fx_path = env

    async def fake_ok():
        return {"ok": True, "fetched_at": time.time(), "provider": "fake",
                "source_url": "https://example.invalid/latest/USD",
                "rates": {"CNY": 7.41, "EUR": 0.91, "JPY": 150.0, "HKD": 7.8, "GBP": 0.79}}

    monkeypatch.setattr(gw, "_fx_fetch_upstream", fake_ok)
    r = c.post("/api/ui/billing/fx/refresh", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["rates"]["CNY"] == 7.41
    snap = json.loads(fx_path.read_text(encoding="utf-8"))
    assert snap["rates"]["CNY"] == 7.41 and snap["fetched_at"] > 0
    c.post("/api/ui/settings", json={"changes": {"fx_source": "upstream"}})
    assert c.get("/api/ui/billing").json()["rates"]["CNY"] == 7.41

    async def fake_fail():
        return {"ok": False, "error": "network down"}

    monkeypatch.setattr(gw, "_fx_fetch_upstream", fake_fail)
    r2 = c.post("/api/ui/billing/fx/refresh", json={})
    assert r2.status_code == 502
    assert "network down" in json.dumps(r2.json(), ensure_ascii=False)


def test_fx_fetch_upstream_parses_response(monkeypatch):
    class _Resp:
        status_code = 200

        def json(self):
            return {"result": "success", "provider": "p",
                    "time_last_update_unix": 1700000000,
                    "rates": {"CNY": 7.31, "EUR": 0.9, "JPY": 150, "HKD": 7.8,
                              "GBP": 0.79, "XXX": 1.0}}

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url):
            return _Resp()

    monkeypatch.setattr(gw.httpx, "AsyncClient", _Client)
    import asyncio
    res = asyncio.run(gw._fx_fetch_upstream())
    assert res["ok"] is True
    assert res["rates"] == {"CNY": 7.31, "EUR": 0.9, "JPY": 150.0, "HKD": 7.8, "GBP": 0.79}
    assert res["upstream_updated_at"] == 1700000000.0
    assert "XXX" not in res["rates"]


# --------------------------------------------------------------------------- #
# 模型成本参考数据库
# --------------------------------------------------------------------------- #

def test_norm_model_key():
    assert gw._norm_model_key("google/gemini-2.5-flash") == "gemini25flash"
    assert gw._norm_model_key("~google/Gemini-3.5-Flash") == "gemini35flash"
    assert gw._norm_model_key("deepseek flash") == "deepseekflash"
    assert gw._norm_model_key("") == ""


def test_model_cost_db_endpoint_real(env):
    c, _reg, _p = env
    r = c.get("/api/ui/model-cost-db", params={"q": "sensenova-6.9-flash"})
    assert r.status_code == 200
    body = r.json()
    assert body["count"] >= 1
    first = body["matches"][0]
    assert first["id"] == "sensenova-6.9-flash"
    assert first["match"] == "exact" and first["score"] == 1.0
    assert first["currency"] == "CNY" and first["input"] == 1.0
    assert first["output"] == 4.0 and first["cache_read"] == 0.1
    # 同 id 仍有 USD 条目（多币种）
    assert any(m.get("currency") == "USD" for m in body["matches"])

    # 带 vendor 前缀 / 空格 / 大小写不敏感
    r2 = c.get("/api/ui/model-cost-db", params={"q": "google/gemini-3.5"})
    assert any(m["id"] == "gemini-3.5-flash" for m in r2.json()["matches"])
    r3 = c.get("/api/ui/model-cost-db", params={"q": "DeepSeek Flash"})
    assert r3.json()["count"] >= 1

    # 空查询 / 无匹配
    assert c.get("/api/ui/model-cost-db", params={"q": ""}).json()["count"] == 0
    assert c.get("/api/ui/model-cost-db", params={"q": "zzzz-nope-999"}).json()["count"] == 0


def test_model_cost_match_custom_db(env, monkeypatch, tmp_path):
    db_path = tmp_path / "mc.json"
    db_path.write_text(json.dumps({"entries": {
        "sensenova-6.9-flash": [
            {"currency": "CNY", "input": 1, "output": 4, "cache_read": 0.1, "source": "official-cny"},
        ],
        "gemini-3.5-flash": [
            {"currency": "USD", "input": 1.5, "output": 7.5, "cache_read": 0.15, "source": "google"},
        ],
        "gemini-3.5-flash-lite": [
            {"currency": "USD", "input": 0.3, "output": 2.5, "cache_read": 0.03, "source": "google"},
        ],
        "claude-sonnet-4": [
            {"currency": "USD", "input": 3, "output": 15, "source": "anthropic"},
        ],
    }}), encoding="utf-8")
    monkeypatch.setenv("NEKO_MODEL_COSTS_PATH", str(db_path))
    monkeypatch.setattr(gw, "_COST_DB_CACHE", {"path": None, "data": None})
    c, _reg, _p = env
    r = c.get("/api/ui/model-cost-db", params={"q": "gemini-3.5"}).json()
    ids = [m["id"] for m in r["matches"]]
    assert ids[0] == "gemini-3.5-flash" or "gemini-3.5-flash" in ids
    assert "gemini-3.5-flash-lite" in ids
    assert all(m["match"] in ("exact", "prefix", "contains", "similar") for m in r["matches"])
    # 相似（近名）匹配：claude-sonnet-5 -> claude-sonnet-4
    r2 = c.get("/api/ui/model-cost-db", params={"q": "claude-sonnet-5"}).json()
    assert any(m["id"] == "claude-sonnet-4" and m["match"] == "similar" for m in r2["matches"])


def test_build_model_costs_curated_and_first_party():
    catalog = {
        "google": {"models": {"gemini-x": {"cost": {"input": 1, "output": 2, "cache_read": 0.1}}}},
        "google-vertex": {"models": {"gemini-x": {"cost": {"input": 1, "output": 2.5, "cache_read": 0.1}}}},
        "randomprov": {"models": {"some-model": {"cost": {"input": 0.5, "output": 1.0}}}},
    }
    data = bmc.build(catalog)
    assert data["schema"] == 1
    g = data["entries"]["gemini-x"]
    assert g[0]["source"] == "google" and g[0]["input"] == 1.0 and g[0]["currency"] == "USD"
    assert any(e["source"] == "google-vertex" for e in g)
    # 无一级提供者 → 回落
    assert data["entries"]["some-model"][0]["source"] == "randomprov"
    # 官方 CNY 价目在前
    sn = data["entries"]["sensenova-6.9-flash"]
    assert sn[0]["currency"] == "CNY" and sn[0]["input"] == 1.0 and sn[0]["source"] == "official-cny"


def test_model_cost_db_cny_derived_and_billing(env):
    """无原生 CNY 条目时按汇率派生一条 CNY（derived）；有原生 CNY 时不派生。"""
    c, _reg, _p = env
    r = c.get("/api/ui/model-cost-db", params={"q": "gemini-3.5-flash", "limit": 2}).json()
    assert r["billing"]["usd_to_cny"] == 7.2
    usd = next(m for m in r["matches"] if m["id"] == "gemini-3.5-flash" and m["currency"] == "USD")
    cny = [m for m in r["matches"] if m["id"] == "gemini-3.5-flash" and m["currency"] == "CNY"]
    assert cny and cny[0].get("derived") is True
    assert cny[0]["input"] == round(usd["input"] * 7.2, 4)
    assert cny[0]["output"] == round(usd["output"] * 7.2, 4)
    assert cny[0]["cache_read"] == round(usd["cache_read"] * 7.2, 4)
    assert cny[0]["source"] == "换算" and cny[0]["match"] == "exact"

    # 原生 CNY（official-cny）存在时不再派生 derived
    r2 = c.get("/api/ui/model-cost-db", params={"q": "sensenova-6.9-flash", "limit": 2}).json()
    native = [m for m in r2["matches"] if m["id"] == "sensenova-6.9-flash" and m["currency"] == "CNY"]
    assert native and native[0]["input"] == 1.0
    assert not any(m.get("derived") for m in native)
