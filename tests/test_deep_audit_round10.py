"""第十轮回归：文本 limits 保存回写、URL theme 首屏同源。"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_bp_collect_includes_cfg_extra():
    """bpCollect 必须把文本模式显式编辑的 limits/notify 一起带回，供保存/预览。"""
    import re
    src = Path("webui/ui/pages/blueprints.js").read_text(encoding="utf-8")
    m = re.search(r"function bpCollect\(\) \{.*?\n\}", src, re.S)
    assert m, "bpCollect 未找到"
    body = m.group()
    assert "state.cfgExtra" in body, "bpCollect 未合并 cfgExtra"
    assert "spec.limits" in body, "bpCollect 未写 spec.limits"


def test_inline_theme_reads_url_param():
    """首屏内联主题脚本必须读 URL ?theme=，否则带参数访问 FOUC。"""
    html = Path("webui/index.html").read_text(encoding="utf-8")
    # 取第一个 <script> 内联块
    m = re.search(r"<script>\s*(.*?)</script>", html, re.S)
    assert m
    block = m.group(1)
    assert "URLSearchParams" in block and "theme" in block, "内联脚本未读 URL theme"


def test_boot_theme_same_source():
    """boot() 的 theme 选择与内联脚本同源（都优先 URL）。"""
    src = Path("webui/ui/bind.js").read_text(encoding="utf-8")
    assert "URLSearchParams" in src
    assert 'get("theme")' in src
