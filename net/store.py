"""NekoRouter 配置与运行时状态存储层。

职责（M1 todo 1）：
- 读写/校验 ``~/.config/nekorouter/config.yaml``；文件不存在时从内置模板 ``DEFAULT_CONFIG``
  生成（目录 0700、文件 0600）。
- 建立运行时目录 ``~/.local/share/nekorouter/{mihomo,logs,run}``（全部 0700，含 run/）。
- 读写运行时状态 ``~/.local/share/nekorouter/run/state.json``（0600）：``msg_seq`` 单调递增、
  ``secret`` 一次生成后持久。

本模块**不含业务逻辑**：不启进程、不发网络请求、不装配日志。

下游消费者速查（避免各 todo 重复猜测口径）
----------------------------------------
- todo 6 netd configgen：``load_state()["secret"]`` 即 mihomo external-controller 的 secret（A5）；
  逐个 ``config["bindings"]`` 生成 selector 组 + listener。
- todo 9 gateway：``load_config()`` 需**每请求重读**（enabled/binding 即时生效，评审 M3）；
  x-opencode-request 的 msg_seq 走 write-ahead：``load_state()`` → ``next_msg_seq(state)`` →
  ``save_state(state)``，**先写回磁盘再服务请求**（防崩溃后复用旧值）。
- todo 10 forwarder / todo 16 nodeguard：``bindings[name]["node"]`` 取值语义为
  ``""``（未指派）| 节点名 | ``"pool:auto"``（池首自动，todo 16 消费）。
- 保留名 ``"direct"`` **不是** binding：``models[<id>]["binding"] == "direct"`` 表示直连、
  不生成 listener（故模板 ``bindings`` 中没有 direct；todo 6 的「listener 数 == binding 数」据此成立）。
"""

from __future__ import annotations

import copy
import json
import os
import secrets
import tempfile
from collections.abc import Iterable, Mapping, MutableMapping
from pathlib import Path
from typing import Any

import yaml

__all__ = [
    "APP_NAME",
    "CONFIG_FILENAME",
    "STATE_FILENAME",
    "DIRECT_BINDING",
    "MUSE_BINDING",
    "POOL_AUTO",
    "MUSE_PROBE_ON_DEMAND",
    "DEFAULT_CONFIG",
    "NEW_STATE_MSG_SEQ",
    "StoreError",
    "ConfigError",
    "StateError",
    "config_dir",
    "config_path",
    "data_dir",
    "mihomo_dir",
    "logs_dir",
    "run_dir",
    "state_path",
    "ensure_runtime_dirs",
    "generate_secret",
    "new_state",
    "validate_config",
    "load_config",
    "save_config",
    "load_state",
    "save_state",
    "next_msg_seq",
    "default_model_entry",
    "ensure_models",
]

# --- 常量 -------------------------------------------------------------------

APP_NAME = "nekorouter"
CONFIG_FILENAME = "config.yaml"
STATE_FILENAME = "state.json"

# 保留绑定名：直连（不生成 listener）
DIRECT_BINDING = "direct"
# 模板内置的模型绑定名（muse 系模型默认走它）
MUSE_BINDING = "muse"
# 绑定节点取值：由 todo 16 的备援池选出池首
POOL_AUTO = "pool:auto"
# muse 探针仅在按需时发起（红线：无周期性 muse 流量）
MUSE_PROBE_ON_DEMAND = "on-demand"

DIR_MODE = 0o700
FILE_MODE = 0o600

_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_LOOPBACK_LISTEN = ("127.0.0.1", "::1", "localhost")

# 运行时目录（相对 data_dir()）：mihomo/ 放二进制与生成配置，logs/ 放日志，run/ 放状态与 mihomo.yaml
RUNTIME_SUBDIRS = ("mihomo", "logs", "run")

# 用户自有数据段：这些段不做默认值深合并（否则用户无法清空 models/bindings/nodes/subscriptions）
_USER_OWNED_SECTIONS = ("models", "bindings", "nodes", "subscriptions")

# 全新状态的 msg_seq 起点（重启归零只发生在删除 state.json 时）
NEW_STATE_MSG_SEQ = 0

