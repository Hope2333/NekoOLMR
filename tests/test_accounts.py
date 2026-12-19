"""多帐号（accounts）接线：标签轮转 / 按帐号分桶 / 缺省回退"""
import pytest

import gateway.gateway as gw
from gateway.gateway import Backend, _account_label


@pytest.fixture(autouse=True)
def _allow_tmp_keys(tmp_path, monkeypatch):
    """本测试用 tmp_path 下的临时 key 文件；把 tmp 加入白名单根。"""
    monkeypatch.setattr("gateway.gateway._SECRET_PATH_ROOTS", gw._SECRET_PATH_ROOTS + (str(tmp_path),))


def _be(cfg):
    return Backend("agnes", {"backend": "online", "base_url": "https://x/v1", **cfg})


def test_semicolon_keypath_rotation_labels_default_main(tmp_path):
    p1, p2 = tmp_path / "a", tmp_path / "b"
    p1.write_text("K1"); p2.write_text("K2")
    be = _be({"key_path": f"{p1};{p2}"})
    assert be.key_count() == 2
    assert be.api_key() == "K1" and be.account_name() == "主"
    assert be.rotate_key() is True
    assert be.api_key() == "K2" and be.account_name() == "主"
    assert be.rotate_key() is True and be.api_key() == "K1"


def test_accounts_labels_round_robin(tmp_path):
    p1, p2 = tmp_path / "a", tmp_path / "b"
    p1.write_text("K1"); p2.write_text("K2")
    be = _be({"accounts": [
        {"name": "主", "key_path": str(p1)},
        {"name": "GH:DLL2333", "key_path": str(p2)},
    ]})
    assert be.key_count() == 2
    assert (be.api_key(), be.account_name()) == ("K1", "主")
    assert be.rotate_key() is True
    assert (be.api_key(), be.account_name()) == ("K2", "GH:DLL2333")
    assert be.rotate_key() is True
    assert (be.api_key(), be.account_name()) == ("K1", "主")


def test_account_label_prefers_cfg_then_backend_then_empty(tmp_path):
    p = tmp_path / "a"; p.write_text("K")
    be = _be({"accounts": [{"name": "A", "key_path": str(p)}]})
    assert _account_label({"account": "model-x"}, be) == "model-x"
    assert _account_label({}, be) == "A"
    assert _account_label({}, object()) == ""  # 假后端无 account_name 不炸


def test_single_key_no_rotation(tmp_path):
    p = tmp_path / "a"; p.write_text("K")
    be = _be({"key_path": str(p)})
    assert be.key_count() == 1 and be.rotate_key() is False
    assert be.account_name() == "主"


def test_accounts_with_semicolon_keypath_expands(tmp_path):
    p1, p2 = tmp_path / "a", tmp_path / "b"
    p1.write_text("K1"); p2.write_text("K2")
    be = _be({"accounts": [{"name": "A", "key_path": f"{p1};{p2}"}]})
    assert be.key_count() == 2 and be.account_name() == "A"
