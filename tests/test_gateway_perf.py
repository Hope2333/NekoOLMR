"""网关性能护栏：解析缓存与共享连接池的语义（不触网络）。"""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as gw  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_gateway_state():
    """每个用例独立：清共享连接池与解析缓存，杜绝跨用例前态污染（hermetic）。"""
    gw._HTTP_POOL.clear()
    gw._invalidate_cfg_cache()
    yield
    asyncio.run(gw._close_pool())
    gw._invalidate_cfg_cache()


def test_pool_client_reuses_same_instance():
    a = gw._pool_client(None, 1800.0)
    b = gw._pool_client(None, 1800.0)
    assert a is b
    c = gw._pool_client("http://127.0.0.1:7890", 1800.0)
    assert c is not a  # 代理不同不共用


def test_close_pool_closes_and_clears():
    client = gw._pool_client(None, 1800.0)
    asyncio.run(gw._close_pool())
    assert gw._HTTP_POOL == {}
    assert client.is_closed


def test_live_cfg_caches_until_invalidated(monkeypatch):
    # 不读盘上 registry：注入假 registry，断言只依赖本用例输入。
    fake_reg = SimpleNamespace(
        models=lambda: {"fake-model": {"ctx": 4096}},
        resolve_model=lambda n: {"ctx": 4096} if n == "fake-model" else {},
    )
    monkeypatch.setattr(gw, "REG", fake_reg)
    name = next(iter(gw.REG.models()), None)
    assert name == "fake-model", "假 registry 里应有模型"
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
