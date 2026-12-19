#!/usr/bin/env python3
"""t16：T1 升级为 ``teams.T1{kind:"vram-tier"}`` 团组（行为不变）的 QA。

覆盖：
- kind 分派：``teams.select_for_kind`` 对 vram-tier 调注入的选档器，其余 kind 原样
  走 t12 的 ``select_member`` 打分。
- 旧 T1 断言复跑：VRAM 阈值、ctx 升级 long、在跑后端降档、余显存不足降档、
  选档日志行 + 历史记录（仓库内此前无 T1 测试文件，这 5 条是从升级前
  ``_tier_decision`` 的文档行为逐条复刻，断言文本保持不改）。
- 别名：``t1`` → ``bonsai2-t1`` → ``teams.T1``，同 ctx_hint 下与升级前同档。
- ``/v1/models`` 字段面：``bonsai2-t1`` 别名壳与四档成员仍在。
- 通用 router 团队（``_tmp_router`` 类）不受影响。
- ``/api/ui/overview`` 的 t1 档位/历史字段不变。
"""

from __future__ import annotations

import asyncio
import types
from typing import Any

import pytest

import gateway.gateway as gw
import gateway.teams as teams


# ---- 测试夹具 ---------------------------------------------------------------


def _smi(free_mib: int) -> types.SimpleNamespace:
    return types.SimpleNamespace(stdout=f"{free_mib}\n", stderr="", returncode=0)


class _AliveProc:
    def poll(self) -> None:
        return None


def _alive_backend() -> types.SimpleNamespace:
    return types.SimpleNamespace(static=False, online=False, proc=_AliveProc())


def _fake_smi(monkeypatch: pytest.MonkeyPatch, free_mib: int) -> None:
    monkeypatch.setattr(gw.subprocess, "run", lambda *a, **k: _smi(free_mib))


# ---- 旧 T1 断言复跑（5 条，原样） -------------------------------------------


def test_legacy_t1_vram_thresholds(monkeypatch: pytest.MonkeyPatch) -> None:
    """[旧断言 1] 余显存阈值：>=7600→27b，>=6200→9b，>=4200→4b，否则 2b。"""
    cases = [(8000, "bonsai-27b"), (7999, "bonsai-27b"),
             (7000, "bonsai-9b"), (6532, "bonsai-9b"),
             (6000, "bonsai-4b"), (5487, "bonsai-4b"),
             (4000, "bonsai-2b"), (3292, "bonsai-2b")]
    for free, expected in cases:
        _fake_smi(monkeypatch, free)
        assert gw._tier_decision(0, True)["tier"] == expected, free


def test_legacy_t1_long_ctx_upgrade(monkeypatch: pytest.MonkeyPatch) -> None:
    """[旧断言 2] 27b 档且 ctx_hint>8192 → 27b-long。"""
    _fake_smi(monkeypatch, 9999)
    assert gw._tier_decision(8192, True)["tier"] == "bonsai-27b"
    decision = gw._tier_decision(8193, True)
    assert decision["tier"] == "bonsai-27b-long"
    assert "ctx_want=8193 > 8192 -> long" in decision["reasons"]


def test_legacy_t1_running_downgrade(monkeypatch: pytest.MonkeyPatch) -> None:
    """[旧断言 3] 在跑本地后端 >=2 → 降一档。"""
    _fake_smi(monkeypatch, 9999)
    monkeypatch.setitem(gw.BACKENDS, "__t1_fake_a", _alive_backend())
    monkeypatch.setitem(gw.BACKENDS, "__t1_fake_b", _alive_backend())
    decision = gw._tier_decision(0, True)
    assert decision["running"] >= 2
    assert decision["tier"] == "bonsai-9b"
    assert "running=2 >= 2 -> downgrade bonsai-9b" in decision["reasons"]


def test_legacy_t1_free_headroom_downgrade(monkeypatch: pytest.MonkeyPatch) -> None:
    """[旧断言 4] free < 档位估算+512 → 降一档。"""
    _fake_smi(monkeypatch, 6500)  # 9b 起步（>=6200），但 6500 < 6020+512
    decision = gw._tier_decision(0, True)
    assert decision["tier"] == "bonsai-4b"
    assert "free < estimate+512 -> downgrade bonsai-4b" in decision["reasons"]


