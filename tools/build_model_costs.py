#!/usr/bin/env python3
"""构建模型成本参考数据库（gateway/model_costs.json）。

数据来源：
- ``~/.cache/opencode/models.json``（models.dev 目录）：优先取官方/一级提供者的价目
  （google/openai/anthropic/deepseek/zhipuai/zai/moonshotai/sensenova/agnes/...），
  同族模型按去重后最常见价目收录；无一级提供者时回落全体提供者的最常见价目。
- 内置少量官方 CNY 价目（人工核对，见 ``CURATED``）。

用法::

    python3 tools/build_model_costs.py [--input ~/.cache/opencode/models.json]
                                       [--output gateway/model_costs.json]

输出结构::

    {"schema": 1, "updated": "YYYY-MM-DD", "note": "...",
     "entries": {"<base-model-id>": [
         {"currency": "USD", "input": ..., "output": ..., "cache_read": ...,
          "cache_write": ..., "input_audio": ..., "reasoning": ..., "source": "google"},
         ...
     ]}}
"""

from __future__ import annotations

import argparse
import collections
import datetime
import json
import os
import sys

#: 一级/官方提供者优先（顺序即优先级；较前的价目排前面）。
FIRST_PARTY = [
    "google", "openai", "anthropic", "deepseek", "zhipuai", "zai",
    "moonshotai", "moonshotai-cn", "sensenova", "agnes", "alibaba",
    "alibaba-cn", "minimax", "minimax-cn", "xai", "mistral", "cohere",
    "meta", "stepfun", "xiaomi", "nvidia", "amazon-bedrock", "azure",
    "google-vertex", "openrouter", "vercel", "opencode",
]

#: 价格键（与 costing._PRICE_KEYS 对齐）。
PRICE_KEYS = ("input", "output", "cache_read", "cache_write", "reasoning", "input_audio")

#: 人工核对的官方 CNY 价目（per 1M tokens）。
CURATED = {
    "sensenova-6.9-flash": {
        "currency": "CNY", "input": 1.0, "output": 4.0, "cache_read": 0.1,
        "source": "official-cny",
    },
    "sensenova-6.8-flash": {
        "currency": "CNY", "input": 1.0, "output": 4.0, "cache_read": 0.1,
        "source": "official-cny",
    },
}


def base_id(model_id: str) -> str:
    """模型 id 归一到「基名」：去提供者前缀与 openrouter 的 ``~`` 前缀，小写。"""
    return str(model_id or "").split("/")[-1].strip().lower().lstrip("~")


def clean_cost(cost: dict) -> dict:
    out = {}
    for key in PRICE_KEYS:
        val = cost.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            out[key] = float(val)
    return out


def build(catalog: dict) -> dict:
    # provider -> {base_id: cost_json: {...}}
    per_provider: dict[str, dict[str, dict]] = collections.defaultdict(dict)
    for pid, prov in catalog.items():
        if not isinstance(prov, dict):
            continue
        models = prov.get("models")
        if not isinstance(models, dict):
            continue
        for mid, meta in models.items():
            if not isinstance(meta, dict):
                continue
            cost = meta.get("cost")
            if not isinstance(cost, dict):
                continue
            cleaned = clean_cost(cost)
            if not cleaned:
                continue
            per_provider[base_id(mid)][pid] = cleaned

    entries: dict[str, list] = {}
    for base, by_prov in sorted(per_provider.items()):
        if not base:
            continue
        # 候选提供者：一级优先，其次按名称排序的其它提供者。
        ordered = [p for p in FIRST_PARTY if p in by_prov]
        rest = sorted(p for p in by_prov if p not in ordered)
        rows: list[dict] = []
        seen: set[str] = set()
        # 一级提供者：每个都收录（不同提供者可能有差异，按优先级排序）。
        for pid in ordered:
            cost = by_prov[pid]
            sig = json.dumps(cost, sort_keys=True)
            if sig in seen:
                continue
            seen.add(sig)
            rows.append({"currency": "USD", **cost, "source": pid})
            if len(rows) >= 3:
                break
        if not rows:
            # 无一级提供者：取全体提供者中出现最多的价目。
            counter: collections.Counter = collections.Counter()
            owner: dict[str, str] = {}
            for pid in rest:
                sig = json.dumps(by_prov[pid], sort_keys=True)
                counter[sig] += 1
                owner.setdefault(sig, pid)
            sig, _n = counter.most_common(1)[0]
            rows.append({"currency": "USD", **json.loads(sig), "source": owner[sig]})
        entries[base] = rows

    # 官方 CNY 价目：插到最前（同 id 多币种/多来源并存）。
    for mid, row in CURATED.items():
        entries.setdefault(mid, [])
        entries[mid] = [dict(row)] + [r for r in entries[mid] if r.get("source") != row["source"]]

    return {
        "schema": 1,
        "updated": datetime.date.today().isoformat(),
        "note": "模型成本参考库（per 1M tokens，多币种）。优先取一级/官方提供者价目；匹配模型名可参考。",
        "entries": entries,
    }


def main(argv: list[str] | None = None) -> int:
    default_in = os.path.expanduser("~/.cache/opencode/models.json")
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    default_out = os.path.join(here, "gateway", "model_costs.json")
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=default_in)
    ap.add_argument("--output", default=default_out)
    args = ap.parse_args(argv)
    with open(args.input, "r", encoding="utf-8") as fh:
        catalog = json.load(fh)
    data = build(catalog)
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
    print(f"wrote {args.output}: {len(data['entries'])} models, "
          f"{os.path.getsize(args.output)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
