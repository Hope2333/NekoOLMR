#!/usr/bin/env python3
"""M0 契约字段自省：compile_graph 输出 vs docs/REWRITE-STUDY.md §4 冻结表。

离线运行，不依赖网关/网络/上游。输出 JSON 报告到 stdout（或 --out 文件）。
字段集合必须与 §4 冻结表逐字段一致；漂移则 exit 1。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from gateway.bluegraph import compile_graph, preset_graph  # noqa: E402
from gateway.registry import CURRENT_SCHEMA_VERSION  # noqa: E402

# docs/REWRITE-STUDY.md §4 冻结表（逐字段），改动需 ADR。
CONTRACT: dict = {
    "retry": {
        "keys": {"on", "max", "ignore_retry_after", "no_cooldown", "hedge", "budget"},
        "on_classes": {"rate_limit", "server", "timeout"},
        "action_keys": {"kind", "wait_ms", "max", "ignore_retry_after", "no_cooldown"},
        "hedge_keys": {"n", "delay_ms", "adaptive", "max_parallel"},
        "budget_keys": {"max_wall_s", "max_waves", "max_parallel"},
    },
    "limits_keys": set(),
    "notify_keys": set(),
    "ctx_range": {"min", "max"},  # 蓝图层字段（gateway._validate_blueprint_spec），不入 compile 输出
    "error_types": {
        "neko.upstream_error", "neko.local_rate_limit", "neko.retry_budget_exhausted",
    },
    "sse_frames": ["data: [DONE]", "event:"],
    "route_keys": ["sid", "model", "passthrough", "/GP"],
}
PRESETS = ["instant", "hedged", "accelerate", "backoff", "strict", "cost-saver", "off"]


def _keys(d) -> set:
    return set(d) if isinstance(d, dict) else set()


def check() -> tuple[dict, list[str]]:
    errs: list[str] = []
    seen: dict[str, dict] = {}
    for kind in PRESETS:
        g = preset_graph(kind)
        out, err = compile_graph(g)
        if err:
            errs.append(f"preset {kind}: compile error {err}")
            continue
        seen[kind] = out
        if _keys(out) != {"retry", "limits", "notify"}:
            errs.append(f"{kind}: top keys={sorted(out)} != retry/limits/notify")
        r = out.get("retry", {})
        if not _keys(r) <= CONTRACT["retry"]["keys"]:
            errs.append(f"{kind}: retry keys={sorted(r)} ⊄ {sorted(CONTRACT['retry']['keys'])}")
        on = r.get("on", {})
        if _keys(on) != CONTRACT["retry"]["on_classes"]:
            errs.append(f"{kind}: on classes={sorted(on)}")
        for cls, actions in on.items():
            for a in actions or []:
                if not _keys(a) <= CONTRACT["retry"]["action_keys"]:
                    errs.append(f"{kind}/{cls}: action keys={sorted(a)} ⊄ action contract")
        for sub, key in (("hedge", "hedge_keys"), ("budget", "budget_keys")):
            if sub in r and not _keys(r[sub]) <= CONTRACT["retry"][key]:
                errs.append(f"{kind}/{sub}: keys={sorted(r[sub])} ⊄ contract")
        if not _keys(out.get("limits", {})) <= CONTRACT["limits_keys"]:
            errs.append(f"{kind}: limits keys={sorted(out.get('limits', {}))} ⊄ contract")
        if not _keys(out.get("notify", {})) <= CONTRACT["notify_keys"]:
            errs.append(f"{kind}: notify keys={sorted(out.get('notify', {}))} ⊄ contract")

    # 源码侧不变量（错误类型 / SSE 帧 / 路由键）——文本存在性检查，非行为测试。
    src = (ROOT / "gateway/gateway.py").read_text(encoding="utf-8")
    for t in CONTRACT["error_types"]:
        if t not in src:
            errs.append(f"gateway.py 缺 error.type {t}")
    for f in CONTRACT["sse_frames"]:
        if f not in src:
            errs.append(f"gateway.py 缺 SSE 帧 {f}")
    if CURRENT_SCHEMA_VERSION != 1:
        errs.append(f"CURRENT_SCHEMA_VERSION={CURRENT_SCHEMA_VERSION} != 1")

    def _jsonable(o):
        if isinstance(o, set):
            return sorted(o)
        raise TypeError(repr(o))

    report = {
        "frozen_at": "2026-11-17",
        "current_schema_version": CURRENT_SCHEMA_VERSION,
        "contract": CONTRACT,
        "presets_checked": seen,
        "errors": errs,
        "ok": not errs,
    }
    return report, errs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", help="写 JSON 报告到文件")
    args = ap.parse_args()
    report, errs = check()
    def _default(o):
        if isinstance(o, set):
            return sorted(o)
        raise TypeError(repr(o))

    text = json.dumps(report, ensure_ascii=False, indent=2, default=_default) + "\n"
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 1 if errs else 0


if __name__ == "__main__":
    raise SystemExit(main())
