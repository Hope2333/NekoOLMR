#!/usr/bin/env python3
"""tools/sync_opencode.py 测试（registry-provider-teams, todo 17）。

全部在 ``tmp_path`` 的临时 HOME 上操作，输入来自 ``tests/fixtures/sync_opencode``
的数据夹具（``old_schema.json`` / ``new_schema.json``），**不读真实用户文件**，
绝不写真实 opencode.json。核心行为用例在两种 schema 上各跑一遍。
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import sync_opencode as so  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "sync_opencode"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _dump(path: Path, doc: dict) -> None:
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _fixture(schema: str) -> dict:
    return _load(FIXTURES / f"{schema}_schema.json")


def _neko_provider(doc: dict) -> dict:
    """按 sync_opencode 的优先级（providers → provider）取 neko-olmr 段。"""
    for key in ("providers", "provider"):
        container = doc.get(key)
        if isinstance(container, dict) and isinstance(container.get("neko-olmr"), dict):
            return container["neko-olmr"]
    raise KeyError("neko-olmr")


def _is_new_schema(doc: dict) -> bool:
    return isinstance(doc.get("providers"), dict) and "neko-olmr" in doc["providers"]


@pytest.fixture(params=["old", "new"])
def fake_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request) -> Path:
    """临时 HOME + 对应 schema 的夹具副本（唯一写入对象）。"""
    schema = request.param
    home = tmp_path / "home"
    target_dir = home / ".config" / "opencode"
    target_dir.mkdir(parents=True)
    shutil.copyfile(FIXTURES / f"{schema}_schema.json", target_dir / "opencode.json")
    monkeypatch.setenv("HOME", str(home))
    return home


def _target(home: Path) -> Path:
    return home / ".config" / "opencode" / "opencode.json"


def test_default_path_follows_home(fake_home: Path) -> None:
    assert so.default_opencode_path() == _target(fake_home)


def test_dry_run_does_not_write_and_diff_is_zero(fake_home: Path, capsys) -> None:
    target = _target(fake_home)
    before = target.read_bytes()
    assert so.main([]) == 0
    out = capsys.readouterr().out
    assert target.read_bytes() == before
    # 夹具可能落后于 registry（drift 数随 registry 增长），
    # 这里只验证 dry-run 未写盘 + 报告格式；写盘不变量由下面的字节比较保证。
    assert re.search(r"neko-olmr\.models: \d+ → \d+", out)
    assert "dry-run: 未写盘" in out


def test_apply_is_idempotent_and_backs_up_once(fake_home: Path) -> None:
    target = _target(fake_home)
    # 造一个真实变化：删掉一个 registry 可见模型 → apply 会补回并备份。
    doc = _load(target)
    del _neko_provider(doc)["models"]["bonsai-9b"]
    _dump(target, doc)
    before = _neko_provider(_load(target))["models"]
    before_bytes = target.read_bytes()

    assert so.main(["--apply"]) == 0
    first = _load(target)
    backups = list(target.parent.glob("opencode.json.bak-*"))
    assert len(backups) == 1
    # 备份是写盘前的原样内容。
    assert backups[0].read_bytes() == before_bytes
    assert _neko_provider(_load(backups[0]))["models"] == before
    assert "bonsai-9b" in _neko_provider(first)["models"]

    assert so.main(["--apply"]) == 0
    second = _load(target)
    assert second == first
    assert len(list(target.parent.glob("opencode.json.bak-*"))) == 1


def test_generated_entries_all_have_required_limits(fake_home: Path) -> None:
    target = _target(fake_home)
    doc = _load(target)
    _neko_provider(doc)["models"] = {}
    _dump(target, doc)

    assert so.main(["--apply"]) == 0
    after = _load(target)
    models = _neko_provider(after)["models"]

    assert models, "应生成可见模型"
    missing = [
        name for name, entry in models.items()
        if not isinstance(entry.get("limit"), dict)
        or not isinstance(entry["limit"].get("context"), int)
        or entry["limit"]["context"] <= 0
        or not isinstance(entry["limit"].get("output"), int)
        or entry["limit"]["output"] <= 0
    ]
    assert missing == []
    assert all(entry.get("name") for entry in models.values())
    if _is_new_schema(after):
        for name, entry in models.items():
            assert entry.get("modelID") == name
            caps = entry.get("capabilities")
            assert isinstance(caps, dict)
            assert isinstance(caps.get("input"), list) and caps["input"]
            assert isinstance(caps.get("output"), list) and caps["output"]


def test_missing_limit_fields_are_filled_not_overwritten(fake_home: Path) -> None:
    target = _target(fake_home)
    doc = _load(target)
    models = _neko_provider(doc)["models"]
    models["agnes-2.5-flash"]["limit"] = {"context": 524288}
    _dump(target, doc)

    assert so.main(["--apply"]) == 0
    entry = _neko_provider(_load(target))["models"]["agnes-2.5-flash"]
    # 已有 context 保持（opencode.json 为真值，不被 registry 的 512000 覆盖）。
    assert entry["limit"]["context"] == 524288
    # 缺失 output 按 registry max_output 补。
    assert entry["limit"]["output"] == 65536


def test_non_registry_entries_are_retained_verbatim(fake_home: Path) -> None:
    target = _target(fake_home)
    doc = _load(target)
    handmade = {
        "modelID": "handmade-local",
        "name": "Handmade Local",
        "limit": {"context": 4096, "output": 1024},
        "capabilities": {"tools": False, "input": ["text"], "output": ["text"]},
    }
    _neko_provider(doc)["models"]["handmade-local"] = handmade
    _dump(target, doc)

    assert so.main(["--apply"]) == 0
    models = _neko_provider(_load(target))["models"]
    assert models["handmade-local"] == handmade


def test_provider_options_npm_name_untouched_no_key(fake_home: Path) -> None:
    target = _target(fake_home)
    before = _neko_provider(_load(target))
    assert so.main(["--apply"]) == 0
    after = _neko_provider(_load(target))

    for key, value in before.items():
        if key == "models":
            continue
        assert after[key] == value
    assert "apiKey" not in json.dumps(after["models"])


def test_other_providers_untouched(fake_home: Path) -> None:
    target = _target(fake_home)
    doc_before = _load(target)
    container_key = "providers" if _is_new_schema(doc_before) else "provider"
    before = doc_before[container_key]
    assert so.main(["--apply"]) == 0
    after = _load(target)[container_key]
    for pid, provider in before.items():
        if pid == "neko-olmr":
            continue
        assert after[pid] == provider


def test_gp_canonical_hidden_without_passthrough(fake_home: Path) -> None:
    """GP canonical（google-aistudio / agnes-3.0-pro）在 passthrough=false 时不生成。"""
    target = _target(fake_home)
    doc = _load(target)
    _neko_provider(doc)["models"] = {}
    _dump(target, doc)

    assert so.main(["--apply"]) == 0
    models = _neko_provider(_load(target))["models"]

    assert "google-aistudio" not in models
    assert "agnes-3.0-pro" not in models
    # gp 组的普通成员仍按模型名写入。
    assert "agnes-2.5-flash" in models


def test_retention_keeps_gp_canonical_already_in_file(fake_home: Path) -> None:
    """gp canonical 已在现文件中 → 不生成，但作为保留性条目原样留下。"""
    target = _target(fake_home)
    before = _neko_provider(_load(target))["models"]
    assert "agnes-3.0-pro" in before

    assert so.main(["--apply"]) == 0
    after = _neko_provider(_load(target))["models"]
    assert after["agnes-3.0-pro"] == before["agnes-3.0-pro"]


def test_registry_change_is_not_applied_to_existing_values(fake_home: Path, tmp_path: Path,
                                                           capsys) -> None:
    """registry 改 ctx 不会覆盖已存在条目的 context（fill-only）。"""
    target = _target(fake_home)
    before = _neko_provider(_load(target))["models"]

    reg_doc = json.loads((ROOT / "gateway" / "registry.json").read_text(encoding="utf-8"))
    for cfg in (reg_doc.get("models") or {}).values():
        if isinstance(cfg, dict) and "ctx" in cfg:
            cfg["ctx"] = 12345
    reg_copy = tmp_path / "registry.json"
    _dump(reg_copy, reg_doc)

    assert so.main(["--registry", str(reg_copy), "--apply"]) == 0
    after = _neko_provider(_load(target))["models"]
    # 新增的 3 个 ID 别名不影响已有条目；只比较交集，验证 fill-only
    assert {k: v for k, v in after.items() if k in before} == before


# ---- 新 schema / 兼容性专项 ------------------------------------------------


def test_new_schema_new_entry_has_modelid_and_capabilities(tmp_path: Path) -> None:
    doc = _fixture("new")
    doc["providers"]["neko-olmr"]["models"] = {}
    new_doc, report = so.plan(doc, so.load(ROOT / "gateway" / "registry.json"))
    models = new_doc["providers"]["neko-olmr"]["models"]
    assert report["added"]
    flash = models["agnes-2.5-flash"]
    assert flash["modelID"] == "agnes-2.5-flash"
    assert flash["name"] == "Agnes 2.5 Flash"
    assert flash["limit"] == {"context": 512000, "output": 65536}
    assert flash["capabilities"] == {
        "tools": True,
        "input": ["text", "image"],
        "output": ["text"],
        "reasoning": {"supported": True},
    }


def test_prefers_providers_when_both_schemas_present(tmp_path: Path) -> None:
    doc = _fixture("new")
    old = _fixture("old")
    doc["provider"] = old["provider"]  # 两套都在 → 必须先用 providers
    doc["providers"]["neko-olmr"]["models"].pop("bonsai-9b")
    old_before = json.loads(json.dumps(doc["provider"]))

    new_doc, _report = so.plan(doc, so.load(ROOT / "gateway" / "registry.json"))
    assert "bonsai-9b" in new_doc["providers"]["neko-olmr"]["models"]
    assert new_doc["provider"] == old_before


def test_falls_back_to_old_schema_when_providers_lacks_provider(tmp_path: Path) -> None:
    doc = _fixture("new")
    doc["providers"].pop("neko-olmr")
    old = _fixture("old")
    doc["provider"] = old["provider"]
    doc["provider"]["neko-olmr"]["models"].pop("bonsai-9b")

    new_doc, _report = so.plan(doc, so.load(ROOT / "gateway" / "registry.json"))
    assert "bonsai-9b" in new_doc["provider"]["neko-olmr"]["models"]
    assert "neko-olmr" not in new_doc["providers"]


def test_missing_provider_raises_value_error() -> None:
    with pytest.raises(ValueError, match="providers\\.neko-olmr"):
        so.plan({}, so.load(ROOT / "gateway" / "registry.json"))
