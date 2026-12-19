#!/usr/bin/env python3
"""审计 R4#6/#7：netctl 只读文件尾部（不整份 read_text）。"""

from __future__ import annotations

from pathlib import Path

import gateway.netctl as nc


def test_tail_lines_returns_last_n(tmp_path: Path) -> None:
    p = tmp_path / "hist.jsonl"
    p.write_text("\n".join(f'{{"i":{i}}}' for i in range(5000)) + "\n", encoding="utf-8")
    lines = nc._tail_lines(p, 20)
    assert len(lines) == 20
    assert lines[-1] == '{"i":4999}'


def test_tail_lines_small_file(tmp_path: Path) -> None:
    p = tmp_path / "mihomo.log"
    p.write_text("a\nb\nc\n", encoding="utf-8")
    assert nc._tail_lines(p, 200) == ["a", "b", "c"]


def test_tail_lines_drops_partial_head(tmp_path: Path) -> None:
    p = tmp_path / "x.log"
    p.write_text("x" * 300 + "\nlast\n", encoding="utf-8")
    assert nc._tail_lines(p, 1, chunk=4) == ["last"]
