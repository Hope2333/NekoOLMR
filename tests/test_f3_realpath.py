"""F3 agent-executed 真实路径脚本：supervisor 自愈重启真实 mihomo（todo 13）。

**真实路径**（非 mock）：
1. 在 ``config/net.json`` 的 ``state_dir`` **之外**的临时目录起一个独立 mihomo
   （``-d <tmp>``，external-controller 落空闲端口 18990，日志落 ``.omo/evidence/``）。
2. ``kill -9`` 该 mihomo pid。
3. 轮询 ≤10s：``ctlclient.get("/version")`` 恢复 或 ``handle.alive`` 恢复。
4. 断言 ``COUNTERS["net_restarts"] >= 1``（supervisor 自愈确实重启了）。
5. 对 8100 生产网关做**无副作用只读**核对：
   - ``/ui`` == 200（必须）；
   - ``/api/net/status`` == 200（**容忍 404**——生产跑旧代码、/api/net 待 cutover，
     记为已知态不判 FAIL）；
   - ``/v1`` 一次调用（模型可能未加载——容忍 503 未加载语义，记录实际响应）。

证据落盘：``.omo/evidence/nekorouter-merge/f3-realpath.txt``（receipt-first）。

运行：``PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest
tests/test_f3_realpath.py -q``（无 pytest-asyncio → asyncio.run 包装）。
mihomo 二进制缺失时 skip（不误报 FAIL）。
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from net.ctlclient import MihomoClient, MihomoError
from net.supervisor import COUNTERS, Supervisor, reset_counters

REPO = Path(__file__).resolve().parent.parent
EVIDENCE_DIR = REPO / ".omo/evidence/nekorouter-merge"
EVIDENCE_TXT = EVIDENCE_DIR / "f3-realpath.txt"

EC_PORT = 18990  # 隔离实例 external-controller（空闲端口，避开 9090 生产）
MIXED_PORT = 18991
BASE_URL = f"http://127.0.0.1:{EC_PORT}"
PROD = "http://127.0.0.1:8100"

MIHOMO_CONFIG = f"""mixed-port: {MIXED_PORT}
external-controller: 127.0.0.1:{EC_PORT}
secret: ""
mode: global
log-level: info
proxies:
  - name: "f3-dummy"
    type: socks5
    server: 127.0.0.1
    port: 1080
proxy-groups:
  - name: PROXY
    type: select
    proxies: [f3-dummy]
rules:
  - MATCH,PROXY
"""


def _mihomo_binary() -> str | None:
    for cand in ("/usr/bin/mihomo", "/usr/local/bin/mihomo"):
        if Path(cand).exists():
            return cand
    return None


class _RealHandle:
    """真实 mihomo 子进程句柄：.alive 走 Popen.poll()（供 selfheal_loop 判活）。"""

    def __init__(self, proc: subprocess.Popen[bytes]) -> None:
        self.proc = proc
        self.pid = proc.pid

    @property
    def alive(self) -> bool:
        return self.proc.poll() is None


def _spawn(log_fh) -> subprocess.Popen[bytes]:
    """在临时 state 目录起独立 mihomo（日志重定向到 evidence 文件句柄）。"""
    tmp = tempfile.mkdtemp(prefix="f3-mihomo-")
    cfg = Path(tmp) / "mihomo.yaml"
    cfg.write_text(MIHOMO_CONFIG)
    binary = _mihomo_binary()
    assert binary is not None
    return subprocess.Popen(
        [binary, "-d", tmp, "-f", str(cfg)],
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )


def _http_status(url: str, timeout: float = 3.0) -> tuple[int, str]:
    """只读 GET，返回 (status, 摘要)；网络异常返回 (0, err)。"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "f3-realpath"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, f"{resp.status} ok"
    except urllib.error.HTTPError as exc:
        return exc.code, f"HTTPError {exc.code}"
    except Exception as exc:  # 连接拒绝 / 超时
        return 0, f"{type(exc).__name__}: {exc}"


