"""ctlclient 模块测试：PUT /proxies 真实下发、Bearer 认证、401 抛错、连接失败路径。

用 stdlib ``http.server.ThreadingHTTPServer`` 起临时 EC 服务（随机空闲端口），
绝不触碰真实 mihomo；连接失败用例则把客户端指向一个已关闭的端口。
"""

from __future__ import annotations

import json
import socket
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from net.ctlclient import MihomoClient, MihomoError


class _EchoHandler(BaseHTTPRequestHandler):
    """记录请求行/头部/body，按服务端配置返回状态码。"""

    # 由测试用例写入（服务端可变配置/捕获区）
    captured: list[dict] = []
    status: int = 200
    secret: str | None = None  # 非空时服务端强制校验 Bearer

    def log_message(self, *args) -> None:  # 静音访问日志
        return

    def _record(self, body: bytes) -> None:
        _EchoHandler.captured.append(
            {
                "method": self.command,
                "path": self.path,
                "headers": dict(self.headers.items()),
                "body": body.decode("utf-8", errors="replace"),
            }
        )

    def _authorized(self) -> bool:
        if _EchoHandler.secret is None:
            return True
        return self.headers.get("Authorization") == f"Bearer {_EchoHandler.secret}"

    def _respond(self, body: bytes) -> None:
        self._record(body)
        if not self._authorized():
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"message":"Unauthorized"}')
            return
        self.send_response(_EchoHandler.status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def do_GET(self) -> None:  # noqa: N802
        self._respond(b"")

    def do_PUT(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        self._respond(self.rfile.read(length))


@pytest.fixture()
def server():
    """起一个临时 EC 服务，返回 (base_url, captured)。每个用例重置捕获/配置。"""
    _EchoHandler.captured = []
    _EchoHandler.status = 200
    _EchoHandler.secret = None
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _EchoHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", _EchoHandler.captured
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_put_proxy_issues_put_with_body(server):
    base_url, captured = server
    client = MihomoClient(base_url=base_url)
    client.put_proxy("G", "n1")
    assert len(captured) == 1
    req = captured[0]
    assert req["method"] == "PUT"
    assert req["path"] == "/proxies/G"
    assert json.loads(req["body"]) == {"name": "n1"}


def test_secret_carries_bearer_header(server):
    base_url, captured = server
    _EchoHandler.secret = "s3cret"
    client = MihomoClient(base_url=base_url, secret="s3cret")
    client.get_proxies()
    assert captured[0]["headers"].get("Authorization") == "Bearer s3cret"


def test_401_raises_with_status_in_message(server):
    base_url, _ = server
    _EchoHandler.status = 401
    client = MihomoClient(base_url=base_url)
    with pytest.raises(MihomoError) as excinfo:
        client.get_proxies()
    assert "401" in str(excinfo.value)


def test_closed_port_raises_not_none():
    # 起一个服务占住端口，再立刻关掉 → 连接必然被拒绝
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    client = MihomoClient(base_url=f"http://127.0.0.1:{port}")
    with pytest.raises(MihomoError) as excinfo:
        client.get_proxies()
    msg = str(excinfo.value)
    assert msg  # 确实抛错而非返回 None
    assert ("连接失败" in msg) or ("连接被拒绝" in msg) or isinstance(
        excinfo.value.__cause__, urllib.error.URLError
    )
