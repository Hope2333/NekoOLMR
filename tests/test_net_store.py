"""store 模块测试：模板生成 / 字段断言 / roundtrip / 校验失败 / 运行时状态。

依赖 PyYAML 与 pytest（由 todo 3 安装）。全部用例把 ``HOME`` 指到 tmp，绝不触碰真实用户目录。
"""

from __future__ import annotations

import copy
import json
import os
import stat

import pytest
import yaml

from net import store
from net.store import (
    DIRECT_BINDING,
    MUSE_PROBE_ON_DEMAND,
    POOL_AUTO,
    ConfigError,
    StateError,
)


@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    """把 HOME 指向 tmp，使 config_path()/data_dir() 落在临时目录。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


# --- 路径 -------------------------------------------------------------------


def test_paths_follow_home(fake_home):
    assert store.config_path() == fake_home / ".config" / "nekorouter" / "config.yaml"
    assert store.data_dir() == fake_home / ".local" / "share" / "nekorouter"
    assert store.run_dir() == store.data_dir() / "run"
    assert store.state_path() == store.run_dir() / "state.json"


# --- 模板生成与字段断言 ------------------------------------------------------


def test_load_config_generates_template_with_0600(fake_home):
    config_path = store.config_path()
    assert not config_path.exists()

    config = store.load_config()

    assert config_path.exists()
    assert _mode(config_path) == 0o600
    assert _mode(config_path.parent) == 0o700
    assert config == store.DEFAULT_CONFIG


def test_template_scalar_fields():
    config = store.DEFAULT_CONFIG
    assert config["router"] == {
        "listen": "127.0.0.1",
        "port": 8317,
        "retry": 2,
        "translate_responses": False,
        "passthrough_session_header": False,
    }
    assert config["bindings"] == {"muse": {"node": ""}}
    assert config["models"] == {}
    assert config["nodes"] == []
    assert config["subscriptions"] == []


def test_template_health_fields():
    health = store.DEFAULT_CONFIG["health"]
    assert health["probe_interval"] == 600
    assert health["pool_size"] == 5
    assert health["muse_probe"] == "on-demand"
    # 字面量与常量不得漂移
    assert health["muse_probe"] == MUSE_PROBE_ON_DEMAND


def test_template_privacy_fields():
    privacy = store.DEFAULT_CONFIG["privacy"]
    assert privacy == {
        "https_only": True,
        "body_variation": True,
        "per_ip_sessions": True,
        "redact_logs": True,
    }


def test_template_logging_fields():
    logging_section = store.DEFAULT_CONFIG["logging"]
    assert logging_section == {
        "level": "INFO",
        "file": True,
        "console": True,
        "max_bytes": 5242880,
        "backups": 3,
    }


def test_plan_acceptance_assertions(fake_home):
    """计划 acceptance criteria 的等价断言（todo 3 后由命令行原样补跑）。"""
    config = store.load_config()
    assert config["router"]["port"] == 8317
    assert config["health"]["pool_size"] == 5
    assert config["privacy"]["per_ip_sessions"] is True
    assert config["logging"]["max_bytes"] == 5242880
    store.save_config(config)


# --- roundtrip --------------------------------------------------------------


def test_save_load_roundtrip(fake_home):
    config = store.load_config()
    config["router"]["port"] = 9000
    config["bindings"]["muse"]["node"] = "node-a"
    config["nodes"].append({"name": "node-a", "type": "ss", "server": "example.com", "port": 443})
    store.save_config(config)

    reloaded = store.load_config()
    assert reloaded == config
    assert reloaded["router"]["port"] == 9000
    assert _mode(store.config_path()) == 0o600


def test_save_is_atomic_and_leaves_no_temp_files(fake_home):
    store.load_config()
    store.save_config(store.load_config())
    leftovers = [p.name for p in store.config_dir().iterdir() if p.name != "config.yaml"]
    assert leftovers == []


def test_saved_file_is_readable_yaml(fake_home):
    config = store.load_config()
    text = store.config_path().read_text(encoding="utf-8")
    assert yaml.safe_load(text) == config


def test_missing_sections_are_filled_from_template(fake_home):
    """部分配置（如只有 router.port）也能加载，其余段取模板默认。"""
    path = fake_home / "partial.yaml"
    path.write_text("router:\n  port: 9000\n", encoding="utf-8")

    config = store.load_config(path)

    assert config["router"] == {
        "listen": "127.0.0.1",
        "port": 9000,
        "retry": 2,
        "translate_responses": False,
        "passthrough_session_header": False,
    }
    assert config["health"]["pool_size"] == 5
    assert config["privacy"]["redact_logs"] is True

def test_old_config_without_translate_responses_migrates(fake_home):
    """schema 迁移门：旧 config（无 translate_responses 字段）加载零错误 + 默认 false 注入。"""
    old = copy.deepcopy(store.DEFAULT_CONFIG)
    old["router"].pop("translate_responses", None)  # 模拟旧版配置（无此字段）
    path = fake_home / "old.yaml"
    path.write_text(yaml.safe_dump(old, allow_unicode=True, sort_keys=False), encoding="utf-8")

    config = store.load_config(path)

    assert config["router"]["translate_responses"] is False  # 默认注入
    assert config["router"] == {
        "listen": "127.0.0.1",
        "port": 8317,
        "retry": 2,
        "translate_responses": False,
        "passthrough_session_header": False,
    }

def test_user_owned_sections_are_not_refilled(fake_home):
    """用户清空 bindings 后不得被模板补回 muse。"""
    path = fake_home / "cleared.yaml"
    path.write_text("bindings: {}\nmodels: {}\n", encoding="utf-8")

    config = store.load_config(path)

    assert config["bindings"] == {}


def test_load_config_create_false_raises(fake_home):
    with pytest.raises(ConfigError, match="不存在"):
        store.load_config(create=False)


# --- 损坏 / 非法配置（failure 段） -------------------------------------------


def test_broken_yaml_raises_readable_error(fake_home):
    path = fake_home / "broken.yaml"
    path.write_text("router: {port: 8317\nmodels: [oops\n", encoding="utf-8")

    with pytest.raises(ConfigError) as excinfo:
        store.load_config(path)

    message = str(excinfo.value)
    assert "配置解析失败" in message
    assert str(path) in message
    assert "行" in message and "列" in message
    # 不得把 PyYAML 原始异常类型漏出去
    assert not isinstance(excinfo.value, yaml.YAMLError)


def test_empty_file_raises(fake_home):
    path = fake_home / "empty.yaml"
    path.write_text("", encoding="utf-8")
    with pytest.raises(ConfigError, match="为空"):
        store.load_config(path)


def test_non_mapping_root_raises(fake_home):
    path = fake_home / "list.yaml"
    path.write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="配置根必须是映射"):
        store.load_config(path)


def test_non_loopback_listen_rejected(fake_home):
    config = copy.deepcopy(store.DEFAULT_CONFIG)
    config["router"]["listen"] = "0.0.0.0"
    with pytest.raises(ConfigError, match="本机回环"):
        store.validate_config(config)


def test_undefined_binding_rejected():
    config = copy.deepcopy(store.DEFAULT_CONFIG)
    config["models"]["big-pickle"] = {"enabled": True, "binding": "nope"}
    with pytest.raises(ConfigError, match="未在 bindings 中定义"):
        store.validate_config(config)


def test_direct_binding_is_reserved():
    config = copy.deepcopy(store.DEFAULT_CONFIG)
    config["bindings"]["direct"] = {"node": ""}
    with pytest.raises(ConfigError, match="保留名"):
        store.validate_config(config)


def test_periodic_muse_probe_rejected():
    config = copy.deepcopy(store.DEFAULT_CONFIG)
    config["health"]["muse_probe"] = "periodic"
    with pytest.raises(ConfigError, match="muse_probe"):
        store.validate_config(config)


def test_bool_is_not_accepted_as_int():
    config = copy.deepcopy(store.DEFAULT_CONFIG)
    config["router"]["port"] = True
    with pytest.raises(ConfigError, match="router.port 必须是整数"):
        store.validate_config(config)


def test_port_out_of_range_rejected():
    config = copy.deepcopy(store.DEFAULT_CONFIG)
    config["router"]["port"] = 70000
    with pytest.raises(ConfigError, match="超过上限"):
        store.validate_config(config)


def test_all_problems_reported_at_once():
    config = copy.deepcopy(store.DEFAULT_CONFIG)
    config["router"]["port"] = "8317"
    config["privacy"]["https_only"] = "yes"
    with pytest.raises(ConfigError) as excinfo:
        store.validate_config(config)
    message = str(excinfo.value)
    assert "router.port" in message and "privacy.https_only" in message


def test_save_rejects_invalid_config(fake_home):
    config = copy.deepcopy(store.DEFAULT_CONFIG)
    config["logging"]["level"] = "LOUD"
    with pytest.raises(ConfigError, match="logging.level"):
        store.save_config(config)
    assert not store.config_path().exists()


# --- 模型默认项 -------------------------------------------------------------


def test_default_model_entry():
    assert store.default_model_entry("big-pickle") == {"enabled": True, "binding": DIRECT_BINDING}
    assert store.default_model_entry("muse-spark-1.3-contributor-free") == {
        "enabled": True,
        "binding": "muse",
    }


def test_ensure_models_only_adds_missing():
    config = copy.deepcopy(store.DEFAULT_CONFIG)
    config["models"]["big-pickle"] = {"enabled": False, "binding": DIRECT_BINDING}

    added = store.ensure_models(config, ["big-pickle", "muse-spark-1.2"])

    assert added == ["muse-spark-1.2"]
    assert config["models"]["big-pickle"]["enabled"] is False  # 已有项不被覆盖
    assert config["models"]["muse-spark-1.2"] == {"enabled": True, "binding": "muse"}


# --- 运行时目录与状态 --------------------------------------------------------


def test_ensure_runtime_dirs(fake_home):
    dirs = store.ensure_runtime_dirs()

    assert set(dirs) == {"mihomo", "logs", "run"}
    assert dirs["run"] == store.run_dir()
    for path in dirs.values():
        assert path.is_dir()
        assert _mode(path) == 0o700


def test_load_state_creates_file_with_secret(fake_home):
    state = store.load_state()

    assert state["msg_seq"] == 0
    assert isinstance(state["secret"], str) and len(state["secret"]) == 64
    assert store.state_path().exists()
    assert _mode(store.state_path()) == 0o600
    assert _mode(store.run_dir()) == 0o700
    # run/ 及父目录可读写
    assert os.access(store.state_path(), os.R_OK | os.W_OK)


def test_state_secret_persists_across_loads(fake_home):
    first = store.load_state()
    second = store.load_state()
    assert first["secret"] == second["secret"]


def test_msg_seq_is_monotonic_across_write_back(fake_home):
    """write-ahead 语义：递增即写回，重新加载（模拟重启）不归零、不回退。"""
    state = store.load_state()
    seen = []
    for _ in range(3):
        seen.append(store.next_msg_seq(state))
        store.save_state(state)

    assert seen == [1, 2, 3]
    assert store.load_state()["msg_seq"] == 3
    # 重启后继续递增
    reopened = store.load_state()
    assert store.next_msg_seq(reopened) == 4


def test_next_msg_seq_invalidate_on_bad_value():
    with pytest.raises(StateError):
        store.next_msg_seq({"msg_seq": -1, "secret": "x"})


def test_load_state_recovers_missing_secret(fake_home):
    store.ensure_runtime_dirs()
    store.state_path().write_text(json.dumps({"msg_seq": 7}), encoding="utf-8")

    state = store.load_state()

    assert state["msg_seq"] == 7
    assert len(state["secret"]) == 64
    # 补出的 secret 已落盘
    assert json.loads(store.state_path().read_text(encoding="utf-8"))["secret"] == state["secret"]


def test_broken_state_raises_readable_error(fake_home):
    store.ensure_runtime_dirs()
    store.state_path().write_text("{not json", encoding="utf-8")

    with pytest.raises(StateError) as excinfo:
        store.load_state()

    message = str(excinfo.value)
    assert "解析失败" in message
    assert "行" in message and "列" in message


def test_save_state_requires_secret():
    with pytest.raises(StateError, match="secret"):
        store.save_state({"msg_seq": 1, "secret": ""})


def test_save_state_keeps_unknown_keys(fake_home):
    store.ensure_runtime_dirs()
    store.save_state({"msg_seq": 2, "secret": "abc", "extra": {"k": "v"}})
    assert store.load_state()["extra"] == {"k": "v"}


def test_load_state_missing_sessions_preserves_usage(fake_home):
    """回归：旧 state 缺 sessions 键时补 {}，不得顺带清空已有 usage 统计。"""
    store.ensure_runtime_dirs()
    usage = {"models": {"muse": {"calls": 3}}, "bindings": {"muse": 7}}
    old = {"msg_seq": 5, "secret": "s" * 64, "usage": usage}
    store.state_path().write_text(json.dumps(old), encoding="utf-8")

    loaded = store.load_state()

    assert loaded["sessions"] == {}
    assert loaded["usage"] == usage


# --- 绑定节点取值 ------------------------------------------------------------


def test_binding_node_accepts_pool_auto_and_names():
    config = copy.deepcopy(store.DEFAULT_CONFIG)
    config["bindings"]["muse"] = {"node": POOL_AUTO}
    config["bindings"]["fast"] = {"node": "node-a"}
    config["bindings"]["later"] = {"node": ""}
    config["models"]["muse-spark-1.2"] = {"enabled": True, "binding": "muse"}

    validated = store.validate_config(config)
    assert validated["bindings"]["muse"]["node"] == POOL_AUTO


def test_binding_node_rejects_non_string():
    config = copy.deepcopy(store.DEFAULT_CONFIG)
    config["bindings"]["muse"] = {"node": 123}
    with pytest.raises(ConfigError, match=r"bindings\.muse\.node 必须是字符串"):
        store.validate_config(config)


# --- 链式绑定语法 + budget TTL（2026-09 冻结项解冻子集）----------------------


def test_node_chain_syntax_accepted():
    """链式语法：'pool:auto|direct' / '节点A|direct' / '节点A|节点B' 通过校验。"""
    config = copy.deepcopy(store.DEFAULT_CONFIG)
    config["bindings"]["free-out"] = {"node": "pool:auto|direct"}
    config["bindings"]["mid-out"] = {"node": "节点A|direct"}
    config["bindings"]["two-nodes"] = {"node": "节点A|节点B"}
    validated = store.validate_config(config)
    assert validated["bindings"]["free-out"]["node"] == "pool:auto|direct"


def test_node_chain_empty_segment_rejected():
    """非法链：'a||b' / '|a' / 'a|' → 校验错误且消息含 '链'。"""
    for bad in ("a||b", "|a", "a|"):
        config = copy.deepcopy(store.DEFAULT_CONFIG)
        config["bindings"]["free-out"] = {"node": bad}
        with pytest.raises(ConfigError, match="链"):
            store.validate_config(config)


def test_node_chain_direct_only_last():
    """direct 只能作为链式绑定的末段兜底：'direct|a' / 单值 'direct' → 拒绝。"""
    for bad in ("direct|a", "direct"):
        config = copy.deepcopy(store.DEFAULT_CONFIG)
        config["bindings"]["free-out"] = {"node": bad}
        with pytest.raises(ConfigError, match="direct"):
            store.validate_config(config)


def test_health_free_tier_rotate_ttl_default():
    """health 默认含 free_tier_rotate_ttl=3600；小于 1 拒绝。"""
    assert store.DEFAULT_CONFIG["health"]["free_tier_rotate_ttl"] == 3600
    config = copy.deepcopy(store.DEFAULT_CONFIG)
    config["health"]["free_tier_rotate_ttl"] = 0
    with pytest.raises(ConfigError, match="free_tier_rotate_ttl"):
        store.validate_config(config)
