#!/usr/bin/env python3
"""可选插件框架（元数据 + 启用状态）。

设计约束：
- 纯数据模块，不 import gateway（避免循环导入）；持久化由 gateway 的 `_registry_save` 负责。
- 启用状态存 `registry.json` 的 `plugins.<id>.enabled`；默认关闭（可选启用）。
- 路由在应用启动时**全部注册**，处理器内部用 `is_enabled()` 做运行时门禁，
  因此启用/停用**无需重启**（不停机维护）。
"""

from __future__ import annotations

from typing import Any

# 每个插件：id / name / version / description / page（前端页面 key）/ level
PLUGIN_METAS: list[dict[str, Any]] = [
    {
        "id": "nekorouter",
        "name": "NekoRouter",
        "version": "1.0.0",
        "description": "高级网络控制 + OpenCode(Zen) 反代（/zen/v1/*）",
        "page": "nr",
        "level": "network",
    },
    {
        "id": "wsprobe",
        "name": "wsprobe",
        "version": "1.0.0",
        "description": "本地 LLM 与 GPU（T1 阶梯 / 显存 / 本地后端）",
        "page": "wsprobe",
        "level": "local",
    },
]

PLUGIN_IDS: frozenset[str] = frozenset(m["id"] for m in PLUGIN_METAS)


def meta(pid: str) -> dict[str, Any] | None:
    for item in PLUGIN_METAS:
        if item["id"] == pid:
            return dict(item)
    return None


def state_of(reg_data: dict[str, Any], pid: str) -> dict[str, Any]:
    plugins = reg_data.get("plugins")
    if not isinstance(plugins, dict):
        return {}
    entry = plugins.get(pid)
    return dict(entry) if isinstance(entry, dict) else {}


# 默认启用态：未显式配置时按此返回（wsprobe 默认开，nekorouter 默认关）
DEFAULT_ENABLED: dict[str, bool] = {"wsprobe": True, "nekorouter": False}


def is_enabled(reg_data: dict[str, Any], pid: str) -> bool:
    entry = state_of(reg_data, pid)
    if "enabled" in entry:
        return bool(entry["enabled"])
    return bool(DEFAULT_ENABLED.get(pid, False))


def enabled_map(reg_data: dict[str, Any]) -> dict[str, bool]:
    return {pid: is_enabled(reg_data, pid) for pid in PLUGIN_IDS}


def view(reg_data: dict[str, Any]) -> list[dict[str, Any]]:
    """管理面列表（含启用状态）。"""
    out: list[dict[str, Any]] = []
    for item in PLUGIN_METAS:
        row = dict(item)
        row["enabled"] = is_enabled(reg_data, item["id"])
        out.append(row)
    return out