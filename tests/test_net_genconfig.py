"""netd 配置生成测试：结构断言 / 写盘权限 / 端口唯一性 / mihomo -t 验证与 fake-ip 回退。

全部用例把 HOME 指到 tmp（fake_home），绝不触碰真实用户目录。
``mihomo -t`` 相关用例在二进制缺失时跳过（本机已装 ``~/.local/share/nekorouter/bin/mihomo``）。
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

from net import store
from net import genconfig
from net.genconfig import (
    BIND_ADDRESS,
    CONTROLLER_ADDR,
    DNS_NAMESERVERS,
    LISTENER_BASE_PORT,
    MIXED_PORT,
    PROVIDER_INTERVAL,
    GenConfigError,
    generate_config,
    render_yaml,
    validate_config,
    write_config,
)
from net.preflight import find_mihomo_binary

# 模块导入时（fixture 之前）的真实 HOME——fake_home 会 monkeypatch HOME，
# 而 find_mihomo_binary() 按 HOME 查找，故真实 -t 用例须在导入期钉住真实二进制路径。
_REAL_HOME = Path(os.path.expanduser("~"))

@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    """把 HOME 指向 tmp，使 run_dir()/config_path() 落在临时目录。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def _sample_config():
    """带 2 binding + 2 节点 + 2 订阅的配置（节点为 mihomo proxy 字典形态）。"""
    config = store.load_config()
    config["bindings"] = {
        "muse": {"node": "node-a"},
        "work": {"node": "pool:auto"},
    }
    config["nodes"] = [
        {"name": "node-a", "type": "ss", "server": "example.com", "port": 443,
         "cipher": "aes-128-gcm", "password": "test-secret"},
        {"name": "node-b", "type": "vmess", "server": "vm.example.com", "port": 8443,
         "uuid": "test-uuid", "alterId": 0, "cipher": "auto"},
    ]
    config["subscriptions"] = ["https://example.com/sub1", "https://example.com/sub2"]
    return config


# --- 结构断言 ---------------------------------------------------------------

def test_generate_config_structure(fake_home):
    config = _sample_config()
    state = store.load_state()
    cfg = generate_config(config, state)

    # 顶层：全局 bind-address 兜底 + mixed-port 显式绑定
    assert cfg["bind-address"] == BIND_ADDRESS
    assert cfg["mixed-port"] == MIXED_PORT
    assert cfg["external-controller"] == CONTROLLER_ADDR
    assert cfg["secret"] == state["secret"]
    assert cfg["geo-auto-update"] is False
    assert cfg["mode"] == "rule"
    assert cfg["log-level"] == "info"
    assert cfg["ipv6"] is False

    # DNS：fake-ip + CN nameserver
    dns = cfg["dns"]
    assert dns["enable"] is True
    assert dns["nameserver"] == DNS_NAMESERVERS
    assert dns["ipv6"] is False
    assert dns["enhanced-mode"] == "fake-ip"

    # proxies：nodes[] 透传
    assert cfg["proxies"] == config["nodes"]

    # proxy-groups：每 binding 一个 select 组（DIRECT 兜底 + 全部节点）
    assert [g["name"] for g in cfg["proxy-groups"]] == ["muse", "work"]
    for group in cfg["proxy-groups"]:
        assert group["type"] == "select"
        assert group["proxies"] == ["DIRECT", "node-a", "node-b"]

    # listeners：每 binding 一个 mixed 入站，显式 127.0.0.1，proxy 钉组
    assert [l["name"] for l in cfg["listeners"]] == ["muse", "work"]
    for index, listener in enumerate(cfg["listeners"]):
        assert listener["type"] == "mixed"
        assert listener["port"] == LISTENER_BASE_PORT + index
        assert listener["listen"] == BIND_ADDRESS
        assert listener["udp"] is True
        assert listener["proxy"] == listener["name"]

    # proxy-providers：每订阅一个 http provider
    assert list(cfg["proxy-providers"]) == ["provider-0", "provider-1"]
    for provider in cfg["proxy-providers"].values():
        assert provider["type"] == "http"
        assert provider["interval"] == PROVIDER_INTERVAL
    assert cfg["proxy-providers"]["provider-0"]["url"] == "https://example.com/sub1"

    # rules：兜底走 GLOBAL（避免 MATCH,DIRECT 直连被墙站点）
    assert cfg["rules"] == ["MATCH,GLOBAL"]


