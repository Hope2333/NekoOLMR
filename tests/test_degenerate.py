"""退化检测/清理纯函数测试。"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from gateway import degenerate as dg


def test_normal_text_not_flagged():
    text = (
        "自组织临界性指系统自发演化到临界态，呈现幂律雪崩分布。"
        "神经元雪崩实验显示皮层网络处于临界点附近，兼具最大动态范围与信息传递能力。"
        "与稳定态相比，临界态在扰动下不易饱和，也不至于完全失活。"
        "开放问题包括临界性的因果作用、尺度与观测偏差等。" * 2
    )
    info = dg.analyze(text)
    assert info["degenerate"] is False
    out, info2 = dg.clean(text)
    assert out == text and info2["degenerate"] is False


def test_repeated_line_flagged_and_trimmed():
    block = "参考列表：Shao & Shao 2003; Beggs & Plenz 2003; Cua et al. 2017; Shlens 2010 review."
    text = "开头正常的一段分析文字。" + "\n" + (block + "\n") * 8
    info = dg.analyze(text)
    assert info["degenerate"] is True
    assert info["reason"] in {"line_repeat", "shingle_repeat", "run_repeat"}
    out, info2 = dg.clean(text)
    assert len(out) < len(text)
    assert out.startswith("开头正常的一段分析文字")
    assert block not in out or out.count(block) <= 1


def test_varied_but_repeating_blocks_flagged():
    para = (
        "Let's start by understanding the task. This is research task 053 on self-organized "
        "criticality in the nervous system. I need to create a Markdown report with core data "
        "with URLs, functional implications, comparison with stable states, and open problems. "
    )
    text = "".join(para.replace("053", str(i)) for i in range(12))
    info = dg.analyze(text)
    assert info["degenerate"] is True
    out, _ = dg.clean(text)
    assert len(out) < len(text)


def test_short_text_never_flagged():
    assert dg.analyze("短短一句话。")["degenerate"] is False
    assert dg.analyze("")["degenerate"] is False


def test_sensitivity_monotonic():
    base = ("alpha beta gamma delta epsilon zeta eta theta " * 30)
    weak = dg.analyze(base, sensitivity=0.0)
    strong = dg.analyze(base, sensitivity=1.0)
    # 高敏感度阈值更低，不应更难触发
    assert not (weak["degenerate"] and not strong["degenerate"])
    assert dg._threshold(0.0) > dg._threshold(1.0)