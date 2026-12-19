"""节点健康探测与备援池（todo 16）。

两级探测（全部经 external-controller REST，不绕过 forward 路径）：
- **L1 轻探测**：``GET /proxies/{node}/delay?timeout=5000&url=...`` —— 延迟探测，
  导入即测 + 周期 600s±60s 抖动（周期调度由调用方/gateway 负责，本模块只提供探测原语）。
- **L2 重探测**：PUT selector 选中节点 + 经节点实测连通（delay 请求走节点出口）。

:class:`NodeGuard` 职责：
- 维护 ``pool_size=5`` 的在线备援池（按延迟升序取前 N 个存活节点）。
- ``pool:auto`` 绑定经**单飞锁**（asyncio.Lock）串行化解析池首——并发请求不得各取各的池首。
- **先测再用（B3）**：``pre_use_check`` 变更节点先 L1，fail 拒绝。
- **首次使用前 L2（M7）**：``first_use_check`` 手动绑定任何模型，首次请求前自动 L2 一次。
- 池空 → :class:`PoolUnavailable`（网关映射 503 RouteUnavailable）。

事件经 ``get_logger("health")`` 记录（extra 白名单键：node/status/latency/event/reason）。

配置兜底
--------
本模块**不在 import 期读 ``config/net.json``**（保持零副作用，与 net 包其余模块一致）。
预算与不可用窗口 TTL 由**调用方**（gateway serve 侧）从 ``health`` 段读出后作为
``ttl`` 参数传入 ``mark_budget_exhausted`` / ``mark_unhealthy``；本模块提供内置默认值
常量（``FREE_TIER_ROTATE_TTL`` / ``DEFAULT_UNHEALTHY_TTL``），调用方缺键 / 缺文件时
沿用这些默认——与上游 ``forward.py`` 的 ``(config.get("health") or {}).get(
"free_tier_rotate_ttl", 3600)`` 语义逐字对齐。
"""

from __future__ import annotations

import asyncio
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any

from net.log import get_logger
from net.ctlclient import MihomoClient, MihomoError
from net.store import POOL_AUTO

__all__ = [
    "L1_TIMEOUT_MS",
    "L1_URL",
    "POOL_SIZE",
    "FREE_TIER_ROTATE_TTL",
    "DEFAULT_UNHEALTHY_TTL",
    "ProbeResult",
    "NodeHealth",
    "PoolUnavailable",
    "L1Probe",
    "L2Probe",
    "NodeGuard",
]

# L1 探测参数（mihomo delay 端点）
L1_TIMEOUT_MS = 5000
L1_URL = "https://www.gstatic.com/generate_204"
# 默认备援池大小
POOL_SIZE = 5
# FreeTier 匿名预算恢复窗口（秒）；调用方可传 health.free_tier_rotate_ttl 覆盖。
FREE_TIER_ROTATE_TTL = 3600
# C8 流量级 failover 默认不可用窗口（秒）。
DEFAULT_UNHEALTHY_TTL = 60.0

_log = get_logger("health")


@dataclass(frozen=True)
class ProbeResult:
    """一次探测的结果：ok + latency_ms（成功）或 error（失败）。"""

    node_name: str
    ok: bool
    latency_ms: int | None = None
    error: str | None = None


@dataclass
class NodeHealth:
    """单节点健康记录（状态机 unknown/alive/dead + 延迟 + 失败计数 + 最近探测）。"""

    node_name: str
    state: str = "unknown"  # unknown | alive | dead
    latency_ms: int | None = None
    fail_count: int = 0
    last_probe: float = 0.0


class PoolUnavailable(RuntimeError):
    """pool:auto 解析时池内无可用节点（网关映射 503 RouteUnavailable）。"""


def _delay_path(node_name: str) -> str:
    """构造 delay 端点路径（节点名与 URL 均做百分号编码）。"""
    quoted = urllib.parse.quote(node_name, safe="")
    url = urllib.parse.quote(L1_URL, safe="")
    return f"/proxies/{quoted}/delay?timeout={L1_TIMEOUT_MS}&url={url}"