def test_generate_config_defaults(fake_home):
    """模板配置（bindings 仅 muse 且未指派）→ 1 组 + 1 listener，无节点无订阅。"""
    cfg = generate_config()
    assert [g["name"] for g in cfg["proxy-groups"]] == ["muse"]
    assert cfg["proxy-groups"][0]["proxies"] == ["DIRECT"]
    assert len(cfg["listeners"]) == 1
    assert cfg["listeners"][0]["port"] == LISTENER_BASE_PORT
    assert cfg["proxies"] == []
    assert cfg["proxy-providers"] == {}


def test_generate_config_redir_host_mode(fake_home):
    cfg = generate_config(enhanced_mode="redir-host")
    assert cfg["dns"]["enhanced-mode"] == "redir-host"


def test_generate_config_invalid_mode(fake_home):
    with pytest.raises(ValueError, match="enhanced_mode"):
        generate_config(enhanced_mode="bogus")


def test_listener_count_equals_binding_count(fake_home):
    config = _sample_config()
    config["bindings"]["third"] = {"node": ""}
    cfg = generate_config(config)
    assert len(cfg["listeners"]) == len(config["bindings"]) == 3
    ports = [l["port"] for l in cfg["listeners"]]
    assert ports == [7891, 7892, 7893]
    assert len(set(ports)) == len(ports)  # 无重复


def test_every_listener_explicit_bind(fake_home):
    """红线：每个 listener 必须显式写 127.0.0.1（缺省绑 0.0.0.0 = LAN 暴露）。"""
    cfg = generate_config(_sample_config())
    assert cfg["listeners"]
    for listener in cfg["listeners"]:
        assert listener["listen"] == BIND_ADDRESS


# --- 渲染与写盘 -------------------------------------------------------------

def test_render_yaml_roundtrip(fake_home):
    cfg = generate_config(_sample_config())
    text = render_yaml(cfg)
    assert yaml.safe_load(text) == cfg
    # 头部注释含 fake-ip 语义说明（计划要求注释写明）
    assert "fake-ip" in text[:400]


def test_write_config_0600(fake_home):
    target = write_config(_sample_config())
    assert target == store.run_dir() / "mihomo.yaml"
    assert target.exists()
    assert _mode(target) == 0o600
    assert _mode(target.parent) == 0o700
    assert yaml.safe_load(target.read_text(encoding="utf-8"))["mixed-port"] == MIXED_PORT


def test_write_config_custom_path(fake_home, tmp_path):
    target = write_config(_sample_config(), path=tmp_path / "custom" / "mihomo.yaml")
    assert target == tmp_path / "custom" / "mihomo.yaml"
    assert _mode(target) == 0o600


# --- 端口唯一性（failure 场景）---------------------------------------------

def test_duplicate_port_raises_valueerror(fake_home):
    """重复端口 → ValueError，且不写坏 yaml（文件不落盘）。"""
    config = _sample_config()
    ports = {"muse": 7891, "work": 7891}
    with pytest.raises(ValueError, match="端口重复"):
        generate_config(config, ports=ports)
    with pytest.raises(ValueError, match="端口重复"):
        write_config(config, ports=ports)
    assert not (store.run_dir() / "mihomo.yaml").exists()


def test_port_collision_with_mixed_port(fake_home):
    config = _sample_config()
    with pytest.raises(ValueError, match="mixed-port"):
        generate_config(config, ports={"muse": MIXED_PORT})


def test_port_out_of_range(fake_home):
    config = _sample_config()
    with pytest.raises(ValueError, match="1-65535"):
        generate_config(config, ports={"muse": 0})


def test_binding_name_collides_with_node(fake_home):
    """binding 名与节点名同命名空间冲突 → 可读 ValueError（而非 mihomo 晦涩报错）。"""
    config = _sample_config()
    config["bindings"] = {"node-a": {"node": ""}}
    with pytest.raises(ValueError, match="节点名冲突"):
        generate_config(config)


# --- mihomo -t 验证 ---------------------------------------------------------

