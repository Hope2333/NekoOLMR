"""mihomo external-controller REST 客户端（自 NekoRouter 私有仓原样迁入）。

同步 urllib 实现：Bearer 认证、5s 超时、非 2xx 抛结构化错误。
连接被拒绝 → 错误信息提示 mihomo 可能未运行。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from net.constants import EC_URL

__all__ = [
    "DEFAULT_BASE_URL",
    "REQUEST_TIMEOUT",
    "MihomoError",
    "MihomoClient",
]

DEFAULT_BASE_URL = EC_URL
REQUEST_TIMEOUT = 5.0  # 秒

class MihomoError(RuntimeError):
    """external-controller 请求失败（连接 / 超时 / 非 2xx / 非 JSON）。"""

class MihomoClient:
    """mihomo external-controller REST 客户端（同步，Bearer 认证）。"""

    def __init__(self, base_url: str | None = None, secret: str | None = None) -> None:
        self._base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self._secret = secret

    # -- 底层请求 -----------------------------------------------------------

    def _headers(self, body: Any) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self._secret:
            headers["Authorization"] = f"Bearer {self._secret}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        return headers

    def _request(self, method: str, path: str, body: Any = None) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers=self._headers(body), method=method)
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
                status = resp.status
                payload = resp.read()
        except urllib.error.HTTPError as exc:
            raise MihomoError(self._format_error(method, path, exc.code, exc.read())) from exc
        except urllib.error.URLError as exc:
            raise MihomoError(self._network_error(method, path, exc)) from exc
        except TimeoutError as exc:
            raise MihomoError(f"{method} {path} 超时（{REQUEST_TIMEOUT:.0f}s）") from exc
        if not 200 <= status < 300:
            raise MihomoError(self._format_error(method, path, status, payload))
        if not payload:
            return {}
        try:
            return json.loads(payload)
        except json.JSONDecodeError as exc:
            raise MihomoError(f"{method} {path} 响应非 JSON：{payload[:200]!r}") from exc

    def _network_error(self, method: str, path: str, exc: urllib.error.URLError) -> str:
        reason = exc.reason
        if isinstance(reason, TimeoutError):
            return f"{method} {path} 超时（{REQUEST_TIMEOUT:.0f}s）"
        if isinstance(reason, ConnectionRefusedError):
            return f"{method} {path} 连接被拒绝（{self._base_url}）：mihomo 可能未运行"
        return f"{method} {path} 网络错误：{reason}"

    def _format_error(self, method: str, path: str, status: int, payload: bytes) -> str:
        body = payload.decode("utf-8", errors="replace")[:200] if payload else ""
        return f"{method} {path} 失败（HTTP {status}）：{body}"

    # -- 公开 API -----------------------------------------------------------

    def get(self, path: str) -> dict[str, Any]:
        """GET 请求，返回 JSON dict。"""
        return self._request("GET", path)

    def put(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        """PUT 请求（JSON body），返回 JSON dict（204 无 body 时返回 {}）。"""
        return self._request("PUT", path, body)

    def get_proxies(self) -> dict[str, Any]:
        """GET /proxies：全部代理与 selector 组。"""
        return self.get("/proxies")

    def get_proxy(self, name: str) -> dict[str, Any]:
        """GET /proxies/{name}：单个代理/组详情。"""
        return self.get(f"/proxies/{urllib.parse.quote(name, safe='')}")

    def put_proxy(self, name: str, proxy_name: str) -> None:
        """PUT /proxies/{name} {"name": proxy_name}：切换 selector 组选中项。"""
        self.put(f"/proxies/{urllib.parse.quote(name, safe='')}", {"name": proxy_name})

    def get_connections(self) -> dict[str, Any]:
        """GET /connections：当前活动连接。"""
        return self.get("/connections")
