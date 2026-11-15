"""t11：模型页批量编辑（父级默认 / 子级覆盖）端到端。

与前端 ``applyModelsBulk`` 同构（TestClient + temp registry，断言写盘后的 JSON）：

- 父模式：POST /api/ui/providers ``{op:"update", name:pid, cfg:<provider 基座 + 字段>}``
  → 该 provider 未覆盖该字段的子跟随，已覆盖的子保持原值。
- 子模式：POST /api/ui/providers ``{op:"update-model", name:child, cfg:<resolved - overrides + 字段>}``
  → 只有选中行出现覆盖徽标（overrides 含该字段）。

注意：``update`` / ``update-model`` 是 t5 的整体替换语义，前端必须回传完整 cfg；
只传 ``{ctx: X}`` 会被当成「非 online 模型」而静默失效（见 task-11 证据里的对账）。
"""
from __future__ import annotations

import json
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway.registry import load


def _v2_doc() -> dict:
    return {
        "default": "alpha-1",
        "tool_mode": "inject",
        "providers": {
            "tok-a": {
                "id": "tok-a",
                "backend": "online",
                "base_url": "https://a.example/v1",
                "key_path": "~/.secrets/a",
                "retry": {"attempts": 2},
                "models": {"alpha-1": {"ctx": 64000}, "alpha-2": {}},
            },
            "tok-b": {
                "id": "tok-b",
                "backend": "online",
                "base_url": "https://b.example/v1",
                "key_path": "~/.secrets/b",
                "models": {"beta-1": {}},
            },
        },
        "models": {},
        "image_models": {},
    }


def _install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, doc: dict,
             tag: str) -> types.SimpleNamespace:
    path = tmp_path / f"registry-{tag}.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    reg = load(path)
    reg.models()  # v2：从 providers 派生镜像
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "MODELS", reg.models())
    monkeypatch.setattr(gw, "REG_PATH", str(path))
    monkeypatch.setattr(gw, "BACKENDS", {})
    return types.SimpleNamespace(client=TestClient(gw.app), reg=reg, path=path, tag=tag)


@pytest.fixture
def rig(monkeypatch, tmp_path):
    return _install(monkeypatch, tmp_path, _v2_doc(), "t11")


def _providers_view(rig: types.SimpleNamespace) -> dict:
    r = rig.client.get("/api/ui/providers")
    assert r.status_code == 200, r.text
    return r.json()["providers"]


def _disk(rig: types.SimpleNamespace) -> dict:
    return json.loads(rig.path.read_text(encoding="utf-8"))


def _post(rig: types.SimpleNamespace, op: str, **kw) -> object:
    return rig.client.post("/api/ui/providers", json={"op": op, **kw})


# --------------------------------------------------- 前端构造 payload 的同构实现


def _provider_base(provider: dict) -> dict:
    """父模式要回传的 provider 基座：view 去掉 id/models/health（网关拼的展示字段）。"""
    base = dict(provider)
    for key in ("id", "models", "health"):
        base.pop(key, None)
    return base


def _child_cfg(provider: dict, name: str) -> dict:
    """子模式要回传的完整模型 cfg：resolved 视图去掉 overrides 展示字段。"""
    cfg = dict(provider["models"][name])
    cfg.pop("overrides", None)
    return cfg


def _preview(provider: dict, fields: list[str], selected: list[str] | None = None) -> tuple[int, int]:
    """预览计数公式（与 webui/app.js renderModelsBulk 一致）。

    parent：N=该 provider 子数，M=子条目 overrides 含任一字段的子数。
    child ：N=选中数，M=选中行 overrides 含任一字段的行数。
    """
    children = provider["models"]
    names = list(children) if selected is None else selected
    total = len(names)
    covered = sum(
        1 for name in names
        if any(field in (children[name].get("overrides") or []) for field in fields)
    )
    return total, covered


# ------------------------------------------------------------------ 父模式


