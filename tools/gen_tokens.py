#!/usr/bin/env python3
"""从 webui/app.css 提取设计 token，生成 docs/TOKENS.md；--check 只校验是否最新。

用法:
  python3 tools/gen_tokens.py           # 写入 docs/TOKENS.md
  python3 tools/gen_tokens.py --check   # 文件落后则退出 1（CI 用）
"""
from __future__ import annotations
import re
import sys
from pathlib import Path

CSS = Path(__file__).resolve().parent.parent / "webui" / "app.css"
OUT = Path(__file__).resolve().parent.parent / "docs" / "TOKENS.md"


def parse(css: str) -> dict[str, dict[str, str]]:
    """按选择器块收集 --var 定义（:root / [data-theme=...] / .no-local）。"""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    blocks: dict[str, dict[str, str]] = {}
    i = 0
    while True:
        m = re.search(r"(:root[^{}]*|\[data-theme[^{}]*|body\.[^{}]*)\{", css[i:])
        if not m:
            break
        sel = " ".join(m.group(1).split())
        b = i + m.end() - 1
        depth, k = 0, b
        while k < len(css):
            if css[k] == "{":
                depth += 1
            elif css[k] == "}":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        body = css[b + 1:k]
        # 只取顶层声明（跳过嵌套块）
        flat, d = [], 0
        for ch in body:
            if ch == "{": d += 1
            elif ch == "}": d -= 1
            elif d == 0: flat.append(ch)
        vars_ = dict(re.findall(r"(--[A-Za-z0-9-]+)\s*:\s*([^;]+);", "".join(flat)))
        if vars_:
            blocks.setdefault(sel, {}).update({k2: v.strip() for k2, v in vars_.items()})
        i = k + 1
    return blocks


def render(blocks: dict[str, dict[str, str]]) -> str:
    total = len({k for b in blocks.values() for k in b})
    lines = [
        "# 设计 Token 表（自动生成，勿手改）",
        "",
        f"由 `python3 tools/gen_tokens.py` 从 `webui/app.css` 提取，共 **{total}** 个 token 名。",
        "新增/修改 token 后重新运行；`--check` 用于 CI 校验是否落后。",
        "",
    ]
    for sel, vars_ in blocks.items():
        lines.append(f"## `{sel}`")
        lines.append("")
        lines.append("| Token | 值 |")
        lines.append("| --- | --- |")
        for k, v in vars_.items():
            v2 = v.replace("|", "\\|")
            lines.append(f"| `{k}` | `{v2}` |")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    css = CSS.read_text(encoding="utf-8")
    md = render(parse(css))
    if "--check" in sys.argv:
        if not OUT.exists():
            print(f"MISSING {OUT}")
            return 1
        if OUT.read_text(encoding="utf-8") != md:
            print(f"STALE {OUT} — 请运行 python3 tools/gen_tokens.py")
            return 1
        print(f"TOKENS OK ({OUT})")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(md, encoding="utf-8")
    print(f"wrote {OUT} ({len(md.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())