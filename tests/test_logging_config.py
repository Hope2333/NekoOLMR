#!/usr/bin/env python3
"""gateway 日志配置契约测试（Round1 P1：print→logging）。

覆盖两点：
- NEKO_LOG_LEVEL 环境变量决定 logger 级别（默认 INFO）；
- handler 格式化器可用且不带异常，输出含 时间/级别/模块名/消息。
"""

from __future__ import annotations

import logging
import sys

import pytest

import gateway.gateway as gw


@pytest.fixture(autouse=True)
def _restore_level():
    """测试会改写 logger 级别，结束后还原，避免污染其它用例。"""
    before = gw.log.level
    yield
    gw.log.setLevel(before)


def test_log_level_from_env(monkeypatch):
    """NEKO_LOG_LEVEL=DEBUG → logger 级别 DEBUG；非法值回落 INFO。"""
    monkeypatch.setenv("NEKO_LOG_LEVEL", "DEBUG")
    gw._setup_logging()
    assert gw.log.level == logging.DEBUG

    monkeypatch.setenv("NEKO_LOG_LEVEL", "not-a-level")
    gw._setup_logging()
    assert gw.log.level == logging.INFO


def test_formatter_renders_without_error():
    """handler 输出到 stderr，格式化器能渲染带级别/名称/消息的记录。"""
    gw._setup_logging()
    handlers = [h for h in gw.log.handlers if getattr(h, "_neko_gateway", False)]
    assert handlers, "gateway logger 应挂载 _neko_gateway 标记的 handler"
    handler = handlers[0]
    assert isinstance(handler, logging.StreamHandler)
    assert handler.stream is sys.stderr

    record = logging.LogRecord(
        name="neko.gateway", level=logging.WARNING, pathname=__file__,
        lineno=1, msg="磁盘 %s 剩余不足 {hint}", args=("/tmp",), exc_info=None,
    )
    fmt = handler.formatter
    assert fmt is not None
    rendered = fmt.format(record)
    assert "WARNING" in rendered
    assert "neko.gateway" in rendered
    assert "磁盘 /tmp 剩余不足 {hint}" in rendered
