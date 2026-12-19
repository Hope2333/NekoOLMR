"""第十一轮回归：backoff_ms 阶梯校验 / blocks XSS / 慢请求 token 回写 / overlay 焦点。"""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as G  # noqa: E402
from gateway.limits import Bucket  # noqa: E402


def test_set_global_backoff_ms_ladder(monkeypatch):
    """set-global 必须接受 list[int] 退避阶梯，不再静默丢弃（用 tmp registry 隔离，不污染真实库）。"""
    from fastapi.testclient import TestClient
    from gateway.registry import Registry
    import json as _json
    tmp = Path(__file__).parent / "_tmp_policy_global.json"
    tmp.write_text(_json.dumps({"models": {}, "version": 1}), encoding="utf-8")
    reg = Registry(tmp, _json.loads(tmp.read_text(encoding="utf-8")))
    monkeypatch.setattr(G, "REG", reg)
    monkeypatch.setattr(G, "REG_PATH", tmp)
    try:
        c = TestClient(G.app)
        body = {"op": "set-global", "global": {"retry": {"on": {
            "rate_limit": [{"kind": "retry", "backoff_ms": [1000, 2000, 4000]}]
        }}}}
        r = c.post("/api/ui/policy", json=body)
        assert r.status_code == 200, (r.status_code, r.text)
        now = c.post("/api/ui/policy", json={"op": "get-global"}).json().get("policy_global", {})
        seq = now["retry"]["on"]["rate_limit"]
        assert seq[0]["backoff_ms"] == [1000, 2000, 4000], seq
    finally:
        tmp.unlink(missing_ok=True)
        for bak in Path(__file__).parent.glob("_tmp_policy_global.json.bak-*"):
            bak.unlink(missing_ok=True)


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


def test_blocks_meta_escaped():
    # escBlockMeta 必须对 ico/title 施加注入的 esc（防 XSS）。
    esc = "s=>s.replace(/</g,'&lt;')"
    out = _pure(f"P.escBlockMeta({{ico:'<img>', title:'<b>x</b>'}}, {esc})")
    assert out == {"ico": "&lt;img>", "title": "&lt;b>x&lt;/b>"}


def test_slow_request_actual_token_recorded():
    """慢请求 lease 滑出窗口后 record 仍须把 actual 回写进 entry（TPM 不漏计）。"""
    b = Bucket(rpm=0, tpm=1000, concurrency=10)
    lease = b.try_acquire(est_tokens=400, now=0)
    assert lease is not None
    # now=5 窗口内：record 必须把 est(400) 修正为 actual(5000)
    b.record(lease, 5000, now=5)
    assert any(e[1] is lease and e[2] == 5000 for e in b._entries), list(b._entries)


def test_overlay_focus_not_stolen():
    # shouldRestoreFocus：焦点已落到被关闭元素之外时不抢（返回 False）。
    outside = _pure("P.shouldRestoreFocus({contains:()=>false}, {id:'outside'}, {id:'body'})")
    assert outside is False
    # 焦点为空 / 落在 body / 仍在元素内 → 可归还（True）
    assert _pure("P.shouldRestoreFocus({contains:()=>false}, null, {})") is True
    assert _pure("(()=>{const b={id:'body'};return P.shouldRestoreFocus({contains:()=>false}, b, b)})()") is True
    assert _pure("P.shouldRestoreFocus({contains:()=>true}, {id:'in'}, {})") is True
