"""第十轮回归：文本 limits 保存回写、URL theme 首屏同源。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _pure(expr: str):
    """在 webui/ui/pure.js 上求值并返回解析后的 JSON（驱动真实纯函数逻辑，非源码字面）。"""
    import json
    import subprocess

    root = Path(__file__).resolve().parents[1]
    out = subprocess.run(
        ["bun", "-e", f'import * as P from "{root}/webui/ui/pure.js"; console.log(JSON.stringify({expr}))'],
        cwd=root, check=True, capture_output=True, text=True,
    )
    return json.loads(out.stdout.strip())


def test_bp_collect_includes_cfg_extra():
    """bpCollect 必须把文本模式显式编辑的 limits/retry 一起带回（驱动 mergeBpSpec）。"""
    spec = _pure("P.mergeBpSpec({nodes:[]}, 0, 0, {limits:{rpm:5}, retry:{hedge:{n:2}}})")
    assert spec["graph"] == {"nodes": []}
    assert spec["ctx_range"] == [0, 0]
    assert spec["limits"] == {"rpm": 5}
    assert spec["retry"] == {"hedge": {"n": 2}}
    # 空派生对象不写冗余键
    keys = _pure("Object.keys(P.mergeBpSpec({nodes:[]}, 0, 0, {retry:{}})).sort()")
    assert keys == ["ctx_range", "graph"]


def test_inline_theme_reads_url_param():
    """首屏 ?theme= 解析（themeFromSearch）：合法值优先、非法/缺省回落 None。
    内联经典脚本复用同一逻辑；单测无法执行内联脚本，故驱动共享纯函数。"""
    assert _pure('P.themeFromSearch("?theme=light")') == "light"
    assert _pure('P.themeFromSearch("?theme=bad")') is None
    assert _pure('P.themeFromSearch("")') is None


def test_boot_theme_same_source():
    """boot 与首屏同源：themeFromSearch 覆盖 dark/light/amoled 三主题。"""
    for t in ("dark", "light", "amoled"):
        assert _pure(f'P.themeFromSearch("?theme={t}")') == t
