"""第五轮深度审计回归：reaper 异步等待/lint 递归防护/metrics prune 内存同步/probe 失效/指标在途保护。"""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as G  # noqa: E402


def test_reaper_wait_is_async(monkeypatch):
    """reaper 里等待优雅退出必须异步（不能同步 proc.wait 占住事件循环）。"""
    import inspect
    src = inspect.getsource(G._reaper)
    assert "asyncio.to_thread" in src or "wait_for" in src
    assert "proc.wait(10)" not in src.replace("to_thread(backend.proc.wait, 10)", "")


def test_config_lint_recursion_returns_400(monkeypatch):
    from fastapi.testclient import TestClient
    c = TestClient(G.app)
    monkeypatch.setattr(G._config_api, "lint", lambda text: (_ for _ in ()).throw(RecursionError("deep")))
    r = c.post("/api/ui/config/lint", json={"text": "{}"})
    assert r.status_code == 400, r.text
    body = r.json()
    assert body.get("ok") is False
    assert "递归" in body["diagnostics"][0]["message"]


def test_metrics_prune_syncs_memory(monkeypatch, tmp_path):
    import json, time
    monkeypatch.setattr(G, "METRICS_STATE", str(tmp_path / "metrics.json"))
    monkeypatch.setattr(G, "METRICS", [
        {"ts": time.time(), "ms": 1},
        {"ts": time.time() - 86400 * 5, "ms": 2},
    ])
    Path(G.METRICS_STATE).write_text(json.dumps({"metrics": list(G.METRICS)}), encoding="utf-8")
    # 直接调剪枝的内部逻辑（通过 logs 端点）
    from fastapi.testclient import TestClient
    c = TestClient(G.app)
    r = c.post("/api/ui/logs", json={"op": "prune", "target": "metrics", "keep_days": 1})
    assert r.status_code == 200, r.text
    disk = json.loads(Path(G.METRICS_STATE).read_text(encoding="utf-8"))["metrics"]
    assert len(disk) == 1
    assert len(G.METRICS) == 1, G.METRICS  # 内存同步，否则 flush 后复活
    assert G.METRICS[0]["ms"] == 1


def test_registry_save_clears_probe(monkeypatch, tmp_path):
    reg = G.Registry(tmp_path / "r.json", {"models": {}, "version": 1}) if hasattr(G, "Registry") else None
    if reg is None:
        from gateway.registry import Registry
        reg = Registry(tmp_path / "r.json", {"models": {}, "version": 1})
    monkeypatch.setattr(G, "REG", reg)
    monkeypatch.setattr(G, "ONLINE_PROBE", {"m": {"ok": True}})
    G._registry_save()
    assert G.ONLINE_PROBE == {}, G.ONLINE_PROBE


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


def test_refresh_metrics_has_seq_guard():
    # 慢响应 seq 落后于当前计数器时必须丢弃；相等则保留。
    assert _pure("P.isStaleMetrics(1, 2)") is True
    assert _pure("P.isStaleMetrics(3, 3)") is False
