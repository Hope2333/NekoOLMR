#!/usr/bin/env python3
"""gateway/gp.py + /api/ui/gp/*（todo 13）：GP 自动编组。

纯逻辑测试用 tmp registry fixture（绝不碰真实 gateway/registry.json）；
端点测试复用 test_api_providers 的 Rig 模式：monkeypatch gw.REG/MODELS/
REG_PATH/BACKENDS 后打 TestClient，断言读回写盘 JSON。
"""

from __future__ import annotations

import ast
import json
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway import gp
from gateway.registry import load


def _provider(pid: str, models: dict) -> dict:
    return {
        "id": pid,
        "backend": "online",
        "base_url": f"https://{pid}.example/v1",
        "key_path": f"~/.secrets/{pid}",
        "models": models,
    }


def _v2_doc() -> dict:
    """3 个 provider、9 个子条目：canonical 命中 3 个，其余靠模型名归一。"""
    return {
        "default": "alpha-flash",
        "providers": {
            "p-a": _provider("p-a", {
                "alpha-flash": {},
                "alpha-flash-lite": {},
                "alpha-pro": {},
                "shared-model": {"canonical_model_id": "vendor/shared"},
            }),
            "p-b": _provider("p-b", {
                "beta-2.5-flash": {"canonical_model_id": "vendor/beta-2.5-flash-2026"},
                "beta-2.5-flash-lite": {},
                "beta-2.5-pro-alpha": {},
                "beta-2.5-pro-beta": {},
            }),
            "p-c": _provider("p-c", {
                "gamma-1.0-think": {"canonical_model_id": "vendor/shared"},
            }),
        },
        "models": {},
        "teams": {
            "主力": {"kind": "policy", "passthrough": True, "members": []},
        },
    }


def _v1_doc() -> dict:
    return {
        "default": "web-a",
        "models": {
            "web-a": {"backend": "online", "base_url": "https://w.example/v1",
                      "key_path": "~/.secrets/w"},
            "web-a-lite": {"backend": "online", "base_url": "https://w.example/v1",
                           "key_path": "~/.secrets/w"},
        },
    }


def _write(tmp_path: Path, doc: dict, tag: str = "gp") -> Path:
    path = tmp_path / f"registry-{tag}.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


@pytest.fixture()
def registry(tmp_path: Path):
    return load(_write(tmp_path, _v2_doc()))


def _install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, doc: dict,
             tag: str) -> types.SimpleNamespace:
    path = _write(tmp_path, doc, tag)
    reg = load(path)
    reg.models()
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "MODELS", reg.models())
    monkeypatch.setattr(gw, "REG_PATH", str(path))
    monkeypatch.setattr(gw, "BACKENDS", {})
    return types.SimpleNamespace(client=TestClient(gw.app), reg=reg, path=path, tag=tag)


@pytest.fixture()
def rig(monkeypatch, tmp_path):
    return _install(monkeypatch, tmp_path, _v2_doc(), "v2")


def _disk(rig: types.SimpleNamespace) -> dict:
    return json.loads(rig.path.read_text(encoding="utf-8"))


def _baks(rig: types.SimpleNamespace) -> list[Path]:
    return sorted(rig.path.parent.glob(f"{rig.path.name}.bak-*"))


# ------------------------------------------------------------------ 归一规则


@pytest.mark.parametrize("raw, expected", [
    ("alpha-flash", "alpha"),
    ("alpha-flash-lite", "alpha"),
    ("alpha-pro", "alpha-pro"),                    # 能力名 pro 保留
    ("gemini-3.5-flash-lite", "gemini-3.5"),
    ("vendor/gemma-4-26b-a4b-it", "gemma-4-26b-a4b"),
    ("agnes-2.5-pro-beta", "agnes-2.5-pro"),
    ("Model_X", "model-x"),
    ("flash", "flash"),                            # 全剥空 → 退回原名
])
def test_normalize_name_rules(raw: str, expected: str) -> None:
    assert gp.normalize_name(raw) == expected


def test_canonical_prefers_canonical_model_id() -> None:
    assert gp.canonical_of("whatever", {"canonical_model_id": " vendor/x "}) == "vendor/x"
    assert gp.canonical_of("alpha-flash", {}) == "alpha"
    assert gp.canonical_of("alpha-flash", {"canonical_model_id": ""}) == "alpha"
    assert gp.canonical_of("alpha-flash", {"canonical_model_id": 7}) == "alpha"