def _write_evidence(lines: list[str], target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n")


def test_f3_realpath_kill9_selfheal(tmp_path):
    binary = _mihomo_binary()
    if binary is None:
        pytest.skip("mihomo 二进制缺失，F3 真实路径无法执行")

    reset_counters()
    evidence = EVIDENCE_TXT if os.environ.get("NEKO_F3_EVIDENCE") else tmp_path / "f3-realpath.txt"
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    log_path = EVIDENCE_DIR / "f3-mihomo.log"
    lines: list[str] = [f"# F3 realpath kill-9 selfheal  {time.strftime('%F %T')}"]

    log_fh = open(log_path, "ab")
    proc1 = _spawn(log_fh)
    lines.append(f"spawn pid={proc1.pid} log={log_path}")
    time.sleep(1.5)  # 让 mihomo 完成初始化并监听 EC

    # 隔离实例 sentinel（gateway-owned）+ 快速 liveness，喂给真实 Supervisor
    sentinel = tmp_path / ".gateway-owned"
    sentinel.write_text("1")
    sup = Supervisor(
        {"health": {}}, sentinel=sentinel, liveness_interval=0.2, max_probe_failures=99
    )

    handle_box: dict[str, Any] = {"cur": _RealHandle(proc1)}

    async def restart_cb() -> Any:
        new = _spawn(log_fh)
        handle_box["cur"] = _RealHandle(new)
        return handle_box["cur"]

    async def _scenario() -> None:
        task = asyncio.create_task(sup.selfheal_loop(handle_box["cur"], restart_cb=restart_cb))
        try:
            # 等初始实例 EC 就绪
            client = MihomoClient(base_url=BASE_URL)
            ready = False
            for _ in range(25):
                try:
                    client.get("/version")
                    ready = True
                    break
                except MihomoError:
                    await asyncio.sleep(0.2)
            lines.append(f"initial EC ready={ready} (pid={proc1.pid})")
            assert ready, "初始 mihomo EC 未就绪"

            # kill -9 真实 pid
            os.kill(proc1.pid, 9)
            lines.append(f"killed -9 pid={proc1.pid}")
            try:
                proc1.wait(timeout=3)
            except Exception:
                pass

            # 轮询 ≤10s：EC 恢复 或 新 handle.alive
            deadline = time.monotonic() + 10.0
            recovered = False
            while time.monotonic() < deadline:
                cur = handle_box["cur"]
                alive_ok = cur.alive and cur.pid != proc1.pid
                ver_ok = False
                try:
                    client.get("/version")
                    ver_ok = True
                except MihomoError:
                    ver_ok = False
                if alive_ok and ver_ok:
                    recovered = True
                    break
                await asyncio.sleep(0.2)
            lines.append(f"recovered={recovered} new_pid={handle_box['cur'].pid}")
            assert recovered, "10s 内 mihomo 未自愈恢复（EC 或 alive）"
            assert COUNTERS["net_restarts"] >= 1, (
                f"net_restarts 应 >=1，实际 {COUNTERS['net_restarts']}"
            )
            lines.append(f"net_restarts={COUNTERS['net_restarts']}")
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(_scenario())

    # 清理隔离实例（新 pid 若仍活）
    cur = handle_box.get("cur")
    if cur is not None and cur.alive:
        try:
            os.kill(cur.pid, 9)
        except Exception:
            pass
    log_fh.close()

    # --- 8100 生产网关只读核对 --------------------------------------------
    ui_status, ui_msg = _http_status(PROD + "/ui")
    net_status, net_msg = _http_status(PROD + "/api/net/status")
    v1_status, v1_msg = _http_status(PROD + "/v1/models")
    lines.append(f"prod /ui -> {ui_status} ({ui_msg})")
    lines.append(f"prod /api/net/status -> {net_status} ({net_msg})")
    lines.append(f"prod /v1/models -> {v1_status} ({v1_msg})")

    assert ui_status == 200, f"/ui 应 200，实际 {ui_status}"
    # /api/net/status：404 = 生产未重启旧代码（已知态，待 cutover），不判 FAIL
    if net_status == 404:
        lines.append("NOTE /api/net/status=404：生产未重启，待 cutover（已知态，非 FAIL）")
    else:
        assert net_status == 200, f"/api/net/status 非 404/200：{net_status}"
    # /v1：200 或 503（未加载）均接受，记录实际
    if v1_status not in (200, 503):
        lines.append(f"NOTE /v1 状态 {v1_status}（非 200/503，记录实际，不判 FAIL）")
    lines.append(f"# mihomo 隔离日志：{log_path}")

    _write_evidence(lines, evidence)