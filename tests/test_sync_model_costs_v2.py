"""sync_model_costs v2：子条目覆盖缺 cost 也写入、重载生效、原子写+备份（audit round13 P2-8）。"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))


@pytest.fixture(scope="module")
def sc():
    return importlib.import_module("sync_model_costs")


def _v2_registry() -> dict:
    return {
        "version": 1,
        "default": "m1",
        "models": {
            "m1": {
                "provider": "firstparty",
                "backend": "online",
                "base_url": "http://firstparty.local/v1",
                "key_path": "firstparty-key",
                "ctx": 1000,
                "upstream_model": "m1",
                "cost": {"input": 1, "output": 2, "currency": "CNY", "time_tiers": [{"name": "x"}]},
            },
            "local-x": {
                "provider": "local",
                "backend": "local",
                "cost": {"input": 1, "output": 2, "currency": "USD"},
            },
        },
        "providers": {
            "firstparty": {
                "id": "firstparty",
                "backend": "online",
                "base_url": "http://firstparty.local/v1",
                "key_path": "firstparty-key",
                "cost": {"input": 1, "output": 2, "currency": "CNY", "time_tiers": [{"name": "x"}]},
                "models": {
                    # 子条目没有 cost 覆盖（旧实现只更新顶层镜像 → 重载丢失）
                    "m1": {
                        "provider": "firstparty",
                        "ctx": 1000,
                        "upstream_model": "m1",
                    }
                },
            }
        },
    }


def _db() -> dict:
    return {
        "entries": {
            "m1": [{"input": 3, "output": 4, "cache_read": 0.5, "currency": "CNY"}],
            "local-x": [{"input": 5, "output": 6, "currency": "USD"}],
        }
    }


def test_v2_cost_sync_writes_child_override_and_persists(sc, tmp_path):
    from gateway import registry as regmod

    reg_path = tmp_path / "registry.json"
    db_path = tmp_path / "model_costs.json"
    original = json.dumps(_v2_registry())
    reg_path.write_text(original, encoding="utf-8")
    db_path.write_text(json.dumps(_db()), encoding="utf-8")

    rc = sc.main(["--registry", str(reg_path), "--db", str(db_path)])
    assert rc == 0

    # 备份约定 .bak-<ts>，内容是写盘前原文
    baks = list(tmp_path.glob("registry.json.bak-*"))
    assert len(baks) == 1
    assert baks[0].read_text(encoding="utf-8") == original
    # 无 tmp 残留
    assert not list(tmp_path.glob(".registry.json.*.tmp"))

    raws = json.loads(reg_path.read_text(encoding="utf-8"))
    child = raws["providers"]["firstparty"]["models"]["m1"]
    assert child["cost"]["input"] == 3
    assert child["cost"]["output"] == 4
    assert child["cost"]["cache_read"] == 0.5
    assert child["cost"]["currency"] == "CNY"
    # registry 独有字段保留
    assert child["cost"]["time_tiers"] == [{"name": "x"}]
    # 顶层镜像 + 非 online 也更新
    assert raws["models"]["m1"]["cost"]["input"] == 3
    assert raws["models"]["local-x"]["cost"]["input"] == 5

    # 网关重载后生效（provider base 仍是旧价，子条目覆盖胜出）
    reg = regmod.load(reg_path)
    m1 = reg.models()["m1"]
    assert m1["cost"]["input"] == 3
    assert m1["cost"]["output"] == 4
    assert m1["cost"]["cache_read"] == 0.5
    assert m1["cost"]["time_tiers"] == [{"name": "x"}]
    assert reg.models()["local-x"]["cost"]["input"] == 5

    # 幂等：--check 返回 0
    assert sc.main(["--check", "--registry", str(reg_path), "--db", str(db_path)]) == 0


def test_check_does_not_write(sc, tmp_path):
    reg_path = tmp_path / "registry.json"
    db_path = tmp_path / "model_costs.json"
    original = json.dumps(_v2_registry())
    reg_path.write_text(original, encoding="utf-8")
    db_path.write_text(json.dumps(_db()), encoding="utf-8")

    assert sc.main(["--check", "--registry", str(reg_path), "--db", str(db_path)]) == 1
    assert reg_path.read_text(encoding="utf-8") == original
    assert not list(tmp_path.glob("registry.json.bak-*"))


def test_atomic_write_failure_preserves_original(sc, tmp_path, monkeypatch):
    target = tmp_path / "registry.json"
    sc.write_json_atomic(str(target), {"a": 1})

    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(sc.os, "replace", boom)
    with pytest.raises(RuntimeError):
        sc.write_json_atomic(str(target), {"a": 2})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}
    assert not list(tmp_path.glob(".registry.json.*.tmp"))