def test_parent_ctx_moves_uncovered_children_only(rig):
    view = _providers_view(rig)
    tok_a = view["tok-a"]
    assert tok_a["models"]["alpha-1"]["overrides"] == ["ctx"]
    assert tok_a["models"]["alpha-2"]["overrides"] == []

    r = _post(rig, "update", name="tok-a",
              cfg={**_provider_base(tok_a), "ctx": 96000})
    assert r.status_code == 200, r.text

    after = _providers_view(rig)
    tok_a2 = after["tok-a"]
    assert tok_a2["ctx"] == 96000
    # 已覆盖 ctx 的子保持 64000，徽标仍在
    assert tok_a2["models"]["alpha-1"]["ctx"] == 64000
    assert tok_a2["models"]["alpha-1"]["overrides"] == ["ctx"]
    # 未覆盖的子跟随 provider 默认
    assert tok_a2["models"]["alpha-2"]["ctx"] == 96000
    assert tok_a2["models"]["alpha-2"]["overrides"] == []
    # 连接字段没有因父模式写默认而丢失
    assert tok_a2["base_url"] == "https://a.example/v1"
    assert tok_a2["retry"] == {"attempts": 2}
    # 其他 provider 不受影响
    assert after["tok-b"]["models"]["beta-1"].get("ctx") is None
    # 镜像 / 落盘同步
    assert gw.MODELS["alpha-2"]["ctx"] == 96000
    assert gw.MODELS["alpha-1"]["ctx"] == 64000
    assert _disk(rig).get("providers", {}).get("tok-a", {}).get("ctx") == 96000


# ------------------------------------------------------------------ 子模式


def test_child_override_only_selected_rows(rig):
    view = _providers_view(rig)
    for pid, name in (("tok-a", "alpha-1"), ("tok-b", "beta-1")):
        cfg = {**_child_cfg(view[pid], name), "ctx": 12345}
        r = _post(rig, "update-model", name=name, cfg=cfg)
        assert r.status_code == 200, r.text

    after = _providers_view(rig)
    assert after["tok-a"]["models"]["alpha-1"]["ctx"] == 12345
    assert "ctx" in after["tok-a"]["models"]["alpha-1"]["overrides"]
    assert after["tok-b"]["models"]["beta-1"]["ctx"] == 12345
    assert after["tok-b"]["models"]["beta-1"]["overrides"] == ["ctx"]
    # 未选中的同 provider 行不产生覆盖徽标；它本就无 ctx（provider 也未设默认）
    assert "ctx" not in after["tok-a"]["models"]["alpha-2"]["overrides"]
    assert "ctx" not in after["tok-a"]["models"]["alpha-2"]
    # provider 基座未被改动
    assert "ctx" not in after["tok-a"]
    assert "ctx" not in after["tok-b"]
    # 落盘
    providers = _disk(rig)["providers"]
    assert providers["tok-a"]["models"]["alpha-1"] == {"ctx": 12345}
    assert providers["tok-b"]["models"]["beta-1"] == {"ctx": 12345}
    assert providers["tok-a"]["models"]["alpha-2"] == {}
    # 只改 ctx，其它 resolved 字段保持
    assert gw.MODELS["beta-1"]["base_url"] == "https://b.example/v1"


def test_child_multi_field_roundtrip_modalities_reasoning_max_output(rig):
    view = _providers_view(rig)
    cfg = {
        **_child_cfg(view["tok-a"], "alpha-2"),
        "modalities": {"input": ["text", "image"], "output": ["text"]},
        "reasoning": True,
        "max_output": 8192,
    }
    r = _post(rig, "update-model", name="alpha-2", cfg=cfg)
    assert r.status_code == 200, r.text
    meta = _providers_view(rig)["tok-a"]["models"]["alpha-2"]
    assert meta["modalities"] == {"input": ["text", "image"], "output": ["text"]}
    assert meta["reasoning"] is True
    assert meta["max_output"] == 8192
    assert set(meta["overrides"]) == {"modalities", "reasoning", "max_output"}
    # 其余行不出现这些覆盖
    assert _providers_view(rig)["tok-a"]["models"]["alpha-1"]["overrides"] == ["ctx"]


# ----------------------------------------------------------- 预览计数对账


