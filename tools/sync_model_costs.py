#!/usr/bin/env python3
"""把 registry 中模型的 cost 对齐 gateway/model_costs.json 的首方官方价。

规则：
- 只更新「价格字段」（input/output/cache_read/cache_write/reasoning/input_audio）与 currency；
- registry 独有的字段（time_tiers / tiers / context_over_200k）原样保留；
- 成本库 entries 已按「内置官方 CNY 价 → 一级/官方提供者 → 其余」排序，取第一条；
- 成本库查不到该模型时保持 registry 原值并提示。

用法::

    python3 tools/sync_model_costs.py [--check]
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REG = os.path.join(ROOT, "gateway", "registry.json")
DB = os.path.join(ROOT, "gateway", "model_costs.json")
PRICE_KEYS = ("input", "output", "cache_read", "cache_write", "reasoning", "input_audio")


def pick_entry(entries: list[dict]) -> dict | None:
    return entries[0] if entries else None


def merge_cost(old: dict | None, entry: dict) -> tuple[dict, list[str]]:
    new = dict(old or {})
    changes: list[str] = []
    for key in PRICE_KEYS:
        if key not in entry:
            continue
        val = entry[key]
        if new.get(key) != val:
            changes.append(f"{key}: {new.get(key)} -> {val}")
            new[key] = val
    cur = entry.get("currency")
    if cur:
        prev = new.get("currency")
        if cur != "USD":
            if prev != cur:
                changes.append(f"currency: {prev} -> {cur}")
                new["currency"] = cur
        elif prev not in (None, "USD"):
            changes.append(f"currency: {prev} -> USD")
            new["currency"] = "USD"
    return new, changes


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只报告差异，不写盘")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--registry", default=REG)
    args = ap.parse_args()

    registry = json.load(open(args.registry, encoding="utf-8"))
    entries = json.load(open(args.db, encoding="utf-8")).get("entries", {})

    total = 0
    untouched = []
    for mid, model in (registry.get("models") or {}).items():
        old = model.get("cost")
        if not old:
            continue
        entry = pick_entry(entries.get(mid) or [])
        if not entry:
            untouched.append(mid)
            continue
        new, changes = merge_cost(old, entry)
        if not changes:
            continue
        total += 1
        print(f"{mid}:")
        for c in changes:
            print(f"  - {c}")
        if not args.check:
            model["cost"] = new
            # 提供者覆盖里的同名模型同步更新
            for prov in (registry.get("providers") or {}).values():
                pm = (prov.get("models") or {}).get(mid)
                if isinstance(pm, dict) and pm.get("cost"):
                    pm["cost"] = dict(new)

    if untouched:
        print("成本库无条目（保持原值）:", ", ".join(untouched))
    if total == 0:
        print("OK: registry 成本与成本库首方价一致")
        return 0
    if args.check:
        print(f"差异 {total} 个模型（--check 未写盘）")
        return 1
    with open(args.registry, "w", encoding="utf-8") as f:
        json.dump(registry, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"已更新 {total} 个模型的成本 -> {args.registry}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
