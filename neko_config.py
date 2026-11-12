"""NekoOLMR 路径/配置发现。

原则：不硬编码绝对路径。任何文件/二进制的定位遵循统一搜索顺序，
使系统无论装在 $HOME、/opt 还是 /etc 都能用默认发现跑起来。

文件搜索顺序（首个存在者胜）：
  1. 环境变量显式覆盖
  2. $XDG_CONFIG_HOME/neko-olmr/   （默认 ~/.config/neko-olmr/）
  3. /etc/neko-olmr/
  4. /opt/neko-olmr/
  5. <repo-root>/config/           （仓内打包默认，兜底）

二进制搜索顺序：
  1. 环境变量
  2. 配置里的路径键（可选）
  3. PATH（shutil.which）
  4. 一组标准 bin 目录
"""
from __future__ import annotations

import os
import shutil

APP = "neko-olmr"


def repo_root() -> str:
    """仓根 = 本文件所在目录（neko_config.py 位于仓根）。"""
    return os.path.dirname(os.path.abspath(__file__))


def config_dirs() -> list[str]:
    """配置文件搜索目录，优先级从高到低（env 之外）。

    遵循 FHS：用户态 (~/.config) 高于系统级 (/etc)；/opt/ 放配置之外的
    二进制/数据，不入配置搜索（见 resolve_bin 的 _BIN_DIRS）。
    """
    xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return [
        os.path.join(xdg, APP),
        os.path.join("/etc", APP),
        os.path.join(repo_root(), "config"),
    ]


def find_file(name: str, env_var: str | None = None) -> str | None:
    """按名定位配置文件。env 覆盖 > 标准目录。返回首个存在的路径，找不到返回 None。"""
    if env_var:
        v = os.environ.get(env_var)
        if v and os.path.exists(v):
            return v
    for d in config_dirs():
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return None


def resolve_file(name: str, env_var: str | None = None, default: str | None = None) -> str:
    """定位配置文件；全找不到则回落 default（再不行用仓内 config/ 兜底）。"""
    p = find_file(name, env_var)
    if p:
        return p
    if default and os.path.exists(default):
        return default
    return os.path.join(config_dirs()[-1], name)


# 标准 bin 目录（用于二进制兜底查找）
_BIN_DIRS = [
    "/usr/local/bin",
    "/usr/bin",
    "/opt/neko-olmr/bin",
]


def resolve_bin(name: str, env_var: str | None = None) -> str:
    """定位可执行文件。env > PATH(which) > 标准 bin 目录。找不到返回原名（交由调用方报错）。"""
    if env_var:
        v = os.environ.get(env_var)
        if v and os.path.exists(v):
            return v
    found = shutil.which(name)
    if found:
        return found
    for d in _BIN_DIRS:
        p = os.path.join(d, name)
        if os.path.exists(p) and os.access(p, os.X_OK):
            return p
    return name