# 内置配置模板。
# 注意：下面必须保持为**纯字面量**（不可引用上面的常量）——todo 1 的取证脚本用 ast 抽取本字面量
# 来验证生成的 config.yaml 与之等价；tests/test_store.py 断言字面量与常量取值一致。
# ``notify`` 段与 ``zone/notify.py`` 的 ``DEFAULT_NOTIFY`` 必须逐项一致（test_notify.py 断言防漂移）。
DEFAULT_CONFIG: dict[str, Any] = {
    "router": {
        "listen": "127.0.0.1",
        "port": 8317,
        "retry": 2,
        "translate_responses": False,
        "passthrough_session_header": False,
    },
    "models": {},
    "bindings": {
        "muse": {"node": ""},
    },
    "nodes": [],
"subscriptions": [],
    "api_keys": [],
    "attach": {
        "port": 8318,
        "path": "",
    },
    "health": {
        "probe_interval": 600,
        "pool_size": 5,
        "muse_probe": "on-demand",
        "ip_ttl": 600,
        "free_tier_rotate_ttl": 3600,
    },
    "privacy": {
        "https_only": True,
        "body_variation": True,
        "per_ip_sessions": True,
        "redact_logs": True,
    },
    "logging": {
        "level": "INFO",
        "file": True,
        "console": True,
        "max_bytes": 5242880,
        "backups": 3,
    },
    "cache": {
        "enabled": False,
        "ttl_seconds": 3600,
        "max_entries": 256,
    },
    "notify": {
        "enabled": True,
        "cooldown": 300.0,
        "available_floor": 1,
        "heartbeat_max_age": 90.0,
        "morgue_ratio": 0.5,
        "morgue_min_group": 2,
        "gate3_failures": 3,
    },
}


# --- 异常 -------------------------------------------------------------------


class StoreError(Exception):
    """存储层可读错误基类（CLI 捕获后打印单行提示，不吐裸 traceback）。"""


class ConfigError(StoreError):
    """配置文件缺失/不可读/损坏/校验不通过。"""


class StateError(StoreError):
    """运行时状态文件不可读/损坏/取值非法。"""


# --- 路径 -------------------------------------------------------------------


def _home() -> Path:
    """当前用户主目录。展开 ``~`` 而非读取常量，使测试可经 ``HOME`` 覆盖。"""
    return Path(os.path.expanduser("~"))


def config_dir() -> Path:
    """配置目录 ``~/.config/nekorouter``。"""
    return _home() / ".config" / APP_NAME


def config_path() -> Path:
    """配置文件 ``~/.config/nekorouter/config.yaml``。"""
    return config_dir() / CONFIG_FILENAME


def data_dir() -> Path:
    """运行时数据根目录 ``~/.local/share/nekorouter``。"""
    return _home() / ".local" / "share" / APP_NAME


def mihomo_dir() -> Path:
    """mihomo 二进制目录 ``.../nekorouter/mihomo``。"""
    return data_dir() / "mihomo"


def logs_dir() -> Path:
    """日志目录 ``.../nekorouter/logs``。"""
    return data_dir() / "logs"


def run_dir() -> Path:
    """运行目录 ``.../nekorouter/run``（0700；放 state.json、生成的 mihomo.yaml）。"""
    return data_dir() / "run"


def state_path() -> Path:
    """运行时状态 ``.../nekorouter/run/state.json``。"""
    return run_dir() / STATE_FILENAME


# --- 低层工具 ---------------------------------------------------------------


def _typename(value: Any) -> str:
    if value is None:
        return "空值(null)"
    if isinstance(value, bool):
        return "布尔值"
    if isinstance(value, int):
        return "整数"
    if isinstance(value, float):
        return "浮点数"
    if isinstance(value, str):
        return "字符串"
    if isinstance(value, Mapping):
        return "映射"
    if isinstance(value, (list, tuple)):
        return "列表"
    return type(value).__name__


def _ensure_dir(path: Path, mode: int) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
        os.chmod(path, mode)
    except OSError as exc:
        raise StoreError(f"无法创建/设置目录 {path}（权限 {mode:04o}）：{exc}") from exc


def _atomic_write(path: Path, text: str, mode: int) -> None:
    """同目录临时文件 + os.replace 原子落盘，并强制 ``mode``（不依赖 umask）。"""
    _ensure_dir(path.parent, DIR_MODE)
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
        raise StoreError(f"无法设置文件权限 {path}（权限 {mode:04o}）：{exc}") from exc


def ensure_runtime_dirs(base: Path | None = None) -> dict[str, Path]:
    """创建运行时目录树 ``{mihomo,logs,run}``（均 0700），返回各目录路径。"""
    root = Path(base) if base is not None else data_dir()
    created: dict[str, Path] = {}
    for name in RUNTIME_SUBDIRS:
        target = root / name
        _ensure_dir(target, DIR_MODE)
        created[name] = target
    return created


