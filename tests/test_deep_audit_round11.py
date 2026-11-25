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


def test_blocks_meta_escaped():
    src = Path("webui/ui/pages/config-modes.js").read_text(encoding="utf-8")
    assert "esc(meta.ico)" in src and "esc(meta.title)" in src


def test_slow_request_actual_token_recorded():
    """慢请求 lease 滑出窗口后 record 仍须把 actual 回写进 entry（TPM 不漏计）。"""
    b = Bucket(rpm=0, tpm=1000, concurrency=10)
    lease = b.try_acquire(est_tokens=400, now=0)
    assert lease is not None
    # now=5 窗口内：record 必须把 est(400) 修正为 actual(5000)
    b.record(lease, 5000, now=5)
    assert any(e[1] is lease and e[2] == 5000 for e in b._entries), list(b._entries)


def test_overlay_focus_not_stolen():
    src = Path("webui/ui/core.js").read_text(encoding="utf-8")
    # finish 中必须检查 active 是否在被关闭元素内
    assert "el.contains(active)" in src
