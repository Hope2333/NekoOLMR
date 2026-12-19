"""log 模块测试（todo 2 红测）。

本文件是 todo 2 的 **RED 阶段**产物：先钉死日志子系统的对外契约，绿测阶段实现
``src/nekorouter/log.py`` 使其满足。计划参考：``.omo/plans/nekorouter.md`` todo 2。

钉死的契约（绿测实现须逐条满足）
--------------------------------
C1  ``init_logging(config, verbose=False)`` 是唯一装配入口；**每次调用都重新装配**
    （本文件在用例之间清空 handler，故「已初始化就直接 return」的写法会在第二个用例上失败）；
    重复调用不得让 handler 数量增长、不得重复写行（幂等）。
C2  ``get_logger(name)`` 只接受 6 个组件名（netd/gateway/forward/health/tui/store），
    返回 ``logging.Logger`` 且 ``logger.name == name``；非法名抛 ``ValueError``。
C3  装配后每个组件 logger ``propagate is False``，级别由 config 的 ``logging.level`` 决定，
    ``verbose=True`` 时降到 DEBUG；handler 挂在组件 logger 上（不依赖 root logger）。
C4  sink：console = stderr StreamHandler；file = RotatingFileHandler 写
    ``store.logs_dir()/nekorouter.log``，``maxBytes=logging.max_bytes``、
    ``backupCount=logging.backups``、utf-8 编码。``logging.file`` / ``logging.console``
    为 false 时对应 sink 不存在（不产文件 / 不写 stderr）。
C5  格式常量 ``LOG_FORMAT == "%(asctime)s %(levelname)s [%(name)s] %(message)s"``。
C6  每个 handler 都挂 ``RedactionFilter``；filter 永不丢弃记录（返回真值）。
C7  extra 白名单 ``msg_id/model/binding/status/latency/attempt/node/event/reason/session`` 以
    ``key=str(value)`` 追加到消息尾部（供证据 grep）；禁键（messages/input/output/content/body/
    prompt/password/secret/token/uuid/authorization）在记录上被置为 ``REDACTED``，明文永不落盘；
    白名单之外的其它 extra 不渲染（不泄漏）。
C8  ``sanitize_line(line) -> str`` 与 RedactionFilter 用同一规则集：``?token=`` 等敏感键值、
    明文 password/secret/uuid、完整 ``https?://`` URL、长 base64 串
    （``[A-Za-z0-9+/]{40,}={0,2}``，vmess/ssr 载荷）一律换成 ``REDACTED``；
    **host:port 与节点 alias 必须保留**（误杀会毁掉 todo 7/14 的可用日志）；幂等。

规格归属速查：C1→todo 2「init_logging 单入口」；C2/C3/C5→「组件 logger 工厂 + 格式」；
C4→「双 sink + 5MB×3 轮转」；C6/C8→「RedactionFilter + 保守规则集（评审 M4）」；
C7→「extra 白名单 + 节点只记 alias+host:port」；C8 的 sanitize_line 供 todo 7（mihomo.log 写盘前）、
todo 14（TUI 显示前）与全部证据通道（Verification strategy 评审 M5）复用。
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

import net
from net import constants, log, store

REPO_ROOT = Path(__file__).resolve().parents[1]
# 当前被测包的根目录（src，或红测自检用的 scratch 包），供 CLI 子进程复用同一实现
PKG_ROOT = Path(net.__file__).resolve().parent.parent

COMPONENT_NAMES = ("netd", "gateway", "forward", "health", "tui", "store")

# extra 白名单（C7）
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
# 禁键（C7；计划原文「messages/input/output/content/body/prompt/password/secret/token/uuid 等」）
FORBIDDEN_EXTRA_KEYS = (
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

# 日志行格式正则：asctime（容忍 "," / "." 毫秒）+ 级别 + [组件名] + 消息
FORMAT_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[,.]\d{1,6})?"
    r"\s+(?:DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+\[([^\]]+)\]\s+\S"
)

# 测试哨兵与凭证样本（全部为自造假值，不含真实凭证）
SENTINEL = "S3NT1NEL9f2a"
TOKEN_SECRET = "TOKENSECRET9f2a"
PASS_SECRET = "PASSSECRET9f2a"
UUID_SECRET = "UUIDSECRET9f2a"
BODY_SECRET = "BODYSECRET9f2a"
EXTRA_SECRET = "EXTRASECRET9f2a"
# vmess/ssr 典型载荷：混合大小写 + 数字 + 结尾 "="，长度远超 40
VMESS_PAYLOAD = "Vm0wd2QyUXlVWGxWV0d4V1YwZDRWMVl3WkRSV01WbDNXa1JTVjAxV2JETlhhMUpUVjBaS2RHVkdXbFpOCg=="
# 边界样本：39 个 [A-Za-z0-9] 字符（`{40,}` 的门槛之下，不得被误杀）
ALNUM_39 = "Zx9" * 13
# 64 个十六进制字符（= store.generate_secret() 的形态；见 test_sanitize_line_hex_secret_form_redacted_too）
HEX_64 = "0123456789abcdef" * 4
# 节点 alias 与 host:port（必须保留，不得误杀）
NODE_ALIAS = "hk-01"
HOST_PORT = "203.0.113.7:443"
LOOPBACK_PORT = "127.0.0.1:7890"


# --- 夹具与助手 --------------------------------------------------------------


@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    """把 HOME 指向 tmp，使 config/logs/run 全部落在临时目录，绝不触碰真实用户目录。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    # 本仓状态目录在 import 期固化，测试同步指向 tmp 下的 state/logs
    monkeypatch.setattr(constants, "STATE_DIR", home / ".local" / "share" / "neko-olmr" / "net")
    return home


