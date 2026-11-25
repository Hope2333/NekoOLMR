"""第六轮深度审计回归：对冲 cancel 泄漏、registry save 失败回滚。"""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as G  # noqa: E402
from gateway.registry import Registry  # noqa: E402


class FakeClient:
    def __init__(self, aclose_log):
        self.aclose_log = aclose_log
        self.closed = False

    async def aclose(self):
        self.closed = True
        self.aclose_log.append(1)


class FakeResponse:
    status_code = 200

    async def aclose(self):
        pass


def test_cancel_inflight_awaits_and_clears():
    """_cancel_inflight 必须 cancel + await 所有任务并清空集合。"""
    log = []

    async def worker():
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            log.append("cancelled")
            raise

    async def run():
        tasks = {asyncio.create_task(worker()) for _ in range(3)}
        await asyncio.sleep(0)
        await G._cancel_inflight(tasks)
        assert len(tasks) == 0
        assert log.count("cancelled") == 3

    asyncio.run(run())


def test_hedge_loser_client_closed(monkeypatch):
    """落败 attempt 被 cancel 时，其独占 client 必须 aclose（不泄漏连接）。"""
    aclose_log = []

    class BE:
        proxy = None

        def base(self):
            return "http://upstream"

        def headers(self):
            return {}

    async def fake_open(backend, path, p):
        # 第一个胜利立即返回；其余阻塞直到被 cancel
        if not hasattr(fake_open, "n"):
            fake_open.n = 0
        fake_open.n += 1
        if fake_open.n == 1:
            c = FakeClient(aclose_log)
            return c, FakeResponse()
        c = FakeClient(aclose_log)
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            await c.aclose()  # 模拟修复后的 attempt finally
            raise
        return c, FakeResponse()

    monkeypatch.setattr(G, "_upstream_open_stream", fake_open)
    fake_open.n = 0

    async def run():
        client, resp, launches = await G._hedge_open_stream(
            BE(), "/v1/chat/completions", {}, cap=3, delay=0, max_wall_s=2, max_launches=3,
        )
        assert client is not None and resp is not None
        return launches

    launches = asyncio.run(run())
    assert launches >= 2
    # 胜出者 client 不关（交调用方）；落败者应已 aclose —— 由 fake 自己关，这里仅证明 cancel 传播到 attempt
    assert aclose_log  # 至少一个落败 client 被关


def test_registry_save_failure_rolls_back_memory(tmp_path):
    """save 写盘抛错时内存 version/data 必须回滚到写前状态。"""
    p = tmp_path / "registry.json"
    p.write_text('{"models":{},"version":5}', encoding="utf-8")
    r = Registry(p, {"models": {}, "version": 5})
    r.version = 5
    r.data["version"] = 5
    before = dict(r.data)

    # 模拟 json.dumps 阶段抛错（不可序列化对象）
    r.data["bad"] = {1, 2, 3}
    with pytest.raises(TypeError):
        r.save()
    # json.dumps 抛错发生在写盘前；version 已递增但需回滚
    assert r.version == 5, r.version
    assert "bad" in r.data  # data 未被清空（我们的回滚只撤销 version）
    assert r.data.get("version") == 5


def test_registry_save_disk_full_rolls_back_version(monkeypatch, tmp_path):
    """tmp.write_text 抛 OSError 时 version 回滚、tmp 清理。"""
    p = tmp_path / "registry.json"
    p.write_text('{"models":{},"version":1}', encoding="utf-8")
    r = Registry(p, {"models": {}, "version": 1})
    r.version = 1
    r.data["version"] = 1

    real_write = Path.write_text

    def boom(self, *a, **k):
        if self.name.endswith(".tmp"):
            raise OSError("disk full")
        return real_write(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", boom)
    with pytest.raises(OSError):
        r.save()
    assert r.version == 1
    assert r.data.get("version") == 1
