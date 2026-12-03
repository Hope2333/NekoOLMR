"""netd 配置生成：store 配置 → ``run/mihomo.yaml``（todo 6）。

职责（M1 todo 6）：
- 从 store 配置（``load_config``）与运行时状态（``load_state``）生成 mihomo 配置字典。
- 渲染为 YAML 写盘 ``run/mihomo.yaml``（目录 0700、文件 0600）。
- 验证门：``mihomo -t -d run -f run/mihomo.yaml`` 必须 exit 0；
  ``enhanced-mode: fake-ip`` 不被支持时自动回退 ``redir-host`` 重生成并记录回退。

安全红线（评审 B1）：
- 顶层全局 ``bind-address: 127.0.0.1`` 兜底一切端口；
- ``mixed-port`` 与每个 listener 都**显式**写 ``bind-address: 127.0.0.1``——
  mihomo 的 listener ``listen`` 缺省是 ``0.0.0.0``（绑全接口 = LAN 暴露），必须显式写死。

下游消费者速查：
- todo 7 REST client：``external-controller: 127.0.0.1:9090`` + ``secret``（state.json）；
  selector 组名 = binding 名（``PUT /proxies/<binding名>`` 切换）。
- todo 8/14：listener 端口 = ``7891 + 序号``（bindings 字典序），``proxy`` 钉到组名。
- todo 16 pool:auto：组内节点全集 + DIRECT，池首经 REST select 切换（本模块不消费）。

与计划文字的偏差（已按实证纠正）：
- 计划写「proxies from nodes[] via linkparser.parse_text()」，但 store 校验（
  ``validate_config``）要求 ``nodes[]`` 每项**必须是映射**（mihomo proxy 字典），
  linkparser 在导入时（todo 14）已把分享链接转成字典入库。故本模块直接透传
  ``config["nodes"]``，不再二次解析。
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import yaml

from net import store
from net.preflight import find_mihomo_binary, missing_mihomo_hint

__all__ = [
    "MIXED_PORT",
    "CONTROLLER_ADDR",
    "LISTENER_BASE_PORT",
    "DNS_NAMESERVERS",
    "PROVIDER_INTERVAL",
    "BIND_ADDRESS",
    "CONFIG_FILENAME",
    "ENHANCED_MODES",
    "GenConfigError",
    "ValidationResult",
    "generate_config",
    "render_yaml",
    "write_config",
    "validate_config",
]

# --- 常量 -------------------------------------------------------------------

MIXED_PORT = 7890
CONTROLLER_ADDR = "127.0.0.1:9090"
LISTENER_BASE_PORT = 7891
DNS_NAMESERVERS = ["223.5.5.5", "119.29.29.29"]
PROVIDER_INTERVAL = 86400
BIND_ADDRESS = "127.0.0.1"
CONFIG_FILENAME = "mihomo.yaml"
ENHANCED_MODES = ("fake-ip", "redir-host")
FILE_MODE = 0o600
DIR_MODE = 0o700

# 生成文件头部注释：fake-ip 语义与安全红线（计划要求注释写明，勿删）
_HEADER = """\
# NekoRouter 生成的 mihomo 配置 — 由 net/genconfig.py 生成，勿手改。
# 安全红线：所有监听端口显式绑定 127.0.0.1（顶层 bind-address 兜底 + 每 listener 显式写死）；
# mihomo 的 listener listen 缺省绑 0.0.0.0（= LAN 暴露），故每个 listener 必须显式写 127.0.0.1。
# DNS enhanced-mode: fake-ip — 代理绑定的域查询由节点侧解析，CN DNS 不再看到；
# direct 绑定域名仍经 nameserver 解析（直连固有）。若 mihomo 不支持 fake-ip，
# 验证门自动回退 enhanced-mode: redir-host 并记录回退。
"""

# --- 异常 -------------------------------------------------------------------

class GenConfigError(ValueError):
    """配置生成/验证错误基类（可读单行消息，CLI 捕获后不吐裸 traceback）。"""

# --- 结果类型 ---------------------------------------------------------------

@dataclass(frozen=True)
class ValidationResult:
    """``mihomo -t`` 验证结果。

    ``fallback=True`` 表示已从 fake-ip 回退 redir-host；``enhanced_mode`` 为最终生效模式。
    """

    ok: bool
    output: str
    fallback: bool = False
    enhanced_mode: str = "fake-ip"

# --- 低层工具 ---------------------------------------------------------------

def _atomic_write(path: Path, text: str, mode: int) -> None:
    """同目录临时文件 + os.replace 原子落盘，并强制 ``mode``（不依赖 umask）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, DIR_MODE)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    try:
        os.chmod(path, mode)
    except OSError as exc:
        raise GenConfigError(f"无法设置文件权限 {path}（权限 {mode:04o}）：{exc}") from exc