def test_legacy_t1_log_line_and_history(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """[旧断言 5] 选档日志行格式与历史记录字段不变（print→logging 后改抓日志）。"""
    _fake_smi(monkeypatch, 9999)
    gw.log.addHandler(caplog.handler)
    try:
        gw._tier_decision(0, False)
    finally:
        gw.log.removeHandler(caplog.handler)
    assert "[t1] free=9999MiB running=0 ctx_want=0 -> bonsai-27b" in caplog.text
    assert gw.T1_HISTORY, "历史记录应至少有一条"
    assert set(gw.T1_HISTORY[-1]) == {
        "ts", "tier", "from", "free_mib", "running", "ctx_hint", "reasons"}


# ---- 新增：kind 分派 / 团队定义 / 别名 / 字段面 ------------------------------


def test_registry_t1_team_shape() -> None:
    team = gw.REG["teams"]["T1"]
    assert team["kind"] == "vram-tier"
    assert team["passthrough"] is True
    assert [m["ref"] for m in team["members"]] == [
        "model:bonsai-2b", "model:bonsai-4b",
        "model:bonsai-9b", "model:bonsai-27b",
    ]
    assert teams.get_team(gw.REG, "T1")["kind"] == teams.VRAM_TIER


def test_select_for_kind_vram_tier_uses_selector() -> None:
    seen: list[int] = []

    def selector(ctx_hint: int = 0) -> str:
        seen.append(ctx_hint)
        return "bonsai-4b"

    team = teams.get_team(gw.REG, "T1")
    member, reason = teams.select_for_kind(team, gw.REG, ctx_hint=777,
                                           vram_selector=selector)
    assert seen == [777]
    assert reason is None
    assert member is not None
    assert member["model"] == "bonsai-4b"
    assert member["ref"] == "model:bonsai-4b"
    assert member["ctx"] == 262144
    assert member["provider"] is None
    # 未注入选档器：不 fallback 打分（vram-tier 没有可用档）
    assert teams.select_for_kind(team, gw.REG) == (None, teams.NO_MEMBERS)


def test_select_for_kind_policy_unchanged() -> None:
    """非 vram-tier 完全走 t12 打分，且不会调用 vram 选档器。"""
    team = {"kind": "policy", "members": [
        "model:bonsai-2b", {"ref": "model:bonsai-27b", "ctx_pref": 100},
    ]}

    def boom(ctx_hint: int = 0) -> str:
        raise AssertionError("policy 团组不应调用 vram 选档器")

    forwarded = teams.select_for_kind(team, gw.REG, ctx_hint=0, vram_selector=boom)
    direct = teams.select_member(team, gw.REG, ctx_hint=0)
    assert forwarded == direct
    assert forwarded[0] is not None


def test_resolve_t1_alias_via_team(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def fake_plan(free_mib: int = 0, ctx_hint: int = 0, running: int = 0, vision: bool = False) -> dict[str, Any]:
        calls.append(ctx_hint)
        return {"tier": "bonsai-9b", "ctx": 8192, "free_mib": free_mib, "running": running,
                "want_ctx": ctx_hint, "reasons": []}

    monkeypatch.setattr(gw, "_tier_plan", fake_plan)
    assert gw.ALIASES["t1"] == "bonsai2-t1"
    assert gw.TEAM_ALIASES["bonsai2-t1"] == "T1"
    assert gw.resolve("t1", 1234) == "bonsai-9b"
    assert gw.resolve("bonsai2-t1", 1234) == "bonsai-9b"
    assert calls == [1234, 1234]


def test_models_surface_has_t1_and_four_tiers() -> None:
    shell = gw.MODELS["bonsai2-t1"]
    assert shell["team"] == "T1"
    for name in ("bonsai-2b", "bonsai-4b", "bonsai-9b", "bonsai-27b"):
        assert name in gw.MODELS
        assert name in shell["tiers"]
    card = gw.model_card("bonsai2-t1")
    assert card["id"] == "bonsai2-t1"
    assert card["context_length"] == 262144
    assert card["capabilities"] == ["completion", "chat"]
    assert card["meta"]["backend"] == "router"


def test_generic_router_team_unaffected(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """``_tmp_router`` 类通用 tiers 配置仍走 _pick_router_tier，不碰团组选档。"""
    monkeypatch.setitem(gw.MODELS, "_tmp_router", {
        "backend": "router",
        "tiers": ["bonsai-2b", "bonsai-9b", "bonsai-27b-long"],
    })
    assert gw._team_for("_tmp_router") is None
    gw.log.addHandler(caplog.handler)
    try:
        assert gw.resolve("_tmp_router", 9000) == "bonsai-2b"
    finally:
        gw.log.removeHandler(caplog.handler)
    assert "[router] _tmp_router -> bonsai-2b (ctx_hint=9000)" in caplog.text


def test_overview_t1_fields_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_probes() -> dict[str, Any]:
        return {}

    monkeypatch.setattr(gw, "_probe_all", fake_probes)
    monkeypatch.setattr(gw, "_gpu_snapshot",
                        lambda: {"available": True, "free_mib": 5000, "used_mib": 3188,
                                 "total_mib": 8188, "util_pct": 0})
    monkeypatch.setattr(gw, "_running_local_count", lambda: 0)
    payload = asyncio.run(gw.ui_overview())
    t1 = payload["t1"]
    expected = gw._tier_plan(5000, 0, 0, False)
    assert t1["decision"]["tier"] == expected["tier"]
    assert t1["decision"]["ctx"] == expected["ctx"]
    assert t1["decision"]["reserve_mib"] == gw.T1_RESERVE_MIB
    assert [row["name"] for row in t1["ladder"]] == [t[0] for t in gw.T1_TIERS]
    assert [row["active"] for row in t1["ladder"]] == [
        row["name"] == expected["tier"] for row in t1["ladder"]]
    assert isinstance(t1["history"], list)
    assert payload["default"] == gw.REG["default"]
