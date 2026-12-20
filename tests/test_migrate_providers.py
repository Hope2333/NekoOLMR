#!/usr/bin/env python3
"""tools/migrate_providers.py 测试（registry-provider-teams, todo 3）。

全部在 tmp_path 的临时副本上操作，绝不写真实 gateway/registry.json。
核心不变量：迁移只搬位置、不改值——迁移后 `Registry.derived_models()`
必须与迁移前 `models` 逐字段相等（含 `model_prefix` 仍留在子条目）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gateway.registry import Registry, load  # noqa: E402
from tools import migrate_providers as mp  # noqa: E402

REAL = ROOT / "gateway" / "registry.json"


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _as_v1(data: dict) -> dict:
    """生产现态可能已迁移；测试固定从 v1 形状出发（只回退结构，值不动）。"""
    data = json.loads(json.dumps(data))
    teams = data.pop("teams", {})
    data.pop("providers", None)
    groups = [k for k in teams if k != "online_groups"]
    if groups:
        data["online_groups"] = groups
    for cfg in (data.get("image_models") or {}).values():
        cfg.pop("provider_id", None)
    return data


@pytest.fixture()
def real_doc() -> dict:
    return _as_v1(json.loads(REAL.read_text(encoding="utf-8")))


@pytest.fixture()
def real_copy(tmp_path: Path, real_doc: dict) -> Path:
    path = tmp_path / "registry.json"
    _write(path, real_doc)
    return path


def test_merges_three_providers(real_doc: dict) -> None:
    new, report = mp.plan_migration(real_doc)
    providers = new["providers"]
    assert set(providers) == {
        "token-sensenova-cn",
        "apihub-agnes-ai-com",
        "generativelanguage-googleapis-com",
        "api-agnes-ai-cn",
    }
    assert report["provider_sizes"] == {
        "token-sensenova-cn": 5,
        "apihub-agnes-ai-com": 5,
        "generativelanguage-googleapis-com": 18,
        "api-agnes-ai-cn": 6,
    }
    assert sum(report["provider_sizes"].values()) == 34
    # 17 个本地/静态/路由模型不进入 provider
    assert "local" not in providers
    assert Registry("<plan>", new).derived_models() == real_doc["models"]


def test_pid_collision_appends_dash_2() -> None:
    data = {
        "models": {
            "a": {"backend": "online", "base_url": "https://dup.example/v1", "key_path": "k", "ctx": 1},
            "b": {"backend": "online", "base_url": "https://dup.example/v2", "key_path": "k", "ctx": 2},
            "loc": {"backend": "llama", "ctx": 3},
        },
        "online_groups": ["g"],
        "image_models": {},
    }
    new, report = mp.plan_migration(data)
    assert list(new["providers"]) == ["dup-example", "dup-example-2"]
    assert len(set(new["providers"])) == 2
    assert report["provider_sizes"] == {"dup-example": 1, "dup-example-2": 1}
    assert Registry("<plan>", new).derived_models() == data["models"]


def test_all_models_fields_unchanged_and_model_prefix_stays(real_doc: dict) -> None:
    before = real_doc["models"]
    assert len(before) == 51
    new, _ = mp.plan_migration(real_doc)
    after = Registry("<plan>", new).derived_models()
    assert after == before
    for name in before:
        assert after[name] == before[name], name

    gemini = new["providers"]["generativelanguage-googleapis-com"]
    assert gemini["models"]["google-aistudio"]["model_prefix"] == ["gemini-", "gemma-"]
    assert "model_prefix" not in gemini  # 不自动提升到 provider 基座
    # 其余 17 个 gemini 子条目不得凭空多出 model_prefix 键
    assert "model_prefix" not in gemini["models"]["gemini-2.5-flash"]


def test_image_models_get_provider_id_and_keep_values(real_doc: dict) -> None:
    before = real_doc["image_models"]
    new, report = mp.plan_migration(real_doc)
    expected = {
        "sensenova-u1.6-lite": "token-sensenova-cn",
        "sensenova-u1.5-lite": "token-sensenova-cn",
        "sensenova-u1.5-fast": "token-sensenova-cn",
        "gemini-2.5-flash-image": "generativelanguage-googleapis-com",
        "gemini-3-pro-image": "generativelanguage-googleapis-com",
        "gemini-3.1-flash-image": "generativelanguage-googleapis-com",
        "gemini-nano-banana-2.1": "generativelanguage-googleapis-com",
        # Agnes 生成模型条目不带连接字段（连接由 provider 实体决定）→ v1 迁移归 local
        "agnes-image-2.0-flash": "local",
        "agnes-image-2.1-flash": "local",
        "agnes-image-2.5-flash": "local",
    }
    assert report["image_models"] == expected
    assert {n: c["provider_id"] for n, c in new["image_models"].items()} == expected
    for name, cfg in before.items():
        kept = dict(new["image_models"][name])
        kept.pop("provider_id")
        assert kept == cfg, name


def test_teams_created_online_groups_removed(real_doc: dict) -> None:
    new, report = mp.plan_migration(real_doc)
    assert "online_groups" not in new
    # 迁移为 online_groups 里的每个名字建 policy 壳；_as_v1 会把它在 v1 里的
    # 全部组名（生产 registry 迁 v2 后含 T1）都还原进 online_groups → 壳是超集。
    assert {"主力", "备用", "多模态", "长文"} <= set(report["teams"])
    for tid, shell in new["teams"].items():
        assert shell["kind"] == "policy", tid
        assert shell["passthrough"] is True
        assert shell["members"] == []
    # 模型自身 group 字段原样保留
    assert new["models"]["agnes-3.0-flash"]["group"] == "主力"


def test_dry_run_does_not_write(tmp_path: Path, real_copy: Path) -> None:
    before = real_copy.read_bytes()
    rc = mp.main(["--registry", str(real_copy), "--dry-run"])
    assert rc == 0
    assert real_copy.read_bytes() == before
    assert not list(tmp_path.glob("*.bak-*"))


def test_apply_is_idempotent(real_copy: Path) -> None:
    first = mp.apply_migration(real_copy)
    assert first["changed"] is True
    assert first["changed_fields"] == ["providers", "teams", "image_models", "online_groups"]
    once = real_copy.read_bytes()

    second = mp.apply_migration(real_copy)
    assert second["changed"] is False
    assert second["changed_fields"] == []
    assert real_copy.read_bytes() == once


def test_save_after_migration_does_not_duplicate_providers(real_copy: Path, real_doc: dict) -> None:
    """回归：v2 文档镜像已归属子条目时，save() 的 re-split 不得再建 -2 provider。"""
    mp.apply_migration(real_copy)
    reg = load(real_copy)
    assert set(reg["providers"]) == {
        "token-sensenova-cn",
        "apihub-agnes-ai-com",
        "generativelanguage-googleapis-com",
        "api-agnes-ai-cn",
    }
    reg.save()
    again = load(real_copy)
    assert set(again["providers"]) == set(reg["providers"])
    assert again.derived_models() == real_doc["models"]


def test_migrated_load_derives_same_models(real_copy: Path, real_doc: dict) -> None:
    mp.apply_migration(real_copy)
    loaded = load(real_copy)
    assert loaded.has_providers is True
    assert loaded.derived_models() == real_doc["models"]
    assert len(loaded.derived_models()) == 51
