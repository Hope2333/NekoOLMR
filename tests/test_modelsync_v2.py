"""modelsync v2：enrich 写入 provider 子条目覆盖，网关重载后仍生效（audit round13 P2-7）。"""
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
def ms():
    return importlib.import_module("modelsync")


def _catalog() -> dict:
    return {
        "firstparty": {
            "id": "firstparty",
            "models": {
                "m1": {
                    "id": "m1",
                    "limit": {"context": 200000, "output": 8192},
                    "canonical_model_id": "firstparty/m1",
                    "reasoning": True,
                    "tool_call": True,
                    "attachment": False,
                    "modalities": {"input": ["text"], "output": ["text"]},
                    "cost": {"input": 1, "output": 2},
                },
                "local-x": {
                    "id": "local-x",
                    "limit": {"context": 321000, "output": 4096},
                },
            },
        }
    }


def _v2_registry() -> dict:
    return {
        "version": 1,
        "default": "m1",
        "models": {
            # 顶层是派生镜像（v2）
            "m1": {
                "provider": "firstparty",
                "backend": "online",
                "base_url": "http://firstparty.local/v1",
                "key_path": "firstparty-key",
                "ctx": 100,
                "upstream_model": "m1",
                "kind": "text",
            },
            "local-x": {
                "provider": "local",
                "backend": "local",
                "ctx": 123,
            },
        },
        "providers": {
            "firstparty": {
                "id": "firstparty",
                "backend": "online",
                "base_url": "http://firstparty.local/v1",
                "key_path": "firstparty-key",
                "models": {
                    "m1": {
                        "provider": "firstparty",
                        "ctx": 100,
                        "upstream_model": "m1",
                        "kind": "text",
                    }
                },
            }
        },
    }


def test_v2_apply_persists_after_reload(ms, tmp_path):
    from gateway import registry as regmod

    reg_path = tmp_path / "registry.json"
    cat_path = tmp_path / "catalog.json"
    reg_path.write_text(json.dumps(_v2_registry()), encoding="utf-8")
    cat_path.write_text(json.dumps(_catalog()), encoding="utf-8")

    rc = ms.main(["--catalog", str(cat_path), "--registry", str(reg_path), "--apply"])
    assert rc == 0

    # 备份存在且原文件已变更
    assert list(tmp_path.glob("registry.json.bak-*"))

    raws = json.loads(reg_path.read_text(encoding="utf-8"))
    # 顶层镜像也更新（文件自洽）
    assert raws["models"]["m1"]["ctx"] == 200000
    # provider 子条目覆盖被写入（source of truth）
    child = raws["providers"]["firstparty"]["models"]["m1"]
    assert child["ctx"] == 200000
    assert child["max_output"] == 8192
    assert child["ctx_source"] == "models.dev"
    assert child["cost"] == {"input": 1, "output": 2}
    # 非 online 模型仍只在顶层更新
    assert raws["models"]["local-x"]["ctx"] == 321000

    # 网关重载：_rebuild_mirror 从 providers 派生，enrich 不丢
    reg = regmod.load(reg_path)
    m1 = reg.models()["m1"]
    assert m1["ctx"] == 200000
    assert m1["max_output"] == 8192
    assert m1["ctx_source"] == "models.dev"
    assert m1["cost"] == {"input": 1, "output": 2}
    assert reg.models()["local-x"]["ctx"] == 321000

    # 幂等：再跑 diff 0 changes
    diff = ms.build_diff(raws, ms.build_indexes(_catalog()))
    assert diff["changes"] == 0


def test_v2_build_diff_uses_provider_truth_over_stale_mirror(ms):
    reg = _v2_registry()
    # 顶层镜像过时（ctx=100 但 provider 子条目已被改成 50）
    reg["providers"]["firstparty"]["models"]["m1"]["ctx"] = 50
    diff = ms.build_diff(reg, ms.build_indexes(_catalog()))
    entry = next(e for e in diff["models"] if e["model"] == "m1")
    assert entry["ctx_old"] == 50
    assert entry["changed_fields"]["ctx"] == {"old": 50, "new": 200000}
