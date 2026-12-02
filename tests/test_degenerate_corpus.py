"""退化语料库回归：/home/miao/Music/文本文件.txt 的四类形态各一份"""
from pathlib import Path

from gateway.degenerate import analyze

CORPUS = Path(__file__).parent / "fixtures" / "degenerate-corpus.txt"


def _cases():
    parts = CORPUS.read_text(encoding="utf-8").split("===== case:")
    out = {}
    for chunk in parts[1:]:
        head, _, body = chunk.partition(" =====")
        num, _, label = head.strip().partition(" ")
        out[int(num)] = (label.strip(), body)
    return out


def test_corpus_blank_run():
    name, body = _cases()[1]
    r = analyze(body)
    # 数字行归一化后同形 → suffix_repeat 可能以更早 cut 胜出；两者皆为正确退化判定
    assert r["degenerate"], name
    assert r["reason"] in ("blank_run", "suffix_repeat"), name
    assert r["cut"] <= 2000, name


def test_corpus_short_repeat():
    name, body = _cases()[2]
    r = analyze(body)
    assert r["degenerate"] and r["reason"] == "short_repeat", name


def test_corpus_verbatim_loop():
    name, body = _cases()[3]
    r = analyze(body)
    assert r["degenerate"], name
    assert r["reason"] in ("suffix_repeat", "token_repeat", "shingle_repeat", "line_repeat"), name


def test_corpus_normal_not_flagged():
    name, body = _cases()[4]
    assert analyze(body)["degenerate"] is False, name