def _target_loggers() -> dict[str, logging.Logger]:
    """需要隔离的 logger 集合：6 个组件名 + 名字以 nekorouter 开头的 + root。"""
    targets: dict[str, logging.Logger] = {name: logging.getLogger(name) for name in COMPONENT_NAMES}
    targets["<root>"] = logging.getLogger()
    for name, obj in list(logging.Logger.manager.loggerDict.items()):
        if isinstance(obj, logging.Logger) and name.startswith("nekorouter"):
            targets[name] = obj
    return targets


@pytest.fixture(autouse=True)
def isolate_logging():
    """用例之间清空/复原 handler 与级别，避免跨用例串味与 fd 泄漏。

    注意：本夹具会在每个用例结束后**摘掉**全部 handler，因此 ``init_logging`` 必须每次
    重新装配（不能有「已初始化就跳过」的短路），这是 C1 的一部分。
    """
    targets = _target_loggers()
    snapshot = {
        name: (list(lg.handlers), lg.level, lg.propagate) for name, lg in targets.items()
    }
    yield
    for name, lg in _target_loggers().items():
        saved = snapshot.get(name)
        saved_handlers = saved[0] if saved else []
        for handler in lg.handlers:
            if handler not in saved_handlers:
                try:
                    handler.close()
                except Exception:  # noqa: BLE001 - 清理阶段不得影响用例结果
                    pass
        lg.handlers = saved_handlers
        if saved:
            lg.setLevel(saved[1])
            lg.propagate = saved[2]
        else:
            lg.setLevel(logging.NOTSET)
            lg.propagate = True


def _cfg(**overrides):
    """构造最小配置（只需要 logging 段；实现须用 store.DEFAULT_CONFIG 补齐缺省）。"""
    section = dict(store.DEFAULT_CONFIG["logging"])
    section.update(overrides)
    return {"logging": section}


def _log_path() -> Path:
    return constants.STATE_DIR / "logs" / "nekorouter.log"


def _log_text() -> str:
    path = _log_path()
    assert path.exists(), f"日志文件不存在：{path}"
    return path.read_text(encoding="utf-8")


def _lines_with(text: str, needle: str) -> list[str]:
    return [line for line in text.splitlines() if needle in line]


def _effective_handlers(logger: logging.Logger) -> list[logging.Handler]:
    """按 propagate 链收集真正会收到记录的 handler。"""
    handlers = list(logger.handlers)
    if logger.propagate:
        node = logger.parent
        while node is not None:
            handlers.extend(node.handlers)
            if not node.propagate:
                break
            node = node.parent
    return handlers


def _record(msg: str = "message", **extras) -> logging.LogRecord:
    record = logging.LogRecord(
        name="netd",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=msg,
        args=None,
        exc_info=None,
    )
    for key, value in extras.items():
        setattr(record, key, value)
    return record


# --- 常量与工厂 --------------------------------------------------------------


def test_module_constants():
    assert log.LOG_FORMAT == "%(asctime)s %(levelname)s [%(name)s] %(message)s"
    assert log.REDACTED == "[REDACTED]"
    assert log.LOG_FILENAME == "nekorouter.log"
    assert tuple(log.COMPONENT_NAMES) == COMPONENT_NAMES


@pytest.mark.parametrize("name", COMPONENT_NAMES)
def test_get_logger_returns_component_logger(name):
    logger = log.get_logger(name)
    assert isinstance(logger, logging.Logger)
    assert logger.name == name


