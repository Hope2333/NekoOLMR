"""Task9 M0：registry version 契约（递增 / 兼容 / 备份含旧值）。"""
from __future__ import annotations

import json
import logging

from gateway.registry import CURRENT_SCHEMA_VERSION, Registry, load


def _registry(path):
    return Registry(path, {"models": {"m": {"backend": "llama"}}})


def test_save_increments_version_from_zero(tmp_path):
    p = tmp_path / "registry.json"
    reg = _registry(p)
    assert reg.version == 0 and "version" not in reg.data
    reg.save()
    assert reg.version == 1 and reg.data["version"] == 1
    assert json.loads(p.read_text())["version"] == 1
    reg.save()
    assert reg.version == 2 and json.loads(p.read_text())["version"] == 2


def test_load_records_low_and_high_version_without_rejecting(tmp_path, caplog):
    for v in (0, CURRENT_SCHEMA_VERSION + 5):
        p = tmp_path / f"r{v}.json"
        p.write_text(json.dumps({"version": v, "models": {}}))
        with caplog.at_level(logging.WARNING, logger="gateway.registry"):
            reg = load(p)
        assert reg.version == v  # 低/高版本都加载成功，只记录
        assert "version=" in caplog.text
    # 缺省（无 version 键）→ 0，仍加载成功
    p = tmp_path / "nov.json"
    p.write_text(json.dumps({"models": {}}))
    assert load(p).version == 0


def test_backup_contains_old_version(tmp_path):
    p = tmp_path / "registry.json"
    reg = _registry(p)
    reg.save()  # version -> 1
    reg.save()  # version -> 2；备份应含旧值 1
    assert reg.last_backup is not None
    bk = json.loads(reg.last_backup.read_text())
    assert bk["version"] == 1 and json.loads(p.read_text())["version"] == 2
