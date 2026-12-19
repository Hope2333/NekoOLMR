"""NekoRouter 统一日志子系统（M1 todo 2；纯 stdlib ``logging``，无第三方依赖）。

职责
----
- **组件 logger 工厂**：:func:`get_logger` 只放行 6 个组件名
  （netd / gateway / forward / health / tui / store），非法名抛 :class:`ValueError`。
- **双 sink**：stderr（门控 ``logging.console``）＋ ``logs/nekorouter.log``
  （:class:`~logging.handlers.RotatingFileHandler`，``max_bytes`` 默认 5242880、``backups`` 默认 3）。
- **统一格式**：``%(asctime)s %(levelname)s [%(name)s] %(message)s``。
- **隐私过滤**：:class:`RedactionFilter` 挂在**全部** handler 上，消息体形态、禁键 extra、
  订阅 token、完整 URL、长 base64 载荷（vmess/ssr）一律换成 ``[REDACTED]``。
- **公共原语**：:func:`sanitize_line` 与过滤器同一规则集，供本模块以外的三处复用
  （mihomo.log 写盘前、TUI 日志视图显示前、**全部证据通道**）。

调用规范（照着做，别绕开）
--------------------------
必须：
1. ``init_logging(config, verbose)`` 在进程启动时**调一次**（CLI 已在 ``__main__`` 接好）；
   它可在运行期重复调用（每次重新装配，幂等），但不要在每请求路径上调用。
2. 取 logger 一律 ``get_logger("netd")`` 这类**组件名**；不要自己 ``logging.getLogger(...)``
   另造 logger（那样会绕过本模块挂载的 sink 与过滤器）。
3. 结构化元数据走 **extra 白名单键**——
   ``msg_id`` / ``model`` / ``binding`` / ``status`` / ``latency`` / ``attempt`` /
   ``node`` / ``event`` / ``reason`` / ``session``——它们会以 ``key=str(value)``
   追加到该行行尾（供证据 grep，如 ``session=ses_<uuid4>``）。
4. 记录节点时**只记 alias + host:port**（例如 ``node=hk-01 peer 203.0.113.7:443``）。
5. 任何**非本模块**产出的、要落盘或要显示的文本（mihomo 子进程输出、TUI 读回的历史行、
   证据文件内容）在写盘/显示**之前**必须过 :func:`sanitize_line`。

禁止（禁例）：
- **禁止**把消息体、提示词、上游响应体、图片/文件内容写进日志（``messages`` / ``input`` /
  ``output`` / ``content`` / ``body`` / ``prompt``）——即使传了，过滤器也会置成 ``[REDACTED]``，
  但那是兜底不是许可；调用点就不该把消息体送进来。
- **禁止**把凭证交给日志：ss/ssr/trojan 密码、vmess/tuic uuid、订阅 URL 与其 ``?token=``、
  external-controller secret、``Authorization`` 头。禁键 extra
  （``password`` / ``secret`` / ``token`` / ``uuid`` / ``authorization`` + 上述消息体键）
  会被强制置为 ``[REDACTED]``。
- **禁止**记录完整的 ``https?://`` URL（会被替换成 ``[REDACTED]``）：需要 URL 时只记 host:port。
- **禁止**引入第三方日志库（运行时依赖白名单只有 aiohttp + PyYAML，日志仅 stdlib）。
- **禁止**在 ``/tmp`` 或其它位置另开大文件 sink；运行时产物只落 ``store.logs_dir()``。

保守规则集（评审 M4）与**已知代价**
------------------------------------
规则集（:func:`sanitize_line` 与 :class:`RedactionFilter` 共用）：
``?token=`` 等 query 敏感键值、JSON 形态的禁键值、``Bearer`` 令牌、完整 ``https?://`` URL、
长 base64 串 ``[A-Za-z0-9+/]{40,}={0,2}``、节点链接（``vmess|vless|ss|ssr|trojan|hysteria2|tuic``
scheme 整段脱敏，词边界 ``(?<![A-Za-z0-9_-])`` 防误伤普通单词尾部）。

该规则集刻意「宁多杀不漏」，两处**已知且已获批准**的过度脱敏（勿擅自收紧）：
- 字符类含 ``/``，故**不含点号/下划线的长绝对路径**会被判为载荷
  （实测 ``/data/data/com.termux/files/home/develop/NekoRouter/tests/test_log.py``
  → ``/data/data/com.[REDACTED]_log.py``）。收紧会带来真实载荷漏网风险，故保持字面规则。
- 字符类含全部 hex 字符，故**64 位十六进制串**（``store.generate_secret()`` 的形态）同样被脱敏；
  隐私优先于「store.py docstring 里 hex 不被误伤」的说法（该说法就字面正则而言不成立）。

下游消费者速查
--------------
- todo 7 netd：mihomo stdout/stderr 逐行先 :func:`sanitize_line` 再写 ``logs/mihomo.log``；
  生命周期事件经 ``get_logger("netd")``；mihomo.log 的 handler 同样要挂 :class:`RedactionFilter`。
- todo 9 gateway / todo 10 forward：每请求一行元数据（白名单 extra，含 ``session``／``msg_id``）。
- todo 13/14 TUI：日志视图读回行**显示前**再过一次 :func:`sanitize_line`（双保险）。
- 全部证据落盘（Verification strategy 评审 M5）：写盘前 :func:`sanitize_line`。
"""

