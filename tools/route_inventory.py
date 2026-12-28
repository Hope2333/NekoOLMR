#!/usr/bin/env python3
"""Route inventory — 从 gateway/gateway.py 的装饰器清点 HTTP 路由 → contracts/routes.json。

口径（与 docs/CONTRACT.md 一致）：
- 路由条目 = `@app.<get|post|put|delete|patch|head|options>("<path>")` 每条 1 条；
- `@app.api_route("<path>", methods=[...])` 按 methods 展开为多条（标记 api_route=true）；
- `@app.middleware` / `@app.exception_handler` 等非路由装饰器只计入 meta，不进 routes。

用法：
  python3 tools/route_inventory.py           # 重新生成 contracts/routes.json
  python3 tools/route_inventory.py --check   # 与仓内文件比对；一致 exit 0，漂移 exit 1
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "gateway" / "gateway.py"
OUT = ROOT / "contracts" / "routes.json"

ROUTE_RE = re.compile(r'^@app\.(get|post|put|delete|patch|head|options)\(\s*"([^"]+)"')
API_ROUTE_RE = re.compile(r'^@app\.api_route\(\s*"([^"]+)"\s*,\s*methods\s*=\s*\[([^\]]*)\]')
ANY_APP_RE = re.compile(r"^@app\.")
DEF_RE = re.compile(r"^(?:async\s+)?def\s+([A-Za-z_]\w*)")


def _handler_after(lines: list[str], i: int) -> str:
    for j in range(i + 1, min(i + 8, len(lines))):
        m = DEF_RE.match(lines[j])
        if m:
            return m.group(1)
    return ""


def parse() -> dict:
    lines = SRC.read_text(encoding="utf-8").splitlines()
    routes: list[dict] = []
    route_lines = 0
    other_lines = 0
    api_expanded: list[str] = []
    for i, line in enumerate(lines):
        m = ROUTE_RE.match(line)
        if m:
            route_lines += 1
            routes.append({
                "method": m.group(1).upper(),
                "path": m.group(2),
                "handler": _handler_after(lines, i),
                "line": i + 1,
            })
            continue
        m = API_ROUTE_RE.match(line)
        if m:
            route_lines += 1
            api_expanded.append(m.group(1))
            handler = _handler_after(lines, i)
            for method in re.findall(r'"([A-Za-z]+)"', m.group(2)):
                routes.append({
                    "method": method.upper(),
                    "path": m.group(1),
                    "handler": handler,
                    "line": i + 1,
                    "api_route": True,
                })
            continue
        if ANY_APP_RE.match(line):
            other_lines += 1
    routes.sort(key=lambda r: (r["path"], r["method"]))
    return {
        "count": len(routes),
        "meta": {
            "source": "gateway/gateway.py",
            "route_decorator_lines": route_lines,
            "non_route_decorator_lines": other_lines,
            "app_decorator_lines": route_lines + other_lines,
            "api_route_paths": api_expanded,
        },
        "routes": routes,
    }


def dumps(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str]) -> int:
    check = "--check" in argv
    fresh = parse()
    text = dumps(fresh)
    if check:
        if not OUT.exists():
            print(f"FAIL: {OUT.relative_to(ROOT)} 不存在")
            return 1
        current = OUT.read_text(encoding="utf-8")
        if current == text:
            print(f"OK: routes.json 一致（count={fresh['count']}, decorator_lines={fresh['meta']['app_decorator_lines']}）")
            return 0
        try:
            old = json.loads(current)
            old_keys = {(r.get("method"), r.get("path")) for r in old.get("routes", [])}
        except Exception:
            old_keys = set()
        new_keys = {(r["method"], r["path"]) for r in fresh["routes"]}
        added = sorted(new_keys - old_keys)
        removed = sorted(old_keys - new_keys)
        print(f"FAIL: routes.json 漂移（+{len(added)} / -{len(removed)}）")
        for a in added[:10]:
            print("  +", *a)
        for r in removed[:10]:
            print("  -", *r)
        return 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: count={fresh['count']} "
          f"(routes={fresh['meta']['route_decorator_lines']} lines, "
          f"non-route={fresh['meta']['non_route_decorator_lines']})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