def L1Probe(client: MihomoClient, node_name: str) -> ProbeResult:
    """轻探测：GET /proxies/{node}/delay，返回延迟或错误。"""
    try:
        data = client.get(_delay_path(node_name))
    except MihomoError as exc:
        return ProbeResult(node_name, ok=False, error=str(exc))
    delay = data.get("delay")
    if isinstance(delay, (int, float)) and not isinstance(delay, bool) and delay >= 0:
        return ProbeResult(node_name, ok=True, latency_ms=int(delay))
    return ProbeResult(node_name, ok=False, error=f"delay 响应异常：{data!r}")


def _find_selector_group(client: MihomoClient, node_name: str) -> str | None:
    """在 /proxies 中找包含该节点的第一个 Selector 组名。"""
    try:
        proxies = client.get_proxies()
    except MihomoError:
        return None
    for name, info in proxies.get("proxies", {}).items():
        if not isinstance(info, dict):
            continue
        if info.get("type") == "Selector" and node_name in (info.get("all") or []):
            return name
    return None


def L2Probe(client: MihomoClient, node_name: str) -> ProbeResult:
    """重探测：PUT selector 选中节点 + 经节点实测连通（delay 走节点出口）。"""
    group = _find_selector_group(client, node_name)
    if group is None:
        return ProbeResult(
            node_name, ok=False, error=f"节点 {node_name} 不在任何 Selector 组"
        )
    try:
        client.put_proxy(group, node_name)
    except MihomoError as exc:
        return ProbeResult(node_name, ok=False, error=f"选中 {group} → {node_name} 失败：{exc}")
    # 选中后经节点出口实测连通
    return L1Probe(client, node_name)