from __future__ import annotations

import logging
import logging.handlers
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from . import constants, store

__all__ = [
    "LOG_FILENAME",
    "LOG_FORMAT",
    "REDACTED",
    "COMPONENT_NAMES",
    "EXTRA_WHITELIST",
    "FORBIDDEN_KEYS",
    "RedactionFilter",
    "get_logger",
    "init_logging",
    "sanitize_line",
]

# 日志文件名（位于 store.logs_dir() 下；mihomo.log 由 todo 7 另建，共用同一规则集）
LOG_FILENAME = "nekorouter.log"
LOG_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"
REDACTED = "[REDACTED]"

# 只允许这些组件名（非法名直接报错，避免拼错的 logger 静默丢日志）
COMPONENT_NAMES = ("netd", "gateway", "forward", "health", "tui", "store")

# extra 白名单：只有这些键会被渲染进行尾（其余附加属性一律不渲染）
EXTRA_WHITELIST = (
    "msg_id",
    "model",
    "binding",
    "status",
    "latency",
    "attempt",
    "node",
    "event",
    "reason",
    "session",
)

# 禁键：出现在 extra 上时强制置为 [REDACTED]（消息体形态 + 凭证）
FORBIDDEN_KEYS = (
    "messages",
    "input",
    "output",
    "content",
    "body",
    "prompt",
    "password",
    "secret",
    "token",
    "uuid",
    "authorization",
)

# --- 保守规则集（评审 M4）----------------------------------------------------
# 1) JSON 形态的禁键值（消息体形态 + 凭证键）；值可为 "str" / [数组] / {对象} / 裸标量
_JSON_SECRET_RE = re.compile(
    r'"(messages|input|output|content|body|prompt|password|secret|token|uuid|authorization)"'
    r"\s*:\s*(\"[^\"]*\"|\[[^\]]*\]|\{[^{}]*\}|[^,}\s]+)",
    re.IGNORECASE,
)
# 2) Bearer 令牌
_BEARER_RE = re.compile(r"(Bearer\s+)\S+", re.IGNORECASE)
# 3) 完整 http(s) URL（节点只记 alias + host:port，不记 URL）
_URL_RE = re.compile(r"https?://[^\s\"'<>\\]+")
# 4) query 敏感键值（?token= / &password= ...）
_QUERY_SECRET_RE = re.compile(
    r"([?&](?:token|access_token|password|secret|uuid|key)=)([^\s&\"']+)", re.IGNORECASE
)
# 5) 非 URL 形态的敏感键值（password=xxx / secret: xxx / uuid=xxx）
_KV_SECRET_RE = re.compile(
    r"\b(password|secret|token|uuid|authorization)\s*[:=]\s*\"?([^\s\"',}]+)\"?", re.IGNORECASE
)
# 6) 长 base64 串（vmess/ssr 载荷）。刻意保持计划字面形态：字符类同时覆盖 hex 与含 "/" 的长路径，
#    属已知的过度脱敏（见模块 docstring「已知代价」），不放宽。
_BASE64_RE = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")
# 7) 节点链接按 scheme 整段脱敏（todo 2 B 项裁决）：vmess/vless/ss/ssr/trojan/hysteria2/tuic。
#    词边界 (?<![A-Za-z0-9_-]) 是硬要求：否则普通单词尾部（address://127.0.0.1:7890）会被 ss:// 误判。
_NODE_LINK_RE = re.compile(r"(?<![A-Za-z0-9_-])(?:vmess|vless|ss|ssr|trojan|hysteria2|tuic)://[^\s]+")

# LogRecord 的标准属性；用于把「extra 附加属性」与标准字段区分开。
# message / asctime 由 Formatter 在过滤器之后写入，同样必须视为标准字段——
# 否则后跑的 handler 会把前一个 handler 已写好的 asctime 洗成 [REDACTED]。
_STANDARD_ATTRS = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
    "taskName",
}


def sanitize_line(line: str) -> str:
    """按保守规则集脱敏单行文本；**幂等**（对已过滤文本再过滤结果不变），返回 ``str``。

    供三处复用：mihomo 子进程输出写盘前（todo 7）、TUI 日志视图显示前（todo 14）、
    全部证据通道落盘前（Verification strategy 评审 M5）。非 ``str`` 入参先 ``str()`` 归一。
    """
    text = line if isinstance(line, str) else str(line)
    text = _JSON_SECRET_RE.sub(lambda m: f'"{m.group(1)}":{REDACTED}', text)
    text = _BEARER_RE.sub(lambda m: m.group(1) + REDACTED, text)
    text = _URL_RE.sub(REDACTED, text)
    text = _QUERY_SECRET_RE.sub(lambda m: m.group(1) + REDACTED, text)
    text = _KV_SECRET_RE.sub(lambda m: f"{m.group(1)}={REDACTED}", text)
    text = _BASE64_RE.sub(REDACTED, text)
    text = _NODE_LINK_RE.sub(REDACTED, text)
    return text