def test_get_logger_returns_same_object_for_same_name():
    assert log.get_logger("netd") is log.get_logger("netd")
    assert log.get_logger("netd") is not log.get_logger("gateway")


@pytest.mark.parametrize("bad", ["", "unknown", "NETD", "netd.sub", "nekorouter"])
def test_get_logger_rejects_unknown_component(bad):
    with pytest.raises(ValueError) as excinfo:
        log.get_logger(bad)
    assert bad in str(excinfo.value)


# --- sanitize_line（C8） -----------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        (f"GET /providers?token={TOKEN_SECRET} HTTP/1.1", TOKEN_SECRET),
        (f"GET /a?x=1&token={TOKEN_SECRET}&y=2", TOKEN_SECRET),
        (f"GET /a?password={PASS_SECRET}", PASS_SECRET),
        (f"GET /a?secret={PASS_SECRET}", PASS_SECRET),
        (f"GET /a?uuid={UUID_SECRET}", UUID_SECRET),
    ],
)
def test_sanitize_line_query_secret_value_redacted(raw, secret):
    out = log.sanitize_line(raw)
    assert secret not in out
    assert log.REDACTED in out
    # 键名保留（供诊断），只有值被替换
    assert "token=" in out or "password=" in out or "secret=" in out or "uuid=" in out


@pytest.mark.parametrize(
    "raw",
    [
        f"upstream password={PASS_SECRET} retry=2",
        f"upstream secret={PASS_SECRET}",
        f"node uuid={UUID_SECRET}",
        f'{{"password": "{PASS_SECRET}"}}',
        f'{{"uuid": "{UUID_SECRET}", "server": "203.0.113.7"}}',
        f"Authorization: Bearer {TOKEN_SECRET}",
    ],
)
def test_sanitize_line_plaintext_credentials_redacted(raw):
    out = log.sanitize_line(raw)
    assert PASS_SECRET not in out
    assert UUID_SECRET not in out
    assert TOKEN_SECRET not in out
    assert log.REDACTED in out


@pytest.mark.parametrize(
    "raw",
    [
        "https://api.example.com/v1/chat/completions",
        "http://203.0.113.7:8080/status",
        "GET https://user:pw@example.com/path/x HTTP/1.1",
        "subscribe https://sub.example.com/link?token=abc",
    ],
)
def test_sanitize_line_full_url_redacted(raw):
    out = log.sanitize_line(raw)
    assert "https://" not in out
    assert "http://" not in out
    assert "example.com" not in out
    assert log.REDACTED in out


@pytest.mark.parametrize(
    "raw",
    [
        f"vmess://{VMESS_PAYLOAD}",
        f"import payload {VMESS_PAYLOAD}",
        f'{{"data": "{VMESS_PAYLOAD}"}}',
    ],
)
def test_sanitize_line_long_base64_redacted(raw):
    out = log.sanitize_line(raw)
    assert VMESS_PAYLOAD not in out
    assert log.REDACTED in out


def test_sanitize_line_hex_secret_form_redacted_too():
    """64 位十六进制串（= store.generate_secret() 形态）同样落进 base64 保守规则。

    规格裁决：计划原文给出的正则 ``[A-Za-z0-9+/]{40,}={0,2}`` **字面覆盖** 十六进制串；
    隐私红线（「凭证永不入日志」）优先于 store.py docstring 里「hex 不被误伤」的说明
    （该说明就字面正则而言不成立，属 todo 1 遗留措辞问题，本 todo 不改 store.py）。
    这是一条**宽松即安全**的规则：多脱敏不会泄露，少脱敏才会。
    """
    out = log.sanitize_line(f"controller secret {HEX_64} end")
    assert HEX_64 not in out
    assert log.REDACTED in out


def test_sanitize_line_keeps_host_port_and_alias():
    """host:port 与节点 alias 必须原样保留：误杀会毁掉 todo 7/14 的可用日志。"""
    raw = (
        f"mihomo started listener {LOOPBACK_PORT} bind-address 127.0.0.1 "
        f'node {NODE_ALIAS} peer {HOST_PORT} match Match using DIRECT latency=0.42'
    )
    assert log.sanitize_line(raw) == raw


def test_sanitize_line_keeps_39_char_alnum_below_threshold():
    """`{40,}` 的边界：39 个 [A-Za-z0-9] 字符不得被误杀。"""
    assert len(ALNUM_39) == 39
    raw = f"payload {ALNUM_39} done"
    assert log.sanitize_line(raw) == raw


