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
- 本模块**不调用 ``ProcessHandle.wait_ready``**（生产 readiness 由本模块自持轮询：用本仓
  state 的 secret 构造 MihomoClient 轮询 ``GET /version``）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from urllib.parse import quote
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

# 本仓 readiness 轮询（生产不调用 wait_ready）：单次轮询 deadline。
_READY_POLL_DEADLINE = 6.0
_READY_POLL_INTERVAL = 0.2


def _tail_lines(path: Path, n: int, chunk: int = 262144) -> list[str]:
    """只读文件尾部若干字节再切行（审计 P2：避免把整份 jsonl/日志读进内存）。"""
    n = max(1, int(n))
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        pos = max(0, size - max(chunk, n * 512))
        fh.seek(pos)
        data = fh.read()
    if pos > 0:
        nl = data.find(b"\n")
        if nl != -1:
            data = data[nl + 1:]
    return data.decode("utf-8", errors="replace").splitlines()[-n:]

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
        self._egress: dict[str, Any] = {}
        self._egress_ts: float = 0.0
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
        # 与 net.subscriptions 的回退重启共用模块级重启锁（Round12 P1-1）：
        # 持锁期间完成「停残留旧实例 + 起新实例」，任意时刻最多一个 mihomo 存活。
        with process.MIHOMO_RESTART_LOCK:
            if self._available and self._handle is not None and self._handle.alive:
                return self._handle  # 并发路径（订阅回退重启）已拉起可用实例
            prev = self._handle
            if prev is not None and prev.alive:
                # start 之前若已有存活实例（就绪轮询失败但进程仍活着）→ 先停，避免双实例
                process.stop_mihomo(prev)
                self._handle = None
            store.ensure_runtime_dirs(constants.STATE_DIR)
            state = store.load_state(self._state_path)  # 本仓 state.json
            config = store.load_config(self._config_path)  # 本仓 config.yaml（缺省生成模板）
            # 显式传 config/state/path，generate_config 不会回落 store 的上游缺省路径
            cfg_path = genconfig.write_config(
                config=config, state=state, path=self._mihomo_yaml
            )
            binary = self._resolve_binary()
            handle = process.start_mihomo(path=cfg_path, mihomo=binary)

        # 自持 readiness 轮询（生产不调用 wait_ready）：用本仓 state.secret 构造 client，轮询 GET /version。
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

    def switch(self, group: str | None, node: str) -> dict[str, Any]:
        """切换 selector 组选中项（ctlclient ``PUT /proxies/{group}``）。

        ``group`` 为 None/空时自动选：优先「options 含该节点」的 selector 组，
        其次第一个 selector 组。失败返回错误描述不抛。
        """
        if self._disabled:
            return {"ok": False, "error": "network layer disabled"}
        try:
            if not group:
                proxies = self.nodes().get("proxies") or {}
                try:
                    binding_names = set((store.load_config(self._config_path).get("bindings") or {}))
                except Exception:  # noqa: BLE001
                    binding_names = set()
                selectors = [
                    (name, p) for name, p in proxies.items()
                    if isinstance(p, dict) and p.get("type") in ("Selector", "Fallback", "URLTest")
                    and name != "GLOBAL"
                ]
                # 优先 binding 同名组，其次 options 含该节点的组，再退回首组
                preferred = [x for x in selectors if x[0] in binding_names]
                pool = preferred or selectors
                hit = next((name for name, p in pool if node in (p.get("all") or [])), None)
                group = hit or (pool[0][0] if pool else None)
            if not group:
                return {"ok": False, "error": "no selector group available", "node": node}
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

    def egress_cached(self, *, max_age: float = 900.0) -> dict[str, Any]:
        """最近一次出口检测结果（不发起网络 IO；供 /status 快速返回）。"""
        if self._egress and (time.time() - self._egress_ts) <= max_age:
            return dict(self._egress)
        return {}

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
            checker = ipcheck.IpChecker(self._client(), bindings, url=ipcheck.IPSB_URL)
            # check_binding 是 async → 在线程里开独立事件循环跑（本方法为同步接口）
            result = asyncio.run(checker.check_binding(first))
            out = {"binding": first, **result}
            self._egress = out
            self._egress_ts = time.time()
            return out
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {exc}"}


    # -- 深度能力（t14+）：探测 / 分组 / 订阅 / 绑定 / 日志 / 动作 ------------

    def _net_config_path(self) -> Path:
        """config/net.json（订阅源等编排配置）路径；可经 NEKO_NET_CONFIG 覆盖。"""
        env = os.environ.get("NEKO_NET_CONFIG")
        if env:
            return Path(env).expanduser()
        return Path(__file__).resolve().parent.parent / "config" / "net.json"

    def _net_config(self) -> dict[str, Any]:
        try:
            return json.loads(self._net_config_path().read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}

    def _history_path(self) -> Path:
        return self._run_dir / "subscription-history.jsonl"

    async def probe(self, names: list[str] | None = None, *, timeout_ms: int = 5000,
                    concurrency: int = 16) -> dict[str, Any]:
        """并发探测节点延迟（mihomo /proxies/{name}/delay）。永不抛。"""
        if self._disabled:
            return {"ok": False, "error": "network layer disabled", "results": {}}
        if not self._available:
            return {"ok": False, "error": "mihomo not running", "results": {}}
        proxies = (self.nodes().get("proxies") or {})
        targets = [n for n in (names or list(proxies)) if n in proxies]
        sem = asyncio.Semaphore(max(1, int(concurrency)))
        url = quote("https://www.gstatic.com/generate_204", safe="")

        async def one(name: str) -> tuple[str, dict[str, Any]]:
            async with sem:
                try:
                    data = await asyncio.to_thread(
                        self._client().get,
                        f"/proxies/{quote(name, safe='')}/delay?timeout={int(timeout_ms)}&url={url}",
                    )
                    return name, {"ok": True, "ms": int(data.get("delay") or 0)}
                except Exception as exc:  # noqa: BLE001
                    return name, {"ok": False, "ms": 0, "error": f"{type(exc).__name__}: {exc}"[:160]}

        pairs = await asyncio.gather(*(one(n) for n in targets))
        return {"ok": True, "results": dict(pairs), "count": len(pairs)}

    def groups(self) -> dict[str, Any]:
        """代理组列表（Selector/URLTest/Fallback/LoadBalance/Relay）与当前选中。"""
        try:
            proxies = self.nodes().get("proxies") or {}
            rows = []
            for name, p in proxies.items():
                if not isinstance(p, dict):
                    continue
                typ = str(p.get("type", ""))
                if typ not in ("Selector", "URLTest", "Fallback", "LoadBalance", "Relay"):
                    continue
                options = [str(x) for x in (p.get("all") or [])]
                rows.append({
                    "name": name, "type": typ,
                    "now": str(p.get("now") or ""),
                    "options": options,
                })
            rows.sort(key=lambda r: r["name"])
            return {"groups": rows}
        except Exception as exc:  # noqa: BLE001
            return {"groups": [], "error": f"{type(exc).__name__}: {exc}"}

    def subscriptions_view(self, *, tail: int = 20) -> dict[str, Any]:
        """订阅源 + 最近刷新历史（jsonl 尾部）。"""
        cfg = self._net_config()
        sources = cfg.get("subscription_sources") or []
        history: list[dict[str, Any]] = []
        try:
            path = self._history_path()
            if path.exists():
                for line in _tail_lines(path, max(1, int(tail))):
                    try:
                        history.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        except Exception:  # noqa: BLE001
            history = []
        interval = (cfg.get("refresh") or {}).get("interval_s", 3600)
        return {"sources": sources, "history": history, "interval_s": interval}

    async def refresh_subscriptions_now(self, source_id: str | None = None) -> dict[str, Any]:
        """从订阅源热刷节点并热载 mihomo（net.subscriptions.refresh_subscriptions）。"""
        if self._disabled:
            return {"ok": False, "error": "network layer disabled"}
        cfg = self._net_config()
        if source_id:
            cfg = dict(cfg)
            cfg["subscription_sources"] = [
                s for s in (cfg.get("subscription_sources") or []) if s.get("id") == source_id
            ]
            if not cfg["subscription_sources"]:
                return {"ok": False, "error": f"unknown source: {source_id}"}
        try:
            from net import subscriptions as _subs
            state = store.load_state(self._state_path)

            def _adopt_restarted(new_handle: Any) -> None:
                # 回退重启产生了新进程：写回追踪句柄，旧句柄已由 stop_mihomo 停止。
                # 否则 self._handle 指向已停旧句柄，新 mihomo 脱管成孤儿（Round4 P0-1）。
                self._handle = new_handle
                self._available = True
                self._reason = None

            result = await _subs.refresh_subscriptions(
                cfg,
                state=state,
                store_config_path=self._config_path,
                mihomo_yaml=self._mihomo_yaml,
                history_path=self._history_path(),
                base_url=constants.EC_URL,
                secret=state["secret"],
                mihomo_bin=self._resolve_binary(),
                process_handle=self._handle,
                on_restart=_adopt_restarted,
                timeout=20.0,
            )
            return {"source_id": source_id, **result}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def bindings(self) -> dict[str, Any]:
        """binding 列表（名称/节点/监听端口），端口与 genconfig 规则一致。"""
        try:
            config = store.load_config(self._config_path)
            bindings = config.get("bindings") or {}
            names = sorted(bindings)
            rows = []
            for idx, name in enumerate(names):
                entry = bindings[name] if isinstance(bindings[name], dict) else {}
                rows.append({
                    "name": name,
                    "node": str(entry.get("node") or ""),
                    "port": genconfig.LISTENER_BASE_PORT + idx,
                })
            return {"bindings": rows, "listen": "127.0.0.1"}
        except Exception as exc:  # noqa: BLE001
            return {"bindings": [], "error": f"{type(exc).__name__}: {exc}"}

    def set_binding(self, name: str, node: str) -> dict[str, Any]:
        """设置 binding 的出口节点（DRECT 用空串）；在线时同步切 selector。"""
        try:
            config = store.load_config(self._config_path)
            bindings = config.setdefault("bindings", {})
            if name not in bindings:
                return {"ok": False, "error": f"unknown binding: {name}"}
            bindings[name]["node"] = node or ""
            store.save_config(config, self._config_path)
            switched = None
            if self._available:
                switched = self.switch(name, node or "DIRECT")
            return {"ok": True, "binding": name, "node": node or "", "switch": switched}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def logs(self, *, tail: int = 200) -> dict[str, Any]:
        """mihomo 日志尾部（state_dir/logs/mihomo.log）。"""
        path = self._state_dir / "logs" / "mihomo.log"
        try:
            if not path.exists():
                return {"path": str(path), "lines": [], "size": 0}
            text = _tail_lines(path, max(1, int(tail)))
            return {"path": str(path), "lines": text,
                    "size": path.stat().st_size}
        except Exception as exc:  # noqa: BLE001
            return {"path": str(path), "lines": [], "error": f"{type(exc).__name__}: {exc}"}

    async def action(self, op: str) -> dict[str, Any]:
        """start / stop / restart 网络层。"""
        if op not in ("start", "stop", "restart"):
            return {"ok": False, "error": f"unknown action: {op}"}
        if op in ("start", "restart"):
            if self._disabled:
                return {"ok": False, "error": "network layer disabled"}
            if op == "restart":
                await self.shutdown()
            return {"ok": True, **await self.ensure_running()}
        await self.shutdown()
        return {"ok": True, **self.status()}


# gateway.py 持有的模块级单例（创建零副作用；实际工作在 ensure_running）。
netlayer = NetLayer()