class RedactionFilter(logging.Filter):
    """脱敏过滤器：**挂在本模块创建的每一个 handler 上**，且永不丢弃记录。

    两件事：① 消息经 :func:`sanitize_line` 洗过（消息体形态/凭证/URL/base64 一律 [REDACTED]）；
    ② 禁键 extra 属性就地置为 ``[REDACTED]``（即便调用点误传了凭证，也不会有明文落到 sink）。
    非白名单的其它 extra **不渲染**，故其明文同样不会进日志。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        record.msg = sanitize_line(message if isinstance(message, str) else str(message))
        record.args = ()
        for key in FORBIDDEN_KEYS:
            if key in _STANDARD_ATTRS:
                continue
            if hasattr(record, key):
                setattr(record, key, REDACTED)
        return True


class _RedactingFormatter(logging.Formatter):
    """统一格式 + 白名单 extra 以 ``key=value`` 追加行尾（供证据 grep）。"""

    def format(self, record: logging.LogRecord) -> str:
        rendered = super().format(record)
        extras = [
            f"{key}={getattr(record, key)}" for key in EXTRA_WHITELIST if hasattr(record, key)
        ]
        if extras:
            rendered = f"{rendered} {' '.join(extras)}"
        return rendered


def get_logger(name: str) -> logging.Logger:
    """返回组件 logger；``name`` 必须是 :data:`COMPONENT_NAMES` 之一，否则抛 :class:`ValueError`。

    返回的 logger ``name`` 就是组件名本身，故日志行里的 ``[%(name)s]``
    渲染为 ``[netd]`` / ``[gateway]`` …… 便于人眼与证据 grep 直接对齐组件。
    """
    if name not in COMPONENT_NAMES:
        raise ValueError(f"未知日志组件名 {name!r}；允许：{'/'.join(COMPONENT_NAMES)}")
    return logging.getLogger(name)


def _logging_section(config: Any) -> dict[str, Any]:
    """取 ``config['logging']`` 段并用 ``store.DEFAULT_CONFIG`` 补齐缺省（缺段/None 亦可）。"""
    section: dict[str, Any] = dict(store.DEFAULT_CONFIG["logging"])
    if isinstance(config, Mapping):
        given = config.get("logging")
        if isinstance(given, Mapping):
            section.update(given)
    return section


def init_logging(config: Any, verbose: bool = False) -> None:
    """日志子系统**唯一装配入口**：建立 sink、挂过滤器、逐组件设置级别。

    :param config: 完整配置（读 ``config['logging']``；缺段时回落 ``store.DEFAULT_CONFIG``）。
    :param verbose: ``True`` 时把级别压到 DEBUG（对应 CLI ``--verbose``），覆盖 config 的 ``level``。

    幂等语义：**每次调用都重新装配**——先关闭旧 handler 再挂新的，故重复调用不会让 handler
    数量增长、也不会重复写行。没有「已初始化就直接返回」的短路（那会让重复调用后
    handler 被外部摘除时静默丢日志）。
    """
    section = _logging_section(config)
    level_name = str(section.get("level", "INFO")).upper()
    level = getattr(logging, level_name, None)
    if not isinstance(level, int):
        level = logging.INFO
    if verbose:
        level = logging.DEBUG

    handlers: list[logging.Handler] = []

    if bool(section.get("console", True)):
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(_RedactingFormatter(LOG_FORMAT))
        console.addFilter(RedactionFilter())
        handlers.append(console)

    if bool(section.get("file", True)):
        # 统一落本仓状态目录（constants.STATE_DIR/logs），不再写旧 nekorouter 目录
        path = Path(constants.STATE_DIR) / "logs" / LOG_FILENAME
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            path,
            maxBytes=int(section.get("max_bytes", 5242880)),
            backupCount=int(section.get("backups", 3)),
            encoding="utf-8",  # Termux 上 locale 常为 C，必须显式 utf-8，否则中文日志抛错
        )
        file_handler.setFormatter(_RedactingFormatter(LOG_FORMAT))
        file_handler.addFilter(RedactionFilter())
        handlers.append(file_handler)

    for name in COMPONENT_NAMES:
        logger = get_logger(name)
        for handler in logger.handlers:
            try:
                handler.close()
            except Exception:  # noqa: BLE001 - 关闭旧 handler 失败不得影响装配
                pass
        logger.handlers = list(handlers)
        logger.setLevel(level)
        # 不外传：记录不得经 root logger 泄漏到本模块未挂过滤器的 handler
        logger.propagate = False
