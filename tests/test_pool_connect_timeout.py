"""F2 修正：非流式池化 client 的 connect 超时也必须是 10s（否则 on_error 直连挂起永远等不到 ConnectTimeout）。"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as gw  # noqa: E402


def test_non_stream_pool_client_has_short_connect_timeout():
    asyncio.run(gw._close_pool())
    try:
        client = gw._pool_client(None, 1800.0)
        assert client.timeout.connect == 10.0
        assert client.timeout.read == 1800.0
    finally:
        asyncio.run(gw._close_pool())


def test_stream_pool_client_keeps_short_connect_timeout():
    asyncio.run(gw._close_pool())
    try:
        client = gw._pool_client(None, 1800.0, stream=True)
        assert client.timeout.connect == 10.0
    finally:
        asyncio.run(gw._close_pool())
