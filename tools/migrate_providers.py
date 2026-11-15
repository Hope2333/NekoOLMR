#!/usr/bin/env python3
"""registry v1 → v2 迁移（registry-provider-teams, todo 3）。

把扁平 `models` 里 backend=online 的模型按 `(base_url, key_path, proxy)`
三元组归并为 `providers` 实体，并把 `online_groups` 顶层键改成 `teams`
策略壳。**只搬位置，不改任何值**：迁移后
`Registry.derived_models()` 必须与迁移前 `models` 逐字段相等，
`tools/snapshot_registry.py --compare` 45 条指纹全等。

迁移内容：
  a. `providers` = `Registry.providers_view()` 的合成结果（host slug 为 id，
     pid 冲突加 `-2`）；子条目只存与 provider 基座的差异键，`model_prefix`
     保留在子条目（pin 语义，绝不自动上移）。
  b. `teams`：每个原 `online_groups` 值 → `{kind:"policy", passthrough:true,
     members:[]}`，另加 `online_groups` 策略壳；删除顶层 `online_groups` 键
     （模型自带的 `group` 字段原样保留）。
  c. `image_models` 保留顶层（gateway 读顶层键），每条补 `provider_id`
     （按三元组匹配 pid，匹配不到 `local`）；不改既有值。
  d. `templates` 原样保留。

幂等：对已迁移文档再 `--apply` → `changes=0`，不写盘。

CLI:
  python3 tools/migrate_providers.py --dry-run   # 只打印归并方案
  python3 tools/migrate_providers.py --apply     # 备份 .bak-<ts> 后写盘

纯 stdlib + gateway.registry（纯逻辑模块）。
"""
from __future__ import annotations

import argparse
import json
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gateway.registry import Registry, load  # noqa: E402

DEFAULT_REGISTRY = ROOT / "gateway" / "registry.json"

TEAM_POLICY = {"kind": "policy", "passthrough": True, "members": []}


def _triple(cfg: dict[str, Any]) -> tuple:
    return (cfg.get("base_url"), cfg.get("key_path"), cfg.get("proxy"))


def _team_shell() -> dict[str, Any]:
    return deepcopy(TEAM_POLICY)


def plan_migration(data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """计算迁移后的文档（不落盘）。

    返回 ``(new_data, report)``。``report`` 含 providers/子条目/teams/image
    映射以及 ``changed``（是否需要写盘）；对已迁移文档 ``changed`` 为 False。
    """
    new = deepcopy(data)

    # a. providers：v1 由 providers_view() 合成；v2 原样保留（幂等）。
    reg = Registry("<plan>", new)
    providers = reg.providers_view()
    new["providers"] = providers

    # b. online_groups -> teams（只建壳；模型 group 字段不动）。
    groups = new.get("online_groups")
    if isinstance(groups, list):
        teams = deepcopy(new.get("teams") or {})
        teams.setdefault("online_groups", _team_shell())
        for name in groups:
            teams.setdefault(str(name), _team_shell())
        new["teams"] = teams
        del new["online_groups"]
    elif "teams" in data:
        new["teams"] = deepcopy(data["teams"])
    team_map: dict[str, dict[str, Any]] = {
        k: deepcopy(v) for k, v in (new.get("teams") or {}).items() if k != "online_groups"
    }

    # c. image_models：仅补 provider_id（按三元组反查 pid）。
    pid_by_triple: dict[tuple, str] = {}
    for pid, provider in providers.items():
        pid_by_triple.setdefault(_triple(provider), pid)
    image_map: dict[str, str] = {}
    for name, cfg in (new.get("image_models") or {}).items():
        if not isinstance(cfg, dict):
            continue
        pid = pid_by_triple.get(_triple(cfg), "local")
        if "provider_id" not in cfg:
            cfg["provider_id"] = pid
        image_map[name] = cfg["provider_id"]

    changed_fields: list[str] = []
    for key in ("providers", "teams", "image_models", "online_groups"):
        if data.get(key) != new.get(key):
            changed_fields.append(key)
    if data.get("models") != new.get("models"):
        changed_fields.append("models")

    report: dict[str, Any] = {
        "providers": providers,
        "provider_sizes": {pid: len(p.get("models") or {}) for pid, p in providers.items()},
        "teams": team_map,
        "image_models": image_map,
        "changed_fields": changed_fields,
        "changed": bool(changed_fields),
    }
    return new, report


def format_report(report: dict[str, Any]) -> str:
    sizes = ", ".join(f"{pid}({n})" for pid, n in report["provider_sizes"].items())
    teams = ", ".join(report["teams"]) or "(none)"
    images = ", ".join(f"{n}->{pid}" for n, pid in report["image_models"].items()) or "(none)"
    lines = [
        f"providers: {len(report['provider_sizes'])} [{sizes}]",
        f"teams: {teams} (+ online_groups policy shell, passthrough=true)",
        f"image_models provider_id: {images}",
    ]
    if report["changed"]:
        lines.append(f"changes: {len(report['changed_fields'])} "
                     f"({', '.join(report['changed_fields'])})")
    else:
        lines.append("changes: 0")
    return "\n".join(lines)


def apply_migration(path: str | Path) -> dict[str, Any]:
    """对 ``path`` 执行迁移；无变化时不写盘。返回 report。"""
    reg = load(path)
    new, report = plan_migration(reg.data)
    if not report["changed"]:
        return report
    # Registry.save(): 先备份 .bak-<ts>，再 re-split + 重算镜像 + 原子写。
    writer = Registry(path, new)
    writer.save()
    return report


def dry_run(path: str | Path) -> dict[str, Any]:
    reg = load(path)
    _, report = plan_migration(reg.data)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="registry v1 -> v2 provider/teams 迁移")
    parser.add_argument("--registry", default=str(DEFAULT_REGISTRY),
                        help="registry.json 路径（默认 gateway/registry.json）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只打印归并方案，不写盘（默认）")
    mode.add_argument("--apply", action="store_true", help="备份后写盘")
    args = parser.parse_args(argv)

    path = Path(args.registry)
    try:
        if args.apply:
            report = apply_migration(path)
            print(format_report(report))
            print(f"applied: {path} (changes={len(report['changed_fields'])})")
        else:
            report = dry_run(path)
            print(format_report(report))
            print(f"dry-run: {path} (未写盘)")
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