def _mihomo_or_skip():
    """真实 mihomo 二进制（导入期钉住的真实 HOME 下查找）；缺失则跳过。"""
    candidates = [
        _REAL_HOME / ".local/share/nekorouter/bin/mihomo",
        _REAL_HOME / ".local/share/nekorouter/mihomo/mihomo",
    ]
    binary = next((p for p in candidates if p.is_file() and os.access(p, os.X_OK)), None)
    if binary is None:
        pytest.skip("mihomo 二进制缺失，跳过真实 -t 验证")
    return binary


def test_validate_config_happy(fake_home):
    """happy：真实 mihomo -t 通过 + 结构断言。"""
    binary = _mihomo_or_skip()
    result = validate_config(_sample_config(), mihomo=binary)
    assert result.ok is True
    assert result.fallback is False
    assert result.enhanced_mode == "fake-ip"
    assert "successful" in result.output.lower()
    # 落盘文件为 fake-ip 形态
    text = (store.run_dir() / "mihomo.yaml").read_text(encoding="utf-8")
    assert "enhanced-mode: fake-ip" in text


def test_validate_config_fake_ip_fallback(fake_home, monkeypatch):
    """failure2：fake-ip 不被支持 → 回退 redir-host 重生成 + 记录回退。"""
    binary = _mihomo_or_skip()
    calls = {"n": 0}

    def fake_run(cmd, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return subprocess.CompletedProcess(
                cmd, 1, stdout="", stderr="unsupported enhanced-mode: fake-ip"
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="configuration file ... test is successful", stderr="")

    monkeypatch.setattr(genconfig.subprocess, "run", fake_run)
    result = validate_config(_sample_config(), mihomo=binary)
    assert result.ok is True
    assert result.fallback is True
    assert result.enhanced_mode == "redir-host"
    assert calls["n"] == 2
    # 落盘文件已重写为 redir-host
    text = (store.run_dir() / "mihomo.yaml").read_text(encoding="utf-8")
    assert "enhanced-mode: redir-host" in text


def test_validate_config_hard_failure_no_fallback(fake_home, monkeypatch):
    """非 fake-ip 的硬失败 → 不回退，ok=False。"""
    binary = _mihomo_or_skip()

    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="yaml: line 3: bad indentation")

    monkeypatch.setattr(genconfig.subprocess, "run", fake_run)
    result = validate_config(_sample_config(), mihomo=binary)
    assert result.ok is False
    assert result.fallback is False
    assert "bad indentation" in result.output


def test_validate_config_mihomo_missing(fake_home, monkeypatch):
    """缺二进制 → 可读 GenConfigError（含 get-mihomo.sh 引导）。"""
    monkeypatch.setattr(genconfig, "find_mihomo_binary", lambda: None)
    with pytest.raises(GenConfigError, match="get-mihomo.sh"):
        validate_config(_sample_config())


# --- 端口安全断言（NekoOLMR 固化：取消 socks-port，监听端口唯一且只绑 127.0.0.1）


def test_generated_config_has_no_socks_port(fake_home):
    """生成结果不得含 socks-port 键（NekoRouter 演进为显式 listeners，socks-port 已取消）。"""
    cfg = generate_config(_sample_config())
    assert "socks-port" not in cfg


def test_listener_ports_are_unique(fake_home):
    """listeners[*].port 必须唯一（消除 7891 冲突）。"""
    cfg = generate_config(_sample_config())
    assert len({l["port"] for l in cfg["listeners"]}) == len(cfg["listeners"])


def test_listener_bind_address_is_loopback(fake_home):
    """每个 listener 必须显式绑定 127.0.0.1（禁止 0.0.0.0）。"""
    cfg = generate_config(_sample_config())
    assert all(l["bind-address"] == "127.0.0.1" for l in cfg["listeners"])


def test_duplicate_listener_port_teeth(fake_home):
    """failure 牙齿：两个 binding 指派同一端口 → ValueError 且消息含“重复”。"""
    config = _sample_config()
    config["bindings"] = {
        "muse": {"node": "node-a"},
        "work": {"node": "node-b"},
    }
    with pytest.raises(ValueError, match="重复"):
        generate_config(config, ports={"muse": 7891, "work": 7891})