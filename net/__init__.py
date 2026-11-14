"""``net`` —— NekoOLMR 网络层（自 NekoRouter 私有仓原样迁入的地基模块）。

本包刻意保持**轻量**：
- 顶层只 re-export :mod:`net.linkparser` 的公开解析 API（纯解析，无网络/磁盘/store 依赖），
  便于 ``from net import parse_text, emit_yaml`` 这类调用。
- **不在 import 期**导入 :mod:`net.store` / :mod:`net.log`——二者各自有明确的使用时机
  （配置/状态持久化、日志装配），且 import 期必须零副作用（不建目录、不写文件、不起进程）。
- 需要时显式导入：``from net import store`` / ``from net import log``。

公开名（与 :mod:`net.linkparser.__all__` 一致）：见下 ``__all__``。
"""
from __future__ import annotations

from .linkparser import (
    DuplicateEvent,
    InvalidLink,
    Link,
    LinkParseError,
    ParseResult,
    SUPPORTED_SCHEMES,
    SUBSCRIPTION_SCHEMES,
    UnsupportedScheme,
    emit_yaml,
    parse_line,
    parse_lines,
    parse_text,
)

__all__ = [
    "SUPPORTED_SCHEMES",
    "SUBSCRIPTION_SCHEMES",
    "LinkParseError",
    "UnsupportedScheme",
    "InvalidLink",
    "Link",
    "DuplicateEvent",
    "ParseResult",
    "parse_line",
    "parse_lines",
    "parse_text",
    "emit_yaml",
]
