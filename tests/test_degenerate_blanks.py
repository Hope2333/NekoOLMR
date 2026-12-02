"""退化守卫：空白洪流与极短行刷屏（样本来自 /home/miao/Music/文本文件.txt 的退化形态）"""
from gateway.degenerate import analyze


def test_blank_flood_cuts_before_flood():
    plan = "\n".join(f"{i}) plan line {i}" for i in range(1, 62))
    text = plan + "\n" + "\n" * 1400
    r = analyze(text)
    assert r["degenerate"] is True
    assert r["reason"] == "blank_run"
    assert r["cut"] <= len(plan) + 2
    assert r["ratio"] >= 0.6


def test_short_line_spam():
    text = "ok\n" + "继续\n" * 80
    r = analyze(text)
    assert r["degenerate"] is True
    assert r["reason"] == "short_repeat"


def test_normal_code_with_blanks_not_flagged():
    code = "\n".join(("def f%d():" % i if i % 5 else "") for i in range(80))
    assert analyze(code)["degenerate"] is False


def test_short_text_below_floor():
    assert analyze("继续\n继续\n")["degenerate"] is False
