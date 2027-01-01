#!/usr/bin/env python3
"""registry v2 → opencode.json 的 neko-olmr 模型段同步器（registry-provider-teams, todo 17）。

只生成 ``providers.neko-olmr.models``（新 schema）或 ``provider.neko-olmr.models``
（旧 schema，自动兼容、新 schema 优先），其它键（npm/name/options 或
name/package/settings、其它 provider）原样保留；**不写 key**（apiKey 由现文件
自带，本工具不增不改不删）。

可见性
------
* 文本模型：``registry.models()`` 的镜像名；若该名字本身就是 ``kind == "gp"``
  的团组 canonical，且 ``teams[canon].passthrough`` 不为真 → 不写入
  （当前只有 ``google-aistudio`` 命中：它是 gp 组，passthrough=false）。
* 图像模型：``registry.data["image_models"]`` 全部写入（它们不在 models 镜像里，
  但同样是 registry v2 的事实源，/v1/images/* 依赖这些 id）。

limit 必填
----------
每条生成/保留的条目都保证有 ``limit.context`` 与 ``limit.output``：

* 已存在的条目 **fill-only**：已有值一律不动（registry 的 note 明确
  「ctx/能力以 opencode.json 为真值」，覆盖会回退），只在缺失时补：
  context ← ``resolve_model(name).get("ctx")`` 或 cfg ctx，缺省 32768；
  output ← cfg ``max_output``，缺省 32768。
* 新条目：context 同上；output ← ``max_output``，缺省 32768。

保留性条目
----------
opencode.json 里存在、但 registry 不可见的条目（手工别名/临时模型）**原样
保留**——只增改不删。

CLI::

    python3 tools/sync_opencode.py --dry-run   # 默认，只打印 diff，不写盘
    python3 tools/sync_opencode.py --apply     # 备份 opencode.json.bak-<ts> 后写盘

退出码：0 成功（含无变化）；1 I/O 或文档结构错误。
纯 stdlib + gateway.registry（纯逻辑模块）。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from copy import deepcopy
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gateway.registry import load  # noqa: E402

DEFAULT_REGISTRY = ROOT / "gateway" / "registry.json"
PROVIDER_ID = "neko-olmr"

#: context 缺省：registry 未声明 ctx 时的兜底（与现有本地模型段一致）。
DEFAULT_CONTEXT = 32768
#: output 缺省：现有 opencode.json 使用最多的 output 值。
DEFAULT_OUTPUT = 32768


def default_opencode_path() -> Path:
    """运行时解析（测试可 monkeypatch HOME 后复用默认值）。"""
    return Path.home() / ".config" / "opencode" / "opencode.json"


# ---- 生成 -----------------------------------------------------------------


def _is_gp_hidden(name: str, teams: dict[str, Any]) -> bool:
    """名字本身是 gp 团组 canonical 且未开透传 → 不写入主可见集。

    只有 canonical 自己（``google-aistudio``）会被隐藏；gp 组的普通成员
    （``members`` 里的 ``model:xxx``）仍按各自名字写入。
    """
    team = teams.get(name)
    if not isinstance(team, dict):
        return False
    if team.get("kind") != "gp":
        return False
    return team.get("passthrough") is not True


def visible_models(reg: Any) -> dict[str, tuple[dict[str, Any], bool]]:
    """``{模型名: (cfg, is_image)}``，按 registry 顺序，保持 CLI 输出稳定。"""
    data = getattr(reg, "data", {}) or {}
    teams = data.get("teams") or {}
    out: dict[str, tuple[dict[str, Any], bool]] = {}
    for name, cfg in reg.models().items():
        cfg = cfg or {}
        if _is_gp_hidden(name, teams):
            continue
        out[name] = (cfg, False)
    for name, cfg in (data.get("image_models") or {}).items():
        if name in out or not isinstance(cfg, dict):
            continue
        out[name] = (cfg, True)
    return out


def _resolved_ctx(reg: Any, name: str, cfg: dict[str, Any], is_image: bool) -> int:
    value: Any = None
    if not is_image:
        try:
            value = (reg.resolve_model(name) or {}).get("ctx")
        except (KeyError, ValueError):
            value = None
    if value is None:
        value = cfg.get("ctx")
    try:
        ctx = int(value)
    except (TypeError, ValueError):
        return DEFAULT_CONTEXT
    return ctx if ctx > 0 else DEFAULT_CONTEXT


def _default_output(cfg: dict[str, Any]) -> int:
    try:
        value = int(cfg.get("max_output"))
    except (TypeError, ValueError):
        return DEFAULT_OUTPUT
    return value if value > 0 else DEFAULT_OUTPUT


def _humanize(name: str) -> str:
    """新条目的 display name：``agnes-2.5-flash`` → ``Agnes 2.5 Flash``。"""
    stem = name.rsplit("/", 1)[-1].replace("_", "-")
    words = [w for w in stem.split("-") if w]
    pretty = [
        w.upper() if (w.isdigit() or (len(w) <= 2 and w.isalpha()))
        else (w[:1].upper() + w[1:])
        for w in words
    ]
    return " ".join(pretty) or name


def _fill_limits(entry: dict[str, Any], reg: Any, name: str,
                 cfg: dict[str, Any], is_image: bool) -> list[str]:
    """补全缺失的 limit 字段，返回实际改动的字段名；已有值绝不覆盖。"""
    changed: list[str] = []
    limit = entry.get("limit")
    if not isinstance(limit, dict):
        limit = {}
        entry["limit"] = limit
        changed.append("limit")
    if limit.get("context") in (None, "", 0):
        limit["context"] = _resolved_ctx(reg, name, cfg, is_image)
        changed.append("limit.context")
    if limit.get("output") in (None, "", 0):
        limit["output"] = _default_output(cfg)
        changed.append("limit.output")
    return changed


def _new_entry(reg: Any, name: str, cfg: dict[str, Any], is_image: bool,
               *, new_schema: bool = False) -> dict[str, Any]:
    if new_schema:
        modalities = cfg.get("modalities")
        modalities = modalities if isinstance(modalities, dict) else {}
        input_mods = modalities.get("input")
        output_mods = modalities.get("output")
        capabilities: dict[str, Any] = {}
        if isinstance(cfg.get("tool_call"), bool):
            capabilities["tools"] = cfg["tool_call"]
        capabilities["input"] = (
            list(input_mods) if isinstance(input_mods, list) and input_mods else ["text"]
        )
        capabilities["output"] = (
            list(output_mods) if isinstance(output_mods, list) and output_mods else ["text"]
        )
        if "reasoning" in cfg:
            supported = cfg["reasoning"] if isinstance(cfg["reasoning"], bool) else False
            capabilities["reasoning"] = {"supported": supported}
        entry: dict[str, Any] = {
            "modelID": name,
            "name": _humanize(name),
            "limit": {
                "context": _resolved_ctx(reg, name, cfg, is_image),
                "output": _default_output(cfg),
            },
            "capabilities": capabilities,
        }
    else:
        entry = {
            "name": _humanize(name),
            "limit": {
                "context": _resolved_ctx(reg, name, cfg, is_image),
                "output": _default_output(cfg),
            },
        }
        for flag in ("tool_call", "reasoning", "attachment"):
            if isinstance(cfg.get(flag), bool):
                entry[flag] = cfg[flag]
    if isinstance(cfg.get("cost"), dict):
        entry["cost"] = deepcopy(cfg["cost"])
    return entry


def _provider_container(doc: dict[str, Any]) -> tuple[str, dict[str, Any], bool]:
    """定位 neko-olmr provider 段：返回 (顶层键, 容器, 是否新 schema)。

    优先新 schema ``providers``；两者都在时先用 ``providers``，其次回退旧
    ``provider``。都不含 neko-olmr 时报错。
    """
    for key in ("providers", "provider"):
        container = doc.get(key)
        if isinstance(container, dict) and isinstance(container.get(PROVIDER_ID), dict):
            return key, container, key == "providers"
    raise ValueError(
        f"opencode.json 缺少 providers.{PROVIDER_ID} 或 provider.{PROVIDER_ID}"
    )


def plan(doc: dict[str, Any], reg: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """计算同步后的完整 opencode.json 文档（不落盘）。

    ``doc`` 必须是解析后的 dict；返回 ``(new_doc, report)``。
    """
    new = deepcopy(doc)
    _key, container, new_schema = _provider_container(new)
    provider = container[PROVIDER_ID]
    current = provider.get("models")
    if not isinstance(current, dict):
        current = {}
    visible = visible_models(reg)

    generated: dict[str, dict[str, Any]] = {}
    updated: dict[str, list[str]] = {}
    for name, (cfg, is_image) in visible.items():
        if name in current and isinstance(current[name], dict):
            entry = deepcopy(current[name])
            entry.setdefault("name", _humanize(name))
            if new_schema:
                entry.setdefault("modelID", name)
            fields = _fill_limits(entry, reg, name, cfg, is_image)
            if fields:
                updated[name] = fields
        else:
            entry = _new_entry(reg, name, cfg, is_image, new_schema=new_schema)
        generated[name] = entry

    retained: list[str] = [k for k in current if k not in generated]
    added: list[str] = [k for k in generated if k not in current]

    # 顺序：沿用现文件顺序（生成+保留），新模型按名字追加（稳定、幂等）。
    models: dict[str, Any] = {}
    for key, value in current.items():
        models[key] = generated.get(key, deepcopy(value))
    for key in sorted(added):
        models[key] = generated[key]

    provider["models"] = models

    missing = [
        key for key, entry in generated.items()
        if not isinstance(entry.get("limit"), dict)
        or entry["limit"].get("context") in (None, "", 0)
        or entry["limit"].get("output") in (None, "", 0)
    ]
    report: dict[str, Any] = {
        "current": len(current),
        "generated": len(generated),
        "added": added,
        "retained": retained,
        "updated": updated,
        "missing_limits": missing,
        "changed": models != current,
        "models": models,
    }
    return new, report


# ---- 落盘 -----------------------------------------------------------------


def _read(path: Path) -> dict[str, Any]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError(f"{path} 顶层不是 JSON object")
    return doc


def _backup_path(path: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    candidate = path.with_name(f"{path.name}.bak-{stamp}")
    n = 1
    while candidate.exists():
        candidate = path.with_name(f"{path.name}.bak-{stamp}-{n}")
        n += 1
    return candidate


def apply(path: Path, registry_path: Path = DEFAULT_REGISTRY) -> dict[str, Any]:
    """读 → 规划 → 有变化才备份并原子写。返回 report（含 backup 键）。"""
    doc = _read(path)
    reg = load(registry_path)
    new_doc, report = plan(doc, reg)
    report["backup"] = None
    if report["changed"]:
        backup = _backup_path(path)
        backup.write_bytes(path.read_bytes())
        report["backup"] = str(backup)
        tmp = path.with_name(f".{path.name}.tmp-{time.time_ns()}")
        tmp.write_text(json.dumps(new_doc, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        tmp.replace(path)
    return report


def format_report(report: dict[str, Any], *, dry_run: bool) -> str:
    lines = [
        f"neko-olmr.models: {report['current']} → {report['generated']} "
        f"(+{len(report['added'])} 新增, {len(report['retained'])} 保留, "
        f"{len(report['updated'])} 补 limit)",
    ]
    for key in report["added"]:
        lines.append(f"+ {key}")
    for key, fields in report["updated"].items():
        lines.append(f"~ {key}: {', '.join(fields)}")
    for key in report["retained"]:
        lines.append(f"= {key} (非 registry 来源，原样保留)")
    if not report["changed"]:
        lines.append("diff: 0")
    if report["missing_limits"]:
        lines.append(f"ERROR 生成条目缺 limit ({len(report['missing_limits'])}): "
                     + ", ".join(report["missing_limits"]))
    if report.get("backup"):
        lines.append(f"backup: {report['backup']}")
    lines.append("dry-run: 未写盘" if dry_run else "applied")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="registry v2 → opencode.json neko-olmr 模型段")
    parser.add_argument("--registry", default=str(DEFAULT_REGISTRY),
                        help="registry.json 路径（默认 gateway/registry.json）")
    parser.add_argument("--opencode", default=None,
                        help="opencode.json 路径（默认 $HOME/.config/opencode/opencode.json）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只打印 diff，不写盘（默认）")
    mode.add_argument("--apply", action="store_true", help="备份后写盘")
    args = parser.parse_args(argv)

    target = Path(args.opencode) if args.opencode else default_opencode_path()
    registry_path = Path(args.registry)
    try:
        if args.apply:
            report = apply(target, registry_path)
        else:
            doc = _read(target)
            reg = load(registry_path)
            _, report = plan(doc, reg)
            report["backup"] = None
        print(format_report(report, dry_run=not args.apply))
        print(f"{'applied' if args.apply else 'dry-run'}: {target}")
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
