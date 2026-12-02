"""生成退化（degeneration）检测与清理。

模型偶尔会陷入无限重复：同一段落、同一句引用、同一行列表反复输出，
直到撞上 max_tokens 才停。这类输出对下游毫无价值，还会污染会话与统计。

本模块只做纯文本判定，不依赖网关/网络，便于单测与回放：

- ``analyze(text, sensitivity)`` -> dict(degenerate, cut, reason, ratio)
- ``clean(text, sensitivity)``    -> (cleaned_text, info)

判定三类信号（取最早触发者）：
1. 行级重复：最近窗口内，同一非空行（长度 >= 20）重复 >= 5 次且占比 >= 45%。
2. 片段重复：按 60 字符滑窗切片，重复切片占比超过阈值
   （阈值 = 0.90 - 0.30 * sensitivity，默认 sensitivity=0.75 -> 0.675）。
3. 短串高频：同一 12 字符片段在末尾 400 字符内出现 >= 12 次。

cut 指向重复开始的位置，保留它之前的正常内容。
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

__all__ = ["analyze", "clean", "DEFAULTS"]

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "sensitivity": 0.75,
    "max_retries": 1,
}

_SHINGLE = 60
_SHINGLE_STEP = 20
_LINE_MIN_LEN = 20
_LINE_MIN_COUNT = 5
_LINE_RATIO = 0.45
_TOKEN_N = 24
_RUN_LEN = 12
_RUN_WINDOW = 400
_RUN_MIN_COUNT = 12


def _threshold(sensitivity: float) -> float:
    try:
        s = float(sensitivity)
    except (TypeError, ValueError):
        s = DEFAULTS["sensitivity"]
    s = max(0.0, min(1.0, s))
    return 0.90 - 0.30 * s


def _line_signal(text: str) -> tuple[bool, int, float]:
    lines = [ln.strip() for ln in text[-6000:].splitlines()]
    lines = [ln for ln in lines if len(ln) >= _LINE_MIN_LEN]
    if len(lines) < _LINE_MIN_COUNT:
        return False, 0, 0.0
    counter = Counter(lines)
    line, count = counter.most_common(1)[0]
    ratio = count / len(lines)
    if count >= _LINE_MIN_COUNT and ratio >= _LINE_RATIO:
        # cut 到该行第二次出现之前，保留第一份
        first = text.find(line)
        second = text.find(line, first + len(line)) if first >= 0 else -1
        cut = second if second >= 0 else len(text) - 6000
        return True, max(0, cut), ratio
    return False, 0, 0.0


def _shingle_signal(text: str, sensitivity: float) -> tuple[bool, int, float]:
    tail = text[-12000:]
    if len(tail) < _SHINGLE * 6:
        return False, 0, 0.0
    starts = list(range(0, len(tail) - _SHINGLE + 1, _SHINGLE_STEP))
    shingles = [tail[i:i + _SHINGLE] for i in starts]
    counter = Counter(shingles)
    dup = sum(v - 1 for v in counter.values() if v > 1)
    ratio = dup / max(1, len(shingles))
    if ratio >= _threshold(sensitivity):
        seen: dict[str, int] = {}
        cut_local = len(tail)
        for i, sh in zip(starts, shingles):
            if sh in seen:
                cut_local = min(cut_local, seen[sh])
            else:
                seen[sh] = i
        base = len(text) - len(tail)
        return True, max(0, base + cut_local), ratio
    return False, 0, ratio


def _run_signal(text: str) -> tuple[bool, int, float]:
    tail = text[-_RUN_WINDOW:]
    if len(tail) < _RUN_LEN * _RUN_MIN_COUNT:
        return False, 0, 0.0
    counter = Counter(tail[i:i + _RUN_LEN] for i in range(0, len(tail) - _RUN_LEN + 1, 4))
    frag, count = counter.most_common(1)[0]
    if count >= _RUN_MIN_COUNT:
        base = len(text) - len(tail)
        first = tail.find(frag)
        second = tail.find(frag, first + _RUN_LEN) if first >= 0 else -1
        cut = base + (second if second >= 0 else 0)
        return True, max(0, cut), count / max(1, len(tail))
    return False, 0, 0.0


def _token_signal(text: str, sensitivity: float) -> tuple[bool, int, float]:
    """Token n-gram 重复：对轻微改写（数字/个别词变化）导致的位移不敏感。"""
    tail = text[-12000:]
    toks: list[str] = []
    pos: list[int] = []
    for m in re.finditer(r"[0-9A-Za-z_]+|[\u4e00-\u9fff]", tail.lower()):
        toks.append(m.group(0))
        pos.append(m.start())
    if len(toks) < _TOKEN_N * 6:
        return False, 0, 0.0
    step = max(1, _TOKEN_N // 3)
    starts = list(range(0, len(toks) - _TOKEN_N + 1, step))
    grams = ["\u0001".join(toks[i:i + _TOKEN_N]) for i in starts]
    counter = Counter(grams)
    dup = sum(v - 1 for v in counter.values() if v > 1)
    ratio = dup / max(1, len(grams))
    if ratio >= _threshold(sensitivity):
        seen: dict[str, int] = {}
        cut_tok = len(toks)
        for i, g in zip(starts, grams):
            if g in seen:
                cut_tok = min(cut_tok, seen[g])
            else:
                seen[g] = i
        base = len(text) - len(tail)
        cut = base + (pos[cut_tok] if 0 <= cut_tok < len(pos) else 0)
        return True, max(0, cut), ratio
    return False, 0, ratio


def _suffix_signal(text: str) -> tuple[bool, int, float]:
    """归一化后的长后缀回溯：对「几乎逐字重复、只有数字/空白差异」的循环最敏感。"""
    norm = re.sub(r"\s+", " ", re.sub(r"\d+", "#", text))
    n = len(norm)
    for L in (1600, 1200, 900, 600, 400):
        if n < L * 2:
            continue
        pos = norm.find(norm[-L:], 0, n - L)
        if pos >= 0:
            cut = int((pos + L) * len(text) / n) if n else 0
            return True, max(0, min(len(text), cut)), 1.0
    return False, 0, 0.0


_BLANK_TAIL_MIN = 24      # 尾部连续空行阈值（空白洪流）
_BLANK_TAIL_RATIO = 0.6   # 尾部 60 行内空行占比阈值
_SHORT_LINE_MAX = 6       # 短行重复的行长上限（如「继续」）


def _blank_signal(text: str) -> tuple[bool, int, float]:
    """空白洪流：尾部连续空行过多，或尾部空行占比过高。cut 到洪流起点之前。"""
    lines = text.splitlines()
    if len(lines) < 30:
        return False, 0, 0.0
    run = 0
    for ln in reversed(lines):
        if not ln.strip():
            run += 1
        else:
            break
    tail = lines[-60:]
    blanks = sum(1 for ln in tail if not ln.strip())
    ratio = max(run / len(tail), blanks / len(tail))
    if run >= _BLANK_TAIL_MIN or blanks / len(tail) >= _BLANK_TAIL_RATIO:
        if run:
            cut = len(text) - sum(len(ln) + 1 for ln in lines[-run:])
        else:
            idx = len(lines) - len(tail) + next(i for i, ln in enumerate(tail) if not ln.strip())
            cut = sum(len(ln) + 1 for ln in lines[:idx])
        return True, max(0, cut), round(min(1.0, ratio), 3)
    return False, 0, 0.0


def _short_repeat_signal(text: str) -> tuple[bool, int, float]:
    """极短行重复（如「继续」刷屏）：1–6 字符的行 ≥12 次且占短行 ≥80%。"""
    lines = [ln.strip() for ln in text[-6000:].splitlines()]
    short = [ln for ln in lines if 1 <= len(ln) <= _SHORT_LINE_MAX]
    if len(short) < 16:
        return False, 0, 0.0
    line, count = Counter(short).most_common(1)[0]
    if count >= 12 and count / len(short) >= 0.8:
        first = text.find(line)
        second = text.find(line, first + len(line)) if first >= 0 else -1
        return True, max(0, second if second >= 0 else len(text)), round(count / len(short), 3)
    return False, 0, 0.0


def analyze(text: str, sensitivity: float = DEFAULTS["sensitivity"]) -> dict[str, Any]:
    if not isinstance(text, str) or len(text) < 200:
        return {"degenerate": False, "cut": len(text or ""), "reason": None, "ratio": 0.0}
    checks = [
        ("line_repeat", _line_signal(text)),
        ("shingle_repeat", _shingle_signal(text, sensitivity)),
        ("token_repeat", _token_signal(text, sensitivity)),
        ("suffix_repeat", _suffix_signal(text)),
        ("run_repeat", _run_signal(text)),
        ("blank_run", _blank_signal(text)),
        ("short_repeat", _short_repeat_signal(text)),
    ]
    hits = [(name, cut, ratio) for name, (hit, cut, ratio) in checks if hit]
    if not hits:
        worst = max((r for _n, (_h, _c, r) in checks), default=0.0)
        return {"degenerate": False, "cut": len(text), "reason": None, "ratio": worst}
    # 最早出现的重复起点作为 cut，理由取该信号名
    name, cut, ratio = min(hits, key=lambda h: h[1])
    return {"degenerate": True, "cut": int(cut), "reason": name, "ratio": round(float(ratio), 3)}


def _first_period(text: str, max_period: int = 2000) -> int:
    """检测最小重复周期（用于整体重复、cut=0 时保留一份）。"""
    limit = min(max_period, len(text) // 2)
    for period in range(8, limit + 1):
        if text[:period] == text[period:2 * period]:
            return period
    return 0


def clean(text: str, sensitivity: float = DEFAULTS["sensitivity"]) -> tuple[str, dict[str, Any]]:
    info = analyze(text, sensitivity)
    if not info["degenerate"]:
        return text, info
    cut = max(0, min(int(info["cut"]), len(text)))
    if cut < 24:
        # 全文都在重复：保留一个周期，而不是清成空串。
        period = _first_period(text)
        cut = period if period else min(len(text), 64)
    cleaned = text[:cut].rstrip()
    info = dict(info, removed=len(text) - len(cleaned), cut=cut)
    return cleaned, info