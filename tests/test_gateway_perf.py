"""网关性能护栏：解析缓存与共享连接池的语义（不触网络）。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as gw  # noqa: E402


def test_pool_client_reuses_same_instance():
    a = gw._pool_client(None, 1800.0)
    b = gw._pool_client(None, 1800.0)
    assert a is b
    c = gw._pool_client("http://127.0.0.1:7890", 1800.0)
    assert c is not a  # 代理不同不共用


def test_close_pool_closes_and_clears():
    import asyncio

    client = gw._pool_client(None, 1800.0)
    asyncio.run(gw._close_pool())
    assert gw._HTTP_POOL == {}
    assert client.is_closed


def test_live_cfg_caches_until_invalidated():
    name = next(iter(gw.REG.models()), None)
    assert name, "registry 里应有模型"
    gw._invalidate_cfg_cache()
    first = gw._live_cfg(name, None)
    second = gw._live_cfg(name, None)
    assert first is second and first, "命中缓存且内容非空"
    gw._invalidate_cfg_cache()
    third = gw._live_cfg(name, None)
    assert third == first and third is not first, "失效后重建为等价新对象"


def test_registry_save_invalidates_cfg_cache(monkeypatch):
    gw._CFG_CACHE["x"] = {"ctx": 1}
    monkeypatch.setattr(gw.REG, "save", lambda: "")
    gw._registry_save()
    assert gw._CFG_CACHE == {}