def _assign_listener_ports(
    bindings: Mapping[str, Any], ports: Mapping[str, int] | None
) -> dict[str, int]:
    """为每个 binding 分配 listener 端口（缺省 7891+序号），并做唯一性校验。

    :raises ValueError: 端口重复、与 mixed-port 冲突、或超出合法范围（1-65535）。
    """
    names = list(bindings)
    assigned: dict[str, int] = {}
    seen: set[int] = set()
    for index, name in enumerate(names):
        port = ports.get(name) if ports is not None else LISTENER_BASE_PORT + index
        if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
            raise ValueError(
                f"listener 端口必须是不重复的整数（1-65535），bindings.{name}={port!r}"
            )
        if port in seen or port == MIXED_PORT:
            raise ValueError(
                f"listener 端口重复或与 mixed-port 冲突：{port}（bindings.{name}）"
            )
        seen.add(port)
        assigned[name] = port
    return assigned

# --- 生成 -------------------------------------------------------------------

def generate_config(
    config: Mapping[str, Any] | None = None,
    state: Mapping[str, Any] | None = None,
    *,
    ports: Mapping[str, int] | None = None,
    enhanced_mode: str = "fake-ip",
) -> dict[str, Any]:
    """从 store 配置生成 mihomo 配置字典（纯函数，不落盘）。

    :param config: store 配置（缺省 ``store.load_config()``）。
    :param state: 运行时状态（缺省 ``store.load_state()``）。
    :param ports: 可选端口覆盖 ``{binding名: 端口}``（缺省 7891+序号）；重复端口抛 ValueError。
    :param enhanced_mode: DNS 增强模式（``fake-ip`` / ``redir-host``）。
    :raises ValueError: 端口重复/冲突、binding 名与节点名冲突、enhanced_mode 非法。
    """
    config = config if config is not None else store.load_config()
    state = state if state is not None else store.load_state()
    if enhanced_mode not in ENHANCED_MODES:
        raise ValueError(f"enhanced_mode 必须是 {'/'.join(ENHANCED_MODES)} 之一，实际是 {enhanced_mode!r}")

    bindings = config["bindings"]
    nodes = config["nodes"]
    subscriptions = config["subscriptions"]

    listener_ports = _assign_listener_ports(bindings, ports)

    # proxies：nodes[] 已是 mihomo proxy 字典（linkparser 导入时转换，见模块 docstring 偏差注记）
    proxies = [dict(item.get("_mihomo", item)) for item in nodes]
    proxy_names = [str(p.get("name", "")) for p in proxies]

    # proxy-groups：每 binding 一个 select 组（DIRECT 兜底 + 全部节点，可经 REST select 切换）
    groups: list[dict[str, Any]] = []
    for name in bindings:
        if name in proxy_names:
            raise ValueError(
                f"binding 名 {name!r} 与节点名冲突（mihomo 组名/节点名同命名空间，无法生成）"
            )
        groups.append({"name": name, "type": "select", "proxies": ["DIRECT", *proxy_names]})

    # listeners：每 binding 一个 mixed 入站，显式 127.0.0.1（listen + bind-address 双写），
    # proxy 钉到组名
    listeners: list[dict[str, Any]] = []
    for name in bindings:
        listeners.append(
            {
                "name": name,
                "type": "mixed",
                "port": listener_ports[name],
                "listen": BIND_ADDRESS,
                "bind-address": BIND_ADDRESS,
                "udp": True,
                "proxy": name,
            }
        )

    # proxy-providers：每订阅一个 http provider（interval 86400 = 每日刷新）
    providers: dict[str, dict[str, Any]] = {}
    for index, url in enumerate(subscriptions):
        providers[f"provider-{index}"] = {
            "type": "http",
            "url": str(url),
            "interval": PROVIDER_INTERVAL,
        }

    return {
        "bind-address": BIND_ADDRESS,
        "mixed-port": MIXED_PORT,
        "external-controller": CONTROLLER_ADDR,
        "secret": state["secret"],
        "geo-auto-update": False,
        "mode": "rule",
        "log-level": "info",
        "ipv6": False,
        "dns": {
            "enable": True,
            "nameserver": list(DNS_NAMESERVERS),
            "ipv6": False,
            "enhanced-mode": enhanced_mode,
        },
        "proxies": proxies,
        "proxy-groups": groups,
        "proxy-providers": providers,
        # mixed-port 的兜底出口：走 GLOBAL 选择器（否则 MATCH,DIRECT 会把被墙流量直连）
        "rules": ["MATCH,GLOBAL"],
        "listeners": listeners,
    }

