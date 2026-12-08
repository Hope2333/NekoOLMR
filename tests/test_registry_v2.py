"""registry v2 加载器测试（t2 QA：派生相等、镜像写回、只读兼容、save 幂等）。

全部在 tmp 副本上操作，绝不写真实 gateway/registry.json。
registry.py 是纯逻辑模块（不 import fastapi），可直接在任意解释器跑。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from gateway.registry import load, _host_slug

REAL = Path(__file__).resolve().parent.parent / "gateway" / "registry.json"


def _as_v1(data: dict) -> dict:
    """把生产现态（可能已是 v2）还原成 v1 形状，供 v1 加载器测试使用。

    只回退结构（providers/teams/image provider_id），models 值一字不动。
    """
    data = json.loads(json.dumps(data))
    teams = data.pop("teams", {})
    data.pop("providers", None)
    groups = [k for k in teams if k != "online_groups"]
    if groups:
        data["online_groups"] = groups
    for cfg in (data.get("image_models") or {}).values():
        cfg.pop("provider_id", None)
    return data


def _v1_models() -> dict:
    return _as_v1(json.loads(REAL.read_text(encoding="utf-8")))["models"]


@pytest.fixture()
def regfile(tmp_path: Path) -> Path:
    p = tmp_path / "registry.json"
    data = _as_v1(json.loads(REAL.read_text(encoding="utf-8")))
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def _load(path: Path) -> Registry:
    return load(path)


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def test_v1_load_derived_equal_to_models(regfile: Path) -> None:
    reg = _load(regfile)
    assert not reg.has_providers
    assert reg.derived_models() == _v1_models()
    assert len(reg.derived_models()) == 48  # 含 3 个 deepseek ID 别名


def test_v1_models_is_live_dict(regfile: Path) -> None:
    reg = _load(regfile)
    reg.data["models"]["__x__"] = {"backend": "llama", "ctx": 1}
    assert "__x__" in reg.models()          # 原地改 data 立即可见
    assert reg.models() is reg.data["models"]


def test_v1_resolved_returns_copy(regfile: Path) -> None:
    reg = _load(regfile)
    name = "sensenova-6.8-flash"
    got = reg.resolved(name)
    got["ctx"] = 1
    assert reg.resolved(name)["ctx"] != 1
    with pytest.raises(KeyError):
        reg.resolved("no-such-model-xyz")


def test_v1_save_is_read_only_and_idempotent(regfile: Path) -> None:
    reg = _load(regfile)
    reg.save()
    text1 = regfile.read_text(encoding="utf-8")
    data1 = json.loads(text1)
    assert "providers" not in data1          # v1 模式绝不创建 providers 键
    reg.save()
    text2 = regfile.read_text(encoding="utf-8")
    assert "providers" not in json.loads(text2)
    # 幂等：二次 save 不改内容（v1 镜像 = 原样写回）
    assert json.loads(text2)["models"] == json.loads(text1)["models"]
    assert json.loads(text1)["models"] == _v1_models()


def test_v1_backup_created(regfile: Path) -> None:
    reg = _load(regfile)
    reg.save()
    baks = list(regfile.parent.glob("registry.json.bak-*"))
    assert baks, "save() 必须先备份"
    assert json.loads(baks[0].read_text(encoding="utf-8"))["models"] == _v1_models()


def test_load_missing_and_corrupt(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="不可读"):
        load(tmp_path / "nope.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{oops", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON 损坏"):
        load(bad)
    arr = tmp_path / "arr.json"
    arr.write_text("[1,2]", encoding="utf-8")
    with pytest.raises(ValueError, match="对象"):
        load(arr)


def _to_v2(regfile: Path) -> Registry:
    """按 providers_view 合成 providers 键 → v2 文档。"""
    reg = _load(regfile)
    data = json.loads(regfile.read_text(encoding="utf-8"))
    data["providers"] = reg.providers_view()
    _write(regfile, data)
    return load(regfile)


def test_v1_providers_view_groups_by_triple(regfile: Path) -> None:
    reg = _load(regfile)
    view = reg.providers_view()
    assert len(view) == 3                       # sensenova / agnes / gemini 三个三元组
    sizes = sorted(len(p["models"]) for p in view.values())
    assert sizes == [5, 5, 18]
    for p in view.values():
        assert p["backend"] == "online"
        assert p["base_url"] and p["key_path"]
        real = _v1_models()
        for child, ov in p["models"].items():
            # 子条目只存差异键；合并 provider 基座后必须还原原 cfg
            # （v2 规整省略 None 值键；不得引入原 cfg 没有的新键——
            #  model_prefix 等有语义字段绝不自动上移）
            merged = {k: v for k, v in p.items() if k not in ("id", "models")}
            merged.update(ov)
            orig = real[child]
            assert merged == {k: v for k, v in orig.items() if v is not None}, (
                f"{child} 还原失败: extra={sorted(set(merged) - set(orig))}")
            assert set(merged) <= set(orig)


def _no_none(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


def test_v2_roundtrip_mirror_equal_to_original(regfile: Path) -> None:
    original = _v1_models()
    assert all(v is not None for c in original.values() for v in c.values()), \
        "本断言依赖真实 registry 无 None 值键；若出现请改按 _no_none 比对"
    _to_v2(regfile)
    reg = _load(regfile)
    assert reg.has_providers
    assert reg.derived_models() == original, "v2 派生必须与旧 models 逐字段相等"
    reg.save()                                    # re-split + 镜像重算
    assert json.loads(regfile.read_text(encoding="utf-8"))["models"] == original
    reg2 = _load(regfile)
    assert reg2.derived_models() == original      # 二次 load 仍相等
    reg2.save()                                   # 幂等
    assert json.loads(regfile.read_text(encoding="utf-8"))["models"] == original


def test_v2_inplace_mirror_mutation_survives(regfile: Path) -> None:
    _to_v2(regfile)
    reg = _load(regfile)
    reg.data["models"]["agnes-3.0-flash"]["ctx"] = 123456
    reg.save()
    data = json.loads(regfile.read_text(encoding="utf-8"))
    assert data["models"]["agnes-3.0-flash"]["ctx"] == 123456
    # 改动进了 provider 的子条目差异（或基座），且重载派生一致
    reg2 = load(regfile)
    assert reg2.derived_models()["agnes-3.0-flash"]["ctx"] == 123456


def test_v2_add_new_child_and_remove(regfile: Path) -> None:
    _to_v2(regfile)
    reg = _load(regfile)
    base_cfg = dict(reg.resolved("agnes-3.0-flash"))
    base_cfg["name"] = "agnes-new"
    reg.data["models"]["agnes-new"] = base_cfg
    del reg.data["models"]["agnes-3.0-flash"]
    reg.save()
    data = json.loads(regfile.read_text(encoding="utf-8"))
    assert "agnes-new" in data["models"]
    assert "agnes-3.0-flash" not in data["models"]
    for p in data["providers"].values():
        assert p.get("base_url") == base_cfg["base_url"] or "agnes-new" not in (p.get("models") or {})
    reg2 = load(regfile)
    assert reg2.derived_models()["agnes-new"] == base_cfg


def test_v2_empty_provider_pruned(regfile: Path) -> None:
    _to_v2(regfile)
    reg = _load(regfile)
    reg.data["providers"]
    for pid, p in reg.data["providers"].items():
        reg.data["providers"][pid] = {"id": pid, "backend": "online",
                                      "base_url": "https://ghost.example/v1",
                                      "key_path": "k", "proxy": None, "models": {}}
    reg.save()
    data = json.loads(regfile.read_text(encoding="utf-8"))
    assert all(p["models"] for p in data["providers"].values())
    assert not any(p.get("base_url") == "https://ghost.example/v1" for p in data["providers"].values())


def test_host_slug() -> None:
    assert _host_slug("https://apihub.agnes-ai.com/v1") == "apihub-agnes-ai-com"
    assert _host_slug(None) == "local"


def test_dict_semantics_shim(regfile: Path) -> None:
    real = _as_v1(json.loads(REAL.read_text(encoding="utf-8")))
    reg = _load(regfile)
    assert reg.get("idle_seconds") == real["idle_seconds"]
    assert reg.setdefault("online_groups", []) is reg.data["online_groups"]
    assert "models" in reg
    reg["default"] = "agnes-3.0-flash"
    assert reg.data["default"] == "agnes-3.0-flash"
    assert reg.data["default"] != real["default"]   # setitem 只改内存，未 save
