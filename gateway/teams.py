"""gateway.teams — 团组解析器（todo 12）：成员解析 + 权重/ctx 双控打分 + 冷却。

纯逻辑模块：不 import fastapi/httpx/gateway.gateway，无 I/O。团组定义来自
``registry.data["teams"][team_id]``；本模块只负责「给定团组与上下文，选出本轮
该用哪个成员」，以及在无可用成员时给出原因。接线（``/v1/models`` 暴露、
policy 链级重试、通知）在后续 todo。

成员写法（未知字段一律忽略，不报错）::

    "model:<模型名>"                       # 字符串简写
    "provider:<provider id>"               # 解析到该 provider 的 default_model
    {"ref": "model:x", "weight": 1.0, "min_ctx": 0, "ctx_pref": 0}

- ``weight``   权重，默认 1.0。
- ``min_ctx``  成员要求的最小上下文，默认 0；实际门槛 = max(ctx_hint, min_ctx)。
- ``ctx_pref`` 偏好上下文大的程度（百分比 0..100），默认 0。

打分公式::

    score = weight * (1 + ctx_pref/100 * max(log2(model_ctx / 8192), 0))

- 打分公式（t12 spec-amendment 2026-11-15）：
  计划原文的 ``log(ctx/min_ctx)`` 对同组成员（ctx_pref 相同）乘的是**同一个倍数**，
  排序永不变化，双控滑条失去意义；改为参照基线 8192 后：ctx_pref=0 纯按权重，
  随 ctx_pref 增大排序向大 ctx 成员单调翻转。ctx ≤ 8192 无增益（负 log 截 0）。
- ``model_ctx`` 缺失或 ≤0 → score 0（不参与 log）。
- 平局取 ``ref`` 字典序小者，保证确定性。

不可用原因（``select_member`` 第二返回值）：
``no_members`` = 团组没有成员或成员全部无法解析；``all_filtered`` = 有成员但
全被 ctx/解析过滤；``all_cooling`` = 至少一个成员通过 ctx 过滤，但全在冷却中。
"""
from __future__ import annotations

import logging
import math
import time
from typing import Any

_LOG = logging.getLogger("nekolmr.teams")

#: ctx 偏好参照基线：低于此值无 ctx 增益（spec-amendment 见 _score docstring）
_CTX_BASE = 8192

#: 团组未写 ``max_chain`` 时的链级重试上限（policy 层消费）。
DEFAULT_MAX_CHAIN = 2

#: ``select_member`` 的无可用成员原因。
NO_MEMBERS = "no_members"
ALL_FILTERED = "all_filtered"
ALL_COOLING = "all_cooling"

#: 团组 kind：团队自带专属选择器（t16 T1 VRAM 选档），不走权重打分。
VRAM_TIER = "vram-tier"


# ---- 团组对象（只读查询，接线留给后续 todo） --------------------------------


def _default_passthrough(kind: str) -> bool:
    """默认可见性：GP 默认不混入整体 API，其余团组默认可见（计划 §2.4）。"""
    return kind != "gp"


def _max_chain(team: dict[str, Any]) -> int:
    """链级重试上限：顶层 ``max_chain`` → ``retry.max_chain`` → 2。"""
    candidates = [team.get("max_chain"), (team.get("retry") or {}).get("max_chain")]
    for value in candidates:
        if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
            return value
    return DEFAULT_MAX_CHAIN


def normalize_team(team: dict[str, Any] | None, team_id: str = "") -> dict[str, Any]:
    """返回团组的可查询视图：原字段原样保留，缺失的补默认值（members 不展开）。"""
    out = dict(team or {})
    kind = out.get("kind") or "policy"
    out["kind"] = kind
    if not out.get("id"):
        out["id"] = team_id
    if not out.get("name"):
        out["name"] = team_id
    if "passthrough" not in out:
        out["passthrough"] = _default_passthrough(kind)
    out["max_chain"] = _max_chain(out)
    if not isinstance(out.get("members"), list):
        out["members"] = []
    return out


def _team_store(registry: Any) -> dict[str, Any]:
    """团队字典取数：Registry 对象（.data）与 plain dict 两种输入都支持。"""
    data = getattr(registry, "data", None)
    if data is None and isinstance(registry, dict):
        data = registry
    return (data or {}).get("teams") or {}


def _teams_of(registry: Any) -> dict[str, Any]:
    """registry 可能是 Registry 对象（.data）或 plain dict（测试注入）——双输入容错。"""
    data = getattr(registry, "data", None)
    if data is None:
        data = registry if isinstance(registry, dict) else {}
    teams = data.get("teams")
    return teams if isinstance(teams, dict) else {}