# -------------------------------------------------------------------- 聚合


def test_propose_aggregates_by_canonical_and_family(registry) -> None:
    groups = gp.propose(registry)
    assert groups == {
        "alpha": ["alpha-flash", "alpha-flash-lite"],
        "alpha-pro": ["alpha-pro"],
        "beta-2.5": ["beta-2.5-flash-lite"],
        "beta-2.5-pro": ["beta-2.5-pro-alpha", "beta-2.5-pro-beta"],
        "vendor/beta-2.5-flash-2026": ["beta-2.5-flash"],
        "vendor/shared": ["gamma-1.0-think", "shared-model"],
    }
    assert len(groups) >= 3


def test_propose_canonical_merges_across_providers(registry) -> None:
    groups = gp.propose(registry)
    # 两个不同 provider 的子条目靠同一 canonical 并组
    assert groups["vendor/shared"] == ["gamma-1.0-think", "shared-model"]


def test_propose_works_on_v1_registry(tmp_path) -> None:
    reg = load(_write(tmp_path, _v1_doc(), "v1"))
    assert gp.propose(reg) == {"web-a": ["web-a", "web-a-lite"]}


def test_propose_does_not_mutate_registry(registry) -> None:
    before = json.dumps(registry.data, sort_keys=True, ensure_ascii=False)
    gp.propose(registry)
    assert json.dumps(registry.data, sort_keys=True, ensure_ascii=False) == before


# --------------------------------------------------------------------- apply


def test_apply_writes_gp_team_with_passthrough_false(registry) -> None:
    applied = gp.apply_teams(registry)
    assert applied == sorted(gp.propose(registry))
    team = registry.data["teams"]["alpha"]
    assert team["kind"] == "gp"
    assert team["passthrough"] is False
    assert team["members"] == [{"ref": "model:alpha-flash"},
                               {"ref": "model:alpha-flash-lite"}]
    # 既有 policy 壳不动
    assert registry.data["teams"]["主力"] == {
        "kind": "policy", "passthrough": True, "members": []}


def test_apply_is_idempotent(registry) -> None:
    first = gp.apply_teams(registry)
    assert first
    snapshot = json.dumps(registry.data["teams"], sort_keys=True, ensure_ascii=False)
    assert gp.apply_teams(registry) == []
    assert json.dumps(registry.data["teams"], sort_keys=True, ensure_ascii=False) == snapshot


def test_apply_skips_manual_team(registry) -> None:
    registry.data["teams"]["alpha"] = {
        "kind": "gp", "passthrough": False, "manual": True,
        "members": [{"ref": "model:hand-picked"}],
    }
    applied = gp.apply_teams(registry)
    assert "alpha" not in applied
    assert registry.data["teams"]["alpha"]["members"] == [{"ref": "model:hand-picked"}]
    assert gp.is_protected(registry, "alpha") is True


def test_apply_skips_non_gp_same_id(registry) -> None:
    registry.data["teams"]["alpha"] = {
        "kind": "policy", "passthrough": True,
        "members": [{"ref": "model:keeper"}],
    }
    applied = gp.apply_teams(registry)
    assert "alpha" not in applied
    assert registry.data["teams"]["alpha"]["kind"] == "policy"
    assert registry.data["teams"]["alpha"]["members"] == [{"ref": "model:keeper"}]


def test_apply_accepts_explicit_proposal(registry) -> None:
    applied = gp.apply_teams(registry, {"only": ["alpha-flash"]})
    assert applied == ["only"]
    assert registry.data["teams"]["only"]["members"] == [{"ref": "model:alpha-flash"}]


# -------------------------------------------------------------------- refresh


def test_refresh_adds_all_groups_on_fresh_registry(registry) -> None:
    result = gp.refresh(registry)
    assert result["added"] == sorted(gp.propose(registry))
    assert result["updated"] == []
    assert result["skipped_manual"] == []


def test_refresh_updates_non_manual_gp_team(registry) -> None:
    gp.apply_teams(registry)
    registry.data["teams"]["vendor/shared"]["members"] = [{"ref": "model:stale"}]
    result = gp.refresh(registry)
    assert result == {"added": [], "updated": ["vendor/shared"], "skipped_manual": []}
    assert registry.data["teams"]["vendor/shared"]["members"] == [
        {"ref": "model:gamma-1.0-think"}, {"ref": "model:shared-model"}]