def test_sanitize_line_benign_mihomo_line_unchanged():
    raw = "[TCP] 203.0.113.7:54321 --> example.com:443 match Match using DIRECT"
    assert log.sanitize_line(raw) == raw


def test_sanitize_line_is_idempotent_and_returns_str():
    for raw in (
        f"GET /a?token={TOKEN_SECRET}",
        f"vmess://{VMESS_PAYLOAD}",
        "plain info line",
        log.REDACTED,
    ):
        once = log.sanitize_line(raw)
        assert isinstance(once, str)
        assert log.sanitize_line(once) == once


# --- 装配：双 sink / 格式 / 级别 -------------------------------------------------


def test_init_logging_creates_file_sink_with_format(fake_home):
    assert not _log_path().parent.exists()
    log.init_logging(_cfg())
    logger = log.get_logger("netd")
    logger.info("listener ready %s", SENTINEL)

    assert _log_path().parent.is_dir()
    text = _log_text()
    lines = _lines_with(text, SENTINEL)
    assert len(lines) == 1, f"期望恰好一行含哨兵，实际 {len(lines)} 行"
    match = FORMAT_RE.match(lines[0])
    assert match is not None, f"行格式不符：{lines[0]!r}"
    assert match.group(1) == "netd"
    assert " INFO " in lines[0]


def test_init_logging_console_sink_goes_to_stderr(fake_home, capsys):
    log.init_logging(_cfg())
    log.get_logger("gateway").warning("console sink %s", SENTINEL)
    captured = capsys.readouterr()
    lines = _lines_with(captured.err, SENTINEL)
    assert len(lines) == 1, f"stderr 期望恰好一行，实际 {len(lines)} 行；out={captured.out!r}"
    match = FORMAT_RE.match(lines[0])
    assert match is not None, f"stderr 行格式不符：{lines[0]!r}"
    assert match.group(1) == "gateway"


def test_init_logging_console_disabled_writes_no_stderr(fake_home, capsys):
    log.init_logging(_cfg(console=False))
    log.get_logger("netd").info("silent console %s", SENTINEL)
    captured = capsys.readouterr()
    assert SENTINEL not in captured.err
    assert SENTINEL not in captured.out
    # 文件 sink 仍生效（门控只关 console）
    assert len(_lines_with(_log_text(), SENTINEL)) == 1


def test_init_logging_file_disabled_creates_no_file(fake_home, capsys):
    log.init_logging(_cfg(file=False))
    log.get_logger("netd").info("no file sink %s", SENTINEL)
    assert not _log_path().exists()
    assert len(_lines_with(capsys.readouterr().err, SENTINEL)) == 1


@pytest.mark.parametrize("name", COMPONENT_NAMES)
def test_init_logging_configures_all_components(fake_home, name):
    log.init_logging(_cfg())
    logger = log.get_logger(name)
    assert logger.propagate is False
    assert logger.level == logging.INFO
    logger.info("component %s %s", name, SENTINEL)
    line = _lines_with(_log_text(), SENTINEL)[0]
    assert FORMAT_RE.match(line).group(1) == name


def test_init_logging_honours_configured_level(fake_home):
    log.init_logging(_cfg(level="WARNING"))
    logger = log.get_logger("netd")
    assert logger.level == logging.WARNING
    logger.debug("debug %s", SENTINEL)
    logger.info("info %s", SENTINEL)
    logger.warning("warning %s", SENTINEL)
    lines = _lines_with(_log_text(), SENTINEL)
    assert len(lines) == 1, f"WARNING 级别下期望只落 WARNING 行，实际 {len(lines)} 行：{lines!r}"
    assert " WARNING " in lines[0]


def test_debug_not_persisted_at_info_level(fake_home, capsys):
    """QA failure 场景：INFO 级别下 DEBUG 不落盘、不上 stderr。"""
    log.init_logging(_cfg())
    log.get_logger("forward").debug("debug detail %s", SENTINEL)
    assert SENTINEL not in _log_text()
    assert SENTINEL not in capsys.readouterr().err


def test_verbose_persists_debug(fake_home):
    """QA 场景：--verbose 时 DEBUG 落盘。"""
    log.init_logging(_cfg(), verbose=True)
    logger = log.get_logger("forward")
    assert logger.level == logging.DEBUG
    logger.debug("debug detail %s", SENTINEL)
    line = _lines_with(_log_text(), SENTINEL)[0]
    assert " DEBUG " in line


def test_log_file_is_utf8(fake_home):
    """Termux 上 locale 常为 C：文件 sink 必须显式 utf-8，否则中文日志抛 UnicodeEncodeError。"""
    log.init_logging(_cfg())
    log.get_logger("tui").info("中文日志 %s", SENTINEL)
    assert "中文日志" in _log_text()