def get_team(registry: Any, team_id: str) -> dict[str, Any] | None:
    """按 id 取团组（补默认值）；不存在/非对象 → None。"""
    team = _teams_of(registry).get(team_id)
    if not isinstance(team, dict):
        return None
    return normalize_team(team, team_id)


def list_teams(registry: Any) -> dict[str, dict[str, Any]]:
    """全部团组视图 ``{team_id: team}``。"""
    return {
        tid: normalize_team(team, tid)
        for tid, team in _teams_of(registry).items()
        if isinstance(team, dict)
    }


def passthrough_teams(registry: Any) -> dict[str, dict[str, Any]]:
    """``passthrough:true`` 的团组（``/v1/models`` 暴露团队别名时消费）。"""
    return {tid: team for tid, team in list_teams(registry).items()
            if team.get("passthrough") is True}


# ---- 成员解析 ---------------------------------------------------------------


def _r_float(value: Any, default: float) -> float:
    try:
        if isinstance(value, bool):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _r_int(value: Any, default: int) -> int:
    try:
        if isinstance(value, bool):
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_member(raw: Any) -> dict[str, Any] | None:
    """字符串简写或 dict → 规范化成员；无法识别 → None（忽略，不崩）。"""
    if isinstance(raw, str):
        fields: dict[str, Any] = {"ref": raw}
    elif isinstance(raw, dict):
        fields = raw
    else:
        return None
    ref = fields.get("ref")
    if not isinstance(ref, str) or not ref:
        return None
    return {
        "ref": ref,
        "weight": _r_float(fields.get("weight", 1.0), 1.0),
        "min_ctx": max(_r_int(fields.get("min_ctx", 0), 0), 0),
        "ctx_pref": _r_float(fields.get("ctx_pref", 0.0), 0.0),
    }


def _provider_of_model(registry: Any, name: str) -> str | None:
    providers = (getattr(registry, "data", None) or {}).get("providers") or {}
    if not isinstance(providers, dict):
        return None
    for pid, provider in providers.items():
        if isinstance(provider, dict) and name in (provider.get("models") or {}):
            return pid
    return None


def _resolve_member(registry: Any, member: dict[str, Any]) -> dict[str, Any] | None:
    """成员 → {model, provider, ctx}；解析失败 → None（reason 由调用方归入 filtered）。"""
    kind, sep, name = member["ref"].partition(":")
    if not sep or not name:
        return None
    if kind == "model":
        cfg = _cfg_of_model(registry, name)
        if cfg is None:
            return None
        return {
            "model": name,
            "provider": _provider_of_model(registry, name),
            "ctx": _r_int(cfg.get("ctx"), 0),
        }
    if kind == "provider":
        providers = (getattr(registry, "data", None) or {}).get("providers") or {}
        provider = providers.get(name) if isinstance(providers, dict) else None
        if not isinstance(provider, dict):
            return None
        model = provider.get("default_model")
        if not isinstance(model, str) or not model:
            return None
        if model not in (provider.get("models") or {}):
            return None
        cfg = _cfg_of_model(registry, model)
        if cfg is None:
            return None
        return {
            "model": model,
            "provider": name,
            "ctx": _r_int(cfg.get("ctx"), 0),
        }
    return None


def _cfg_of_model(registry: Any, name: str) -> dict[str, Any] | None:
    """取模型解析后 cfg；兼容 Registry 对象（.resolve_model）与 plain dict（.models）。"""
    resolver = getattr(registry, "resolve_model", None)
    if callable(resolver):
        try:
            return resolver(name)
        except KeyError:
            return None
    models = registry.get("models") or {}
    return models.get(name) if isinstance(models, dict) else None


def _score(member: dict[str, Any], ctx: int) -> float:
    """权重 × ctx 双控打分；缺 ctx / ctx≤0 → 0。

    公式（t12 spec-amendment）：参照基线 8192，ctx ≤ 基线无增益（负 log 截 0）。
    """
    if ctx <= 0:
        return 0.0
    boost = math.log2(ctx / _CTX_BASE) if ctx > _CTX_BASE else 0.0
    return member["weight"] * (1.0 + member["ctx_pref"] / 100.0 * boost)


def _cooling(
    model: str,
    provider: str | None,
    health: dict[str, float] | None,
    limits: Any,
    now: float,
) -> bool:
    """health（模型名 → 冷却结束 monotonic）与 limits provider 冷却任一未过 → True。"""
    if health:
        deadline = health.get(model)
        if deadline is not None and now < float(deadline):
            return True
    if limits is not None and provider:
        pending = getattr(limits, "pending_cooldown_s", None)
        if callable(pending) and pending(provider) > 0:
            return True
    return False


