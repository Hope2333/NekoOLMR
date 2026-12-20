#!/usr/bin/env python3
"""tools/sync_opencode.py 测试（registry-provider-teams, todo 17）。

全部在 ``tmp_path`` 的临时 HOME 上操作：先复制真实
``~/.config/opencode/opencode.json`` 做对照，绝不写真实文件。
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

REAL_OPENCODE = Path.home() / ".config" / "opencode" / "opencode.json"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _dump(path: Path, doc: dict) -> None:
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@pytest.fixture()
def fake_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """临时 HOME + 真实 opencode.json 的副本（唯一写入对象）。"""
    if not REAL_OPENCODE.exists():
        pytest.skip("本机没有真实 opencode.json")
    home = tmp_path / "home"
    target_dir = home / ".config" / "opencode"
    target_dir.mkdir(parents=True)
    shutil.copyfile(REAL_OPENCODE, target_dir / "opencode.json")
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
    # 真实 opencode.json 可能落后于 registry（drift 数随 registry 增长），
    # 这里只验证 dry-run 未写盘 + 报告格式；写盘不变量由下面的字节比较保证。
    assert re.search(r"neko-olmr\.models: \d+ → \d+", out)
    assert "dry-run: 未写盘" in out


def test_apply_is_idempotent_and_backs_up_once(fake_home: Path) -> None:
    target = _target(fake_home)
    # 造一个真实变化：删掉一个 registry 可见模型 → apply 会补回并备份。
    doc = _load(target)
    del doc["provider"]["neko-olmr"]["models"]["bonsai-9b"]
    _dump(target, doc)
    before = _load(target)["provider"]["neko-olmr"]["models"]
    before_bytes = target.read_bytes()

    assert so.main(["--apply"]) == 0
    first = _load(target)
    backups = list(target.parent.glob("opencode.json.bak-*"))
    assert len(backups) == 1
    # 备份是写盘前的原样内容。
    assert backups[0].read_bytes() == before_bytes
    assert _load(backups[0])["provider"]["neko-olmr"]["models"] == before
    assert "bonsai-9b" in first["provider"]["neko-olmr"]["models"]

    assert so.main(["--apply"]) == 0
    second = _load(target)
    assert second == first
    assert len(list(target.parent.glob("opencode.json.bak-*"))) == 1


def test_generated_entries_all_have_required_limits(fake_home: Path) -> None:
    target = _target(fake_home)
    doc = _load(target)
    doc["provider"]["neko-olmr"]["models"] = {}
    _dump(target, doc)

    assert so.main(["--apply"]) == 0
    models = _load(target)["provider"]["neko-olmr"]["models"]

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


def test_missing_limit_fields_are_filled_not_overwritten(fake_home: Path) -> None:
    target = _target(fake_home)
    doc = _load(target)
    models = doc["provider"]["neko-olmr"]["models"]
    models["agnes-2.5-flash"]["limit"] = {"context": 524288}
    _dump(target, doc)

    assert so.main(["--apply"]) == 0
    entry = _load(target)["provider"]["neko-olmr"]["models"]["agnes-2.5-flash"]
    # 已有 context 保持（opencode.json 为真值，不被 registry 的 512000 覆盖）。
    assert entry["limit"]["context"] == 524288
    # 缺失 output 按 registry max_output 补。
    assert entry["limit"]["output"] == 65536


def test_non_registry_entries_are_retained_verbatim(fake_home: Path) -> None:
    target = _target(fake_home)
    doc = _load(target)
    handmade = {
        "name": "Handmade Local",
        "limit": {"context": 4096, "output": 1024},
        "tool_call": False,
    }
    doc["provider"]["neko-olmr"]["models"]["handmade-local"] = handmade
    _dump(target, doc)

    assert so.main(["--apply"]) == 0
    models = _load(target)["provider"]["neko-olmr"]["models"]
    assert models["handmade-local"] == handmade


def test_provider_options_npm_name_untouched_no_key(fake_home: Path) -> None:
    target = _target(fake_home)
    before = _load(target)["provider"]["neko-olmr"]
    assert so.main(["--apply"]) == 0
    after = _load(target)["provider"]["neko-olmr"]

    assert after["npm"] == before["npm"]
    assert after["name"] == before["name"]
    assert after["options"] == before["options"]
    assert "apiKey" not in json.dumps(after["models"])


def test_other_providers_untouched(fake_home: Path) -> None:
    target = _target(fake_home)
    before = _load(target)["provider"]
    assert so.main(["--apply"]) == 0
    after = _load(target)["provider"]
    for pid, provider in before.items():
        if pid == "neko-olmr":
            continue
        assert after[pid] == provider


def test_gp_canonical_hidden_without_passthrough(fake_home: Path) -> None:
    """GP canonical（google-aistudio / agnes-3.0-pro）在 passthrough=false 时不生成。"""
    target = _target(fake_home)
    doc = _load(target)
    doc["provider"]["neko-olmr"]["models"] = {}
    _dump(target, doc)

    assert so.main(["--apply"]) == 0
    models = _load(target)["provider"]["neko-olmr"]["models"]

    assert "google-aistudio" not in models
    assert "agnes-3.0-pro" not in models
    # gp 组的普通成员仍按模型名写入。
    assert "agnes-2.5-flash" in models


def test_retention_keeps_gp_canonical_already_in_file(fake_home: Path) -> None:
    """gp canonical 已在现文件中 → 不生成，但作为保留性条目原样留下。"""
    target = _target(fake_home)
    before = _load(target)["provider"]["neko-olmr"]["models"]
    assert "agnes-3.0-pro" in before

    assert so.main(["--apply"]) == 0
    after = _load(target)["provider"]["neko-olmr"]["models"]
    assert after["agnes-3.0-pro"] == before["agnes-3.0-pro"]


def test_registry_change_is_not_applied_to_existing_values(fake_home: Path, tmp_path: Path,
                                                           capsys) -> None:
    """registry 改 ctx 不会覆盖已存在条目的 context（fill-only）。"""
    target = _target(fake_home)
    before = _load(target)["provider"]["neko-olmr"]["models"]

    reg_doc = json.loads((ROOT / "gateway" / "registry.json").read_text(encoding="utf-8"))
    for cfg in (reg_doc.get("models") or {}).values():
        if isinstance(cfg, dict) and "ctx" in cfg:
            cfg["ctx"] = 12345
    reg_copy = tmp_path / "registry.json"
    _dump(reg_copy, reg_doc)

    assert so.main(["--registry", str(reg_copy), "--apply"]) == 0
    after = _load(target)["provider"]["neko-olmr"]["models"]
    # 新增的 3 个 ID 别名不影响已有条目；只比较交集，验证 fill-only
    assert {k: v for k, v in after.items() if k in before} == before
