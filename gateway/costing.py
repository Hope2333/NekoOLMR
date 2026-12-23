"""理论费用 vs 实际花费估值器（纯逻辑模块，无副作用，不 import gateway）。

数据源：``gateway/registry.json`` 的 ``models.<id>.cost``，价格均为 per 1M USD：

    {"input": 0.15, "output": 0.6, "reasoning": 0.6, "cache_read": 0.003}

可选字段：

- ``cache_write``：缓存写入单价；缺失时按全价 ``input`` 计。
- ``reasoning``：思考 token 单价；缺失时思考 token 并入 ``output``。
- ``tiers``：``[{..., "tier": {"type": "context", "size": N}}]``，当
  ``prompt_tokens > N`` 时用该档价格覆盖基础价（不依赖 ``context_over_200k``）。
- ``aliases``：别名写在父模型条目上（``models.<父>.aliases=[{id,name}]``），
  以 ``id`` 反查父模型配置。

语义约定：``prompt_tokens`` 是**总** prompt（含 cached 与 cache_write），
``theoretical_usd`` 假设全部按全价计，``saved_usd = max(0, 理论 - 实际)``。
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

__all__ = ["lookup_cost", "estimate", "aggregate"]

_PER_MILLION = 1_000_000.0

#: 返回的价格键（顺序固定，便于消费方直接展示）。
_PRICE_KEYS = ("input", "output", "cache_read", "cache_write", "reasoning", "input_audio")

#: 缺失时回落 0.0 的键；其余键缺失保持 None（表示「无此价」）。
_ZERO_DEFAULT = ("input", "output")


def _num(value):
    """把价格字段转成 float；None/非法值返回 None。"""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _count(value):
    """把 token 计数转成非负 int；None/非法值按 0。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


def _resolve_model(models: Mapping, model_id: str):
    """按 id 取模型配置；id 未命中时扫描 ``aliases[].id`` 返回父模型配置。"""
    if not isinstance(models, Mapping):
        return None
    cfg = models.get(model_id)
    if isinstance(cfg, Mapping):
        return cfg
    for parent in models.values():
        if not isinstance(parent, Mapping):
            continue
        aliases = parent.get("aliases")
        if not isinstance(aliases, (list, tuple)):
            continue
        for alias in aliases:
            if isinstance(alias, Mapping) and alias.get("id") == model_id:
                return parent
    return None


def _select_prices(cost: Mapping, prompt_tokens: int):
    """返回 (价格 dict, tier 名)。命中 context 档时用档位价覆盖基础价。"""
    prices = {}
    for key in _PRICE_KEYS:
        value = _num(cost.get(key))
        if value is None and key in _ZERO_DEFAULT:
            value = 0.0
        prices[key] = value

    tier_name = None
    tiers = cost.get("tiers")
    if isinstance(tiers, (list, tuple)):
        for tier in tiers:
            if not isinstance(tier, Mapping):
                continue
            meta = tier.get("tier")
            if not isinstance(meta, Mapping) or meta.get("type") != "context":
                continue
            size = _num(meta.get("size"))
            if size is None or prompt_tokens <= size:
                continue
            tier_name = meta.get("name") or "context"
            for key in _PRICE_KEYS:
                value = _num(tier.get(key))
                if value is not None:
                    prices[key] = value
            break
    return prices, tier_name


def _parse_hhmm(value):
    """把 ``"HH:MM"`` 转成当日分钟数；非法返回 None。"""
    try:
        hh, mm = str(value).split(":", 1)
        hour, minute = int(hh), int(mm)
    except (TypeError, ValueError):
        return None
    if not (0 <= hour <= 24 and 0 <= minute < 60):
        return None
    return hour * 60 + minute


