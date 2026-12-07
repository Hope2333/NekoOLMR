"""HTTP 客户端：优先 requests，精简环境（无 requests）回退 httpx 垫片。

两处调用方（ocr.py / multi_tools.py）都只需要 post/get + RequestException。
"""
from __future__ import annotations

try:  # 生产 venv 有 requests
    import requests  # type: ignore
except Exception:  # pragma: no cover - 测试/精简 venv
    import httpx

    class _ReqError(Exception):
        pass

    class _RequestsShim:
        RequestException = _ReqError

        @staticmethod
        def _call(method, url, **kw):
            try:
                return httpx.request(method, url, timeout=kw.pop("timeout", None), **kw)
            except httpx.HTTPError as exc:
                raise _ReqError(str(exc))

        def post(self, url, **kw):
            return self._call("POST", url, **kw)

        def get(self, url, **kw):
            return self._call("GET", url, **kw)

    requests = _RequestsShim()
