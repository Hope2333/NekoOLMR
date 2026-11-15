"""gateway.gp — GP 自动编组（todo 13）：提议 / 落盘 / 刷新 / 手工保护。

纯逻辑模块：不 import fastapi/httpx/gateway.gateway，无 I/O。团组定义来自
``registry.data["teams"]``，在线模型来自 ``registry.providers_view()`` 的
provider 子条目。接线（``/api/ui/gp/*``）在 gateway.py。

归一规则（``normalize_name``）
------------------------------
``canonical_model_id`` 存在且非空 → 直接作为 canonical（跨 provider 同名模型
天然并组，如 ``vendor/shared``）。缺失时按模型名归一，保留 family 主干：

1. 取 ``/`` 后最后一段（vendor 前缀由 canonical 承载，回退键只保 family）；
2. 小写，``_`` → ``-``；
3. **反复**剥掉变体尾缀 ``-flash`` / ``-lite`` / ``-preview`` / ``-latest`` /
   ``-alpha`` / ``-beta`` / ``-it``（故 ``x-flash`` 与 ``x-flash-lite`` 同组，
   ``x-2.5-pro-alpha`` 与 ``x-2.5-pro-beta`` 同组）；
4. 能力名 ``-pro`` / ``-omni`` 等**不剥**——flash 与 pro 是不同能力，不并组；
5. 若全被剥空，退回归一化前的名字（保证键非空、成员不丢）。

成员写法与 teams.py 一致：``{"ref": "model:<模型名>"}``。现有 provider 都没有
``default_model``，因此这里只提议 ``model:`` 成员，不造 ``provider:`` 成员。

手工保护：``teams[canonical]["manual"] is True`` 的组由 apply/refresh 跳过；
非 ``kind == "gp"`` 的同 id 组视为用户自有（可能是 policy 壳），同样不覆盖。
"""

from __future__ import annotations

from typing import Any

#: 自动编组写入的团组 kind。
GP_KIND = "gp"

#: 归一化时剥掉的变体尾缀（能力名如 pro/omni 故意保留）。
QUALIFIER_SUFFIXES = (
    "flash",
    "lite",
    "preview",
    "latest",
    "alpha",
    "beta",
    "it",
)


def normalize_name(name: str) -> str:
    """模型名 → family 主干键（无 ``canonical_model_id`` 时的回退规则）。

    规则见模块 docstring；返回值恒非空。
    """
    base = str(name or "").strip()
    if "/" in base:
        base = base.rsplit("/", 1)[-1]
    base = base.lower().replace("_", "-")
    stem = base
    changed = True
    while changed:
        changed = False
        for suffix in QUALIFIER_SUFFIXES:
            tail = f"-{suffix}"
            if stem.endswith(tail) and len(stem) > len(tail):
                stem = stem[: -len(tail)].rstrip("-")
                changed = True
    return stem or base


def canonical_of(name: str, cfg: dict[str, Any] | None = None) -> str:
    """单个模型的 canonical：``canonical_model_id`` 优先，否则 ``normalize_name``。"""
    raw = (cfg or {}).get("canonical_model_id")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return normalize_name(name)


def propose(registry: Any) -> dict[str, list[str]]:
    """聚合在线模型 → ``{canonical: [成员模型名...]}``（按 canonical 排序、成员排序）。

    只遍历 provider 子条目；v1 registry 由 ``providers_view()`` 即时合成。
    """
    view = registry.providers_view()
    groups: dict[str, list[str]] = {}
    if not isinstance(view, dict):
        return groups
    for provider in view.values():
        if not isinstance(provider, dict):
            continue
        children = provider.get("models") or {}
        if not isinstance(children, dict):
            continue
        for name, cfg in children.items():
            if not isinstance(name, str) or not name:
                continue
            canonical = canonical_of(name, cfg if isinstance(cfg, dict) else {})
            members = groups.setdefault(canonical, [])
            if name not in members:
                members.append(name)
    return {canonical: sorted(groups[canonical]) for canonical in sorted(groups)}


def _teams(registry: Any) -> dict[str, Any]:
    """registry 的 teams 容器（缺失则建空 dict；非 dict 视为空，不覆盖损坏数据）。"""
    data = getattr(registry, "data", None)
    if not isinstance(data, dict):
        return {}
    teams = data.get("teams")
    if not isinstance(teams, dict):
        teams = {}
        data["teams"] = teams
    return teams


def _member_refs(team: dict[str, Any]) -> list[str]:
    """团组成员 → ref 字符串列表（字符串简写与 dict 均取 ``ref``）。"""
    refs: list[str] = []
    members = team.get("members")
    if not isinstance(members, list):
        return refs
    for raw in members:
        if isinstance(raw, str):
            refs.append(raw)
        elif isinstance(raw, dict) and isinstance(raw.get("ref"), str):
            refs.append(raw["ref"])
    return refs


def _same_members(team: dict[str, Any], names: list[str]) -> bool:
    return _member_refs(team) == [f"model:{name}" for name in names]


def is_protected(registry: Any, canonical: str) -> bool:
    """该 canonical 是否被保护（manual:true 或同 id 的非 gp 组）。"""
    team = _teams(registry).get(canonical)
    if not isinstance(team, dict):
        return False
    return team.get("manual") is True or team.get("kind") != GP_KIND


def _gp_team(names: list[str]) -> dict[str, Any]:
    return {
        "kind": GP_KIND,
        "passthrough": False,
        "members": [{"ref": f"model:{name}"} for name in names],
    }


def apply_teams(registry: Any, proposed: dict[str, list[str]] | None = None) -> list[str]:
    """把提议落成 ``teams[canonical]``；返回实际写入的 canonical（幂等）。

    与提议一致的既有 gp 组不写、不返回；保护组（见 ``is_protected``）跳过。
    """
    groups = propose(registry) if proposed is None else proposed
    teams = _teams(registry)
    applied: list[str] = []
    for canonical in sorted(groups):
        names = groups[canonical]
        existing = teams.get(canonical)
        if is_protected(registry, canonical):
            continue
        if isinstance(existing, dict) and _same_members(existing, names):
            continue
        teams[canonical] = _gp_team(names)
        applied.append(canonical)
    return applied


def refresh(registry: Any) -> dict[str, list[str]]:
    """重新提议并刷新 gp 组。

    返回 ``{"added": [...], "updated": [...], "skipped_manual": [...]}``。
    ``skipped_manual`` 含 ``manual:true`` 的组以及同 id 的非 gp 组（用户自有，
    如 policy 壳），只报不覆盖；成员未变的 gp 组静默跳过。
    """
    groups = propose(registry)
    teams = _teams(registry)
    added: list[str] = []
    updated: list[str] = []
    skipped: list[str] = []
    for canonical in sorted(groups):
        names = groups[canonical]
        existing = teams.get(canonical)
        if isinstance(existing, dict):
            if is_protected(registry, canonical):
                skipped.append(canonical)
                continue
            if _same_members(existing, names):
                continue
            teams[canonical] = _gp_team(names)
            updated.append(canonical)
            continue
        teams[canonical] = _gp_team(names)
        added.append(canonical)
    return {"added": added, "updated": updated, "skipped_manual": skipped}


def mark_manual(registry: Any, canonical: str) -> bool:
    """把团组标为 ``manual:true``（写侧留给 /api/ui/teams，t15 接线）。

    组存在 → 置位并返回 True；不存在 → False（不凭空建组）。
    """
    team = _teams(registry).get(canonical)
    if not isinstance(team, dict):
        return False
    team["manual"] = True
    return True