def _time_tier(cost: Mapping, at_ts):
    """返回 (命中时段名, 折扣系数, 覆盖价 dict)；无命中返回 (None, 1.0, None)。

    时段窗口含 start 不含 end；``start > end`` 视为跨午夜；``days`` 为当地星期
    （0=周一），给出时仅这些天生效。``tz`` 缺省取 ``cost.time_tz`` 或 Asia/Shanghai。
    """
    tiers = cost.get("time_tiers")
    if not isinstance(tiers, (list, tuple)) or not tiers:
        return None, 1.0, None
    try:
        ts = float(at_ts)
    except (TypeError, ValueError):
        ts = time.time()
    for tier in tiers:
        if not isinstance(tier, Mapping):
            continue
        start = _parse_hhmm(tier.get("start"))
        end = _parse_hhmm(tier.get("end"))
        if start is None or end is None:
            continue
        tz_name = tier.get("tz") or cost.get("time_tz") or "Asia/Shanghai"
        try:
            tz = ZoneInfo(str(tz_name))
        except Exception:
            tz = timezone.utc
        local = datetime.fromtimestamp(ts, tz)
        cur = local.hour * 60 + local.minute
        days = tier.get("days")
        if isinstance(days, (list, tuple)) and days:
            try:
                wanted = [int(d) for d in days]
            except (TypeError, ValueError):
                wanted = []
            if wanted and local.weekday() not in wanted:
                continue
        if start <= end:
            hit = start <= cur < end
        else:
            hit = cur >= start or cur < end
        if not hit:
            continue
        overrides = None
        raw_prices = tier.get("prices")
        if isinstance(raw_prices, Mapping):
            overrides = {}
            for key in _PRICE_KEYS:
                value = _num(raw_prices.get(key))
                if value is not None:
                    overrides[key] = value
        try:
            multiplier = float(tier.get("multiplier", 1.0))
        except (TypeError, ValueError):
            multiplier = 1.0
        name = tier.get("name") or "时段"
        return name, multiplier, overrides
    return None, 1.0, None


def lookup_cost(models: Mapping, model_id: str, prompt_tokens: int = 0,
                at_ts=None) -> dict | None:
    """解析某模型在某 prompt 长度下的有效单价（per 1M USD）。

    返回 ``{input, output, cache_read, cache_write, reasoning, input_audio, tier,
    time_tier, discount}``：``input``/``output`` 缺省 0.0，其余缺省 None；
    未命中 context 档时 ``tier`` 为 None。``at_ts``（epoch 秒，缺省当前）用于
    命中 ``cost.time_tiers`` 时段价；命中时 ``time_tier`` 为时段名，``discount``
    为时段折扣系数（缺省 1.0）。模型不存在或无 cost 时返回 None。
    """
    cfg = _resolve_model(models, model_id)
    if cfg is None:
        return None
    cost = cfg.get("cost")
    if not isinstance(cost, Mapping):
        return None
    prices, tier_name = _select_prices(cost, _count(prompt_tokens))
    tier_name_hit, multiplier, overrides = _time_tier(
        cost, at_ts if at_ts is not None else time.time())
    if overrides:
        for key, value in overrides.items():
            prices[key] = value
    if multiplier != 1.0:
        for key in _PRICE_KEYS:
            if prices.get(key) is not None:
                prices[key] = prices[key] * multiplier
    prices["tier"] = tier_name
    prices["time_tier"] = tier_name_hit
    prices["discount"] = multiplier
    return prices


def _output_cost(output_tokens: int, reasoning_tokens: int, output_price: float,
                 reasoning_price) -> float:
    """输出侧费用：有 reasoning 价且思考 token>0 时把思考 token 单独计价。"""
    if reasoning_price is not None and reasoning_tokens > 0:
        plain = max(0, output_tokens - reasoning_tokens)
        return reasoning_tokens * reasoning_price + plain * output_price
    return output_tokens * output_price


