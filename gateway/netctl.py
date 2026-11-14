#!/usr/bin/env python3
"""网络层编排（gateway 侧 NetLayer）——把 net.* 地基模块装配成网关可用的单一入口。

职责（M1 todo 8）：
- 在网关 lifespan startup 调 :meth:`NetLayer.ensure_running` 拉起本仓 mihomo 实例；
  shutdown 调 :meth:`NetLayer.shutdown` 收尾。
- 对上（/v1/* 转发路径）**零耦合**：任何网络层异常都在本模块内部捕获并降级为
  ``available=False``，绝不外抛到模型转发路径（网络层失效不影响模型转发）。
- 路径收敛（t5 遗留风险）：net.store 的缺省分支仍指向上游 nekorouter 目录
  （``~/.config/nekorouter`` / ``~/.local/share/nekorouter``），本机该目录不存在时
  自动生成分支会写错位置。本模块统一以 ``constants.STATE_DIR``
  （``~/.local/share/neko-olmr/net``）为根，所有 store/genconfig/process 调用**显式传路径**，
  确保 start_mihomo / write_config / state.json 全走本仓路径。

硬约束：
- 只 import ``net.*`` 与 stdlib（**不 import gateway.gateway**，避免环依赖）。
- import 期零副作用：不起进程、不建目录、不写文件、不读配置（全部推迟到
  :meth:`ensure_running` / 显式方法调用时）。
- ``NEKO_NET_DISABLED=1``（import 时读一次存模块常量）→ 所有方法 no-op / 返回 disabled
  状态，不起任何进程。
- 同步阻塞的子进程/配置生成经 ``asyncio.to_thread`` 包裹，``asyncio.wait_for`` 内部等待
  ≤ 8s，绝不阻塞事件循环超过 8s。

偏差记录（相对计划文字）：
- 计划写 ``egress_ip()`` 经 ``ipcheck.check_ip``；实际 ipcheck 模块无 ``check_ip``
  顶层函数（其出网检测在 ``IpChecker.check_binding``，按 binding 经 listener 端口回显）。
  本模块 :meth:`NetLayer.egress_ip` 改用 ``IpChecker.check_binding``（首 binding），
  无 binding 或失败时返回 ``{"error": ...}``，不抛。已在本仓 evidence 记为 deviation。
- ``ProcessHandle.wait_ready`` 内部经 ``store.load_state()``（缺省上游 nekorouter 路径）
  读 secret，且不接受自定义 state 路径。本模块**不调用 wait_ready**，改为自持 readiness
  轮询（用本仓 state 的 secret 构造 MihomoClient 轮询 ``GET /version``），规避写错目录。
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any

from net import constants, genconfig, process, store
from net import ipcheck, preflight
from net.ctlclient import MihomoClient, MihomoError
from net.log import get_logger

__all__ = ["NET_DISABLED", "NET_READY_TIMEOUT", "NetLayer"]

# NEKO_NET_DISABLED=1 → 网络层完全禁用（import 时读一次存模块常量）。
NET_DISABLED = os.environ.get("NEKO_NET_DISABLED", "") in ("1", "true", "yes")

# startup 内部等待上限（asyncio.wait_for）；net.process.START_TIMEOUT=15s 是 mihomo 自身
# 就绪轮询上限，本层用更紧的 8s 兜底（超时即降级，绝不拖垮 startup）。
NET_READY_TIMEOUT = 8.0

# 本仓 readiness 轮询（绕开 wait_ready 的上游路径读取）：单次轮询 deadline。
_READY_POLL_DEADLINE = 6.0
_READY_POLL_INTERVAL = 0.2

_logger = get_logger("gateway")


class NetLayer:
    """网关网络层编排器：拉起/停止本仓 mihomo，切换节点，读状态，出网检测。

    一个进程一个实例（gateway.py 持模块级单例）。实例创建**零副作用**，
    所有实际工作在 :meth:`ensure_running` / 显式方法调用时发生。
    """

    def __init__(self, *, disabled: bool | None = None) -> None:
        # disabled=None → 用模块常量（import 时读的环境变量）；显式传参供测试注入。
        self._disabled = NET_DISABLED if disabled is None else bool(disabled)
        self._available = False
        self._reason: str | None = "not-started" if not self._disabled else "disabled"
        self._restarts = 0
        self._handle: process.ProcessHandle | None = None
        self._lock = asyncio.Lock()

        # 路径收敛：全部落本仓 STATE_DIR，绝不走 store 的上游 nekorouter 缺省分支。
        self._state_dir = Path(constants.STATE_DIR)
        self._run_dir = self._state_dir / "run"
        self._config_path = self._state_dir / "config.yaml"
        self._state_path = self._run_dir / "state.json"
        self._mihomo_yaml = self._run_dir / genconfig.CONFIG_FILENAME

    # -- 状态 ---------------------------------------------------------------

    @property
    def available(self) -> bool:
        """网络层是否可用（mihomo 已拉起且 external-controller 就绪）。"""
        return self._available

    @property
    def disabled(self) -> bool:
        """是否被 NEKO_NET_DISABLED 禁用。"""
        return self._disabled

    def status(self) -> dict[str, Any]:
        """当前网络层状态快照（可观测，供 /status 之类读取；永不抛）。"""
        return {
            "available": self._available,
            "disabled": self._disabled,
            "restarts": self._restarts,
            "reason": self._reason,
            "state_dir": str(self._state_dir),
            "pid": self._handle.pid if self._handle is not None and self._handle.alive else None,
        }

    # -- 生命周期 -----------------------------------------------------------

    def _resolve_binary(self) -> str:
        """解析 mihomo 二进制路径（每次调用现读环境变量，便于测试 monkeypatch）。"""
        return os.environ.get("NEKO_MIHOMO_BIN") or constants.MIHOMO_BIN

    def _start_blocking(self) -> process.ProcessHandle:
        """同步阻塞启动（在线程里跑）：建目录 → 读本仓 config/state → 生成配置 → 起进程 → 轮询就绪。

        所有 store/genconfig 调用**显式传本仓路径**，杜绝写向上游 nekorouter 目录。
        :raises Exception: 任一步失败（由 ensure_running 统一捕获降级）。
        """
        store.ensure_runtime_dirs(constants.STATE_DIR)
        state = store.load_state(self._state_path)  # 本仓 state.json
        config = store.load_config(self._config_path)  # 本仓 config.yaml（缺省生成模板）
        # 显式传 config/state/path，generate_config 不会回落 store 的上游缺省路径
        cfg_path = genconfig.write_config(
            config=config, state=state, path=self._mihomo_yaml
        )
        binary = self._resolve_binary()
        handle = process.start_mihomo(path=cfg_path, mihomo=binary)

        # 自持 readiness 轮询（绕开 wait_ready 的 store.load_state() 上游路径）：
        # 用本仓 state.secret 构造 client，轮询 GET /version。
        client = MihomoClient(base_url=constants.EC_URL, secret=state["secret"])
        deadline = time.monotonic() + _READY_POLL_DEADLINE
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            if not handle.alive:
                raise process.ProcessError(f"mihomo 进程已退出（pid={handle.pid}），启动失败")
            try:
                client.get("/version")
                return handle
            except MihomoError as exc:
                last_error = exc
                time.sleep(_READY_POLL_INTERVAL)
        raise process.ProcessError(f"mihomo 启动超时（{_READY_POLL_DEADLINE:.0f}s）：{last_error}")

    async def ensure_running(self) -> dict[str, Any]:
        """幂等拉起网络层（startup 调用）。失败不抛 → available=False + warning。

        已可用且进程存活 → 直接返回（幂等）。否则在线程里跑 :meth:`_start_blocking`，
        外层 ``asyncio.wait_for`` 兜底 8s 超时。任何异常都降级为 available=False。
        """
        if self._disabled:
            self._reason = "disabled"
            return self.status()
        async with self._lock:
            if self._available and self._handle is not None and self._handle.alive:
                return self.status()  # 幂等：已就绪
            try:
                handle = await asyncio.wait_for(
                    asyncio.to_thread(self._start_blocking), timeout=NET_READY_TIMEOUT
                )
                self._handle = handle
                self._available = True
                self._reason = None
                _logger.info("netlayer: mihomo ready pid=%d", handle.pid)
            except Exception as exc:  # noqa: BLE001 —— 网络层失效绝不外抛到 /v1 路径
                self._available = False
                self._reason = f"{type(exc).__name__}: {exc}"
                _logger.warning("netlayer: ensure_running 失败（降级）：%s", self._reason)
            return self.status()

    async def shutdown(self) -> None:
        """停止网络层（lifespan shutdown 调用）。不抛。"""
        if self._disabled:
            return
        handle = self._handle
        self._handle = None
        self._available = False
        self._reason = "stopped"
        if handle is None:
            return
        try:
            await asyncio.to_thread(process.stop_mihomo, handle)
        except Exception as exc:  # noqa: BLE001
            _logger.warning("netlayer: shutdown 异常：%s", exc)

    # -- 节点 / 切换 --------------------------------------------------------

    def _client(self) -> MihomoClient:
        """构造指向本仓 external-controller 的 client（secret 取本仓 state）。"""
        secret = store.load_state(self._state_path)["secret"]
        return MihomoClient(base_url=constants.EC_URL, secret=secret)

    def nodes(self) -> dict[str, Any]:
        """当前节点/代理组：优先 ctlclient ``GET /proxies``；不可达时回落本仓配置 nodes[]。

        永不抛：失败返回 ``{"error": ...}``。
        """
        if self._disabled:
            return {"error": "network layer disabled", "proxies": {}, "nodes": []}
        try:
            proxies = self._client().get_proxies()
            return {"proxies": proxies.get("proxies", {}), "nodes": list(proxies.get("proxies", {}))}
        except Exception as exc:  # noqa: BLE001
            # 回落：读本仓配置的 nodes[]（不依赖 mihomo 运行）
            try:
                config = store.load_config(self._config_path)
                names = [str(item.get("name", "")) for item in config.get("nodes", [])]
                return {"proxies": {}, "nodes": names, "source": "config"}
            except Exception as exc2:  # noqa: BLE001
                return {"error": f"{type(exc).__name__}: {exc}", "fallback_error": str(exc2),
                        "proxies": {}, "nodes": []}

    def switch(self, group: str, node: str) -> dict[str, Any]:
        """切换 selector 组选中项（ctlclient ``PUT /proxies/{group}``）。失败返回错误描述不抛。"""
        if self._disabled:
            return {"ok": False, "error": "network layer disabled"}
        try:
            self._client().put_proxy(group, node)
            return {"ok": True, "group": group, "node": node}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "group": group, "node": node}

    def refresh(self, source: str | None = None) -> dict[str, Any]:
        """刷新网络层：重读本仓配置并重生成 mihomo.yaml（不拉取订阅，无网络请求）。

        ``source`` 保留为订阅 URL 占位（订阅拉取属后续 todo，本层不做网络 IO）。
        失败返回 ``{"ok": False, "error": ...}`` 不抛。
        """
        if self._disabled:
            return {"ok": False, "error": "network layer disabled"}
        try:
            state = store.load_state(self._state_path)
            config = store.load_config(self._config_path)
            cfg_path = genconfig.write_config(config=config, state=state, path=self._mihomo_yaml)
            n_nodes = len(config.get("nodes", []))
            return {"ok": True, "path": str(cfg_path), "nodes": n_nodes, "source": source}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def reload_config(self) -> dict[str, Any]:
        """重读本仓 config.yaml（重生成 mihomo.yaml）。失败返回错误描述不抛。"""
        result = self.refresh(source=None)
        result["reloaded"] = result.get("ok", False)
        return result

    # -- 出网检测 -----------------------------------------------------------

    def egress_ip(self) -> dict[str, Any]:
        """出网 IP 检测（经首 binding listener 端口回显）。失败/无 binding 返回 ``{"error": ...}``。

        偏差：计划写 ipcheck.check_ip，实际无此函数；改用 IpChecker.check_binding（首 binding）。
        """
        if self._disabled:
            return {"error": "network layer disabled"}
        try:
            config = store.load_config(self._config_path)
            bindings = config.get("bindings", {})
            if not bindings:
                return {"error": "no bindings configured"}
            first = sorted(bindings)[0]
            checker = ipcheck.IpChecker(self._client(), bindings)
            # check_binding 是 async → 在线程里开独立事件循环跑（本方法为同步接口）
            result = asyncio.run(checker.check_binding(first))
            return {"binding": first, **result}
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {exc}"}


# gateway.py 持有的模块级单例（创建零副作用；实际工作在 ensure_running）。
netlayer = NetLayer()
