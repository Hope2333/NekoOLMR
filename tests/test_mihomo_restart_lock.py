"""Round12 P1-1：mihomo 重启锁——订阅回退重启与 netctl.ensure_running 共用同一把锁。

不真起 mihomo：``net.process.start_mihomo`` / ``stop_mihomo`` 全桩，用「存活实例计数 +
并发窗口标记」断言任意时刻最多一个实例，且 stop/start 序列不交错（无孤儿）。
"""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

import gateway.netctl as nc
import net.process as nproc
import net.subscriptions as subs
from net import constants as net_constants


@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


class _StubCluster:
    """mihomo 桩集群：跟踪存活实例数、同时在跑的 stop/start 调用数与事件序列。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.live = 0
        self.max_live = 0
        self.ops = 0
        self.max_ops = 0
        self.events: list[str] = []
        self.handles: list[Any] = []

    def _enter(self, name: str) -> None:
        with self._lock:
            self.ops += 1
            self.max_ops = max(self.max_ops, self.ops)
            self.events.append(f"enter:{name}")

    def _leave(self) -> None:
        with self._lock:
            self.ops -= 1
            self.events.append("leave")

    def start(self, *args, path=None, mihomo=None, **kwargs):
        self._enter("start")
        try:
            time.sleep(0.05)  # 放大并发窗口：无锁时两次 start 会交错且 live=2
            with self._lock:
                self.live += 1
                self.max_live = max(self.max_live, self.live)
                handle = SimpleNamespace(pid=1000 + len(self.handles), alive=True, _stopped=False)
                self.handles.append(handle)
                return handle
        finally:
            self._leave()

    def stop(self, handle):
        self._enter("stop")
        try:
            with self._lock:
                if not getattr(handle, "_stopped", False):
                    handle._stopped = True
                    self.live = max(0, self.live - 1)
        finally:
            self._leave()


def test_shared_lock_object_between_netctl_and_process():
    """两条路径必须共用同一个锁对象（不是各自的 asyncio.Lock）。"""
    assert nc.process.MIHOMO_RESTART_LOCK is nproc.MIHOMO_RESTART_LOCK
    assert nproc.MIHOMO_RESTART_LOCK is not None


def test_restart_mihomo_blocks_while_lock_held(monkeypatch):
    """restart_mihomo 全程持锁：外部持锁期间不产生任何 stop/start。"""
    cluster = _StubCluster()
    monkeypatch.setattr(nproc, "start_mihomo", cluster.start)
    monkeypatch.setattr(nproc, "stop_mihomo", cluster.stop)
    old = SimpleNamespace(pid=1, alive=True, _stopped=False)
    done: list[Any] = []

    def worker():
        done.append(nproc.restart_mihomo(old, path="/tmp/x.yaml", mihomo=None))

    with nproc.MIHOMO_RESTART_LOCK:
        t = threading.Thread(target=worker)
        t.start()
        time.sleep(0.15)
        assert cluster.events == [], "外部持锁时 restart_mihomo 不得越锁执行"
        assert not done
    t.join(timeout=5)
    assert done, "释放锁后 restart_mihomo 应完成"
    assert cluster.events == ["enter:stop", "leave", "enter:start", "leave"]
    assert cluster.max_live == 1 and cluster.live == 1


def test_concurrent_restarts_never_interleave_or_double_start(monkeypatch):
    """两线程并发 restart_mihomo：stop/start 串行、存活实例恒为 1。"""
    cluster = _StubCluster()
    monkeypatch.setattr(nproc, "start_mihomo", cluster.start)
    monkeypatch.setattr(nproc, "stop_mihomo", cluster.stop)
    handles = [SimpleNamespace(pid=10 + i, alive=True, _stopped=False) for i in range(2)]

    def worker(h):
        nproc.restart_mihomo(h, path=f"/tmp/{h.pid}.yaml", mihomo=None)

    threads = [threading.Thread(target=worker, args=(h,)) for h in handles]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert cluster.max_ops == 1, f"stop/start 交错：{cluster.events}"
    assert cluster.max_live == 1, f"出现并发 mihomo 实例：{cluster.events}"
    assert cluster.live == 1


class _FakeClient:
    def __init__(self, *a, **k):
        pass

    def get(self, path):
        return {}


def test_ensure_running_and_subscription_fallback_share_lock(tmp_path, fake_home, monkeypatch):
    """端到端：ensure_running 与订阅回退重启并发 → 最多一个 mihomo 实例。"""
    state_dir = tmp_path / "netstate"
    monkeypatch.setattr(net_constants, "STATE_DIR", state_dir)
    monkeypatch.setattr(nc, "MihomoClient", _FakeClient)
    cluster = _StubCluster()
    monkeypatch.setattr(nproc, "start_mihomo", cluster.start)
    monkeypatch.setattr(nproc, "stop_mihomo", cluster.stop)

    # 订阅源桩：跳过真实网络/文件解析
    monkeypatch.setattr(
        subs,
        "_select_source",
        lambda net_config, *, timeout=15.0: (
            "src",
            [{"name": "HK-1", "type": "ss", "server": "1.2.3.4", "port": 8388, "password": "p"}],
            "digest",
        ),
    )

    async def bad_validate(*a, **k):
        return {"ok": False, "output": "mihomo: config broken"}

    async def noop_reload(*a, **k):
        return {"ok": True}

    async def go():
        layer = nc.NetLayer()  # 读 monkeypatched STATE_DIR
        old = SimpleNamespace(pid=1, alive=True, _stopped=False)
        adopted: list[Any] = []

        def adopt(new_handle):
            layer._handle = new_handle
            layer._available = True
            layer._reason = None
            adopted.append(new_handle)

        ensure = asyncio.create_task(layer.ensure_running())
        refresh = asyncio.create_task(
            subs.refresh_subscriptions(
                {"subscription_sources": [{"id": "s", "kind": "file", "path": "/dev/null"}]},
                state={"secret": "s"},
                store_config_path=tmp_path / "config.yaml",
                mihomo_yaml=tmp_path / "mihomo.yaml",
                history_path=tmp_path / "history.jsonl",
                base_url="http://x",
                secret="s",
                mihomo_bin="/no/such/mihomo",
                process_handle=old,
                on_restart=adopt,
                validate=bad_validate,
                reload=noop_reload,
                now=1.0,
            )
        )
        result = await asyncio.gather(ensure, refresh)
        return result

    _ensure_status, refresh_result = asyncio.run(go())
    assert refresh_result["restarted"] is True, refresh_result
    assert "已回退重启" in refresh_result["error"]
    assert cluster.max_ops == 1, f"stop/start 交错：{cluster.events}"
    assert cluster.max_live == 1, f"并发 mihomo 实例：{cluster.events}"
    assert cluster.live == 1, f"存活实例数应为 1：{cluster.events}"
    assert (state_dir / "config.yaml").exists()