def estimate(models: Mapping, model_id: str, prompt_tokens: int = 0,
             output_tokens: int = 0, cached_tokens: int = 0,
             cache_write_tokens: int = 0, reasoning_tokens: int = 0,
             at_ts=None) -> dict:
    """估算一次调用的理论费用（全价）与实际费用（含缓存折扣）。

    ``prompt_tokens`` 为总 prompt（包含 cached 与 cache_write）。``at_ts`` 透传给
    ``lookup_cost`` 以命中时段价。返回 ``{theoretical_usd, actual_usd, saved_usd,
    priced, time_tier, discount}``（金额 round 6）。
    """
    prompt = _count(prompt_tokens)
    output = _count(output_tokens)
    cached = _count(cached_tokens)
    cache_write = _count(cache_write_tokens)
    reasoning = _count(reasoning_tokens)

    cost = lookup_cost(models, model_id, prompt, at_ts=at_ts)
    if cost is None:
        return {"theoretical_usd": 0.0, "actual_usd": 0.0,
                "saved_usd": 0.0, "priced": False,
                "time_tier": None, "discount": 1.0}

    input_price = cost["input"] or 0.0
    output_price = cost["output"] or 0.0
    cache_read_price = cost["cache_read"]
    cache_write_price = cost["cache_write"]

    out_cost = _output_cost(output, reasoning, output_price, cost["reasoning"])

    theoretical = prompt * input_price + out_cost

    uncached = max(0, prompt - cached - cache_write)
    actual_input = uncached * input_price
    actual_input += cached * (cache_read_price if cache_read_price is not None else input_price)
    actual_input += cache_write * (cache_write_price if cache_write_price is not None else input_price)
    actual = actual_input + out_cost

    return {
        "theoretical_usd": round(theoretical / _PER_MILLION, 6),
        "actual_usd": round(actual / _PER_MILLION, 6),
        "saved_usd": round(max(0.0, theoretical - actual) / _PER_MILLION, 6),
        "priced": True,
        "time_tier": cost.get("time_tier"),
        "discount": cost.get("discount", 1.0),
    }


_ROW_KEYS = (
    ("tokens_prompt", "prompt_tokens"),
    ("tokens_out", "output_tokens"),
    ("tokens_cached", "cached_tokens"),
    ("tokens_cache_write", "cache_write_tokens"),
    ("tokens_reasoning", "reasoning_tokens"),
)


def _empty_bucket() -> dict:
    return {"theoretical_usd": 0.0, "actual_usd": 0.0, "saved_usd": 0.0,
            "priced": False, "priced_calls": 0}


def aggregate(models: Mapping, rows) -> dict:
    """累加多行调用记录的费用估算。

    ``rows`` 每行含 ``model`` 与 ``tokens_prompt/tokens_out/tokens_cached/
    tokens_cache_write/tokens_reasoning``（缺键按 0）；``ts`` 作为时段判定的
    ``at_ts``（缺省按当前时间）。返回总桶、``by_model`` 与 ``by_time_tier``
    （键为时段名，无时段记 ``"标准"``）。``priced`` 表示至少一次调用命中了价格表；
    ``priced_calls`` 为命中的调用数。
    """
    total = _empty_bucket()
    by_model: dict = {}
    by_time_tier: dict = {}
    total_raw = {"theoretical_usd": 0.0, "actual_usd": 0.0, "saved_usd": 0.0}
    raw_by_model: dict = {}

    for row in rows or ():
        if not isinstance(row, Mapping):
            continue
        model = row.get("model") or "unknown"
        kwargs = {}
        for src, dst in _ROW_KEYS:
            kwargs[dst] = _count(row.get(src))
        est = estimate(models, model, at_ts=row.get("ts"), **kwargs)

        bucket = by_model.setdefault(model, _empty_bucket())
        raw = raw_by_model.setdefault(model, {"theoretical_usd": 0.0, "actual_usd": 0.0,
                                              "saved_usd": 0.0})
        for key in raw:
            raw[key] += est[key]
        tier_key = est.get("time_tier") or "标准"
        tier_bucket = by_time_tier.setdefault(
            tier_key, {"calls": 0, "theoretical_usd": 0.0,
                       "actual_usd": 0.0, "saved_usd": 0.0})
        tier_bucket["calls"] += 1
        for key in ("theoretical_usd", "actual_usd", "saved_usd"):
            tier_bucket[key] += est[key]
        if est["priced"]:
            bucket["priced"] = True
            bucket["priced_calls"] += 1
            total["priced"] = True
            total["priced_calls"] += 1
        total_raw["theoretical_usd"] += est["theoretical_usd"]
        total_raw["actual_usd"] += est["actual_usd"]
        total_raw["saved_usd"] += est["saved_usd"]

    for key in total_raw:
        total[key] = round(total_raw[key], 6)
    for model, raw in raw_by_model.items():
        bucket = by_model[model]
        for key in raw:
            bucket[key] = round(raw[key], 6)
    for tier_key, bucket in by_time_tier.items():
        for key in ("theoretical_usd", "actual_usd", "saved_usd"):
            bucket[key] = round(bucket[key], 6)
    total["by_model"] = by_model
    total["by_time_tier"] = by_time_tier
    return total