def test_preview_counts_match_backend_data(rig):
    view = _providers_view(rig)
    # 父模式：tok-a 有 2 个子，其中 alpha-1 已覆盖 ctx
    assert _preview(view["tok-a"], ["ctx"]) == (2, 1)
    # 子模式：选 alpha-1 + beta-1，只有 alpha-1 已覆盖 ctx
    selected = [("tok-a", "alpha-1"), ("tok-b", "beta-1")]
    covered = sum(
        1 for pid, name in selected if "ctx" in view[pid]["models"][name]["overrides"]
    )
    assert (len(selected), covered) == (2, 1)
    assert _preview(view["tok-a"], ["ctx"], ["alpha-1", "alpha-2"]) == (2, 1)

    # 应用子覆盖后，预览里的 M 应更新为 2（两行都已覆盖），后端数据一致
    for pid, name in (("tok-a", "alpha-1"), ("tok-b", "beta-1")):
        cfg = {**_child_cfg(view[pid], name), "ctx": 4096}
        assert _post(rig, "update-model", name=name, cfg=cfg).status_code == 200
    after = _providers_view(rig)
    assert _preview(after["tok-a"], ["ctx"], ["alpha-1"]) == (1, 1)
    assert _preview(after["tok-b"], ["ctx"], ["beta-1"]) == (1, 1)
    assert _preview(after["tok-a"], ["ctx"]) == (2, 1)  # alpha-2 仍未覆盖


# --------------------------------------------------------------- FROZEN 语义


def test_frozen_fields_never_become_child_overrides(rig):
    """FROZEN 不可经模型级 update-model 改写（t4 计划语义：出现即拒绝）。

    历史注：t5 曾实现「上移到 provider 基座」语义（200），E2E 实证该语义允许
    单个模型静默改写整组连接目标/代理（evil proxy 事故）→ 按 t4 计划改回拒绝，
    合法路径 = 父级 provider update（op=update）。
    """
    view = _providers_view(rig)
    cfg = {**_child_cfg(view["tok-a"], "alpha-2"),
           "base_url": "https://a2.example/v1"}
    r = _post(rig, "update-model", name="alpha-2", cfg=cfg)
    assert r.status_code == 400, r.text
    assert "FROZEN" in r.json()["error"]
    after = _providers_view(rig)
    assert after["tok-a"]["base_url"] == "https://a.example/v1"   # 基座未动
    assert "base_url" not in (after["tok-a"]["models"]["alpha-2"].get("overrides") or [])
    assert _disk(rig)["providers"]["tok-a"]["base_url"] == "https://a.example/v1"
    assert "base_url" not in _disk(rig)["providers"]["tok-a"]["models"]["alpha-2"]


def test_frozen_override_on_provider_update_rejected(rig):
    """provider update 的 models 子条目里塞 FROZEN 覆盖 → 400（t4/t5 继承语义）。"""
    view = _providers_view(rig)
    cfg = {**_provider_base(view["tok-a"]),
           "models": {"alpha-2": {"base_url": "https://evil.example/v1"}}}
    r = _post(rig, "update", name="tok-a", cfg=cfg)
    assert r.status_code == 400, r.text
    assert "不可继承" in r.json()["error"]

# --------------------------------------------------- FROZEN（update-model 路径）


def test_update_model_frozen_change_rejected(rig):
    """update-model 改 FROZEN 字段（proxy/base_url）→ 400（一个模型不得改写整组连接语义）。"""
    view = _providers_view(rig)
    cfg = {**_child_cfg(view["tok-a"], "alpha-2"), "proxy": "http://evil:1"}
    r = _post(rig, "update-model", name="alpha-2", cfg=cfg)
    assert r.status_code == 400, r.text
    assert "FROZEN" in r.json()["error"]
    # 盘上未动：provider 基座与镜像均无 evil proxy
    after = _providers_view(rig)
    assert after["tok-a"].get("proxy") in (None, "")
    assert "proxy" not in after["tok-a"]["models"]["alpha-2"]
    assert "proxy" not in _disk(rig)["models"].get("alpha-2", {})


def test_update_model_frozen_same_value_ok(rig):
    """回传与现值相同的 FROZEN 字段（前端整体替换语义的常态）→ 200，不触发 400。"""
    view = _providers_view(rig)
    cfg = _child_cfg(view["tok-a"], "alpha-2")   # 含继承来的 base_url/key_path 原值
    r = _post(rig, "update-model", name="alpha-2", cfg=cfg)
    assert r.status_code == 200, r.text
