"""上游连接池上限回归（2027-01-01「deepseek-flash 不可达（直连）：ConnectTimeout」）。

实测 token.sensenova.cn：25 路并发新建连接全部 ConnectTimeout(10s)，20 路以内正常，
错开 0.2s 建连全成功 → 上游/线路对「瞬时新建连接 burst」有阈值。与会话并发峰值 26 叠加
后，连接池原 max_connections=64 让请求一起开连被丢包挂起。收缩到 16 后由 httpx 池排队摊平。
"""
from __future__ import annotations

import asyncio
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as gw  # noqa: E402


def _limits_of(client):
    pool = client._transport._pool
    return pool._max_connections, pool._max_keepalive_connections


def test_pool_limits_below_upstream_burst_threshold():
    asyncio.run(gw._close_pool())
    try:
        assert gw._POOL_MAX_CONNECTIONS <= 20, "池上限须低于上游实测阈值（25 失败 / 20 通过）"
        for stream in (False, True):
            client = gw._pool_client(None, 1800.0, stream=stream)
            mc, ka = _limits_of(client)
            assert mc == gw._POOL_MAX_CONNECTIONS
            assert mc <= 20
            assert ka <= mc
    finally:
        asyncio.run(gw._close_pool())


class _BurstHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    active = 0
    peak = 0
    lock = threading.Lock()

    def do_GET(self):  # noqa: N802
        cls = type(self)
        with cls.lock:
            cls.active += 1
            cls.peak = max(cls.peak, cls.active)
        time.sleep(0.15)
        body = b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        with cls.lock:
            cls.active -= 1

    def log_message(self, format, *args):  # noqa: A002
        pass


def test_burst_is_queued_by_pool_not_opened_at_once():
    """24 个并发请求经池化 client 只同时开 ≤ _POOL_MAX_CONNECTIONS 条连接（排队摊平）。"""
    _BurstHandler.active = 0
    _BurstHandler.peak = 0
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _BurstHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"

    async def go():
        await gw._close_pool()
        client = gw._pool_client(None, 30.0)
        res = await asyncio.gather(*[client.get(url) for _ in range(24)])
        return [r.status_code for r in res]

    try:
        codes = asyncio.run(go())
        assert codes == [200] * 24
        assert _BurstHandler.peak <= gw._POOL_MAX_CONNECTIONS
        assert _BurstHandler.peak < 24
    finally:
        srv.shutdown()
        srv.server_close()
        asyncio.run(gw._close_pool())