def test_refresh_does_not_overwrite_manual(registry) -> None:
    gp.apply_teams(registry)
    team = registry.data["teams"]["alpha"]
    team["manual"] = True
    team["members"] = [{"ref": "model:hand-picked"}]
    result = gp.refresh(registry)
    assert result["skipped_manual"] == ["alpha"]
    assert registry.data["teams"]["alpha"]["members"] == [{"ref": "model:hand-picked"}]


def test_refresh_is_quiet_when_nothing_changed(registry) -> None:
    gp.apply_teams(registry)
    assert gp.refresh(registry) == {"added": [], "updated": [], "skipped_manual": []}


def test_mark_manual_sets_flag_only_for_existing(registry) -> None:
    assert gp.mark_manual(registry, "alpha") is False
    gp.apply_teams(registry, {"alpha": ["alpha-flash"]})
    assert gp.mark_manual(registry, "alpha") is True
    assert registry.data["teams"]["alpha"]["manual"] is True


# --------------------------------------------------------------------- 端点


def test_get_propose_endpoint(rig) -> None:
    r = rig.client.get("/api/ui/gp/propose")
    assert r.status_code == 200
    body = r.json()
    assert body["registry"] == "v2"
    assert body["count"] == len(body["groups"]) >= 3
    assert body["groups"]["alpha"] == ["alpha-flash", "alpha-flash-lite"]
    assert _disk(rig)["teams"].keys() == {"主力"}  # 纯读，不写盘


def test_apply_endpoint_idempotent(rig) -> None:
    first = rig.client.post("/api/ui/gp/apply", headers={"Content-Type": "application/json"})
    assert first.status_code == 200
    body = first.json()
    assert set(body) == {"applied", "skipped", "count"}
    assert body["count"] == len(body["applied"]) >= 3
    assert body["skipped"] == []
    teams = _disk(rig)["teams"]
    assert teams["alpha"]["kind"] == "gp"
    assert teams["alpha"]["passthrough"] is False
    baks = len(_baks(rig))

    second = rig.client.post("/api/ui/gp/apply", headers={"Content-Type": "application/json"})
    assert second.status_code == 200
    assert second.json() == {"applied": [], "skipped": [], "count": body["count"]}
    assert len(_baks(rig)) == baks  # 幂等：第二次不写盘、不产生备份


def test_apply_endpoint_skips_manual_and_reports(rig) -> None:
    rig.client.post("/api/ui/gp/apply", headers={"Content-Type": "application/json"})
    doc = _disk(rig)
    doc["teams"]["alpha"]["manual"] = True
    doc["teams"]["alpha"]["members"] = [{"ref": "model:hand-picked"}]
    rig.path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    rig.reg.data["teams"]["alpha"]["manual"] = True
    rig.reg.data["teams"]["alpha"]["members"] = [{"ref": "model:hand-picked"}]
    body = rig.client.post("/api/ui/gp/apply", headers={"Content-Type": "application/json"}).json()
    assert body["applied"] == []
    assert body["skipped"] == ["alpha"]
    assert _disk(rig)["teams"]["alpha"]["members"] == [{"ref": "model:hand-picked"}]


def test_refresh_endpoint(rig) -> None:
    first = rig.client.post("/api/ui/gp/refresh", headers={"Content-Type": "application/json"})
    assert first.status_code == 200
    body = first.json()
    assert set(body) == {"added", "updated", "skipped_manual"}
    assert len(body["added"]) >= 3
    assert body["updated"] == [] and body["skipped_manual"] == []
    assert _disk(rig)["teams"]["vendor/shared"]["members"] == [
        {"ref": "model:gamma-1.0-think"}, {"ref": "model:shared-model"}]

    rig.reg.data["teams"]["alpha"]["manual"] = True
    rig.reg.data["teams"]["alpha"]["members"] = [{"ref": "model:hand-picked"}]
    body2 = rig.client.post("/api/ui/gp/refresh", headers={"Content-Type": "application/json"}).json()
    assert body2 == {"added": [], "updated": [], "skipped_manual": ["alpha"]}


def test_gp_module_has_no_web_or_gateway_imports() -> None:
    src = Path(__file__).resolve().parent.parent / "gateway" / "gp.py"
    tree = ast.parse(src.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not imported & {"fastapi", "httpx", "uvicorn", "aiohttp", "gateway"}
