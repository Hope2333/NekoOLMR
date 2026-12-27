"""DeepSeek V4 精确 tokenizer 计数（gateway/token_count.py）与 _est_tokens 接线测试。"""

from __future__ import annotations

import gateway.gateway as gw
from gateway import token_count


def test_is_deepseek_model():
    assert token_count.is_deepseek_model("deepseek-flash")
    assert token_count.is_deepseek_model("deepseek-v4-flash")
    assert token_count.is_deepseek_model("deepseek-v4.1-flash-1214")
    assert not token_count.is_deepseek_model("gemini-2.5-pro")
    assert not token_count.is_deepseek_model(None)


def test_count_text_unavailable_returns_none(monkeypatch):
    monkeypatch.setattr(token_count, "_TOKENIZER", None)
    monkeypatch.setattr(token_count, "_TRIED", True)
    assert token_count.available() is False
    assert token_count.count_text("hello") is None
    assert token_count.count_messages_tokens([{"role": "user", "content": "hello"}]) is None


def test_count_text_real_or_skipped():
    """tokenizers 库可用（生产 venv）时验证真实计数；测试 venv 无库则跳过。"""
    if not token_count.available():
        return
    assert token_count.count_text("Hello!") == 2
    assert token_count.count_text("你好世界") == 2
    assert token_count.count_text("1234567890") == 4
    n = token_count.count_messages_tokens(
        [{"role": "user", "content": "Hello!"}, {"role": "user", "content": "你好世界"}]
    )
    assert n is not None and n > 0
    assert n == token_count.count_text("Hello!\n你好世界")


def test_est_tokens_deepseek_uses_tokenizer(monkeypatch):
    monkeypatch.setattr(token_count, "count_text", lambda text: 42)
    body = {"model": "deepseek-flash", "messages": [{"role": "user", "content": "a" * 400}]}
    assert gw._est_tokens(body) == 42


def test_est_tokens_deepseek_falls_back_when_unavailable(monkeypatch):
    monkeypatch.setattr(token_count, "count_text", lambda text: None)
    body = {"model": "deepseek-v4-flash", "messages": [{"role": "user", "content": "a" * 400}]}
    assert gw._est_tokens(body) == 100


def test_est_tokens_non_deepseek_keeps_heuristic(monkeypatch):
    monkeypatch.setattr(token_count, "count_text", lambda text: 999)
    body = {"model": "gemini-2.5-pro", "messages": [{"role": "user", "content": "a" * 400}]}
    assert gw._est_tokens(body) == 100


def test_est_tokens_empty_and_multimodal():
    assert gw._est_tokens({"model": "deepseek-flash", "messages": []}) == 0
    body = {
        "model": "gemini-2.5-pro",
        "messages": [{"role": "user", "content": [{"type": "text", "text": "x" * 80}]}],
    }
    assert gw._est_tokens(body) == 20
