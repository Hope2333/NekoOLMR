#!/usr/bin/env python3
"""把 registry 中模型的 cost 对齐 gateway/model_costs.json 的首方官方价。

规则：
- 只更新「价格字段」（input/output/cache_read/cache_write/reasoning/input_audio）与 currency；
- registry 独有的字段（time_tiers / tiers / context_over_200k）原样保留；
- 成本库 entries 已按「内置官方 CNY 价 → 一级/官方提供者 → 其余」排序，取第一条；
- 成本库查不到该模型时保持 registry 原值并提示；
- v2 registry（有 ``providers`` 键）：online 模型 cost 真源是 provider 子条目覆盖；
  更新时无条件写入子条目覆盖（即使子条目原先没有 ``cost`` 键），保证重载后仍生效；
- 写盘：同目录 temp + fsync + ``os.replace`` 原子写，并保留 ``.bak-<ts>`` 备份。

用法::

    python3 tools/sync_model_costs.py [--check]
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REG = os.path.join(ROOT, "gateway", "registry.json")
DB = os.path.join(ROOT, "gateway", "model_costs.json")
PRICE_KEYS = ("input", "output", "cache_read", "cache_write", "reasoning", "input_audio")
_V2_META_KEYS = ("id", "models", "enabled", "provider_group")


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


def effective_models(registry: dict) -> dict:
    """与 gateway Registry._rebuild_mirror 一致的当前模型视图（v1 即顶层 models）。"""
    models = registry.get("models") or {}
    providers = registry.get("providers")
    if not isinstance(providers, dict):
        return models
    out: dict = {}
    for name, cfg in models.items():
        if str((cfg or {}).get("backend") or "").lower() != "online":
            out[name] = cfg
    for provider in providers.values():
        if not isinstance(provider, dict):
            continue
        if not bool(provider.get("enabled", True)):
            continue
        base = {
            k: v for k, v in provider.items()
            if k not in _V2_META_KEYS and v is not None
        }
        for child, override in (provider.get("models") or {}).items():
            merged = dict(base)
            merged.update(override or {})
            out[child] = merged
    return out


def _atomic_write(path: str, writer) -> None:
    """同目录 temp + fsync + os.replace；失败清理 tmp，原文件不受影响。"""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=directory, prefix=f".{os.path.basename(path)}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            writer(fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_json_atomic(path: str, data: dict) -> None:
    def _dump(fh) -> None:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    _atomic_write(path, _dump)


def write_text_atomic(path: str, text: str) -> None:
    _atomic_write(path, lambda fh: fh.write(text))


def _backup(path: str) -> str:
    ts = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    bak = f"{path}.bak-{ts}"
    n = 1
    while os.path.exists(bak):
        bak = f"{path}.bak-{ts}-{n}"
        n += 1
    with open(path, "r", encoding="utf-8") as fh:
        original = fh.read()
    write_text_atomic(bak, original)
    return bak


def _set_cost(registry: dict, mid: str, new: dict) -> None:
    """更新顶层镜像（若存在）与 v2 provider 子条目覆盖（无条件写入 cost）。"""
    tm = (registry.get("models") or {}).get(mid)
    if isinstance(tm, dict):
        tm["cost"] = dict(new)
    providers = registry.get("providers")
    if not isinstance(providers, dict):
        return
    for prov in providers.values():
        if not isinstance(prov, dict):
            continue
        pm = (prov.get("models") or {}).get(mid)
        if isinstance(pm, dict):
            pm["cost"] = dict(new)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只报告差异，不写盘")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--registry", default=REG)
    args = ap.parse_args(argv)

    with open(args.registry, encoding="utf-8") as fh:
        registry = json.load(fh)
    with open(args.db, encoding="utf-8") as fh:
        entries = json.load(fh).get("entries", {})

    total = 0
    untouched = []
    for mid, model in effective_models(registry).items():
        if not isinstance(model, dict):
            continue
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
            _set_cost(registry, mid, new)

    if untouched:
        print("成本库无条目（保持原值）:", ", ".join(untouched))
    if total == 0:
        print("OK: registry 成本与成本库首方价一致")
        return 0
    if args.check:
        print(f"差异 {total} 个模型（--check 未写盘）")
        return 1
    bak = _backup(args.registry)
    print(f"apply: backup -> {bak}")
    write_json_atomic(args.registry, registry)
    print(f"已更新 {total} 个模型的成本 -> {args.registry}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
