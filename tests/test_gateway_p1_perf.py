"""P1 性能包回归：流式 client 池化、metrics 后台落盘、overview 短 TTL 缓存。"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as gw  # noqa: E402


def test_stream_pool_key_reuses_same_client():
    asyncio.run(gw._close_pool())
    try:
        a = gw._pool_client(None, 1800.0, stream=True)
        b = gw._pool_client(None, 1800.0, stream=True)
        non_stream = gw._pool_client(None, 1800.0)
        assert a is b
        assert a is not non_stream  # 流式超时语义不同，独立池条目
        assert a.timeout.connect == 10.0
    finally:
        asyncio.run(gw._close_pool())


class _StreamHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        body = b"data: {}\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def log_message(self, *args):  # noqa: D401
        pass


def test_upstream_open_stream_reuses_pooled_client():
    asyncio.run(gw._close_pool())
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _StreamHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    async def go():
        backend = gw.Backend("stream-test", {"backend": "static", "url": base})
        c1, r1 = await gw._upstream_open_stream(backend, "/chat", {"x": 1})
        try:
            await r1.aread()
        finally:
            await r1.aclose()
            await gw._stream_client_close(c1)
        assert not c1.is_closed  # 池化 client 在流收尾后不关闭
        c2, r2 = await gw._upstream_open_stream(backend, "/chat", {"x": 1})
        try:
            await r2.aread()
        finally:
            await r2.aclose()
            await gw._stream_client_close(c2)
            await gw._close_pool()
        return c1, c2

    try:
        c1, c2 = asyncio.run(go())
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2)
        asyncio.run(gw._close_pool())
    assert c1 is c2


def test_metrics_flush_nonblocking_and_written(monkeypatch, tmp_path):
    state = tmp_path / "metrics.json"
    monkeypatch.setattr(gw, "METRICS_STATE", str(state))
    monkeypatch.setattr(gw, "METRICS", [{"ts": 1.0, "model": "m", "status": 200}])
    asyncio.run(gw._metrics_flush_drain())
    started = threading.Event()
    release = threading.Event()
    real_dump = gw.json.dump

    def slow_dump(obj, fp, **kw):
        started.set()
        assert release.wait(2.0)
        return real_dump(obj, fp, **kw)

    monkeypatch.setattr(gw.json, "dump", slow_dump)

    async def go():
        try:
            t0 = time.perf_counter()
            assert gw._metrics_flush(force=True) is True
            elapsed = time.perf_counter() - t0
            assert elapsed < 0.1, f"事件循环内 flush 阻塞了 {elapsed:.3f}s"
            for _ in range(100):
                if started.is_set():
                    break
                await asyncio.sleep(0.005)
            assert started.is_set(), "写盘未提交到后台线程"
            assert not state.exists(), "flush 返回时不应已同步写完"
        finally:
            release.set()
        await gw._metrics_flush_drain()

    asyncio.run(go())
    assert json.loads(state.read_text(encoding="utf-8"))["metrics"][0]["model"] == "m"
    assert not Path(str(state) + ".tmp").exists()


def _reset_overview_cache() -> None:
    gw._OVERVIEW_CACHE.update(ts=-1e9, key=None, value=None)


def test_overview_cache_reuses_result_within_ttl(monkeypatch):
    counts = {"probe": 0, "gpu": 0}

    async def fake_probe():
        counts["probe"] += 1
        return {"local": [], "online": []}

    def fake_gpu():
        counts["gpu"] += 1
        return {"available": False, "free_mib": 1000}

    monkeypatch.setattr(gw, "_probe_all", fake_probe)
    monkeypatch.setattr(gw, "_gpu_snapshot", fake_gpu)
    monkeypatch.setattr(gw, "_running_local_count", lambda: 0)
    _reset_overview_cache()
    try:
        async def go():
            return await gw.ui_overview(), await gw.ui_overview()

        a, b = asyncio.run(go())
        assert a is b
        assert counts == {"probe": 1, "gpu": 1}
    finally:
        _reset_overview_cache()


def test_overview_cache_not_set_on_error(monkeypatch):
    async def boom():
        raise RuntimeError("probe down")

    monkeypatch.setattr(gw, "_probe_all", boom)
    _reset_overview_cache()
    try:
        with pytest.raises(RuntimeError):
            asyncio.run(gw.ui_overview())
        assert gw._OVERVIEW_CACHE["value"] is None
    finally:
        _reset_overview_cache()


def test_overview_cache_expires_after_ttl(monkeypatch):
    calls = 0

    async def fake_probe():
        nonlocal calls
        calls += 1
        return {}

    monkeypatch.setattr(gw, "_probe_all", fake_probe)
    monkeypatch.setattr(gw, "_gpu_snapshot", lambda: {"available": False})
    monkeypatch.setattr(gw, "_running_local_count", lambda: 0)
    _reset_overview_cache()
    try:
        async def go():
            a = await gw.ui_overview()
            gw._OVERVIEW_CACHE["ts"] = time.monotonic() - gw._OVERVIEW_TTL_S - 0.01
            b = await gw.ui_overview()
            return a, b

        a, b = asyncio.run(go())
        assert a is not b and calls == 2
    finally:
        _reset_overview_cache()


def test_ensure_proc_wait_runs_off_event_loop(monkeypatch, tmp_path):
    """Round4 P1-2：ensure() 的 terminate→wait 必须在 worker 线程，不阻塞事件循环。"""
    wait_threads: list[threading.Thread] = []

    class FakeProc:
        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            wait_threads.append(threading.current_thread())
            raise RuntimeError("simulated wait failure")

        def kill(self):
            pass

    b = gw.Backend("loc-b", {"path": "/x", "mmproj": "/m"})
    b.proc = FakeProc()
    b.vision = False
    other = gw.Backend("loc-other", {"path": "/y"})
    other.proc = FakeProc()

    monkeypatch.setitem(gw.BACKENDS, "loc-b", b)
    monkeypatch.setitem(gw.BACKENDS, "loc-other", other)
    fake_bin = tmp_path / "llama-server"
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_bin.chmod(0o755)
    monkeypatch.setattr(
        gw.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("spawn-stop"))
    )

    async def go():
        loop_thread = threading.current_thread()
        with pytest.raises(RuntimeError, match="spawn-stop"):
            await gw.ensure("loc-b", vision=True)
        return loop_thread

    old_bin = gw.LLAMA_BIN
    gw.LLAMA_BIN = str(fake_bin)
    try:
        loop_thread = asyncio.run(go())
    finally:
        gw.LLAMA_BIN = old_bin
    # 自身重启 wait + 其它本地后端 wait 各一次，均在 worker 线程
    assert len(wait_threads) == 2
    assert all(t is not loop_thread for t in wait_threads)