class NodeGuard:
    """节点备援池 + pool:auto 单飞解析 + 先测再用。

    参数：
    - ``client``：MihomoClient（external-controller REST）。
    - ``bindings``：``{binding_name: {"node": ...}}`` 映射；``node`` 取值语义
      ``""``（未指派）| 节点名 | ``"pool:auto"``（池首自动）。
    - ``pool_size``：备援池容量（默认 5）。
    - ``probe_interval``：周期探测间隔秒（默认 600；调度由调用方负责）。
    """

    def __init__(
        self,
        client: MihomoClient,
        bindings: dict[str, dict[str, Any]] | None = None,
        *,
        pool_size: int = POOL_SIZE,
        probe_interval: int = 600,
    ) -> None:
        self._client = client
        self._bindings = dict(bindings or {})
        self._pool_size = pool_size
        self._probe_interval = probe_interval
        self._candidates: dict[str, NodeHealth] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._inflight: dict[str, asyncio.Task[str]] = {}
        self._first_use_done: set[str] = set()
        # C8 流量级 failover：节点 → 不可用窗口过期时间（time.monotonic()）
        self._unhealthy: dict[str, float] = {}
        # 2026-09 冻结子集：FreeTier budget 耗尽（软状态）→ 节点 → 过期时间（monotonic）
        self._budget: dict[str, float] = {}

    @property
    def client(self) -> MihomoClient:
        """external-controller 客户端（C8 failover 闭包取当前 selector 节点）。"""
        return self._client

    # -- 池管理 -----------------------------------------------------------

    def register_node(self, node_name: str) -> None:
        """登记候选节点（订阅刷新后新节点入池候选，B1）。"""
        if node_name not in self._candidates:
            self._candidates[node_name] = NodeHealth(node_name)

    def pool_nodes(self) -> list[str]:
        """当前备援池：按延迟升序的存活节点，至多 pool_size 个。

        过滤未过期不可用节点（C8 mark_unhealthy 窗口）；过期标记惰性清理。
        """
        now = time.monotonic()
        expired = [n for n, exp in self._unhealthy.items() if exp <= now]
        for n in expired:
            del self._unhealthy[n]
        # budget 软状态同样惰性清理（TTL 过期即恢复候选资格）
        expired_budget = [n for n, exp in self._budget.items() if exp <= now]
        for n in expired_budget:
            del self._budget[n]
        alive = [
            h for h in self._candidates.values()
            if h.state == "alive"
            and h.node_name not in self._unhealthy
            and h.node_name not in self._budget
        ]
        alive.sort(
            key=lambda h: (h.latency_ms if h.latency_ms is not None else 10**9, h.node_name)
        )
        return [h.node_name for h in alive[: self._pool_size]]

    async def maintain_pool(self) -> list[str]:
        """探测全部候选节点并维护前 pool_size 个存活节点，返回池列表。"""
        for name in list(self._candidates):
            await self.probe_l1(name)
        return self.pool_nodes()

    def mark_unhealthy(self, node_name: str, ttl: float = DEFAULT_UNHEALTHY_TTL) -> None:
        """标记节点进入 ttl 秒不可用窗口（C8 流量级 failover）。

        内存 ``dict[node, expiry]``；:meth:`pool_nodes` 过滤未过期不可用节点；
        ttl 过期后自动恢复；未登记节点静默忽略（幂等）。
        """
        if node_name not in self._candidates:
            return
        self._unhealthy[node_name] = time.monotonic() + ttl

    def mark_budget_exhausted(
        self, node_name: str, ttl: float = FREE_TIER_ROTATE_TTL
    ) -> None:
        """标记节点 FreeTier 匿名预算耗尽（2026-09 冻结子集，软状态 TTL）。

        ttl 取 ``health.free_tier_rotate_ttl``（秒，默认 :data:`FREE_TIER_ROTATE_TTL`）；
        过期自动恢复；未登记节点静默忽略（幂等，对齐 :meth:`mark_unhealthy`）。
        """
        if node_name not in self._candidates:
            return
        self._budget[node_name] = time.monotonic() + ttl

    def budget_exhausted_until(self) -> dict[str, float]:
        """/status 导出：``{节点名: epoch 秒}``（预算恢复时间）；无标记 → 空表。"""
        now = time.monotonic()
        return {
            name: time.time() + (expiry - now)
            for name, expiry in self._budget.items()
            if expiry > now
        }

    # -- 探测 -------------------------------------------------------------

    def _record(self, node_name: str, result: ProbeResult) -> None:
        health = self._candidates[node_name]
        health.last_probe = time.monotonic()
        if result.ok:
            health.state = "alive"
            health.latency_ms = result.latency_ms
            health.fail_count = 0
        else:
            health.fail_count += 1
            health.state = "dead"
        _log.info(
            "probe node=%s ok=%s latency=%s",
            node_name,
            result.ok,
            result.latency_ms,
            extra={
                "node": node_name,
                "status": "ok" if result.ok else "fail",
                "latency": result.latency_ms,
            },
        )

    async def probe_l1(self, node_name: str) -> ProbeResult:
        """L1 轻探测并更新健康记录（同步 HTTP 走线程，不阻塞事件循环）。"""
        self.register_node(node_name)
        result = await asyncio.to_thread(L1Probe, self._client, node_name)
        self._record(node_name, result)
        return result

    async def probe_l2(self, node_name: str) -> ProbeResult:
        """L2 重探测并更新健康记录（同步 HTTP 走线程，不阻塞事件循环）。"""
        self.register_node(node_name)
        result = await asyncio.to_thread(L2Probe, self._client, node_name)
        self._record(node_name, result)
        return result

    # -- 先测再用 ---------------------------------------------------------

    async def pre_use_check(self, node_name: str) -> bool:
        """先测再用（B3）：变更节点先 L1，fail 拒绝（TUI 可显式 force 覆盖）。"""
        result = await self.probe_l1(node_name)
        return result.ok

    async def first_use_check(self, node_name: str) -> bool:
        """首次使用前 L2（M7）：手动绑定任何模型，首次请求前自动 L2 一次。

        成功后记入 ``_first_use_done``，后续调用不再重复 L2（池成员维持既有周期 L2）。
        """
        if node_name in self._first_use_done:
            return True
        result = await self.probe_l2(node_name)
        if result.ok:
            self._first_use_done.add(node_name)
        return result.ok

    # -- pool:auto 单飞解析 -------------------------------------------------

    def _binding_node(self, binding_name: str) -> str:
        binding = self._bindings.get(binding_name) or {}
        return binding.get("node", "")

    async def resolve_binding(self, binding_name: str) -> str:
        """解析绑定节点（2026-09 冻结子集支持链式）：

        - ``"节点A|节点B"`` / ``"pool:auto|direct"`` / ``"A|direct"``：逐段解析，
          首可用者胜——budget 耗尽段跳过，``pool:auto`` 段池空跳过，``direct`` 段直连兜底；
          全耗尽 → :class:`PoolUnavailable`。
        - 单值 ``pool:auto`` → 池首（单飞）；单值节点名 → budget 耗尽抛 PoolUnavailable。
        """
        node = self._binding_node(binding_name)
        if "|" in node:
            return await self._resolve_chain(binding_name, node)
        if node == POOL_AUTO:
            return await self._pool_head_singleflight(binding_name)
        if node and node in self._budget and self._budget[node] > time.monotonic():
            raise PoolUnavailable(f"binding={binding_name} 节点 {node} budget 耗尽")
        return node

    async def _pool_head_singleflight(self, binding_name: str) -> str:
        """pool:auto 池首解析（单飞）：同一 binding 并发共享一次池解析。"""
        lock = self._locks.setdefault(binding_name, asyncio.Lock())
        async with lock:
            task = self._inflight.get(binding_name)
            if task is None:
                task = asyncio.create_task(self._resolve_pool(binding_name))
                self._inflight[binding_name] = task
        try:
            return await task
        finally:
            # 只清理自己发起的解析：等待者捕获的是同一 task，但新解析可能已入表
            if self._inflight.get(binding_name) is task:
                self._inflight.pop(binding_name, None)

    async def _resolve_chain(self, binding_name: str, chain: str) -> str:
        """链式绑定逐段解析：budget 耗尽段跳过，pool:auto 池空跳过，direct 直连兜底。"""
        last: Exception | None = None
        for seg in chain.split("|"):
            seg = seg.strip()
            if seg == "direct":
                return "direct"
            if seg == POOL_AUTO:
                try:
                    return await self._pool_head_singleflight(binding_name)
                except PoolUnavailable as exc:
                    last = exc
                    continue
            if seg and seg in self._budget and self._budget[seg] > time.monotonic():
                continue
            if seg:
                return seg
        raise PoolUnavailable(
            f"binding={binding_name} 链式绑定全部耗尽：{chain!r}" + (f"（{last}）" if last else "")
        )

    async def _resolve_pool(self, binding_name: str) -> str:
        """从备援池取池首（延迟最低的存活节点）；池空抛 PoolUnavailable。"""
        pool = self.pool_nodes()
        if not pool:
            raise PoolUnavailable(f"binding={binding_name} 池空（无可用节点）")
        return pool[0]

    # -- pool:auto selector 幂等切换 -----------------------------------------

    async def refresh(self) -> None:
        """幂等切换 selector：所有 node == pool:auto 的 binding 解析池首并
        PUT /proxies/{binding}（body 为 {'name': 池首}，同步 client 走 to_thread）。

        池空（PoolUnavailable）时跳过该 binding——不报错不 PUT，
        待池恢复后下次 refresh 再切换；非 pool:auto 绑定不触碰。
        """
        for binding_name, binding in list(self._bindings.items()):
            if not isinstance(binding, dict) or binding.get("node") != POOL_AUTO:
                continue
            try:
                node = await self.resolve_binding(binding_name)
            except PoolUnavailable:
                _log.info(
                    "refresh skip binding=%s reason=pool_empty",
                    binding_name,
                    extra={"node": binding_name, "status": "fail", "event": "refresh_skip"},
                )
                continue
            try:
                await asyncio.to_thread(self._client.put_proxy, binding_name, node)
            except Exception as exc:  # 单个 binding PUT 失败不应中断其余 binding 切换
                _log.warning(
                    "refresh binding=%s put failed (%s: %s), continue",
                    binding_name, type(exc).__name__, exc,
                    extra={"node": binding_name, "status": "fail", "event": "refresh_put_fail"},
                )
                continue
            _log.info(
                "refresh binding=%s node=%s",
                binding_name,
                node,
                extra={"node": node, "status": "ok", "event": "refresh"},
            )