def render_yaml(cfg: Mapping[str, Any]) -> str:
    """配置字典 → YAML 文本（带头部注释；中文不转义；逐字节确定性）。"""
    body = yaml.safe_dump(dict(cfg), allow_unicode=True, sort_keys=False, default_flow_style=False)
    return _HEADER + body

def write_config(
    config: Mapping[str, Any] | None = None,
    state: Mapping[str, Any] | None = None,
    *,
    path: str | os.PathLike[str] | None = None,
    ports: Mapping[str, int] | None = None,
    enhanced_mode: str = "fake-ip",
) -> Path:
    """生成配置并原子写盘（目录 0700、文件 0600），返回落盘路径。"""
    target = Path(path).expanduser() if path is not None else store.run_dir() / CONFIG_FILENAME
    cfg = generate_config(config, state, ports=ports, enhanced_mode=enhanced_mode)
    _atomic_write(target, render_yaml(cfg), FILE_MODE)
    return target

# --- 验证 -------------------------------------------------------------------

def _run_mihomo_test(binary: Path, run_dir: Path, config_path: Path) -> subprocess.CompletedProcess:
    """``mihomo -t -d <run> -f <config>``；30s 超时防挂死。"""
    return subprocess.run(
        [str(binary), "-t", "-d", str(run_dir), "-f", str(config_path)],
        capture_output=True,
        text=True,
        timeout=30,
    )

def validate_config(
    config: Mapping[str, Any] | None = None,
    state: Mapping[str, Any] | None = None,
    *,
    path: str | os.PathLike[str] | None = None,
    mihomo: str | os.PathLike[str] | None = None,
) -> ValidationResult:
    """生成 + 写盘 + ``mihomo -t`` 验证；fake-ip 不被支持时回退 redir-host 重生成。

    :param config: store 配置（缺省 ``store.load_config()``）。
    :param state: 运行时状态（缺省 ``store.load_state()``）。
    :param path: 目标文件（缺省 ``run_dir()/mihomo.yaml``）。
    :param mihomo: mihomo 二进制路径（缺省 ``find_mihomo_binary()`` 按优先级查找）。
    :raises GenConfigError: mihomo 二进制缺失（含 ``bin/get-mihomo.sh`` 引导）。
    """
    target = Path(path).expanduser() if path is not None else store.run_dir() / CONFIG_FILENAME
    binary = Path(mihomo).expanduser() if mihomo is not None else find_mihomo_binary()
    if binary is None:
        raise GenConfigError(missing_mihomo_hint())

    # 1. fake-ip 生成 + 验证
    write_config(config, state, path=target, enhanced_mode="fake-ip")
    proc = _run_mihomo_test(binary, target.parent, target)
    if proc.returncode == 0:
        return ValidationResult(ok=True, output=proc.stdout + proc.stderr)

    # 2. fake-ip 不被支持（错误输出提及 fake-ip）→ 回退 redir-host 重生成 + 复验
    combined = proc.stdout + proc.stderr
    if "fake-ip" in combined:
        write_config(config, state, path=target, enhanced_mode="redir-host")
        proc2 = _run_mihomo_test(binary, target.parent, target)
        return ValidationResult(
            ok=proc2.returncode == 0,
            output=proc2.stdout + proc2.stderr,
            fallback=True,
            enhanced_mode="redir-host",
        )

    return ValidationResult(ok=False, output=combined)