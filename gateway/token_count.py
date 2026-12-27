"""DeepSeek V4 tokenizer 计数（可选依赖：`tokenizers` 库存在时启用，缺失时返回 None 由调用方回落启发式）。

词表来自 DeepSeek 官方下载的 `deepseek_v4_tokenizer.zip`（见同目录 README.md）。
"""

from __future__ import annotations

import os
import threading
from typing import Any

_TOKENIZER_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "tokenizers", "deepseek_v4", "tokenizer.json"
)
_LOCK = threading.Lock()
_TOKENIZER: Any = None
_TRIED = False


def _load() -> Any:
    global _TOKENIZER, _TRIED
    if _TRIED:
        return _TOKENIZER
    with _LOCK:
        if _TRIED:
            return _TOKENIZER
        _TRIED = True
        try:
            from tokenizers import Tokenizer  # type: ignore[import-not-found]

            if os.path.isfile(_TOKENIZER_FILE):
                _TOKENIZER = Tokenizer.from_file(_TOKENIZER_FILE)
        except Exception:
            _TOKENIZER = None
    return _TOKENIZER


def is_deepseek_model(name: Any) -> bool:
    """请求模型名/路由名是否属于 DeepSeek 家族（含别名 deepseek-v4-flash 等）。"""
    return "deepseek" in str(name or "").lower()


def available() -> bool:
    return _load() is not None


def count_text(text: Any) -> int | None:
    """用 DeepSeek V4 tokenizer 统计文本 token 数；库或词表不可用时返回 None。"""
    tok = _load()
    if tok is None:
        return None
    try:
        return len(tok.encode(str(text or ""), add_special_tokens=False).ids)
    except Exception:
        return None


def count_messages_tokens(messages: Any) -> int | None:
    """按与 gateway `_est_tokens` 相同的口径抽取 messages 文本并计数（不统计 role/工具调用开销）。"""
    pieces: list[str] = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        c = m.get("content")
        if isinstance(c, str):
            pieces.append(c)
        elif isinstance(c, list):
            for b in c:
                if isinstance(b, dict):
                    t = b.get("text") or b.get("content")
                    if isinstance(t, str):
                        pieces.append(t)
    if not pieces:
        return 0
    return count_text("\n".join(pieces))