def ctx_range_of(team: dict[str, Any] | None) -> tuple[int, int]:
    """团队上下文区间 ``(lo, hi)``；``hi == 0`` 表示无上界。

    解析失败/缺失 → ``(0, 0)``（不设区间）。
    """
    raw = (team or {}).get("ctx_range")
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        return 0, 0
    lo = max(_r_int(raw[0], 0), 0)
    hi = max(_r_int(raw[1], 0), 0)
    if hi and hi < lo:
        lo, hi = hi, lo
    return lo, hi


def select_member(
    team: dict[str, Any] | None,
    registry: Any,
    ctx_hint: int = 0,
    health: dict[str, float] | None = None,
    limits: Any = None,
    now: float | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """选出一个成员：ctx 过滤 → 打分 → 冷却过滤 → 取最高。

    返回 ``(member, None)`` 或 ``(None, reason)``，reason ∈
    {``no_members``, ``all_filtered``, ``all_cooling``}。member 形态::

        {"ref", "model", "provider", "score", "ctx"}
    """
    if now is None:
        now = time.monotonic()
    raw_members = (team or {}).get("members")
    if not isinstance(raw_members, list) or not raw_members:
        return None, NO_MEMBERS

    required_hint = max(_r_int(ctx_hint, 0), 0)
    range_lo, range_hi = ctx_range_of(team)
    parsed: list[dict[str, Any]] = []
    pre_range: list[dict[str, Any]] = []
    any_ctx_ok = False
    for raw in raw_members:
        member = _parse_member(raw)
        if member is None:
            continue
        resolved = _resolve_member(registry, member)
        if resolved is None:
            continue
        ctx = resolved["ctx"]
        if ctx < max(required_hint, member["min_ctx"]):
            continue
        any_ctx_ok = True
        entry = {
            "ref": member["ref"],
            "model": resolved["model"],
            "provider": resolved["provider"],
            "score": _score(member, ctx),
            "ctx": ctx,
        }
        pre_range.append(entry)
        if range_lo and ctx < range_lo:
            continue
        parsed.append(entry)

    # 下界是硬约束，但配置把团队清空时回退并告警（可用性优先，别让一个滑条打死整组）
    if not parsed and pre_range:
        _LOG.warning(
            "ctx_range 下界 %s 过滤后无成员，回退忽略区间（团队配置可能过严）", range_lo
        )
        parsed = pre_range

    # 区间上界是软约束：区间内有成员就用区间内，否则忽略上界回到原有行为。
    in_range = [m for m in parsed if not range_hi or m["ctx"] <= range_hi]
    pool = in_range if in_range else parsed
    candidates: list[dict[str, Any]] = []
    for m in pool:
        if _cooling(m["model"], m["provider"], health, limits, now):
            continue
        candidates.append(m)

    if any_ctx_ok and not candidates:
        return None, ALL_COOLING
    if not candidates:
        return None, ALL_FILTERED
    best = min(candidates, key=lambda c: (-c["score"], c["ref"]))
    return best, None


# ---- kind 分派 --------------------------------------------------------------


def select_for_kind(
    team: dict[str, Any] | None,
    registry: Any,
    ctx_hint: int = 0,
    health: dict[str, float] | None = None,
    limits: Any = None,
    now: float | None = None,
    vram_selector: Any = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """按团组 ``kind`` 分派选择器（t16）。

    - ``kind == "vram-tier"``：专属选择器优先。``vram_selector(ctx_hint)``
      返回档位模型名（T1 = ``_tier_decision`` 的 tier），据此返回成员形态
      ``{"ref": "model:<tier>", "model", "provider", "score": 0.0, "ctx"}``；
      未注入选择器 / 档位模型不存在 → ``(None, no_members)``。
    - 其余 kind（含缺省 ``policy``）：原样走 t12 的 ``select_member`` 打分。

    本函数不做 I/O；VRAM 选档器的 nvidia-smi 副作用由调用方注入。
    """
    kind = (team or {}).get("kind") or "policy"
    if kind != VRAM_TIER:
        return select_member(team, registry, ctx_hint=ctx_hint, health=health,
                             limits=limits, now=now)
    if vram_selector is None:
        return None, NO_MEMBERS
    tier = vram_selector(ctx_hint)
    if not isinstance(tier, str) or not tier:
        return None, NO_MEMBERS
    cfg = _cfg_of_model(registry, tier)
    if cfg is None:
        return None, NO_MEMBERS
    return {
        "ref": f"model:{tier}",
        "model": tier,
        "provider": _provider_of_model(registry, tier),
        "score": 0.0,
        "ctx": _r_int(cfg.get("ctx"), 0),
    }, None
