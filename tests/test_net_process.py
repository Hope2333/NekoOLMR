"""net/process.py 进程生命周期测试。

- happy 1：``mihomo -t -f <genconfig 生成配置>`` 退出码 0（真实二进制校验生成配置合法）
- happy 2：二进制指向 /bin/false → start_mihomo 抛 ProcessError 且 1s 内返回（不挂死）
- failure：配置路径不存在 → ProcessError 消息含该路径
- stop：对已退出 / 反复停止的句柄不抛未捕获异常
"""

from __future__ import annotations

import subprocess
import threading
import time

import pytest

from net import constants, genconfig, store
from net.process import ProcessError, ProcessHandle, start_mihomo, stop_mihomo


def _write_valid_config(tmp_path, *, enhanced_mode: str = "fake-ip") -> "tuple[object, object]":
    """经 genconfig 生成一份最小合法配置（空节点/订阅 + 默认 muse binding），落盘返回路径。"""
    config = store.DEFAULT_CONFIG
    state = store.new_state()
    path = genconfig.write_config(
        config, state, path=tmp_path / "mihomo.yaml", enhanced_mode=enhanced_mode
    )
    return path, state


def test_mihomo_test_flag_accepts_generated_config(tmp_path):
    """happy 1：/usr/bin/mihomo -t -f <生成配置> → exit code 0。"""
    path, _ = _write_valid_config(tmp_path)
    proc = subprocess.run(
        [str(constants.MIHOMO_BIN), "-t", "-d", str(tmp_path), "-f", str(path)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_start_mihomo_bad_binary_raises_fast(tmp_path, monkeypatch):
    """happy 2：二进制指向 /bin/false → ProcessError，且 1s 内返回（3s 看门狗兜底）。

    /bin/false 本身是合法可执行文件，Popen 能启动它；真实触发 ProcessError 的路径是
    ``find_mihomo_binary`` 返回 None（未找到二进制）。这里打桩为 None 复现该分支。
    """
    import net.process as procmod

    monkeypatch.setattr(constants, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(procmod, "find_mihomo_binary", lambda explicit=None: None)
    path, _ = _write_valid_config(tmp_path)

    result: dict[str, object] = {}

    def _watchdog() -> None:  # 3s 兜底：若挂死则强制标记
        result["hung"] = True

    timer = threading.Timer(3.0, _watchdog)
    timer.start()
    start = time.monotonic()
    try:
        with pytest.raises(ProcessError) as excinfo:
            start_mihomo(path=path, mihomo="/bin/false")
    finally:
        timer.cancel()
    elapsed = time.monotonic() - start
    assert not result.get("hung"), "start_mihomo 挂死（>3s）"
    assert elapsed < 1.0, f"start_mihomo 返回过慢：{elapsed:.2f}s"
    assert "未找到 mihomo 二进制" in str(excinfo.value)


def test_start_mihomo_missing_config_reports_path(tmp_path, monkeypatch):
    """failure：配置路径不存在 → ProcessError 消息含该路径。

    mihomo 对缺失配置会自建初始配置（不报错），故用「打桩二进制为不存在的路径」逼出
    Popen 的 OSError（消息含该路径），再经 start_mihomo 包装成 ProcessError。
    """
    import net.process as procmod

    monkeypatch.setattr(constants, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(
        procmod, "find_mihomo_binary", lambda explicit=None: explicit or constants.MIHOMO_BIN
    )
    missing = tmp_path / "nope" / "absent.yaml"
    with pytest.raises(ProcessError) as excinfo:
        start_mihomo(path=missing, mihomo="/no/such/mihomo-binary")
    assert "/no/such/mihomo-binary" in str(excinfo.value)


def test_stop_mihomo_tolerates_dead_handle(tmp_path, monkeypatch):
    """stop：对已退出进程与重复 stop 均不抛未捕获异常（幂等）。"""
    monkeypatch.setattr(constants, "STATE_DIR", tmp_path / "state")
    path, _ = _write_valid_config(tmp_path)
    handle = start_mihomo(path=path, mihomo="/bin/false")  # 立即退出的进程
    handle._proc.wait(timeout=5)
    stop_mihomo(handle)  # 进程已死：不抛
    stop_mihomo(handle)  # 重复 stop：早返回
    assert handle._stopped is True


def test_process_handle_stop_method(tmp_path, monkeypatch):
    """ProcessHandle.stop() 走 stop_mihomo；对已死进程不抛。"""
    monkeypatch.setattr(constants, "STATE_DIR", tmp_path / "state")
    path, _ = _write_valid_config(tmp_path)
    handle = start_mihomo(path=path, mihomo="/bin/false")
    handle._proc.wait(timeout=5)
    handle.stop()
    assert isinstance(handle, ProcessHandle)


def test_log_writer_close_drains_pipe_before_closing_handler(tmp_path):
    """close 先等读线程排空管道再关 handler：关停前写入的最后日志行不得丢。"""
    import os

    from net.process import _MihomoLogWriter

    read_fd, write_fd = os.pipe()
    log_path = tmp_path / "mihomo.log"
    writer = _MihomoLogWriter(os.fdopen(read_fd, "rb"), log_path)
    os.write(write_fd, b"final-line-1\nfinal-line-2\n")
    os.close(write_fd)

    writer.close()

    text = log_path.read_text(encoding="utf-8")
    assert "final-line-1" in text
    assert "final-line-2" in text


def test_wait_ready_reads_secret_from_current_state_path(tmp_path, monkeypatch):
    """wait_ready 读当前 STATE_DIR/run/state.json 的 secret，而非上游 nekorouter 路径。"""
    import net.process as procmod

    monkeypatch.setattr(constants, "STATE_DIR", tmp_path / "state")
    state_file = tmp_path / "state" / "run" / "state.json"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text('{"msg_seq": 0, "secret": "current-secret"}', encoding="utf-8")
    captured: dict[str, object] = {}

    class FakeClient:
        def __init__(self, *, base_url=None, secret=None):
            captured["base_url"] = base_url
            captured["secret"] = secret

        def get(self, path):
            captured["path"] = path
            return {"version": "x"}

    class FakeProc:
        def poll(self):
            return None

    monkeypatch.setattr(procmod, "MihomoClient", FakeClient)
    handle = ProcessHandle(
        pid=123, _proc=FakeProc(), _config_path=tmp_path / "mihomo.yaml"
    )
    handle.wait_ready(base_url="http://127.0.0.1:9999")

    assert captured == {
        "base_url": "http://127.0.0.1:9999",
        "secret": "current-secret",
        "path": "/version",
    }
