"""nodeguard L1/L2 探测 + 备援池 + 单飞 pool:auto 测试（todo 16 / todo 7 迁入）。

全部用 mock MihomoClient（不启真实 mihomo、不发真实网络请求）。
覆盖：L1 成功/超时、L2 选中+连通、单飞锁（并发只解析一次）、
pool:auto 池首选取、池空报错、先测再用（pre_use L1）、首次使用前 L2、
5 节点池维护、budget 状态与链式绑定。

QA 附加断言（todo 7）：
- ``budget_exhausted_until()`` 返回 ``{节点: epoch}`` 且值 > ``time.time()``（预算窗口在跑时）。
- 所有候选节点均不可达（池空 / budget 全耗尽）时，调用方拿到 ``PoolUnavailable`` 异常，
  绝不静默返回 None。

运行标准：``PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 /usr/bin/python3 -m pytest``（无 pytest-asyncio
插件）→ async 用例统一包装为 ``def test_x(): asyncio.run(_run_x())``（对齐 todo 6 先例）。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from net.ctlclient import MihomoClient, MihomoError
from net.nodeguard import L1Probe, L2Probe, NodeGuard, PoolUnavailable, ProbeResult


class MockClient(MihomoClient):
    """可编程 mock：delay 按节点返回、可注入各类失败、记录调用。"""

    def __init__(
        self,
        delays: dict[str, int] | None = None,
        proxies: dict[str, Any] | None = None,
        *,
        fail_delay: bool = False,
        fail_put: bool = False,
        fail_proxies: bool = False,
    ) -> None:
        super().__init__()
        self.delays = dict(delays or {})
        self.proxies = proxies if proxies is not None else {
            "proxies": {"GLOBAL": {"type": "Selector", "all": []}}
        }
        self.fail_delay = fail_delay
        self.fail_put = fail_put
        self.fail_proxies = fail_proxies
        self.put_calls: list[tuple[str, str]] = []
        self.get_calls: list[str] = []

    def get(self, path: str) -> dict[str, Any]:
        self.get_calls.append(path)
        if "/delay" in path:
            if self.fail_delay:
                raise MihomoError("delay 探测失败（节点不可达）")
            node = path.split("/proxies/")[1].split("/delay")[0]
            delay = self.delays.get(node)
            if delay is None:
                raise MihomoError(f"节点 {node} 不可用")
            return {"delay": delay}
        if path == "/proxies":
            return self.proxies
        if path in self.proxies:
            return self.proxies[path]
        return {}

    def get_proxies(self) -> dict[str, Any]:
        if self.fail_proxies:
            raise MihomoError("get_proxies 失败")
        return self.proxies

    def put_proxy(self, name: str, proxy_name: str) -> None:
        if self.fail_put:
            raise MihomoError("put_proxy 失败")
        self.put_calls.append((name, proxy_name))


def _selector_proxies(*nodes: str) -> dict[str, Any]:
    return {"proxies": {"GLOBAL": {"type": "Selector", "all": list(nodes)}}}


# --- L1 轻探测 -------------------------------------------------------------

def test_l1_probe_success():
    """mock 返回 delay 数据 → ProbeResult ok + latency_ms。"""
    client = MockClient(delays={"node-a": 42})
    result = L1Probe(client, "node-a")
    assert result.ok
    assert result.latency_ms == 42
    assert result.error is None
    assert "/proxies/node-a/delay" in client.get_calls[0]
    assert "timeout=5000" in client.get_calls[0]


def test_l1_probe_timeout():
    """mock 超时（MihomoError）→ 错误结果（latency 为空）。"""
    client = MockClient(delays={}, fail_delay=True)
    result = L1Probe(client, "node-a")
    assert not result.ok
    assert result.latency_ms is None
    assert result.error


# --- L2 重探测 -------------------------------------------------------------

def test_l2_probe_success():
    """mock 成功选中 + 连通 → ProbeResult ok，且 PUT 选中发生。"""
    client = MockClient(delays={"node-a": 88}, proxies=_selector_proxies("node-a", "node-b"))
    result = L2Probe(client, "node-a")
    assert result.ok
    assert result.latency_ms == 88
    assert client.put_calls == [("GLOBAL", "node-a")]


# --- NodeGuard：单飞 pool:auto ---------------------------------------------

def test_single_flight(monkeypatch):
    """并发 resolve_binding 只发生一次池解析（单飞锁断言）。"""

    async def _run() -> None:
        client = MockClient(delays={"node-a": 10})
        guard = NodeGuard(client, bindings={"muse": {"node": "pool:auto"}})
        calls = 0

        async def fake_resolve(binding: str) -> str:
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.01)
            return "node-a"

        monkeypatch.setattr(guard, "_resolve_pool", fake_resolve)
        results = await asyncio.gather(*[guard.resolve_binding("muse") for _ in range(5)])
        assert results == ["node-a"] * 5
        assert calls == 1

    asyncio.run(_run())


def test_pool_auto_select():
    """pool:auto 从池中选延迟最低的存活节点。"""

    async def _run() -> None:
        client = MockClient(delays={"node-a": 50, "node-b": 30})
        guard = NodeGuard(client, bindings={"muse": {"node": "pool:auto"}})
        guard.register_node("node-a")
        guard.register_node("node-b")
        await guard.probe_l1("node-a")
        await guard.probe_l1("node-b")
        assert await guard.resolve_binding("muse") == "node-b"

    asyncio.run(_run())


def test_pool_auto_empty_raises():
    """池空 → PoolUnavailable（网关映射 503 RouteUnavailable）。"""

    async def _run() -> None:
        client = MockClient(delays={})
        guard = NodeGuard(client, bindings={"muse": {"node": "pool:auto"}})
        with pytest.raises(PoolUnavailable):
            await guard.resolve_binding("muse")

    asyncio.run(_run())


# --- NodeGuard：先测再用 ----------------------------------------------------

def test_pre_use_check():
    """先测再用：L1 通过 → True；L1 失败 → False。"""

    async def _run() -> None:
        client = MockClient(delays={"node-a": 20})
        guard = NodeGuard(client)
        assert await guard.pre_use_check("node-a") is True
        client.fail_delay = True
        assert await guard.pre_use_check("node-b") is False

    asyncio.run(_run())


def test_first_use_check():
    """首次使用前 L2：成功 → True 且只 L2 一次；失败 → False。"""

    async def _run() -> None:
        client = MockClient(delays={"node-a": 66}, proxies=_selector_proxies("node-a"))
        guard = NodeGuard(client)
        assert await guard.first_use_check("node-a") is True
        assert client.put_calls == [("GLOBAL", "node-a")]
        # 首次成功后不再重复 L2
        assert await guard.first_use_check("node-a") is True
        assert len(client.put_calls) == 1
        # 失败节点 → False
        client2 = MockClient(delays={}, proxies=_selector_proxies("node-b"), fail_delay=True)
        guard2 = NodeGuard(client2)
        assert await guard2.first_use_check("node-b") is False

    asyncio.run(_run())


# --- NodeGuard：5 节点池维护 ------------------------------------------------

def test_pool_keeps_top_five():
    """7 节点全 alive → 池只保留延迟最低的 5 个。"""

    async def _run() -> None:
        client = MockClient(delays={f"node-{i}": i * 10 for i in range(1, 8)})
        guard = NodeGuard(client, pool_size=5)
        for i in range(1, 8):
            guard.register_node(f"node-{i}")
            await guard.probe_l1(f"node-{i}")
        pool = guard.pool_nodes()
        assert len(pool) == 5
        assert pool == ["node-1", "node-2", "node-3", "node-4", "node-5"]

    asyncio.run(_run())


# --- budget 状态与链式绑定（2026-09 冻结子集）-------------------------------


def test_chain_resolution_first_available():
    """'A|B'：A 未 budget 标记 → 解析 A；A 被 mark_budget_exhausted → 解析 B。"""

    async def _run() -> None:
        client = MockClient(delays={"A": 30, "B": 40})
        guard = NodeGuard(client, bindings={"muse": {"node": "A|B"}})
        guard.register_node("A")
        guard.register_node("B")
        assert await guard.resolve_binding("muse") == "A"
        guard.mark_budget_exhausted("A", ttl=3600)
        assert await guard.resolve_binding("muse") == "B"

    asyncio.run(_run())


def test_chain_direct_tail():
    """'A|direct'：A 耗尽 → 返回 'direct'（直连兜底语义）。"""

    async def _run() -> None:
        client = MockClient(delays={"A": 30})
        guard = NodeGuard(client, bindings={"muse": {"node": "A|direct"}})
        guard.register_node("A")
        assert await guard.resolve_binding("muse") == "A"
        guard.mark_budget_exhausted("A", ttl=3600)
        assert await guard.resolve_binding("muse") == "direct"

    asyncio.run(_run())


def test_budget_exhausted_ttl_expiry():
    """mark_budget_exhausted(node, ttl) 后节点被过滤；ttl 过期自动恢复。"""

    async def _run() -> None:
        client = MockClient(delays={"A": 30, "B": 40})
        guard = NodeGuard(client, bindings={"muse": {"node": "pool:auto"}})
        guard.register_node("A")
        guard.register_node("B")
        await guard.probe_l1("A")
        await guard.probe_l1("B")
        guard.mark_budget_exhausted("A", ttl=0.05)
        assert await guard.resolve_binding("muse") == "B"
        await asyncio.sleep(0.08)
        assert await guard.resolve_binding("muse") == "A"

    asyncio.run(_run())


def test_budget_mark_unknown_node_ignored():
    """未登记节点 mark_budget_exhausted 幂等忽略（对齐 mark_unhealthy 语义）。"""
    client = MockClient(delays={})
    guard = NodeGuard(client)
    guard.mark_budget_exhausted("ghost", ttl=3600)
    assert guard.budget_exhausted_until() == {}


def test_budget_exhausted_until_epoch_export():
    """budget_exhausted_until() 返回 {node: epoch}，时间戳在未来。"""
    client = MockClient(delays={"A": 30})
    guard = NodeGuard(client)
    guard.register_node("A")
    guard.mark_budget_exhausted("A", ttl=3600)
    exported = guard.budget_exhausted_until()
    assert set(exported) == {"A"}
    assert exported["A"] > time.time()


# --- QA 附加断言（todo 7）---------------------------------------------------


def test_qa_budget_window_future_epoch():
    """QA：budget_exhausted_until() 返回 {节点: epoch} 且某值 > time.time()（预算耗尽窗口在跑时）。"""
    client = MockClient(delays={"A": 30, "B": 40})
    guard = NodeGuard(client, bindings={"muse": {"node": "A|B"}})
    guard.register_node("A")
    guard.register_node("B")
    guard.mark_budget_exhausted("A", ttl=1800)
    guard.mark_budget_exhausted("B", ttl=3600)
    exported = guard.budget_exhausted_until()
    # 形状：{节点: epoch 秒}
    assert isinstance(exported, dict)
    assert set(exported) == {"A", "B"}
    now = time.time()
    for name, epoch in exported.items():
        assert isinstance(epoch, float)
        assert epoch > now, f"{name} 预算恢复窗口应仍在未来（epoch={epoch}, now={now}）"
    # 且窗口宽度与 ttl 一致（±2s 容差）
    assert 1798 <= exported["A"] - now <= 1802
    assert 3598 <= exported["B"] - now <= 3602


def test_qa_all_candidates_unreachable_raises():
    """QA（failure 场景）：所有候选节点不可达 → 调用方拿到 PoolUnavailable（非 None / 非静默）。"""

    async def _run() -> None:
        # 场景 1：池内节点全部 delay 探测失败 → 池空 → pool:auto 抛 PoolUnavailable
        client = MockClient(delays={}, fail_delay=True)
        guard = NodeGuard(client, bindings={"muse": {"node": "pool:auto"}})
        for name in ("node-a", "node-b", "node-c"):
            guard.register_node(name)
            await guard.probe_l1(name)
        assert guard.pool_nodes() == []  # 无存活节点
        with pytest.raises(PoolUnavailable):
            await guard.resolve_binding("muse")

        # 场景 2：链式绑定 A|B，A、B 全部 budget 耗尽（无 direct 兜底）→ 抛 PoolUnavailable
        client2 = MockClient(delays={"A": 30, "B": 40})
        guard2 = NodeGuard(client2, bindings={"muse": {"node": "A|B"}})
        guard2.register_node("A")
        guard2.register_node("B")
        guard2.mark_budget_exhausted("A", ttl=3600)
        guard2.mark_budget_exhausted("B", ttl=3600)
        with pytest.raises(PoolUnavailable):
            await guard2.resolve_binding("muse")

        # 场景 3：单值节点 budget 耗尽 → 抛 PoolUnavailable（绝不静默返回 None）
        client3 = MockClient(delays={"A": 30})
        guard3 = NodeGuard(client3, bindings={"muse": {"node": "A"}})
        guard3.register_node("A")
        guard3.mark_budget_exhausted("A", ttl=3600)
        with pytest.raises(PoolUnavailable):
            await guard3.resolve_binding("muse")

    asyncio.run(_run())


# --- 探测不阻塞事件循环 ------------------------------------------------------

def test_probe_l1_runs_sync_probe_in_thread(monkeypatch):
    """probe_l1 的同步探针必须走 to_thread：探针 sleeping 时事件循环仍可调度其它协程。"""

    async def _run() -> None:
        client = MockClient(delays={"node-a": 42})
        guard = NodeGuard(client)

        def slow_probe(_client, node_name):
            time.sleep(0.15)
            return ProbeResult(node_name, ok=True, latency_ms=1)

        monkeypatch.setattr("net.nodeguard.L1Probe", slow_probe)
        order: list[str] = []
        probe_task = asyncio.create_task(guard.probe_l1("node-a"))

        async def ticker() -> None:
            await asyncio.sleep(0.01)
            if not probe_task.done():
                order.append("tick_during_probe")

        tick_task = asyncio.create_task(ticker())
        await asyncio.gather(probe_task, tick_task)
        assert "tick_during_probe" in order

    asyncio.run(_run())


def test_probe_l2_runs_sync_probe_in_thread(monkeypatch):
    async def _run() -> None:
        client = MockClient(delays={"node-a": 42}, proxies=_selector_proxies("node-a"))
        guard = NodeGuard(client)

        def slow_probe(_client, node_name):
            time.sleep(0.15)
            return ProbeResult(node_name, ok=True, latency_ms=1)

        monkeypatch.setattr("net.nodeguard.L2Probe", slow_probe)
        order: list[str] = []
        probe_task = asyncio.create_task(guard.probe_l2("node-a"))

        async def ticker() -> None:
            await asyncio.sleep(0.01)
            if not probe_task.done():
                order.append("tick_during_probe")

        tick_task = asyncio.create_task(ticker())
        await asyncio.gather(probe_task, tick_task)
        assert "tick_during_probe" in order

    asyncio.run(_run())
