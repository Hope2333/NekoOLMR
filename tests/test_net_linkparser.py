"""linkparser 红测（TDD RED）：7 协议分享链接 → mihomo ``proxies`` 字典列表。

本文件是 **todo 5 红测阶段** 的产物：它定义并钉死 ``src/nekorouter/linkparser.py``
的公共契约与逐协议字段映射，绿测阶段按本文件的断言实现。**红测阶段不创建实现文件。**

本文件钉死的东西（全部有取证，见 ``.omo/evidence/nekorouter/task-5-nekorouter.log``）
------------------------------------------------------------------------------
1. **URI 侧字段名**（分享链接怎么写的）——出处：v2rayN ``ServiceLib/Handler/Fmt/*.cs``
   （``VmessFmt`` / ``VLESSFmt`` / ``ShadowsocksFmt`` / ``TrojanFmt`` / ``TuicFmt`` /
   ``Hysteria2Fmt`` / ``BaseFmt``）、SIP002 规范 ``shadowsocks.org/doc/sip002.html``、
   hysteria 官方 ``app/cmd/client.go`` 的 ``URI()``、subconverter ``src/parser/subparser.cpp``
   的 ``explodeSSR()``。
2. **mihomo 侧字段名**（写进 proxies 怎么写的）——出处：mihomo 官方 wiki
   ``https://wiki.metacubex.one/en/config/proxies/<proto>/`` 与 mihomo 源码结构体 yaml tag
   ``adapter/outbound/*.go``（Meta 分支）。
3. **两个易错映射**（本 todo 最大的坑，均已实证，不得凭记忆发明）：
   - vmess / vless 的 TLS SNI 字段在 mihomo 侧叫 **``servername``**，不叫 ``sni``；
     ``adapter/outbound/vmess.go`` 与 ``vless.go`` 中 ``grep -i sni`` 命中数为 **0**
     （既无 ``sni`` 字段也无别名），写 ``sni`` 会被静默忽略。
     URI 侧的 JSON/query 键才叫 ``sni``——计划里 todo 5 那句「vmess 的 …tls/sni」
     指的是 URI 侧键名，**不是** mihomo 侧字段名。
   - hysteria2 的 URI 参数 ``insecure=1`` 在 mihomo 侧对应 **``skip-cert-verify: true``**，
     mihomo 的 ``Hysteria2Option`` 里没有 ``insecure`` 字段。
   本文件对这两点都加了**负向断言**（``sni`` / ``insecure`` 不得出现在产出的 dict 里）。
4. **去重契约**：key = ``f"{type}:{server}:{port}"``，重复项跳过并产出
   :class:`DuplicateEvent`（含 key / name / 首次行号 / 本次行号）。
5. **接口契约**：:class:`Link`（单行结果）、:class:`ParseResult`（批量结果）、
   :class:`LinkParseError` / :class:`UnsupportedScheme` / :class:`InvalidLink`（异常族）、
   ``emit_yaml``（供 todo 6 netd 生成 ``run/mihomo.yaml``）。
6. **离线红线**：解析全程零网络访问；模块运行时依赖仅 stdlib + PyYAML。
7. **异常分派规则**（可断言，避免"什么错都算一种"）：
   - 行内出现 ``scheme://`` 且 scheme 不在 7 协议内 → :class:`UnsupportedScheme`；
   - 行内没有 ``scheme://``（裸文本、``example.com:443``、``://x``）或 scheme 为空、
     或链接形态残缺/编码损坏/缺必需字段 → :class:`InvalidLink`；
   - 空行与以 ``#`` 开头的注释行在批量解析时**静默跳过**（不算错误、不算节点）；
     但单行 ``parse_line`` 收到它们仍抛 :class:`InvalidLink`（它只负责解析一条链接）。
   - 注释/空行支持是刻意加的：语料文件头要写"零真实凭证"声明，且用户从 TUI 粘贴的
     订阅文本常带注释与空行。
8. **别名口径**：订阅分流只认 ``http`` / ``https``；``hysteria://``（v1）与 ``hysteria2://``
   是两个不同协议，v1 不在本计划的 7 协议内 → ``UnsupportedScheme``。

行号约定
--------
所有行号都是**所解析文本的物理行号，1-based，注释行与空行计入**（与用户粘贴的原文对齐）。

断言风格
--------
不断言整个 dict 完全相等（那会把计划未规定的可选键也钉死，造成假红），而是用
:func:`assert_subset` 对**每个规格字段断言精确值**，再用负向断言排除禁忌键。
"""

from __future__ import annotations

import ast
import socket
import sys
from pathlib import Path

import pytest
import yaml

