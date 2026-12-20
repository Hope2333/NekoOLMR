"""Round12 P2-4：oxr/pvl 模型加载必须移出状态锁，且并发请求单飞（只加载一次）。

不依赖 GPU：把 _load_model / _load 换成延时 stub，直接验证
1) 两线程并发 acquire → 加载只发生 1 次；
2) 加载期间状态锁空闲（其它无锁操作不被阻塞）；
3) 加载失败后状态复位、可重试；
4) OXR 的 OOM 重试 sleep 不持锁。
"""
import importlib.util
import sys
import threading
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_module(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def oxr():
    return _load_module("oxr_openai_server_locktest", "oxr-serving/oxr_openai_server.py")


@pytest.fixture(scope="module")
def pvl():
    return _load_module("pvl_server_locktest", "pvl/pvl_server.py")


def _reset_oxr(m):
    with m._state_lock:
        m._state.update(model=None, tokenizer=None, active=0, served=False,
                        last_used=time.monotonic())


def _reset_pvl(m):
    with m._lock:
        m._state.update(model=None, proc=None, active=0, served=False, loading=None,
                        last_used=time.monotonic())


def _run_threads(fn, n):
    out, errs = [], []

    def run():
        try:
            out.append(fn())
        except BaseException as exc:  # noqa: BLE001
            errs.append(exc)

    ts = [threading.Thread(target=run) for _ in range(n)]
    for t in ts:
        t.start()
    return ts, out, errs


# ---------------------------------------------------------------- OXR

def test_oxr_concurrent_acquire_loads_once(oxr, monkeypatch):
    _reset_oxr(oxr)
    calls = []

    def stub():
        calls.append(1)
        time.sleep(0.2)
        return ("net", "tok")

    monkeypatch.setattr(oxr, "_load_model", stub)
    ts, out, errs = _run_threads(oxr._acquire, 2)
    time.sleep(0.05)  # 首个线程已在锁外加载中
    # 加载期间状态锁必须空闲（其它无锁路径不被阻塞）
    assert oxr._state_lock.acquire(timeout=0.1) is True
    oxr._state_lock.release()
    for t in ts:
        t.join(5)
    assert not errs, errs
    assert len(calls) == 1, f"并发加载了 {len(calls)} 次"
    assert [o[0] for o in out] == ["net", "net"]
    with oxr._state_lock:
        assert oxr._state["active"] == 2
        assert oxr._state["served"] is True
    oxr._release()
    oxr._release()
    _reset_oxr(oxr)


def test_oxr_load_failure_resets_state_and_retries(oxr, monkeypatch):
    _reset_oxr(oxr)

    def boom():
        raise RuntimeError("no gpu")

    monkeypatch.setattr(oxr, "_load_model", boom)
    with pytest.raises(oxr.ModelLoadError) as ei:
        oxr._acquire()
    assert ei.value.status == 500
    assert oxr._state["model"] is None
    assert oxr._state["active"] == 0

    monkeypatch.setattr(oxr, "_load_model", lambda: ("net2", "tok2"))
    assert oxr._acquire()[0] == "net2"
    oxr._release()
    _reset_oxr(oxr)


def test_oxr_oom_retry_sleeps_outside_state_lock(oxr, monkeypatch):
    _reset_oxr(oxr)

    class FakeCuda:
        def empty_cache(self):
            pass

        def ipc_collect(self):
            pass

    class FakeTorch:
        OutOfMemoryError = RuntimeError
        cuda = FakeCuda()

    monkeypatch.setattr(oxr, "_runtime", {"torch": FakeTorch(), "OK": None})
    attempts = []

    def stub():
        attempts.append(1)
        if len(attempts) == 1:
            raise FakeTorch.OutOfMemoryError("oom")
        return ("net", "tok")

    monkeypatch.setattr(oxr, "_load_model", stub)
    lock_free = []

    def fake_sleep(_s):
        # 能立即拿到状态锁 = sleep 时没持锁
        lock_free.append(oxr._state_lock.acquire(blocking=False))
        if lock_free[-1]:
            oxr._state_lock.release()

    monkeypatch.setattr(oxr, "time", types.SimpleNamespace(
        sleep=fake_sleep, monotonic=time.monotonic, time=time.time))

    assert oxr._acquire()[0] == "net"
    assert len(attempts) == 2
    assert lock_free == [True], "OOM 重试的 sleep 不得持有 _state_lock"
    oxr._release()
    _reset_oxr(oxr)


# ---------------------------------------------------------------- PVL

def test_pvl_concurrent_ensure_loaded_loads_once(pvl, monkeypatch):
    _reset_pvl(pvl)
    calls = []

    def stub():
        calls.append(1)
        time.sleep(0.2)
        with pvl._lock:
            pvl._state["model"], pvl._state["proc"] = "m", "p"
            pvl._state["served"] = True

    monkeypatch.setattr(pvl, "_load", stub)
    ts, out, errs = _run_threads(pvl._ensure_loaded, 2)
    time.sleep(0.05)
    assert pvl._lock.acquire(timeout=0.1) is True
    pvl._lock.release()
    for t in ts:
        t.join(5)
    assert not errs, errs
    assert len(calls) == 1, f"并发加载了 {len(calls)} 次"
    assert pvl._state["model"] == "m"
    _reset_pvl(pvl)


def test_pvl_load_failure_keeps_state_retryable(pvl, monkeypatch):
    _reset_pvl(pvl)

    def boom():
        raise RuntimeError("no gpu")

    monkeypatch.setattr(pvl, "_load", boom)
    with pytest.raises(RuntimeError):
        pvl._ensure_loaded()
    assert pvl._state["model"] is None
    assert pvl._state["served"] is False

    def ok():
        with pvl._lock:
            pvl._state["model"] = "m2"
            pvl._state["served"] = True

    monkeypatch.setattr(pvl, "_load", ok)
    pvl._ensure_loaded()
    assert pvl._state["model"] == "m2"
    _reset_pvl(pvl)
