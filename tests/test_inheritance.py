"""模型继承解析与覆盖集测试（t4 QA）。

4 组矩阵：全局默认 < provider → provider < 模型 → dict 深合并 → 父改跟随/覆盖不变。
另含冻结字段拒绝路径、restore_inherit 恢复（含 save 落盘）、v1 no-op。
全部在 tmp 副本上操作，绝不写真实 gateway/registry.json。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from gateway.registry import FROZEN_FIELDS, load

REAL = Path(__file__).resolve().parent.parent / "gateway" / "registry.json"

BASE_URL = "https://api.example.com/v1"
KEY_PATH = "~/.secrets/example-key"


def _doc(*, policy_global=None, children=None) -> dict:
    """最小 v2 文档：一个 provider + 若干子模型（override 即子条目差异集）。"""
    provider = {
        "id": "p1",
        "backend": "online",
        "base_url": BASE_URL,
        "key_path": KEY_PATH,
        "ctx": 2,
        "limits": {"rpm": 2, "tpm": 5},
        "models": children if children is not None else {},
    }
    data = {"default": "m1", "models": {}, "providers": {"p1": provider}}
    if policy_global is not None:
        data["policy_global"] = policy_global
    return data


def _load_doc(tmp_path: Path, data: dict):
    p = tmp_path / "registry.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p, load(p)


# ---- 矩阵 1：全局默认 < provider ------------------------------------------
def test_global_layer_is_below_provider(tmp_path: Path) -> None:
    _, reg = _load_doc(tmp_path, _doc(
        policy_global={"ctx": 1, "notify": {"on_error": False}, "limits": {"rpm": 1}},
        children={"m1": {}},
    ))
    got = reg.resolve_model("m1")
    assert got["ctx"] == 2                      # provider 覆盖全局
    assert got["limits"]["rpm"] == 2            # 嵌套同理
    assert got["notify"] == {"on_error": False}  # provider 未定义的字段来自全局


# ---- 矩阵 2：provider < 模型覆盖 ------------------------------------------
def test_model_override_beats_provider(tmp_path: Path) -> None:
    _, reg = _load_doc(tmp_path, _doc(
        policy_global={"ctx": 1},
        children={"m1": {"ctx": 3}, "m2": {}},
    ))
    assert reg.resolve_model("m1")["ctx"] == 3
    assert reg.resolve_model("m2")["ctx"] == 2   # 未覆盖 → 跟随 provider
    assert reg.overrides("m1") == {"ctx"}
    assert reg.overrides("m2") == set()


# ---- 矩阵 3：dict 递归深合并（不是整键替换） -------------------------------
def test_deep_merge_recurses_into_dicts(tmp_path: Path) -> None:
    _, reg = _load_doc(tmp_path, _doc(
        policy_global={"limits": {"rpm": 1, "burst": 9}},
        children={"m1": {}, "m2": {"limits": {"tpm": 7}}},
    ))
    m1 = reg.resolve_model("m1")
    # global 的 burst 保留，provider 的 rpm/tpm 覆盖 global 同名键
    assert m1["limits"] == {"rpm": 2, "tpm": 5, "burst": 9}
    m2 = reg.resolve_model("m2")
    # 子覆盖只改 tpm，其余层仍在（若为整键替换则 rpm/burst 会丢）
    assert m2["limits"] == {"rpm": 2, "tpm": 7, "burst": 9}


# ---- 矩阵 4：父改 ctx → 未覆盖子跟随、已覆盖子不变 -------------------------
def test_parent_change_follows_unless_overridden(tmp_path: Path) -> None:
    _, reg = _load_doc(tmp_path, _doc(children={"m1": {"ctx": 3}, "m2": {}}))
    before1 = reg.resolve_model("m1")["ctx"]
    before2 = reg.resolve_model("m2")["ctx"]
    assert (before1, before2) == (3, 2)

    reg.data["providers"]["p1"]["ctx"] = 99
    reg.data["providers"]["p1"]["limits"] = {"rpm": 99, "tpm": 5}
    assert reg.resolve_model("m1")["ctx"] == 3          # 已覆盖：不变
    assert reg.resolve_model("m2")["ctx"] == 99         # 未覆盖：跟随
    assert reg.resolve_model("m2")["limits"]["rpm"] == 99


# ---- 冻结字段拒绝路径 ------------------------------------------------------
@pytest.mark.parametrize("field", sorted(FROZEN_FIELDS))
def test_frozen_field_in_child_override_rejected(tmp_path: Path, field: str) -> None:
    data = _doc(children={"m1": {field: "hijacked"}})
    p = tmp_path / "registry.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError) as exc:
        load(p)
    msg = str(exc.value)
    assert "m1" in msg and field in msg


def test_frozen_override_after_load_also_rejected_on_resolve(tmp_path: Path) -> None:
    _, reg = _load_doc(tmp_path, _doc(children={"m1": {}}))
    reg.data["providers"]["p1"]["models"]["m1"]["base_url"] = "https://evil.example/v1"
    with pytest.raises(ValueError, match="base_url"):
        reg.resolve_model("m1")


def test_provider_may_set_frozen_fields(tmp_path: Path) -> None:
    # 冻结只约束「子覆盖」，provider/全局层设 dialect 合法
    _, reg = _load_doc(tmp_path, _doc(
        policy_global={"dialect": "openai"}, children={"m1": {}}))
    assert reg.resolve_model("m1")["dialect"] == "openai"
    assert reg.resolve_model("m1")["base_url"] == BASE_URL


# ---- 恢复继承 --------------------------------------------------------------
def test_restore_inherit_selective_then_all(tmp_path: Path) -> None:
    p, reg = _load_doc(tmp_path, _doc(
        children={"m1": {"ctx": 3, "max_output": 8, "limits": {"rpm": 7}}}))
    assert reg.overrides("m1") == {"ctx", "max_output", "limits"}

    removed = reg.restore_inherit("m1", {"ctx", "limits", "absent-field"})
    assert removed == {"ctx", "limits"}
    assert reg.overrides("m1") == {"max_output"}
    assert reg.resolve_model("m1")["ctx"] == 2
    assert reg.resolve_model("m1")["limits"] == {"rpm": 2, "tpm": 5}

    removed = reg.restore_inherit("m1")
    assert removed == {"max_output"}
    assert reg.overrides("m1") == set()

    # restore 后 save 不得从旧镜像把覆盖项写回
    reg.save()
    reg2 = load(p)
    assert reg2.overrides("m1") == set()
    assert reg2.resolve_model("m1")["ctx"] == 2


def test_restore_inherit_noop_for_unknown_and_v1(tmp_path: Path) -> None:
    _, reg = _load_doc(tmp_path, _doc(children={"m1": {}}))
    with pytest.raises(KeyError):
        reg.restore_inherit("no-such-model")

    v1 = tmp_path / "v1.json"
    v1.write_text(json.dumps({"models": {"m1": {"backend": "llama", "ctx": 5}}}),
                  encoding="utf-8")
    reg1 = load(v1)
    assert not reg1.has_providers
    assert reg1.overrides("m1") == set()
    assert reg1.restore_inherit("m1") == set()
    assert reg1.data["models"]["m1"] == {"backend": "llama", "ctx": 5}


# ---- 真实 registry 回归：resolve 与镜像逐字段相等 --------------------------
def test_real_v2_resolve_matches_mirror() -> None:
    reg = load(REAL)
    assert reg.has_providers
    children = [n for p in reg.data["providers"].values() for n in p["models"]]
    assert len(children) == 33          # 4 + 5 + 18 + 6（含 api-agnes-ai-cn；sensenova-6.8-flash 已下线仅作别名）
    mirror = reg.models()
    for name in children:
        assert reg.resolve_model(name) == mirror[name], name
    assert not any(reg.overrides(name) & FROZEN_FIELDS for name in children)


def test_v1_resolve_uses_global_plus_model(tmp_path: Path) -> None:
    p = tmp_path / "v1.json"
    p.write_text(json.dumps({
        "models": {"m1": {"backend": "llama", "ctx": 5}},
        "policy_global": {"ctx": 1, "top_p": 0.9},
    }), encoding="utf-8")
    reg = load(p)
    got = reg.resolve_model("m1")
    assert got == {"backend": "llama", "ctx": 5, "top_p": 0.9}
    with pytest.raises(KeyError):
        reg.resolve_model("nope")
