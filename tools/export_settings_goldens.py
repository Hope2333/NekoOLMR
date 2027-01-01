#!/usr/bin/env python3
"""Export the settings golden (51 spec items / 8 groups / targets) for the Go
port from gateway/gateway.py (read-only, AST-literal extraction).

Usage:
  python3 tools/export_settings_goldens.py --write
  python3 tools/export_settings_goldens.py --check   # exit 1 on drift

Output: go/internal/settings/testdata/settings_spec.json
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "gateway" / "gateway.py"
OUT = ROOT / "go" / "internal" / "settings" / "testdata" / "settings_spec.json"

EXPECTED_ITEMS = 51
EXPECTED_GROUPS = 8


def _parse_targets(node: ast.AST) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if not isinstance(node, ast.Dict):
        raise SystemExit("_SETTING_TARGETS 不是 dict 字面量")
    for k, v in zip(node.keys, node.values):
        if k is None:
            raise SystemExit("_SETTING_TARGETS 不支持 ** 展开")
        key = ast.literal_eval(k)
        if not isinstance(v, ast.Tuple) or len(v.elts) != 2:
            raise SystemExit(f"_SETTING_TARGETS[{key!r}] 不是 (NAME, type) 元组")
        name = ast.literal_eval(v.elts[0])
        type_node = v.elts[1]
        type_name = type_node.id if isinstance(type_node, ast.Name) else ast.unparse(type_node)
        out[key] = [name, type_name]
    return out


def extract() -> dict:
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    spec = None
    labels = None
    targets = None
    for node in tree.body:
        name = None
        value = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name, value = node.target.id, node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name, value = node.targets[0].id, node.value
        if name == "_SETTINGS_SPEC" and value is not None:
            spec = ast.literal_eval(value)
        elif name == "_SETTINGS_GROUP_LABELS" and value is not None:
            labels = ast.literal_eval(value)
        elif name == "_SETTING_TARGETS" and value is not None:
            targets = _parse_targets(value)
    if spec is None or labels is None or targets is None:
        raise SystemExit("未能从 gateway.py 抽取 _SETTINGS_SPEC/_SETTINGS_GROUP_LABELS/_SETTING_TARGETS")
    return {"items": spec, "group_labels": [list(x) for x in labels], "targets": targets}


def render() -> str:
    data = extract()
    if len(data["items"]) != EXPECTED_ITEMS:
        raise SystemExit(f"settings spec 项数 = {len(data['items'])}，期望 {EXPECTED_ITEMS}")
    if len(data["group_labels"]) != EXPECTED_GROUPS:
        raise SystemExit(f"group label 数 = {len(data['group_labels'])}，期望 {EXPECTED_GROUPS}")
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--write", action="store_true", help="写 goldens 到 testdata")
    ap.add_argument("--check", action="store_true", help="重算并与现有 golden 逐字节比对（漂移 exit 1）")
    args = ap.parse_args()
    if not (args.write or args.check):
        ap.print_help()
        return 2
    rendered = render().encode("utf-8")
    if args.write:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_bytes(rendered)
        data = extract()
        print(f"wrote {OUT.relative_to(ROOT)} ({len(data['items'])} items, {len(data['group_labels'])} groups)")
    if args.check:
        if not OUT.exists():
            print(f"missing golden: {OUT}", file=sys.stderr)
            return 1
        current = OUT.read_bytes()
        if current != rendered:
            print(f"DRIFT: {OUT.relative_to(ROOT)} 与 gateway.py 不一致（重跑 --write）", file=sys.stderr)
            return 1
        data = extract()
        print(f"settings goldens OK ({len(data['items'])} items, {len(data['group_labels'])} groups)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