# --- 轮转（C4） --------------------------------------------------------------


def test_file_sink_is_rotating_with_config_values(fake_home):
    log.init_logging(_cfg(max_bytes=1024, backups=3))
    handlers = _effective_handlers(log.get_logger("netd"))
    rotating = [h for h in handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert len(rotating) == 1, f"期望恰好一个 RotatingFileHandler，实际 {len(rotating)}"
    assert rotating[0].maxBytes == 1024
    assert rotating[0].backupCount == 3


def test_file_sink_uses_plan_defaults_from_store_config(fake_home):
    """config 缺 logging 段时回落到 store 模板默认（5MB × 3）。"""
    log.init_logging({})
    rotating = [
        h
        for h in _effective_handlers(log.get_logger("store"))
        if isinstance(h, logging.handlers.RotatingFileHandler)
    ]
    assert len(rotating) == 1
    assert rotating[0].maxBytes == store.DEFAULT_CONFIG["logging"]["max_bytes"] == 5242880
    assert rotating[0].backupCount == store.DEFAULT_CONFIG["logging"]["backups"] == 3


def test_rotation_produces_backup_file(fake_home):
    """用小 max_bytes 的临时配置加速，绝不真写 5MB。

    注意：标记词必须用空格断开——单个 40+ 连续 [A-Za-z0-9] 串会被 base64 保守规则脱敏，
    那样就测不到「轮转是否发生」而是测到了脱敏（自检阶段已实测踩到，故此处显式拆词）。
    """
    log.init_logging(_cfg(max_bytes=1024, backups=3))
    logger = log.get_logger("netd")
    word = "rotate9f2a"
    filler = " ".join([word] * 25)
    for index in range(40):
        logger.info("%s %03d", filler, index)

    main = _log_path()
    backup1 = main.with_name(main.name + ".1")
    assert main.exists()
    assert backup1.exists(), f"未产生轮转备份：{sorted(p.name for p in main.parent.iterdir())}"
    assert backup1.stat().st_size > 0
    # backups=3：最多 .1/.2/.3，绝不出现 .4
    assert not main.with_name(main.name + ".4").exists()
    # 轮转后主文件继续可写可读（且标记词未被脱敏，说明消息内容原样落盘）
    assert word in main.read_text(encoding="utf-8")


# --- RedactionFilter（C6/C7/C8） ---------------------------------------------


def test_redaction_filter_attached_to_every_handler(fake_home):
    log.init_logging(_cfg())
    assert issubclass(log.RedactionFilter, logging.Filter)
    for name in COMPONENT_NAMES:
        handlers = _effective_handlers(log.get_logger(name))
        assert handlers, f"{name} 没有任何 handler"
        for handler in handlers:
            assert any(
                isinstance(f, log.RedactionFilter) for f in handler.filters
            ), f"{name} 的 {handler!r} 未挂 RedactionFilter"


def test_redaction_filter_never_drops_records():
    record = _record(f"token={TOKEN_SECRET}")
    assert log.RedactionFilter().filter(record)


@pytest.mark.parametrize("key", FORBIDDEN_EXTRA_KEYS)
def test_redaction_filter_sets_forbidden_extra_to_marker(key):
    record = _record("payload", **{key: EXTRA_SECRET})
    assert log.RedactionFilter().filter(record)
    assert getattr(record, key) == log.REDACTED


@pytest.mark.parametrize("key", FORBIDDEN_EXTRA_KEYS)
def test_forbidden_extra_plaintext_never_reaches_file(fake_home, key):
    log.init_logging(_cfg())
    log.get_logger("gateway").info("request", extra={key: EXTRA_SECRET})
    text = _log_text()
    assert EXTRA_SECRET not in text
    assert "request" in text


def test_forbidden_extra_with_structured_value_never_reaches_file(fake_home):
    log.init_logging(_cfg())
    log.get_logger("forward").info(
        "chat request",
        extra={"messages": [{"role": "user", "content": BODY_SECRET}]},
    )
    text = _log_text()
    assert BODY_SECRET not in text
    assert "chat request" in text


@pytest.mark.parametrize("key", EXTRA_WHITELIST)
def test_whitelisted_extra_rendered_verbatim_once(fake_home, key):
    value = {"status": 200, "latency": 0.42, "attempt": 1}.get(key, f"{key}_value")
    log.init_logging(_cfg())
    log.get_logger("gateway").info("meta line", extra={key: value})
    text = _log_text()
    lines = _lines_with(text, f"{key}={value}")
    assert len(lines) == 1, f"白名单 extra {key}={value} 期望恰好出现一次，实际 {len(lines)}；text={text!r}"
    assert FORMAT_RE.match(lines[0]) is not None


def test_all_whitelisted_extras_rendered_together(fake_home):
    extra = {
        "msg_id": "msg_42",
        "model": "big-pickle",
        "binding": "muse",
        "status": 200,
        "latency": 0.42,
        "attempt": 1,
        "node": NODE_ALIAS,
        "event": "start",
        "reason": "ok",
        "session": "ses_0f3a1b2c-3d4e-5f60-7182-93a4b5c6d7e8",
    }
    log.init_logging(_cfg())
    log.get_logger("forward").info("request done", extra=extra)
    line = _lines_with(_log_text(), "msg_42")[0]
    for key, value in extra.items():
        assert line.count(f"{key}={value}") == 1, f"{key}={value} 未渲染或重复：{line!r}"


def test_redaction_filter_scrubs_message_credentials_and_base64(fake_home):
    log.init_logging(_cfg())
    log.get_logger("netd").info(
        "provider refresh token=%s url=https://sub.example.com/link?token=%s payload=vmess://%s",
        TOKEN_SECRET,
        TOKEN_SECRET,
        VMESS_PAYLOAD,
    )
    text = _log_text()
    assert TOKEN_SECRET not in text
    assert VMESS_PAYLOAD not in text
    assert "example.com" not in text
    assert log.REDACTED in text


@pytest.mark.parametrize(
    "body",
    [
        f'{{"model":"big-pickle","messages":[{{"role":"user","content":"{BODY_SECRET}"}}]}}',
        f'{{"content":"{BODY_SECRET}"}}',
        f'{{"input":"{BODY_SECRET}"}}',
        f'{{"output":"{BODY_SECRET}"}}',
        f'{{"prompt":"{BODY_SECRET}"}}',
        f'{{"body":"{BODY_SECRET}"}}',
    ],
)
def test_redaction_filter_scrubs_message_body_forms(fake_home, body):
    log.init_logging(_cfg())
    log.get_logger("gateway").info("upstream body %s", body)
    text = _log_text()
    assert BODY_SECRET not in text, f"消息体形态未脱敏：{text!r}"
    assert log.REDACTED in text


def test_node_line_keeps_alias_and_host_port_only(fake_home):
    """节点只记 alias + host:port；完整 URL 与 base64 载荷被脱敏。"""
    log.init_logging(_cfg())
    logger = log.get_logger("health")
    logger.info("node %s peer %s latency=0.42", NODE_ALIAS, HOST_PORT, extra={"node": NODE_ALIAS})
    logger.info("node %s raw vmess://%s", NODE_ALIAS, VMESS_PAYLOAD)
    text = _log_text()
    assert f"node={NODE_ALIAS}" in text
    assert HOST_PORT in text
    assert VMESS_PAYLOAD not in text
    assert "vmess://" not in text


# --- 幂等（C1） --------------------------------------------------------------


def test_init_logging_is_idempotent(fake_home):
    log.init_logging(_cfg(max_bytes=1048576))
    before = {name: _effective_handlers(log.get_logger(name)) for name in COMPONENT_NAMES}
    log.init_logging(_cfg(max_bytes=1048576))
    after = {name: _effective_handlers(log.get_logger(name)) for name in COMPONENT_NAMES}
    for name in COMPONENT_NAMES:
        assert len(after[name]) == len(before[name]), (
            f"{name} 重复 init_logging 后 handler 数量从 {len(before[name])} 变为 {len(after[name])}"
        )

    log.get_logger("netd").info("idempotent %s", SENTINEL)
    occurrences = _log_text().count(SENTINEL)
    assert occurrences == 1, f"重复 init_logging 造成重复写行：{occurrences} 次"


# --- CLI 接线（计划 Acceptance：headless 冒烟首行匹配格式正则） --------------------


@pytest.mark.skip(reason="依赖应用 CLI 入口 `python -m nekorouter --headless`（__main__ + start_mihomo serve 栈），"
                         "超出本次 net/ 端口范围（仅迁 store/linkparser/log）；__main__ 未迁，无法在此以子进程拉起。"
                         "待 todo 7（process）/CLI 接线迁入后再恢复。")
def test_cli_headless_writes_formatted_log_line(tmp_path):
    """--headless 进入 serve 主流程（M2 todo 6）：无 mihomo 时以可读错误退出。

    原契约（M1）是「配置+日志+预检后 exit 0」；serve 化后 ``--headless`` 会真正启动
    持久服务，测试环境无 mihomo 二进制（``NEKOROUTER_MIHOMO_BIN`` 钉死到不存在路径，
    防 PATH 上出现 mihomo 时误走真实启动）→ ``start_mihomo`` 抛 ``ProcessError`` →
    可读错误 + 非零退出。日志子系统在 serve 之前装配，故首行格式契约不变。
    """
    home = tmp_path / "home"
    home.mkdir()
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["PYTHONPATH"] = str(PKG_ROOT)
    env["NEKOROUTER_MIHOMO_BIN"] = str(home / "no-such-mihomo")
    proc = subprocess.run(
        [sys.executable, "-m", "nekorouter", "--headless"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode != 0, f"CLI 应因 mihomo 缺失而失败退出；stdout={proc.stdout!r}"
    assert "mihomo" in proc.stderr, f"stderr 应含可读错误：{proc.stderr!r}"

    log_file = home / ".local" / "share" / "nekorouter" / "logs" / "nekorouter.log"
    assert log_file.exists(), f"headless 未落盘日志：{log_file}；stderr={proc.stderr!r}"
    lines = [line for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert lines, "日志文件为空"
    assert FORMAT_RE.match(lines[0]) is not None, f"首行格式不符：{lines[0]!r}"

# --- todo 2 补丁（B 项裁决）：节点链接按 scheme 整段脱敏 -------------------------
# 缺口（实测量化见 .omo 证据 §12.2，200 样本/类）：``_BASE64_RE``（`[A-Za-z0-9+/]{40,}={0,2}`）
# 只覆盖「连续 ≥40 个 [A-Za-z0-9+/]」的载荷，于是
#   * **URL-safe 字母表**（ssr/tuic 常用，含 `-`/`_` 且常无填充）——被 `-`/`_` 切碎到 <40 即漏网：
#     200 个随机样本只有 11 个被完全脱敏（最长存活片段中位 32 / 最大 39 字符）；
#   * **<40 字符的短载荷**——完全不覆盖，原样落盘。
# 计划隐私红线要求「节点凭证（ss/ssr/trojan 密码、vmess/tuic uuid、订阅 URL token、base64 载荷）
# **永不入日志**」，故补规则：**按 scheme 把节点链接整段脱敏**
#     (?<![A-Za-z0-9_-])(?:vmess|vless|ss|ssr|trojan|hysteria2|tuic)://[^\s]+   →   [REDACTED]
# 该规则必须落在 `sanitize_line` 内，以保证三处复用一致（mihomo.log 写盘前 / TUI 显示前 / 证据通道）。
# 词边界 `(?<![A-Za-z0-9_-])` 是硬要求：否则普通单词尾部（`address://127.0.0.1:7890`）会被 `ss://` 误判。
#
# 下列载荷**刻意取缺口形态**（短载荷 / URL-safe 高频 `-`/`_`），否则会被既有 `_BASE64_RE`
# 顺带脱敏而测不出缺口；长标准 base64 载荷已由既有用例覆盖。本段全部为**追加**用例：
# 不改动本文件任何既有断言。

# 单一共享矩阵（行为 1/2/3/4/6 共用）：7 协议 + 短载荷 + URL-safe 载荷
NODE_LINKS = [
    ("vmess", "vmess://eyJ2IjoiMiIsInBzIjoiZmFrZSJ9"),  # 32 字符短载荷（旧规则完全不拦）
    ("vless", "vless://0f3a1b2c-3d4e-5f60-7182-93a4b5c6d7e8@203.0.113.7:443?type=ws"),
    ("ss", "ss://YWVzLTI1Ni1jZmI6RkFLRVBBU1M=@203.0.113.7:8388"),  # SIP002 userinfo 凭证
    ("ssr", "ssr://" + "aB3-_" * 12),  # URL-safe 字母表 + 高频 -/_（旧规则被切碎漏网）
    ("trojan", "trojan://FAKEPASS9f2a@203.0.113.7:443#hk-01"),
    ("hysteria2", "hysteria2://FAKEPASS9f2a@203.0.113.7:443"),
    ("tuic", "tuic://0f3a1b2c-3d4e-5f60-7182-93a4b5c6d7e8:FAKEPASS9f2a@203.0.113.7:443"),
    ("vmess", "vmess://QUJDREVGR0hJSktMTU5PUA"),  # 21 字符短载荷（内层 base64("ABCDEFGHIJKLMNOP")）
    ("ssr", "ssr://" + "aB3-_" * 12),  # URL-safe 字母表 + 无填充
]

# 行为 1：7 个标准协议（矩阵前 7 项，每协议一例）
SCHEME_LINKS = NODE_LINKS[:7]
# 行为 2/3 的缺口样本（从共享矩阵取，不另立常量）
SHORT_VMESS_LINK = NODE_LINKS[7][1]
URLSAFE_SSR_LINK = NODE_LINKS[8][1]
# 行为 4/6 的全量链接
ALL_NODE_LINKS = [link for _, link in NODE_LINKS]
# 行为 6 端到端覆盖 3 个代表性 scheme（短载荷 / URL-safe / 短密码）
E2E_LINKS = [link for scheme, link in NODE_LINKS if scheme in ("vmess", "ssr", "trojan")][:3]

# 新规则**不得**误伤：host:port、节点 alias、良性 mihomo 行、裸 scheme 名；
# 末条钉住「词边界」——`address://` 是普通单词尾部，不是 `ss://` 节点链接。
UNAFFECTED_TEXT = [
    "127.0.0.1:7890",
    "203.0.113.7:443",
    "hk-01",
    "[TCP] dial DIRECT www.gstatic.com:443 match Match",
    "type=ss match Match using DIRECT",
    "address://127.0.0.1:7890",
]


# 行为 1：7 协议链接**整段**脱敏，且不吃周边文本
@pytest.mark.parametrize(("scheme", "link"), SCHEME_LINKS)
def test_sanitize_line_redacts_node_link_by_scheme(scheme, link):
    """按 scheme 整段脱敏：短载荷与 URL-safe 载荷都不放过，周边文本原样保留。"""
    out = log.sanitize_line(f"import {link} done")
    assert f"{scheme}://" not in out, f"{scheme} 链接未被整段脱敏：{out!r}"
    assert link.split("://", 1)[1] not in out, f"{scheme} 载荷仍在：{out!r}"
    assert log.REDACTED in out
    assert out.startswith("import ") and out.endswith(" done"), f"吃掉了周边文本：{out!r}"


# 行为 2：短载荷（<40 字符）——旧规则**完全**不覆盖（量化缺口）
def test_sanitize_line_redacts_short_vmess_payload():
    payload = SHORT_VMESS_LINK.split("://", 1)[1]
    assert len(payload) < 40, f"本用例钉的是 40 阈值以下的缺口，载荷却长 {len(payload)}"
    out = log.sanitize_line(SHORT_VMESS_LINK)
    assert "vmess://" not in out
    assert payload not in out
    assert log.REDACTED in out


# 行为 3：URL-safe 字母表载荷（含 `-`/`_`、无填充）——旧规则被切碎到 <40 而漏网
def test_sanitize_line_redacts_urlsafe_ssr_payload():
    payload = URLSAFE_SSR_LINK.split("://", 1)[1]
    assert len(payload) > 40, "载荷需显著长于阈值，才能证明「很长的 URL-safe 载荷仍漏网」"
    assert "-" in payload and "_" in payload
    out = log.sanitize_line(URLSAFE_SSR_LINK)
    assert "ssr://" not in out
    assert payload not in out
    assert log.REDACTED in out


# 行为 4：幂等（对已脱敏文本再过滤结果不变；TUI 显示层二次过滤依赖此性质）
@pytest.mark.parametrize("link", ALL_NODE_LINKS)
def test_node_link_redaction_is_idempotent(link):
    once = log.sanitize_line(link)
    assert log.sanitize_line(once) == once


# 行为 5：负向——host:port / alias / 良性 mihomo 行 / 裸 scheme 名 / 词边界不得被误杀
@pytest.mark.parametrize("raw", UNAFFECTED_TEXT)
def test_scheme_rule_does_not_touch_host_port_alias_or_bare_words(raw):
    assert log.sanitize_line(raw) == raw


# 行为 6：端到端——节点链接经 RedactionFilter 落盘后，文件里不得出现 scheme 或载荷
@pytest.mark.parametrize("link", E2E_LINKS)
def test_node_link_never_reaches_log_file(fake_home, link):
    log.init_logging(_cfg())
    logger = log.get_logger("netd")
    logger.info("provider node %s", link)
    text = _log_text()
    scheme = link.split("://", 1)[0]
    assert f"{scheme}://" not in text, f"{scheme} 落盘：{text!r}"
    assert link.split("://", 1)[1] not in text, f"{scheme} 载荷落盘：{text!r}"
    assert log.REDACTED in text
    # 正向复检：脱敏不得毁掉可用日志——良性 host:port 行仍须保留
    logger.info("still useful listener 127.0.0.1:7890")
    assert "127.0.0.1:7890" in _log_text()
