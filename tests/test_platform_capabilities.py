"""平台能力矩阵测试（P0.3 T4）。

覆盖 platform × arch 组合下 capabilities.probe_all() 的契约行为：
- 键集合始终为 CAPABILITIES、不抛异常、platform.os / platform.arch 回显正确
- darwin / win32 下 fs_mounts 不可用且 reason=not_supported_platform
"""
import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
capabilities = importlib.import_module("gateway.capabilities")

RAW_PLATFORMS = ("linux", "darwin", "win32")
ARCHES = ("x86_64", "aarch64", "arm64")


@pytest.fixture(autouse=True)
def _clean_cache():
    capabilities.clear_cache()
    yield
    capabilities.clear_cache()


@pytest.mark.parametrize("plat", RAW_PLATFORMS)
@pytest.mark.parametrize("arch", ARCHES)
def test_probe_all_matrix_keys_and_echo(monkeypatch, plat, arch):
    monkeypatch.setattr(sys, "platform", plat)
    monkeypatch.setattr(capabilities.platform, "machine", lambda: arch)
    monkeypatch.setattr(capabilities, "_which", lambda _binary: None)
    monkeypatch.delenv("CHROME_BIN", raising=False)
    capabilities.clear_cache()

    snap = capabilities.probe_all()

    assert snap["schema_version"] == capabilities.SCHEMA_VERSION
    assert set(snap["capabilities"]) == set(capabilities.CAPABILITIES)
    assert snap["platform"] == {"os": plat, "arch": arch}
    for name, result in snap["capabilities"].items():
        assert set(result) == {"available", "reason", "tool_path", "version", "detail"}, name
        assert isinstance(result["available"], bool), name


@pytest.mark.parametrize("plat", ("darwin", "win32"))
@pytest.mark.parametrize("arch", ARCHES)
def test_fs_mounts_unavailable_on_non_linux(monkeypatch, plat, arch):
    monkeypatch.setattr(sys, "platform", plat)
    monkeypatch.setattr(capabilities.platform, "machine", lambda: arch)
    monkeypatch.setattr(capabilities, "_which", lambda _binary: None)
    capabilities.clear_cache()

    snap = capabilities.probe_all()
    fs = snap["capabilities"]["fs_mounts"]

    assert fs["available"] is False
    assert fs["reason"] == "not_supported_platform"


# ----------------------------- 进程/信号平台分支单测（T4） ----------------------------- #
def test_popen_session_kwargs_posix_and_win32(monkeypatch):
    import net.process as np

    monkeypatch.setattr(np.sys, "platform", "linux")
    assert np._popen_session_kwargs() == {"start_new_session": True}

    monkeypatch.setattr(np.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
    monkeypatch.setattr(np.sys, "platform", "win32")
    assert np._popen_session_kwargs() == {"creationflags": 0x200}


def test_signal_group_posix_killpg_and_win32_terminate_kill(monkeypatch):
    import signal as _signal

    import net.process as np

    calls = []

    class _FakeProc:
        pid = 4242

        def terminate(self):
            calls.append("terminate")

        def kill(self):
            calls.append("kill")

    proc = _FakeProc()
    monkeypatch.setattr(np.sys, "platform", "win32")
    np._signal_group(proc, _signal.SIGTERM)
    np._signal_group(proc, np._SIGKILL)
    assert calls == ["terminate", "kill"]

    monkeypatch.setattr(np.os, "getpgid", lambda pid: 777)
    monkeypatch.setattr(np.os, "killpg", lambda pg, sig: calls.append(("killpg", pg, sig)))
    monkeypatch.setattr(np.sys, "platform", "linux")
    np._signal_group(proc, _signal.SIGTERM)
    assert ("killpg", 777, _signal.SIGTERM) in calls


def test_backend_spawn_kwargs_posix_and_win32(monkeypatch):
    import gateway.gateway as gw

    monkeypatch.setattr(gw.sys, "platform", "linux")
    kw = gw._backend_spawn_kwargs()
    assert kw == {"start_new_session": True, "preexec_fn": gw._die_with_parent}

    monkeypatch.setattr(gw.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
    monkeypatch.setattr(gw.sys, "platform", "win32")
    kw = gw._backend_spawn_kwargs()
    assert kw == {"creationflags": 0x200}
    assert "preexec_fn" not in kw


def test_die_with_parent_noop_on_non_linux(monkeypatch):
    import gateway.gateway as gw

    monkeypatch.setattr(gw.sys, "platform", "darwin")
    # 非 Linux 直接 no-op，不触碰 ctypes/libc
    assert gw._die_with_parent() is None
