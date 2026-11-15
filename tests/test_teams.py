#!/usr/bin/env python3
"""gateway/teams.py（todo 12）：团组解析器 —— 成员解析、权重/ctx 双控、冷却。

纯 stdlib 模块，不 import gateway.gateway（无 fastapi/httpx 依赖）；
系统 python3 亦可通过（PYTEST_DISABLE_PLUGIN_AUTOLOAD=1）。
全部在 tmp_path 的 registry 副本上操作，绝不碰真实 gateway/registry.json。
"""

from __future__ import annotations

import ast
import json
import math
from pathlib import Path

import pytest

from gateway.limits import LimitManager
from gateway.registry import load
from gateway.teams import (
    ALL_COOLING,
    ALL_FILTERED,
    DEFAULT_MAX_CHAIN,
    NO_MEMBERS,
    get_team,
    list_teams,
    normalize_team,
    passthrough_teams,
    select_member,
)


class Clock:
    """可推进的假时钟（LimitManager now_fn 注入用）。"""

    def __init__(self, t: float = 100.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


def _provider(pid: str, model_ctx: dict[str, int], default: str | None = None) -> dict:
    cfg = {
        "id": pid,
        "backend": "online",
        "base_url": f"https://{pid}.example/v1",
        "key_path": f"~/.secrets/{pid}",
        "models": {name: ({} if ctx is None else {"ctx": ctx})
                   for name, ctx in model_ctx.items()},
    }
    if default is not None:
        cfg["default_model"] = default
    return cfg


@pytest.fixture()
def registry(tmp_path: Path):
    data = {
        "default": "small",
        "providers": {
            "p-small": _provider("p-small", {"small": 1000, "alpha": 1000}, "small"),
            "p-mid": _provider("p-mid", {"mid": 16000}, "mid"),
            "p-big": _provider("p-big", {"big": 200000, "omega": 200000}, "big"),
            # default_model 缺失 / 指向不存在的子条目 / 模型无 ctx
            "p-no-default": _provider("p-no-default", {"orphan": 5000}),
            "p-bad-default": _provider("p-bad-default", {"real": 5000}, "absent"),
            "p-noctx": _provider("p-noctx", {"flat": None}, "flat"),
        },
        "models": {},
        "teams": {
            "gp": {"kind": "gp", "members": []},
            "主力": {"kind": "policy", "members": []},
            "hidden": {"kind": "policy", "passthrough": False, "members": []},
            "chain": {"kind": "policy", "max_chain": 4, "members": []},
        },
    }
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    return load(path)


def _team(*members) -> dict:
    return {"kind": "policy", "members": list(members)}


# 1. 团组对象可查询（本任务只要可查，不接线） ------------------------------------


def test_team_defaults_are_queryable(registry) -> None:
    gp = get_team(registry, "gp")
    assert gp is not None
    assert gp["kind"] == "gp"
    assert gp["passthrough"] is False          # gp 默认不暴露
    assert gp["members"] == []

    main = get_team(registry, "主力")
    assert main is not None
    assert main["passthrough"] is True         # policy 默认暴露
    assert main["max_chain"] == DEFAULT_MAX_CHAIN == 2

    assert get_team(registry, "hidden")["passthrough"] is False
    assert get_team(registry, "chain")["max_chain"] == 4
    assert get_team(registry, "missing") is None


def test_list_and_passthrough_teams(registry) -> None:
    teams = list_teams(registry)
    assert set(teams) == {"gp", "主力", "hidden", "chain"}
    exposed = passthrough_teams(registry)
    assert set(exposed) == {"主力", "chain"}
    assert "gp" not in exposed and "hidden" not in exposed


def test_normalize_team_keeps_raw_fields() -> None:
    team = normalize_team({"kind": "gp", "members": ["model:x"], "note": "raw"}, "g1")
    assert team["id"] == "g1" and team["name"] == "g1"
    assert team["note"] == "raw"
    assert team["members"] == ["model:x"]
    assert team["max_chain"] == 2


# 2. 空成员 / 无可用成员 ---------------------------------------------------------


def test_empty_members_returns_no_members(registry) -> None:
    assert select_member(_team(), registry) == (None, NO_MEMBERS)
    assert select_member(None, registry) == (None, NO_MEMBERS)
    assert select_member({"members": "not-a-list"}, registry) == (None, NO_MEMBERS)


def test_unknown_refs_are_filtered(registry) -> None:
    team = _team("model:nope", "provider:nope", "plain-name", 42,
                 {"weight": 2.0})
    assert select_member(team, registry) == (None, ALL_FILTERED)


# 3. 字符串简写 + min_ctx 过滤 ---------------------------------------------------


def test_model_shorthand_selects_member(registry) -> None:
    member, reason = select_member(_team("model:small"), registry, ctx_hint=1000)
    assert reason is None
    assert member == {
        "ref": "model:small",
        "model": "small",
        "provider": "p-small",
        "score": 1.0,
        "ctx": 1000,
    }


def test_min_ctx_and_ctx_hint_filter(registry) -> None:
    # ctx_hint 高于模型 ctx → 过滤
    assert select_member(_team("model:small"), registry, ctx_hint=2000) == (
        None, ALL_FILTERED)
    # 成员 min_ctx 高于模型 ctx → 同样过滤
    assert select_member(
        _team({"ref": "model:small", "min_ctx": 2000}), registry) == (
            None, ALL_FILTERED)
    # 门槛取 max(ctx_hint, min_ctx)：hint 够、成员门槛不够 → 仍过滤
    assert select_member(
        _team({"ref": "model:small", "min_ctx": 8000}), registry,
        ctx_hint=5000) == (None, ALL_FILTERED)
    # 两者都满足 → 选中
    member, _ = select_member(
        _team("model:small", {"ref": "model:mid", "min_ctx": 2000}), registry,
        ctx_hint=2000)
    assert member["model"] == "mid"


def test_missing_ctx_counts_as_zero(registry) -> None:
    member, reason = select_member(_team("model:flat"), registry)
    assert reason is None
    assert member["ctx"] == 0 and member["score"] == 0.0
    # 有 ctx 的成员分数更高
    member, _ = select_member(_team("model:flat", "model:small"), registry)
    assert member["model"] == "small"
    # ctx_hint>0 时无 ctx 成员被过滤
    assert select_member(_team("model:flat"), registry, ctx_hint=1) == (
        None, ALL_FILTERED)


# 4. provider 成员 → default_model ----------------------------------------------


def test_provider_shorthand_resolves_default_model(registry) -> None:
    member, reason = select_member(_team("provider:p-mid"), registry)
    assert reason is None
    assert member["model"] == "mid"
    assert member["provider"] == "p-mid"
    assert member["ctx"] == 16000


def test_provider_member_without_default_model_is_filtered(registry) -> None:
    assert select_member(_team("provider:p-no-default"), registry) == (
        None, ALL_FILTERED)


def test_provider_default_model_not_in_children_is_filtered(registry) -> None:
    assert select_member(_team("provider:p-bad-default"), registry) == (
        None, ALL_FILTERED)


# 5. 打分：权重 + ctx_pref 单调性 ------------------------------------------------


def test_weight_wins(registry) -> None:
    team = _team({"ref": "model:small", "weight": 1.0},
                 {"ref": "model:big", "weight": 2.0})
    member, _ = select_member(team, registry)
    assert member["model"] == "big"
    assert member["score"] == pytest.approx(2.0)


def test_ctx_pref_monotonic_toward_larger_ctx(registry) -> None:
    """pref 越大越偏好 ctx 大的成员；排序不得逆序（omega 出现后不再回 alpha）。"""
    winners = []
    for pref in range(0, 101, 10):
        team = _team({"ref": "model:alpha", "ctx_pref": 0},
                     {"ref": "model:omega", "ctx_pref": pref})
        member, reason = select_member(team, registry)
        assert reason is None
        winners.append(member["ref"])
    # pref=0：同分 → ref 字典序小者（alpha < omega）
    assert winners[0] == "model:alpha"
    # pref=100：大 ctx 成员胜出
    assert winners[-1] == "model:omega"
    seen_omega = False
    for ref in winners:
        if ref == "model:omega":
            seen_omega = True
        else:
            assert not seen_omega, f"ctx_pref 单调性被破坏: {winners}"


def test_score_formula_matches_spec(registry) -> None:
    # t12 spec-amendment：score = weight * (1 + pref/100 * max(log2(ctx/8192), 0))
    team = _team({"ref": "model:alpha", "weight": 1.5,
                  "min_ctx": 0, "ctx_pref": 100})
    member, _ = select_member(team, registry)
    # alpha ctx=1000 < 基线 8192 → 无 ctx 增益，score = weight
    assert member["score"] == pytest.approx(1.5)
    team = _team({"ref": "model:mid", "weight": 1.0,
                  "min_ctx": 1000, "ctx_pref": 100})
    member, _ = select_member(team, registry)
    # mid ctx=16000 → log2(16000/8192) ≈ 0.965
    assert member["score"] == pytest.approx(1.0 * (1 + math.log2(16000 / 8192)))


def test_ctx_pref_flips_ranking_equal_pref(registry) -> None:
    """同组 ctx_pref 相同时排序随 pref 单调翻转（权重反向，大 ctx 成员最终胜出）。"""
    team = _team(
        {"ref": "model:alpha", "weight": 2.0, "ctx_pref": 0},
        {"ref": "model:omega", "weight": 1.0, "ctx_pref": 0},
    )
    assert select_member(team, registry)[0]["ref"] == "model:alpha"  # 纯权重

    team_hi = _team(
        {"ref": "model:alpha", "weight": 2.0, "ctx_pref": 100},
        {"ref": "model:omega", "weight": 1.0, "ctx_pref": 100},
    )
    assert select_member(team_hi, registry)[0]["ref"] == "model:omega"  # 大 ctx 翻转


def test_tie_break_is_lexicographic_and_stable(registry) -> None:
    team = _team("model:omega", "model:alpha")   # pref=0 同分
    picks = [select_member(team, registry)[0]["ref"] for _ in range(3)]
    assert picks == ["model:alpha"] * 3


def test_unknown_member_fields_ignored(registry) -> None:
    team = _team({"ref": "model:small", "weight": "bad", "min_ctx": None,
                  "ctx_pref": "x", "extra": {"ignored": True}})
    member, reason = select_member(team, registry)
    assert reason is None
    assert member["score"] == pytest.approx(1.0)


# 6. 冷却：health 与 limits -----------------------------------------------------


def test_health_cooldown_skips_then_expires(registry) -> None:
    team = _team({"ref": "model:alpha", "ctx_pref": 0},
                 {"ref": "model:omega", "ctx_pref": 100})
    hot, _ = select_member(team, registry, now=1000.0)
    assert hot["model"] == "omega"
    cooled, _ = select_member(team, registry, now=1000.0,
                              health={"omega": 1030.0})
    assert cooled["model"] == "alpha"
    # 冷却结束后恢复
    again, _ = select_member(team, registry, now=1031.0,
                             health={"omega": 1030.0})
    assert again["model"] == "omega"


def test_all_cooling_reason(registry) -> None:
    team = _team("model:alpha", "model:omega")
    assert select_member(team, registry, now=10.0,
                         health={"alpha": 20.0, "omega": 20.0}) == (
        None, ALL_COOLING)
    # 一个被 ctx 过滤、另一个冷却 → 仍归因 all_cooling（有成员通过 ctx）
    team = _team({"ref": "model:alpha", "min_ctx": 5000}, "model:omega")
    assert select_member(team, registry, now=10.0,
                         health={"omega": 20.0}) == (None, ALL_COOLING)


def test_limits_provider_cooldown_skips(registry, tmp_path: Path) -> None:
    clock = Clock(100.0)
    limits = LimitManager(state_path=str(tmp_path / "limits.json"), now_fn=clock)
    limits.cooldown("p-big", 60.0)
    team = _team("provider:p-big", "provider:p-small")
    member, _ = select_member(team, registry, limits=limits, now=100.0)
    assert member["provider"] == "p-small"
    clock.advance(61.0)
    member, _ = select_member(team, registry, limits=limits, now=161.0)
    assert member["provider"] == "p-big"


# 7. 纯逻辑约束 ------------------------------------------------------------------


def test_module_has_no_web_or_gateway_imports() -> None:
    src = Path(__file__).resolve().parent.parent / "gateway" / "teams.py"
    tree = ast.parse(src.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not imported & {"fastapi", "httpx", "uvicorn", "aiohttp", "gateway"}


def test_select_member_does_not_mutate_team(registry) -> None:
    team = _team({"ref": "model:small", "weight": 1.0,
                  "min_ctx": 0, "ctx_pref": 0})
    before = json.dumps(team, sort_keys=True, ensure_ascii=False)
    select_member(team, registry)
    assert json.dumps(team, sort_keys=True, ensure_ascii=False) == before