# --- 校验 -------------------------------------------------------------------


def _as_map(value: Any, where: str, errors: list[str]) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return value
    errors.append(f"{where} 必须是映射，实际是 {_typename(value)}")
    return None


def _check_bool(value: Any, where: str, errors: list[str]) -> None:
    if not isinstance(value, bool):
        errors.append(f"{where} 必须是布尔值（true/false），实际是 {_typename(value)}")


def _check_int(
    value: Any,
    where: str,
    errors: list[str],
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> None:
    if value is None:
        errors.append(f"{where} 缺失或为 null")
        return
    # 注意：bool 是 int 的子类，须显式排除，否则 true 会被当成 1
    if isinstance(value, bool) or not isinstance(value, int):
        errors.append(f"{where} 必须是整数，实际是 {_typename(value)}")
        return
    if minimum is not None and value < minimum:
        errors.append(f"{where}={value} 小于下限 {minimum}")
    if maximum is not None and value > maximum:
        errors.append(f"{where}={value} 超过上限 {maximum}")


def _check_number(
    value: Any,
    where: str,
    errors: list[str],
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> None:
    """连续量校验（int/float 皆可；bool 显式排除，理由同 :func:`_check_int`）。"""
    if value is None:
        errors.append(f"{where} 缺失或为 null")
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append(f"{where} 必须是数值，实际是 {_typename(value)}")
        return
    if minimum is not None and value < minimum:
        errors.append(f"{where}={value} 小于下限 {minimum}")
    if maximum is not None and value > maximum:
        errors.append(f"{where}={value} 超过上限 {maximum}")


def validate_config(config: Mapping[str, Any]) -> dict[str, Any]:
    """全量校验配置，返回同一内容的新 dict；有问题抛 :class:`ConfigError`（一次列出全部问题）。

    校验收紧之处（对应计划红线）：``router.listen`` 仅允许本机回环、
    ``health.muse_probe`` 仅允许 ``"on-demand"``（无周期性 muse 探测）。
    """
    if not isinstance(config, Mapping):
        raise ConfigError(f"配置根必须是映射，实际是 {_typename(config)}")

    errors: list[str] = []
    known_sections = ("router", "models", "bindings", "nodes", "subscriptions", "health", "privacy", "logging")
    for section in known_sections:
        if section not in config:
            errors.append(f"缺少配置段 {section!r}（删除 {CONFIG_FILENAME} 可重建内置模板）")

    router = _as_map(config.get("router"), "router", errors)
    if router is not None:
        listen = router.get("listen")
        if not isinstance(listen, str) or not listen.strip():
            errors.append("router.listen 必须是非空字符串（只允许本机回环：127.0.0.1 / ::1 / localhost）")
        elif listen.strip() not in _LOOPBACK_LISTEN:
            errors.append(
                f"router.listen={listen!r} 不是本机回环地址；本项目红线是所有监听只绑本机"
                f"（允许值：{' / '.join(_LOOPBACK_LISTEN)}）"
            )
        _check_int(router.get("port"), "router.port", errors, minimum=1, maximum=65535)
        _check_int(router.get("retry"), "router.retry", errors, minimum=0, maximum=10)
        _check_bool(router.get("passthrough_session_header"), "router.passthrough_session_header", errors)

    bindings = _as_map(config.get("bindings"), "bindings", errors)
    binding_names = set(bindings) if bindings is not None else set()
    if bindings is not None:
        for name, entry in bindings.items():
            if not isinstance(name, str) or not name:
                errors.append("bindings 的键必须是非空字符串（绑定名）")
                continue
            where = f"bindings.{name}"
            if name == DIRECT_BINDING:
                errors.append(f"{where} 是保留名，不得在 bindings 中定义（direct 表示直连、不生成 listener）")
                continue
            entry_map = _as_map(entry, where, errors)
            if entry_map is None:
                continue
            if "node" not in entry_map:
                errors.append(f"{where}.node 缺失（空串表示尚未指派）")
                continue
            node = entry_map["node"]
            if not isinstance(node, str):
                errors.append(
                    f"{where}.node 必须是字符串（节点名 / {POOL_AUTO!r} / 空串表示尚未指派 / "
                    f"链式 '段1|段2'，'|' 分隔首可用者胜），实际是 {_typename(node)}"
                )
            elif "|" in node:
                # 2026-09 冻结子集：链式绑定语法（'pool:auto|direct' / '节点A|direct'）
                segments = node.split("|")
                if any(not seg for seg in segments):
                    errors.append(
                        f"{where}.node 链式绑定含空段（'|' 分隔，各段不得为空）：{node!r}"
                    )
                for i, seg in enumerate(segments):
                    if seg == "direct" and (i != len(segments) - 1 or len(segments) == 1):
                        errors.append(
                            f"{where}.node 链式绑定 direct 只能作为末段兜底：{node!r}"
                        )
            elif node == "direct":
                errors.append(f"{where}.node direct 只能作为链式绑定的末段兜底：{node!r}")

    models = _as_map(config.get("models"), "models", errors)
    if models is not None:
        for model_id, entry in models.items():
            if not isinstance(model_id, str) or not model_id:
                errors.append("models 的键必须是非空字符串（模型 id 逐字透传，不得改写）")
                continue
            where = f"models.{model_id}"
            entry_map = _as_map(entry, where, errors)
            if entry_map is None:
                continue
            if "enabled" not in entry_map:
                errors.append(f"{where}.enabled 缺失")
            else:
                _check_bool(entry_map["enabled"], f"{where}.enabled", errors)
            binding = entry_map.get("binding")
            if not isinstance(binding, str) or not binding:
                errors.append(f"{where}.binding 必须是非空字符串（{DIRECT_BINDING!r} 或 bindings 键名）")
            elif binding != DIRECT_BINDING and binding not in binding_names:
                errors.append(
                    f"{where}.binding={binding!r} 未在 bindings 中定义（允许：{DIRECT_BINDING!r} 或 "
                    f"{sorted(binding_names)}）"
                )

    for key in ("nodes", "subscriptions"):
        value = config.get(key)
        if not isinstance(value, list):
            errors.append(f"{key} 必须是列表，实际是 {_typename(value)}")
            continue
        for index, item in enumerate(value):
            if key == "nodes" and not isinstance(item, Mapping):
                errors.append(f"{key}[{index}] 必须是映射，实际是 {_typename(item)}")
            elif key == "subscriptions" and not isinstance(item, str):
                errors.append(f"{key}[{index}] 必须是 URL 字符串，实际是 {_typename(item)}")

    health = _as_map(config.get("health"), "health", errors)
    if health is not None:
        _check_int(health.get("probe_interval"), "health.probe_interval", errors, minimum=1)
        _check_int(health.get("pool_size"), "health.pool_size", errors, minimum=1)
        _check_int(health.get("ip_ttl"), "health.ip_ttl", errors, minimum=1)
        _check_int(
            health.get("free_tier_rotate_ttl"), "health.free_tier_rotate_ttl", errors, minimum=1
        )
        muse_probe = health.get("muse_probe")
        if muse_probe != MUSE_PROBE_ON_DEMAND:
            errors.append(
                f"health.muse_probe 只能是 {MUSE_PROBE_ON_DEMAND!r}（实际 {muse_probe!r}）；"
                f"本项目红线是 muse 零周期性流量，仅在按需时探测"
            )

    privacy = _as_map(config.get("privacy"), "privacy", errors)
    if privacy is not None:
        for key in ("https_only", "body_variation", "per_ip_sessions", "redact_logs"):
            if key not in privacy:
                errors.append(f"privacy.{key} 缺失")
            else:
                _check_bool(privacy[key], f"privacy.{key}", errors)

    logging_section = _as_map(config.get("logging"), "logging", errors)
    if logging_section is not None:
        level = logging_section.get("level")
        if not isinstance(level, str) or level.upper() not in _LOG_LEVELS:
            errors.append(f"logging.level 必须是 {'/'.join(_LOG_LEVELS)} 之一，实际是 {level!r}")
        for key in ("file", "console"):
            if key not in logging_section:
                errors.append(f"logging.{key} 缺失")
            else:
                _check_bool(logging_section[key], f"logging.{key}", errors)
        _check_int(logging_section.get("max_bytes"), "logging.max_bytes", errors, minimum=1)
        _check_int(logging_section.get("backups"), "logging.backups", errors, minimum=0)

    notify_section = _as_map(config.get("notify"), "notify", errors)
    if notify_section is not None:
        # 只校验**出现的**键：缺键由 ``zone/notify.py`` 的 DEFAULT_NOTIFY 兜底，旧配置向前兼容。
        if "enabled" in notify_section:
            _check_bool(notify_section["enabled"], "notify.enabled", errors)
        # 计数项：0 会让对应告警永不触发或首个失败即告警，故一律要求下限。
        for count_key, count_min in (
            ("available_floor", 1),
            ("morgue_min_group", 2),
            ("gate3_failures", 1),
        ):
            if count_key in notify_section:
                _check_int(notify_section[count_key], f"notify.{count_key}", errors, minimum=count_min)
        # 连续量：冷却/心跳阈值（秒）与团灭占比。
        for num_key, num_min, num_max in (
            ("cooldown", 0, None),
            ("heartbeat_max_age", 1, None),
            ("morgue_ratio", 0, 1),
        ):
            if num_key in notify_section:
                _check_number(
                    notify_section[num_key],
                    f"notify.{num_key}",
                    errors,
                    minimum=num_min,
                    maximum=num_max,
                )

    if errors:
        raise ConfigError("配置校验失败：\n  - " + "\n  - ".join(errors))
    return dict(config)


# --- 配置读写 ---------------------------------------------------------------


def _describe_yaml_error(exc: yaml.YAMLError) -> str:
    """把 PyYAML 异常转成单行可读描述（行/列 + 原因），避免向上抛裸 traceback。"""
    mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
    problem = getattr(exc, "problem", None) or getattr(exc, "context", None)
    parts: list[str] = []
    if mark is not None:
        parts.append(f"第 {mark.line + 1} 行第 {mark.column + 1} 列")
    if problem:
        parts.append(str(problem).strip())
    if not parts:
        return str(exc).replace("\n", " ").strip()
    return " ".join(parts)


def _parse_yaml(text: str, path: Path) -> Any:
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(
            f"配置解析失败（{path}）：{_describe_yaml_error(exc)}；"
            f"修复该文件或删除它以重建内置模板"
        ) from exc


def _merge_defaults(data: Mapping[str, Any]) -> dict[str, Any]:
    """用内置模板补齐缺失字段（向前兼容新增配置项）。

    用户自有数据段（models/bindings/nodes/subscriptions）整体以文件为准，不合并——否则用户
    无法清空它们。段内缺失的**标量配置项**按模板补齐。
    """
    merged = copy.deepcopy(DEFAULT_CONFIG)
    for key, value in data.items():
        if key in _USER_OWNED_SECTIONS:
            merged[key] = value
        elif isinstance(merged.get(key), dict) and isinstance(value, Mapping):
            merged[key].update(value)
        else:
            merged[key] = value
    return merged


def load_config(path: str | os.PathLike[str] | None = None, *, create: bool = True) -> dict[str, Any]:
    """加载并校验配置；文件不存在时按内置模板生成（0600）。

    :param path: 配置文件路径，缺省为 :func:`config_path`。
    :param create: 文件不存在时是否生成模板；``False`` 则抛 :class:`ConfigError`。
    """
    target = Path(path).expanduser() if path is not None else config_path()
    if not target.exists():
        if not create:
            raise ConfigError(f"配置文件不存在：{target}")
        config = copy.deepcopy(DEFAULT_CONFIG)
        save_config(config, target)
        return config

    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"无法读取配置文件 {target}：{exc}") from exc

    data = _parse_yaml(text, target)
    if data is None:
        raise ConfigError(f"配置文件为空：{target}（删除该文件可重建内置模板）")
    if not isinstance(data, Mapping):
        raise ConfigError(f"配置根必须是映射，实际是 {_typename(data)}：{target}")

    config = _merge_defaults(data)
    validate_config(config)
    return config


def save_config(config: Mapping[str, Any], path: str | os.PathLike[str] | None = None) -> Path:
    """先校验再原子写盘（目录 0700、文件 0600），返回落盘路径。"""
    target = Path(path).expanduser() if path is not None else config_path()
    validate_config(config)
    text = yaml.safe_dump(dict(config), allow_unicode=True, sort_keys=False, default_flow_style=False)
    _atomic_write(target, text, FILE_MODE)
    return target


# --- 运行时状态 -------------------------------------------------------------


def generate_secret(nbytes: int = 32) -> str:
    """生成持久化的 external-controller secret（32 字节 → 64 个十六进制字符）。

    刻意使用 hex 而非 base64：日志子系统的保守脱敏规则会把长 base64 串判为凭证载荷
    （评审 M4），hex 形态不会被误伤，同时保持等强度随机性。
    """
    return secrets.token_hex(nbytes)


def new_state() -> dict[str, Any]:
    """全新运行时状态（``msg_seq`` 从 0 起、secret 新生成、usage 空结构）。"""
    return {
        "msg_seq": NEW_STATE_MSG_SEQ,
        "secret": generate_secret(),
        "usage": {"models": {}, "bindings": {}},
        "sessions": {},
    }


def _check_msg_seq(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise StateError(f"{where} 必须是非负整数（msg_seq 单调递增），实际是 {value!r}")
    return value


def load_state(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """读取运行时状态（无进程内缓存：每次都从磁盘读取，故拿到的一定是最新落盘值）。

    文件不存在 → 生成 :func:`new_state` 并落盘；``secret`` 缺失 → 补生成并落盘（一次生成、长期持久）。
    """
    target = Path(path).expanduser() if path is not None else state_path()
    if not target.exists():
        state = new_state()
        save_state(state, target)
        return state

    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise StateError(f"无法读取运行时状态 {target}：{exc}") from exc

    stripped = text.strip()
    if not stripped:
        raise StateError(f"运行时状态文件为空：{target}（删除该文件可重建）")
    try:
        data = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise StateError(
            f"运行时状态解析失败（{target}）：第 {exc.lineno} 行第 {exc.colno} 列 {exc.msg}；"
            f"删除该文件可重建（msg_seq 归零）"
        ) from exc
    if not isinstance(data, Mapping):
        raise StateError(f"运行时状态根必须是映射，实际是 {_typename(data)}：{target}")

    state = dict(data)
    changed = False
    secret = state.get("secret")
    if not isinstance(secret, str) or not secret:
        state["secret"] = generate_secret()
        changed = True
    if "msg_seq" not in state:
        state["msg_seq"] = NEW_STATE_MSG_SEQ
        changed = True
    if "usage" not in state:
        state["usage"] = {"models": {}, "bindings": {}}
        changed = True
    if "sessions" not in state:
        state["sessions"] = {}
        changed = True
        state["usage"] = {"models": {}, "bindings": {}}
        changed = True
    _check_msg_seq(state["msg_seq"], "state.msg_seq")
    if changed:
        save_state(state, target)
    return state


def save_state(state: Mapping[str, Any], path: str | os.PathLike[str] | None = None) -> Path:
    """原子写盘运行时状态（0600），返回落盘路径。未知字段原样保留。"""
    target = Path(path).expanduser() if path is not None else state_path()
    if not isinstance(state, Mapping):
        raise StateError(f"state 必须是映射，实际是 {_typename(state)}")
    _check_msg_seq(state.get("msg_seq"), "state.msg_seq")
    secret = state.get("secret")
    if not isinstance(secret, str) or not secret:
        raise StateError("state.secret 必须是非空字符串（应为 generate_secret() 的持久值）")
    text = json.dumps(dict(state), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    _atomic_write(target, text, FILE_MODE)
    return target


def next_msg_seq(state: MutableMapping[str, Any]) -> int:
    """就地把 ``state['msg_seq']`` 加一并返回新值（纯内存、无 I/O、无 await 间隙）。

    调用方（todo 9 gateway）必须在**服务请求之前**用 :func:`save_state` 写回磁盘
    （write-ahead），否则崩溃重启后旧值会被复用、会话号出现重复。
    """
    _check_msg_seq(state.get("msg_seq"), "state.msg_seq")
    state["msg_seq"] = int(state["msg_seq"]) + 1
    return state["msg_seq"]


# --- 模型默认项 -------------------------------------------------------------


def default_model_entry(model_id: str) -> dict[str, Any]:
    """新模型的默认项：``enabled=true``；``muse-*`` 默认绑定 ``muse``，其余 ``direct``。"""
    if not isinstance(model_id, str) or not model_id:
        raise ConfigError("模型 id 必须是非空字符串")
    binding = MUSE_BINDING if model_id.startswith("muse-") else DIRECT_BINDING
    return {"enabled": True, "binding": binding}


def ensure_models(config: MutableMapping[str, Any], model_ids: Iterable[str]) -> list[str]:
    """把模型 id 并入 ``config['models']``，只补缺失项（已存在项的 enabled/binding 不动）。

    :return: 本次新增的模型 id 列表（供调用方决定是否 :func:`save_config`）。
    """
    models = config.get("models")
    if not isinstance(models, MutableMapping):
        raise ConfigError("config['models'] 必须是映射")
    added: list[str] = []
    for model_id in model_ids:
        if model_id not in models:
            models[model_id] = default_model_entry(model_id)
            added.append(model_id)
    return added