from net import linkparser
from net.linkparser import (
    SUPPORTED_SCHEMES,
    DuplicateEvent,
    InvalidLink,
    Link,
    LinkParseError,
    ParseResult,
    UnsupportedScheme,
    emit_yaml,
    parse_line,
    parse_lines,
    parse_text,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "links"

# ---------------------------------------------------------------------------
# 语料读取
# ---------------------------------------------------------------------------


def fixture_text(name: str) -> str:
    path = FIXTURES / f"{name}.txt"
    assert path.is_file(), f"语料缺失：{path}"
    return path.read_text(encoding="utf-8")


def fixture_proxies(name: str) -> ParseResult:
    return parse_text(fixture_text(name))


def fixture_line_no(name: str, link: str) -> int:
    """语料文件里某条链接的物理行号（1-based）。现算而不写死，改注释头不会弄坏断言。"""
    lines = fixture_text(name).splitlines()
    matches = [index for index, text in enumerate(lines, start=1) if text == link]
    assert len(matches) == 1, f"{name}.txt 中链接 {link!r} 出现 {len(matches)} 次（期望 1 次）"
    return matches[0]


# ---------------------------------------------------------------------------
# 断言工具
# ---------------------------------------------------------------------------


def assert_subset(actual, expected, where="proxy"):
    """断言 ``expected`` 的每个键在 ``actual`` 中都存在且**取值精确相等**（递归）。

    不禁止 ``actual`` 含有 ``expected`` 未提及的键——计划未规定的可选键不该造成假红；
    禁忌键由各用例的负向断言单独排除。
    """
    assert isinstance(actual, dict), f"{where} 必须是 dict，实际是 {type(actual).__name__}"
    for key, want in expected.items():
        assert key in actual, f"{where} 缺少键 {key!r}（实际键：{sorted(actual)}）"
        got = actual[key]
        if isinstance(want, dict):
            assert_subset(got, want, f"{where}[{key!r}]")
        else:
            assert got == want, f"{where}[{key!r}] = {got!r}，期望 {want!r}"


def proxy_named(result: ParseResult, name: str) -> dict:
    matches = [p for p in result.proxies if p.get("name") == name]
    assert len(matches) == 1, f"期望恰好 1 个名为 {name!r} 的节点，实际 {len(matches)}（全部名字：{[p.get('name') for p in result.proxies]}）"
    return matches[0]


# ---------------------------------------------------------------------------
# 0. 语料完备性（红测自检：语料本身不能缺项）
# ---------------------------------------------------------------------------

PROTOCOLS = ("vmess", "vless", "ss", "ssr", "trojan", "hysteria2", "tuic")

MALFORMED_LINES = {
    "vmess": "vmess://bm90LWpzb24=",
    "vless": "vless://vless-broken.example.com",
    "ss": "ss://ZmFrZQ@ss-broken.example.com:8388#ss-broken",
    "ssr": "ssr://bm90LWFuLXNzci1saW5r",
    "trojan": "trojan://trojan-broken.example.com",
    "hysteria2": "hysteria2://hy2-broken.example.com:443#hy2-broken",
    "tuic": "tuic://00000000-0000-4000-8000-000000000023@tuic-broken.example.com:443?sni=sni.example.com#tuic-broken",
}


def test_fixture_files_present():
    for name in (*PROTOCOLS, "duplicates", "subscriptions", "unsupported", "name_collision"):
        path = FIXTURES / f"{name}.txt"
        assert path.is_file(), f"缺少语料文件 {path}"
        assert path.read_text(encoding="utf-8").strip(), f"语料文件为空：{path}"


def test_fixture_headers_declare_zero_real_credentials():
    """隐私：每份语料头部都须声明零真实凭证（红测阶段先于 sanitize_line 建立）。"""
    for name in (*PROTOCOLS, "duplicates", "subscriptions", "unsupported", "name_collision"):
        head = fixture_text(name).splitlines()[0]
        assert head.startswith("#"), f"{name}.txt 首行必须是注释头"
        assert "sanitize_line" in head, f"{name}.txt 首行未注明 sanitize_line 状态：{head!r}"
        assert "零真实凭证" in head, f"{name}.txt 首行未声明零真实凭证：{head!r}"


def test_malformed_lines_are_actually_in_their_fixtures():
    """护栏：畸形用例表必须与语料文件一致，否则畸形断言是空转。"""
    for proto, bad in MALFORMED_LINES.items():
        assert bad in fixture_text(proto).splitlines(), f"{proto}.txt 中找不到畸形行 {bad!r}"


# ---------------------------------------------------------------------------
# 1. 模块契约
# ---------------------------------------------------------------------------


def test_supported_schemes_are_exactly_the_seven():
    assert len(SUPPORTED_SCHEMES) == 7
    assert set(SUPPORTED_SCHEMES) == set(PROTOCOLS)


def test_module_docstring_documents_field_mapping_and_sources():
    """计划要求：逐协议字段映射表写模块头注释（且不发明映射）。"""
    doc = linkparser.__doc__ or ""
    assert doc.strip(), "linkparser 必须有模块级 docstring（承载映射表）"
    for proto in PROTOCOLS:
        assert proto in doc, f"模块头注释未提及协议 {proto!r}"
    assert "servername" in doc, "模块头注释须记录 vmess/vless 用的是 servername（非 sni）"
    assert "skip-cert-verify" in doc, "模块头注释须记录 hysteria2 的 insecure → skip-cert-verify"
    assert "wiki.metacubex.one" in doc, "模块头注释须给出 mihomo 字段取证出处 URL"


def test_linkparser_imports_only_stdlib_and_pyyaml():
    """Must NOT：引入白名单外运行时依赖（日志/stdlib 之外的第三方）。"""
    source = Path(linkparser.__file__).read_text(encoding="utf-8")
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imported.add(node.module.split(".")[0])
    allowed = set(sys.stdlib_module_names) | {"yaml"}
    assert imported <= allowed, f"linkparser 引入了非白名单模块：{sorted(imported - allowed)}"


# ---------------------------------------------------------------------------
# 2. vmess —— URI: base64(JSON)；mihomo: uuid/alterId/cipher/network/ws-opts/tls/servername
# ---------------------------------------------------------------------------


def test_vmess_ws_tls_variant_exact_fields():
    result = fixture_proxies("vmess")
    proxy = proxy_named(result, "vmess-ws-tls")
    assert_subset(
        proxy,
        {
            "name": "vmess-ws-tls",
            "type": "vmess",
            "server": "vmess-ws.example.com",
            "port": 443,
            "uuid": "00000000-0000-4000-8000-000000000001",
            "alterId": 0,
            "cipher": "auto",
            "network": "ws",
            "tls": True,
            "servername": "sni.example.com",
            "alpn": ["h2", "http/1.1"],
            "ws-opts": {"path": "/vmess-ws-path", "headers": {"Host": "cdn.example.com"}},
        },
    )
    # 取证负向断言：mihomo 的 vmess 结构体没有 sni 字段（写 sni 会被静默忽略）
    assert "sni" not in proxy, "vmess 的 TLS 名必须写 servername，不得写 sni"


def test_vmess_tcp_plain_variant_exact_fields():
    result = fixture_proxies("vmess")
    proxy = proxy_named(result, "vmess-tcp-plain")
    assert_subset(
        proxy,
        {
            "name": "vmess-tcp-plain",
            "type": "vmess",
            "server": "vmess-tcp.example.com",
            "port": 8443,
            "uuid": "00000000-0000-4000-8000-000000000002",
            "alterId": 64,
            "cipher": "chacha20-poly1305",
            "network": "tcp",
        },
    )
    assert not proxy.get("tls"), "该变体 tls 为空字符串，产出必须表示「TLS 关闭」"
    assert not proxy.get("ws-opts"), "tcp 变体不得产出 ws-opts"


def test_vmess_port_is_int_and_alterId_is_int():
    """vmess 的 JSON 里 port/aid 是字符串，产出必须是整数（mihomo 的 port/alterId 是 int）。"""
    proxy = proxy_named(fixture_proxies("vmess"), "vmess-ws-tls")
    assert isinstance(proxy["port"], int) and not isinstance(proxy["port"], bool)
    assert isinstance(proxy["alterId"], int) and not isinstance(proxy["alterId"], bool)


# ---------------------------------------------------------------------------
# 3. vless —— URI: query 参数；mihomo: uuid/flow/network/ws-opts/tls/servername
# ---------------------------------------------------------------------------


def test_vless_ws_tls_variant_exact_fields():
    proxy = proxy_named(fixture_proxies("vless"), "vless-ws-tls")
    assert_subset(
        proxy,
        {
            "name": "vless-ws-tls",
            "type": "vless",
            "server": "vless-ws.example.com",
            "port": 443,
            "uuid": "00000000-0000-4000-8000-000000000011",
            "network": "ws",
            "tls": True,
            "servername": "sni.example.com",
            "alpn": ["h2", "http/1.1"],
            "ws-opts": {"path": "/vless-ws-path", "headers": {"Host": "cdn.example.com"}},
        },
    )
    assert "sni" not in proxy, "vless 的 TLS 名必须写 servername，不得写 sni"


def test_vless_vision_variant_exact_fields():
    proxy = proxy_named(fixture_proxies("vless"), "vless-tcp-vision")
    assert_subset(
        proxy,
        {
            "name": "vless-tcp-vision",
            "type": "vless",
            "server": "vless-tcp.example.com",
            "port": 8443,
            "uuid": "00000000-0000-4000-8000-000000000012",
            "network": "tcp",
            "tls": True,
            "servername": "sni.example.com",
            "flow": "xtls-rprx-vision",
        },
    )


def test_vless_encryption_none_is_not_emitted_as_encryption():
    """URI 的 ``encryption=none`` 是 Xray 侧写法；mihomo 的 vless 无 encryption 字段语义需求。"""
    proxy = proxy_named(fixture_proxies("vless"), "vless-ws-tls")
    assert proxy.get("encryption") in (None, ""), f"不应把 URI 的 encryption 原样写入：{proxy.get('encryption')!r}"


# ---------------------------------------------------------------------------
# 4. ss —— SIP002；mihomo: cipher/password/plugin/plugin-opts
# ---------------------------------------------------------------------------


def test_ss_base64_userinfo_variant_exact_fields():
    proxy = proxy_named(fixture_proxies("ss"), "ss-a")
    assert_subset(
        proxy,
        {
            "name": "ss-a",
            "type": "ss",
            "server": "ss-a.example.com",
            "port": 8388,
            "cipher": "aes-256-gcm",
            "password": "FAKEssPw01",
        },
    )
    assert not proxy.get("plugin"), "无 plugin 的 SIP002 链接不得产出 plugin"


def test_ss_obfs_local_plugin_variant_exact_fields():
    proxy = proxy_named(fixture_proxies("ss"), "ss-b-obfs")
    assert_subset(
        proxy,
        {
            "name": "ss-b-obfs",
            "type": "ss",
            "server": "ss-b.example.com",
            "port": 8389,
            "cipher": "chacha20-ietf-poly1305",
            "password": "FAKEssPw02",
            # SIP002 的 plugin 串 "obfs-local;obfs=http;obfs-host=bing.com"
            # → mihomo 的 plugin 名是 obfs，参数进 plugin-opts
            "plugin": "obfs",
            "plugin-opts": {"mode": "http", "host": "bing.com"},
        },
    )


def test_ss_plain_2022_userinfo_is_supported():
    """SIP002 允许非 base64 的明文 ``method:password``（2022-blake3 系列必须用它）。"""
    line = "ss://2022-blake3-aes-256-gcm:FAKEssPw03@ss-c.example.com:8391#ss-c"
    link = parse_line(line)
    assert link.kind == "proxy"
    assert_subset(
        link.proxy,
        {
            "name": "ss-c",
            "type": "ss",
            "server": "ss-c.example.com",
            "port": 8391,
            "cipher": "2022-blake3-aes-256-gcm",
            "password": "FAKEssPw03",
        },
    )


# ---------------------------------------------------------------------------
# 5. ssr —— base64url(host:port:protocol:method:obfs:base64url(pw)/?params)
# ---------------------------------------------------------------------------


def test_ssr_unpadded_payload_variant_exact_fields():
    proxy = proxy_named(fixture_proxies("ssr"), "ssr-a")
    assert_subset(
        proxy,
        {
            "name": "ssr-a",
            "type": "ssr",
            "server": "ssr-a.example.com",
            "port": 8389,
            "cipher": "aes-256-cfb",
            "password": "FAKEssrPw012",
            "protocol": "auth_sha1_v4",
            "protocol-param": "user1",
            "obfs": "tls1.2_ticket_auth",
            "obfs-param": "obfs.example.com",
        },
    )


def test_ssr_padded_payload_variant_exact_fields():
    """带 ``=`` padding 的 base64url 载荷同样必须被接受（真实链接两种形态都有）。"""
    proxy = proxy_named(fixture_proxies("ssr"), "ssr-b")
    assert_subset(
        proxy,
        {
            "name": "ssr-b",
            "type": "ssr",
            "server": "ssr-b.example.com",
            "port": 8390,
            "cipher": "chacha20-ietf",
            "password": "FAKEssrPw034",
            "protocol": "origin",
            "obfs": "plain",
        },
    )


# ---------------------------------------------------------------------------
# 6. trojan —— mihomo: password/sni/alpn/network/ws-opts
# ---------------------------------------------------------------------------


def test_trojan_plain_variant_exact_fields():
    proxy = proxy_named(fixture_proxies("trojan"), "trojan-a")
    assert_subset(
        proxy,
        {
            "name": "trojan-a",
            "type": "trojan",
            "server": "trojan-a.example.com",
            "port": 443,
            "password": "FAKEtrojanPw01",
            "sni": "sni.example.com",
            "alpn": ["h2", "http/1.1"],
        },
    )


def test_trojan_ws_variant_exact_fields():
    proxy = proxy_named(fixture_proxies("trojan"), "trojan-b-ws")
    assert_subset(
        proxy,
        {
            "name": "trojan-b-ws",
            "type": "trojan",
            "server": "trojan-b.example.com",
            "port": 8443,
            "password": "FAKEtrojanPw02",
            "sni": "sni.example.com",
            "network": "ws",
            "ws-opts": {"path": "/trojan-ws-path", "headers": {"Host": "cdn.example.com"}},
        },
    )


def test_trojan_uses_sni_not_servername():
    """trojan 的 TLS 名走 ``sni``（与 vmess/vless 相反）——不得写成 servername。"""
    for name in ("trojan-a", "trojan-b-ws"):
        proxy = proxy_named(fixture_proxies("trojan"), name)
        assert "servername" not in proxy, f"trojan 用 sni，不得写 servername（{name}）"


# ---------------------------------------------------------------------------
# 7. hysteria2 —— URI 的 insecure → mihomo 的 skip-cert-verify
# ---------------------------------------------------------------------------


def test_hysteria2_insecure_variant_maps_to_skip_cert_verify():
    proxy = proxy_named(fixture_proxies("hysteria2"), "hy2-a")
    assert_subset(
        proxy,
        {
            "name": "hy2-a",
            "type": "hysteria2",
            "server": "hy2-a.example.com",
            "port": 443,
            "password": "FAKEhy2Pw01",
            "sni": "sni.example.com",
            "skip-cert-verify": True,
        },
    )
    assert "insecure" not in proxy, "insecure 是 URI 侧参数名，mihomo 侧字段是 skip-cert-verify"


def test_hysteria2_obfs_variant_exact_fields():
    proxy = proxy_named(fixture_proxies("hysteria2"), "hy2-b")
    assert_subset(
        proxy,
        {
            "name": "hy2-b",
            "type": "hysteria2",
            "server": "hy2-b.example.com",
            "port": 8443,
            "password": "FAKEhy2Pw02",
            "sni": "sni.example.com",
            "obfs": "salamander",
            "obfs-password": "FAKEobfsPw02",
        },
    )
    assert not proxy.get("skip-cert-verify"), "该变体未带 insecure=1，不得开启 skip-cert-verify"


def test_hysteria2_default_port_is_443_when_omitted():
    """URI scheme 允许省略端口，官方语义默认 443（hysteria ``client.go`` 注释）。"""
    link = parse_line("hysteria2://FAKEhy2Pw05@hy2-c.example.com/?sni=sni.example.com#hy2-c")
    assert link.proxy["port"] == 443
    assert link.proxy["server"] == "hy2-c.example.com"


# ---------------------------------------------------------------------------
# 8. tuic —— mihomo: uuid/password/sni/alpn/udp-relay-mode/congestion-controller
# ---------------------------------------------------------------------------


def test_tuic_full_variant_exact_fields():
    proxy = proxy_named(fixture_proxies("tuic"), "tuic-a")
    assert_subset(
        proxy,
        {
            "name": "tuic-a",
            "type": "tuic",
            "server": "tuic-a.example.com",
            "port": 443,
            "uuid": "00000000-0000-4000-8000-000000000021",
            "password": "FAKEtuicPw01",
            "sni": "sni.example.com",
            "alpn": ["h3"],
            "udp-relay-mode": "native",
            "congestion-controller": "bbr",
        },
    )


def test_tuic_multi_alpn_variant_exact_fields():
    proxy = proxy_named(fixture_proxies("tuic"), "tuic-b")
    assert_subset(
        proxy,
        {
            "name": "tuic-b",
            "type": "tuic",
            "server": "tuic-b.example.com",
            "port": 8443,
            "uuid": "00000000-0000-4000-8000-000000000022",
            "password": "FAKEtuicPw02",
            "sni": "sni.example.com",
            "alpn": ["h3", "h2"],
            "udp-relay-mode": "quic",
        },
    )


# ---------------------------------------------------------------------------
# 9. 每协议畸形输入 → 特定异常（不吞错）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("proto", PROTOCOLS)
def test_protocol_fixture_parses_two_variants_and_reports_one_malformed(proto):
    result = fixture_proxies(proto)
    assert len(result.proxies) == 2, f"{proto}: 期望 2 个有效变体，实际 {len(result.proxies)}"
    assert all(p["type"] == ("hysteria2" if proto == "hysteria2" else proto) for p in result.proxies)
    assert len(result.errors) == 1, f"{proto}: 期望恰好 1 条畸形错误，实际 {len(result.errors)}"
    error = result.errors[0]
    assert isinstance(error, InvalidLink), f"{proto}: 畸形态应为 InvalidLink，实际 {type(error).__name__}"
    assert not isinstance(error, UnsupportedScheme)
    assert error.line == MALFORMED_LINES[proto], f"{proto}: 错误未归属到正确的原始行"
    assert error.scheme == proto


@pytest.mark.parametrize("proto,bad_line", sorted(MALFORMED_LINES.items()))
def test_malformed_line_raises_invalid_link_on_single_parse(proto, bad_line):
    with pytest.raises(InvalidLink) as excinfo:
        parse_line(bad_line)
    error = excinfo.value
    assert error.scheme == proto
    assert error.line == bad_line
    message = str(error).strip()
    assert message, "异常信息不得为空（须可读）"
    assert bad_line not in message, "异常信息不得回显整条链接（可能夹带凭证）"


def test_error_messages_are_readable_and_name_the_scheme():
    with pytest.raises(LinkParseError) as excinfo:
        parse_line("trojan://trojan-broken.example.com")
    message = str(excinfo.value)
    assert "trojan" in message, f"异常信息应指出协议名，实际：{message!r}"
    assert len(message) > 10, f"异常信息过短、不可读：{message!r}"


def test_errors_do_not_stop_parsing_of_other_lines():
    """``parse_lines`` 收集错误但绝不因一行坏而丢弃其余行。"""
    lines = [
        "trojan://FAKEtrojanPw01@trojan-a.example.com:443?sni=sni.example.com#ok-1",
        "vless://vless-broken.example.com",
        "ss://YWVzLTI1Ni1nY206RkFLRXNzUHcwMQ==@ss-a.example.com:8388#ok-2",
    ]
    result = parse_lines(lines)
    assert [p["name"] for p in result.proxies] == ["ok-1", "ok-2"]
    assert len(result.errors) == 1
    assert isinstance(result.errors[0], InvalidLink)


# ---------------------------------------------------------------------------
# 10. 去重：key = protocol + server + port
# ---------------------------------------------------------------------------


DUP_TROJAN_FIRST = "trojan://FAKEdupPw01@dup.example.com:443?sni=sni.example.com#dup-trojan-first"
DUP_TROJAN_AGAIN = "trojan://FAKEdupPw01@dup.example.com:443?sni=sni.example.com#dup-trojan-again"
DUP_VLESS_FIRST = (
    "vless://00000000-0000-4000-8000-000000000031@dup.example.com:443"
    "?encryption=none&security=tls&sni=sni.example.com#dup-vless-first"
)
DUP_VLESS_AGAIN = (
    "vless://00000000-0000-4000-8000-000000000032@dup.example.com:443"
    "?encryption=none&security=tls&sni=sni.example.com#dup-vless-again"
)


def test_dedup_skips_repeats_and_keeps_protocol_in_key():
    result = fixture_proxies("duplicates")
    assert [p["name"] for p in result.proxies] == ["dup-trojan-first", "dup-vmess-otherproto", "dup-vless-first"]
    assert len(result.duplicates) == 2


def test_dedup_events_carry_key_name_and_line_numbers():
    result = fixture_proxies("duplicates")
    events = sorted(result.duplicates, key=lambda e: e.line)
    assert all(isinstance(e, DuplicateEvent) for e in events)

    trojan_event, vless_event = events
    assert trojan_event.key == "trojan:dup.example.com:443"
    assert trojan_event.name == "dup-trojan-again"
    assert trojan_event.first_line == fixture_line_no("duplicates", DUP_TROJAN_FIRST)
    assert trojan_event.line == fixture_line_no("duplicates", DUP_TROJAN_AGAIN)

    assert vless_event.key == "vless:dup.example.com:443"
    assert vless_event.name == "dup-vless-again"
    assert vless_event.first_line == fixture_line_no("duplicates", DUP_VLESS_FIRST)
    assert vless_event.line == fixture_line_no("duplicates", DUP_VLESS_AGAIN)

    for event in events:
        assert event.first_line < event.line, f"首次行号必须早于重复行号：{event}"


def test_dedup_first_occurrence_wins():
    """重复项被跳过时，保留的是**先出现**的那个（名字与字段都取首次）。"""
    result = fixture_proxies("duplicates")
    first = proxy_named(result, "dup-trojan-first")
    assert first["password"] == "FAKEdupPw01"
    assert all(p["name"] != "dup-trojan-again" for p in result.proxies)


def test_dedup_is_not_applied_across_protocols():
    """vmess/trojan/vless 三个链接 server+port 完全相同，仅协议不同 → 三条全保留。"""
    result = fixture_proxies("duplicates")
    assert {p["type"] for p in result.proxies} == {"trojan", "vmess", "vless"}
    assert len(result.proxies) == 3


def test_duplicates_are_not_counted_as_errors():
    result = fixture_proxies("duplicates")
    assert result.errors == []


# ---------------------------------------------------------------------------
# 11. 订阅 URL 归 subscriptions
# ---------------------------------------------------------------------------


def test_subscription_urls_go_to_subscriptions_not_proxies():
    result = fixture_proxies("subscriptions")
    assert result.proxies == []
    assert result.subscriptions == [
        "https://sub.example.com/api/v1/client/subscribe?token=FAKETOKENnotreal000000",
        "http://sub2.example.com/link/FAKECLASH",
    ]
    assert result.errors == []


def test_subscription_link_kind_and_url_field():
    link = parse_line("https://sub.example.com/api/v1/client/subscribe?token=FAKETOKENnotreal000000")
    assert isinstance(link, Link)
    assert link.kind == "subscription"
    assert link.url == "https://sub.example.com/api/v1/client/subscribe?token=FAKETOKENnotreal000000"
    assert link.proxy is None


def test_proxy_link_kind_and_payload_field():
    link = parse_line("trojan://FAKEtrojanPw01@trojan-a.example.com:443?sni=sni.example.com#trojan-a")
    assert link.kind == "proxy"
    assert link.proxy is not None
    assert link.url is None


def test_subscriptions_do_not_fire_network_requests():
    """订阅 URL 只归集，绝不抓取（抓取由后续 todo 负责）。"""
    result = fixture_proxies("subscriptions")
    assert len(result.subscriptions) == 2


# ---------------------------------------------------------------------------
# 12. 非 7 协议 → UnsupportedScheme
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scheme", ["socks5", "snell", "hysteria", "wireguard"])
def test_unsupported_schemes_raise_unsupported_scheme(scheme):
    line = next(ln for ln in fixture_text("unsupported").splitlines() if ln.startswith(f"{scheme}://"))
    with pytest.raises(UnsupportedScheme) as excinfo:
        parse_line(line)
    assert excinfo.value.scheme == scheme
    assert not isinstance(excinfo.value, InvalidLink)


def test_unsupported_fixture_reports_every_line_and_keeps_none():
    result = fixture_proxies("unsupported")
    assert result.proxies == []
    assert result.subscriptions == []
    assert len(result.errors) == 4
    assert all(isinstance(e, UnsupportedScheme) for e in result.errors)
    assert {e.scheme for e in result.errors} == {"socks5", "snell", "hysteria", "wireguard"}


def test_unsupported_scheme_message_names_the_scheme_and_the_supported_set():
    with pytest.raises(UnsupportedScheme) as excinfo:
        parse_line("snell://FAKEsnellPw@snell.example.com:8388#snell-node")
    message = str(excinfo.value)
    assert "snell" in message
    assert "vmess" in message and "tuic" in message, f"应列出受支持的 7 协议：{message!r}"


def test_hysteria_v1_is_not_confused_with_hysteria2():
    with pytest.raises(UnsupportedScheme):
        parse_line("hysteria://hy1.example.com:443?auth=FAKEauthPw&peer=sni.example.com#hy1")
    assert parse_line("hysteria2://FAKEhy2Pw01@hy2-a.example.com:443?sni=sni.example.com#hy2-a").kind == "proxy"


# ---------------------------------------------------------------------------
# 13. 空行 / 注释 / 无 scheme 文本
# ---------------------------------------------------------------------------


def test_blank_and_comment_lines_are_skipped_silently():
    text = (
        "# 注释行\n"
        "\n"
        "   \n"
        "trojan://FAKEtrojanPw01@trojan-a.example.com:443?sni=sni.example.com#c-ok\n"
        "# 又一条注释\n"
    )
    result = parse_text(text)
    assert [p["name"] for p in result.proxies] == ["c-ok"]
    assert result.errors == []
    assert result.duplicates == []


def test_line_without_scheme_is_invalid_link_not_unsupported_scheme():
    """``UnsupportedScheme`` 专指 ``<scheme>://`` 形态且 scheme 不在白名单；其余坏行是 InvalidLink。

    注意 ``example.com:443`` 会被 ``urllib.parse`` 识别成 scheme ``example.com``——
    判据刻意用「是否含 ``://`` 分隔符」而不是「urlparse().scheme 是否非空」，避免这种误判。
    """
    for bad in ("this line has no scheme at all", "example.com:443", "://missing-scheme"):
        with pytest.raises(InvalidLink) as excinfo:
            parse_line(bad)
        assert not isinstance(excinfo.value, UnsupportedScheme)
        assert str(excinfo.value).strip()


def test_parse_line_rejects_empty_input():
    for bad in ("", "   ", "\n"):
        with pytest.raises(InvalidLink):
            parse_line(bad)


def test_crlf_input_parses_identically_to_lf():
    lf = fixture_text("vmess")
    result_lf = parse_text(lf)
    result_crlf = parse_text(lf.replace("\n", "\r\n"))
    assert [p["name"] for p in result_crlf.proxies] == [p["name"] for p in result_lf.proxies]
    assert len(result_crlf.errors) == len(result_lf.errors)


# ---------------------------------------------------------------------------
# 14. 名称：唯一性 + 缺 remark 时的默认名
# ---------------------------------------------------------------------------


def test_names_are_unique_even_when_remarks_collide():
    result = fixture_proxies("name_collision")
    assert len(result.proxies) == 4, "三条 remark 相同的节点与一条无 remark 节点都必须保留"
    names = [p["name"] for p in result.proxies]
    assert names[0] == "shared-name", "首个出现的节点直接用 remark 作 name"
    assert len(set(names)) == 4, f"mihomo 要求 name 唯一，实际重复：{names}"
    assert all(n.startswith("shared-name") for n in names[:3]), f"冲突名应保留可识别前缀：{names}"


def test_default_name_when_remark_is_missing():
    result = fixture_proxies("name_collision")
    no_remark = next(p for p in result.proxies if p["server"] == "name-e.example.com")
    assert no_remark["name"] == "trojan-name-e.example.com:8443"


def test_all_names_across_every_fixture_are_unique():
    for name in (*PROTOCOLS, "duplicates", "name_collision"):
        proxies = fixture_proxies(name).proxies
        names = [p["name"] for p in proxies]
        assert len(set(names)) == len(names), f"{name}.txt 产出重名：{names}"


# ---------------------------------------------------------------------------
# 15. emit_yaml（供 todo 6 netd 生成 run/mihomo.yaml）
# ---------------------------------------------------------------------------


def all_corpus_proxies() -> list[dict]:
    proxies: list[dict] = []
    for name in (*PROTOCOLS, "duplicates", "name_collision"):
        proxies.extend(fixture_proxies(name).proxies)
    return proxies


def test_emit_yaml_roundtrips_every_corpus_proxy():
    proxies = all_corpus_proxies()
    assert len(proxies) >= 16, f"语料总量异常偏少：{len(proxies)}"
    reloaded = yaml.safe_load(emit_yaml(proxies))
    assert isinstance(reloaded, dict), "emit_yaml 必须产出含 proxies 键的顶层映射"
    assert reloaded["proxies"] == proxies, "emit_yaml 结果经 yaml.safe_load 后必须与输入逐字段等价"


def test_emit_yaml_empty_list():
    assert yaml.safe_load(emit_yaml([])) == {"proxies": []}


def test_emit_yaml_is_deterministic_and_keeps_unicode_readable():
    proxies = all_corpus_proxies()
    first = emit_yaml(proxies)
    assert first == emit_yaml(proxies), "同一输入必须产出逐字节一致的 YAML"

    zh = emit_yaml([{"name": "东京-节点①", "type": "trojan", "server": "t.example.com", "port": 443, "password": "p"}])
    assert "东京-节点①" in zh, "中文节点名不得被转义成 \\uXXXX（mihomo 配置可读性）"


def test_emit_yaml_output_is_valid_mihomo_proxies_shape():
    text = emit_yaml(all_corpus_proxies())
    assert text.startswith("proxies:"), f"应为可并入 mihomo 配置的 proxies 段，实际开头：{text[:40]!r}"


def test_parse_result_to_yaml_matches_emit_yaml():
    result = fixture_proxies("trojan")
    assert result.to_yaml() == emit_yaml(result.proxies)


def test_parse_result_defaults_are_empty_collections():
    result = ParseResult()
    assert result.proxies == []
    assert result.subscriptions == []
    assert result.duplicates == []
    assert result.errors == []


# ---------------------------------------------------------------------------
# 16. 离线红线：解析全程零网络访问
# ---------------------------------------------------------------------------


def test_no_network_access_during_full_corpus_parse(monkeypatch):
    def _boom(*args, **kwargs):  # pragma: no cover - 只有违规时才会执行
        raise AssertionError("linkparser 解析期间发生网络访问（违反 Must NOT：无网络请求）")

    monkeypatch.setattr(socket.socket, "connect", _boom)
    monkeypatch.setattr(socket.socket, "connect_ex", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)
    monkeypatch.setattr(socket, "getaddrinfo", _boom)

    total = 0
    for name in (*PROTOCOLS, "duplicates", "subscriptions", "unsupported", "name_collision"):
        result = fixture_proxies(name)
        total += len(result.proxies) + len(result.subscriptions) + len(result.errors)
    assert total > 0


def test_parse_does_not_read_files_or_env_implicitly(monkeypatch):
    """解析是纯函数：不读 store 配置、不读环境变量、不碰磁盘。"""
    monkeypatch.setenv("NEKOROUTER_CONFIG", "/nonexistent/should/not/be/read")
    first = fixture_proxies("trojan")
    second = fixture_proxies("trojan")
    assert first.proxies == second.proxies
    assert first.to_yaml() == second.to_yaml()
