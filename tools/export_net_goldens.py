#!/usr/bin/env python3
"""Export golden fixtures from the Python ``net`` implementation for Go tests.

This script only reads the existing Python implementation (``net/store.py`` and,
in later phases, ``net/linkparser.py`` / ``net/configgen.py``) and writes JSON
fixtures under ``go/internal/store/testdata/``. It never touches tracked Python
files.

Usage (run with the project test venv):
    ~/.venvs/neko-test/bin/python tools/export_net_goldens.py
    ~/.venvs/neko-test/bin/python tools/export_net_goldens.py --check

``--check`` regenerates the fixtures in memory and exits non-zero when any file
is missing or differs byte-for-byte. It writes nothing.
"""

from __future__ import annotations

import argparse
import base64
import copy
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from net import genconfig, linkparser, store  # noqa: E402


def _dumps(value: Any) -> str:
    """Canonical JSON text used for goldens (sorted keys, UTF-8, indent 2)."""
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _default_config() -> str:
    return _dumps(store.DEFAULT_CONFIG)


def _validate_case(name: str, config: Any) -> dict[str, Any]:
    try:
        store.validate_config(config)
    except store.ConfigError as exc:
        return {"name": name, "config": config, "error": str(exc)}
    return {"name": name, "config": config, "error": None}


def _validate_cases() -> str:
    base = store.DEFAULT_CONFIG

    def cfg(**overrides: Any) -> dict[str, Any]:
        out = copy.deepcopy(base)
        out.update(overrides)
        return out

    cases: list[dict[str, Any]] = []
    cases.append(_validate_case("default_ok", copy.deepcopy(base)))

    cases.append(_validate_case("missing_sections", {}))

    c = cfg()
    c["router"]["listen"] = ""
    cases.append(_validate_case("router_listen_empty", c))

    c = cfg()
    c["router"]["listen"] = "0.0.0.0"
    cases.append(_validate_case("router_listen_nonloopback", c))

    c = cfg()
    c["router"]["port"] = 0
    c["router"]["retry"] = 11
    c["router"]["passthrough_session_header"] = "yes"
    cases.append(_validate_case("router_port_retry_bool", c))

    c = cfg()
    c["bindings"]["direct"] = {"node": ""}
    cases.append(_validate_case("bindings_reserved_direct", c))

    c = cfg()
    c["bindings"]["muse"]["node"] = "direct"
    cases.append(_validate_case("bindings_node_direct", c))

    c = cfg()
    c["bindings"]["muse"]["node"] = "direct|muse"
    cases.append(_validate_case("bindings_chain_direct_not_last", c))

    c = cfg()
    c["bindings"]["muse"]["node"] = "pool:auto||direct"
    cases.append(_validate_case("bindings_chain_empty_segment", c))

    c = cfg()
    c["bindings"]["muse"]["node"] = 123
    cases.append(_validate_case("bindings_node_not_string", c))

    c = cfg()
    c["bindings"]["muse"] = {}
    cases.append(_validate_case("bindings_missing_node", c))

    c = cfg()
    c["bindings"] = []
    cases.append(_validate_case("bindings_not_map", c))

    c = cfg()
    c["models"] = {"gpt-x": {"enabled": "yes", "binding": "nope"}}
    cases.append(_validate_case("models_bad_entry", c))

    c = cfg()
    c["models"] = {"gpt-x": {"enabled": True, "binding": "direct"}}
    cases.append(_validate_case("models_direct_ok", c))

    c = cfg()
    c["models"] = {"muse-1": {"enabled": True, "binding": "muse"}}
    cases.append(_validate_case("models_muse_ok", c))

    c = cfg()
    c["models"] = {"gpt-x": {"binding": "direct"}}
    cases.append(_validate_case("models_missing_enabled", c))

    c = cfg()
    c["nodes"] = [1, {"name": "n"}]
    c["subscriptions"] = [1, "http://example.test/sub"]
    cases.append(_validate_case("nodes_and_subscriptions_bad", c))

    c = cfg()
    c["health"]["probe_interval"] = 0
    c["health"]["pool_size"] = "5"
    c["health"]["ip_ttl"] = 0
    c["health"]["free_tier_rotate_ttl"] = 0
    c["health"]["muse_probe"] = "always"
    cases.append(_validate_case("health_bad", c))

    c = cfg()
    del c["privacy"]["https_only"]
    c["privacy"]["body_variation"] = "x"
    del c["privacy"]["redact_logs"]
    cases.append(_validate_case("privacy_bad", c))

    c = cfg()
    c["logging"]["level"] = "TRACE"
    c["logging"]["file"] = "yes"
    c["logging"]["max_bytes"] = 0
    c["logging"]["backups"] = -1
    cases.append(_validate_case("logging_bad", c))

    c = cfg()
    c["notify"]["enabled"] = 1
    c["notify"]["available_floor"] = 0
    c["notify"]["morgue_min_group"] = 1
    c["notify"]["gate3_failures"] = 0
    c["notify"]["cooldown"] = -1
    c["notify"]["heartbeat_max_age"] = 0
    c["notify"]["morgue_ratio"] = 2.0
    cases.append(_validate_case("notify_bad", c))

    c = cfg()
    del c["notify"]
    cases.append(_validate_case("notify_missing", c))

    c = cfg(custom={"x": 1})
    cases.append(_validate_case("unknown_section_allowed", c))

    c = cfg(api_keys="oops")
    cases.append(_validate_case("api_keys_not_validated", c))

    cases.append(_validate_case("root_not_map", []))

    return _dumps(cases)


def _save_state_cases() -> str:
    states: list[tuple[str, dict[str, Any]]] = [
        (
            "minimal",
            {"msg_seq": 0, "secret": "a" * 64},
        ),
        (
            "full_unicode_nested",
            {
                "msg_seq": 12,
                "secret": "0123456789abcdef" * 4,
                "usage": {"models": {"muse-1": 3}, "bindings": {"muse": 2}},
                "sessions": {
                    "sess-1": {
                        "msg_seq": 12,
                        "note": "中文备注",
                        "tags": ["甲", "乙"],
                        "active": True,
                        "extra": None,
                        "ratio": 0.5,
                    }
                },
                "自定义段": {"键": "值"},
            },
        ),
    ]
    out = []
    for name, state in states:
        out.append(
            {
                "name": name,
                "state": state,
                "expected_text": json.dumps(
                    state, ensure_ascii=False, indent=2, sort_keys=True
                )
                + "\n",
            }
        )
    return _dumps(out)


def _load_state_cases() -> str:
    raw_cases: list[tuple[str, str, list[str]]] = [
        ("empty", "", ["运行时状态文件为空"]),
        ("bad_json", "{not json", ["运行时状态解析失败"]),
        ("root_not_map", "[]", ["运行时状态根必须是映射"]),
        (
            "negative_msg_seq",
            json.dumps({"msg_seq": -1, "secret": "x"}),
            ["state.msg_seq 必须是非负整数（msg_seq 单调递增），实际是 -1"],
        ),
        (
            "float_msg_seq",
            json.dumps({"msg_seq": 1.5, "secret": "x"}),
            ["state.msg_seq 必须是非负整数（msg_seq 单调递增），实际是 1.5"],
        ),
        (
            "bool_msg_seq",
            json.dumps({"msg_seq": True, "secret": "x"}),
            ["state.msg_seq 必须是非负整数（msg_seq 单调递增），实际是 True"],
        ),
    ]
    out = []
    for name, text, error_contains in raw_cases:
        out.append(
            {
                "name": name,
                "text": text,
                "expect_error": True,
                "error_contains": error_contains,
                "expect_state": None,
                "expect_secret_generated": False,
            }
        )

    success_inputs: list[tuple[str, dict[str, Any]]] = [
        ("missing_fields_keeps_secret", {"secret": "abc"}),
        ("missing_secret_generated", {"msg_seq": 3}),
        (
            "missing_usage_and_sessions",
            {"msg_seq": 5, "secret": "keep-me", "extra": {"keep": True}},
        ),
    ]
    for name, state in success_inputs:
        secret_generated = not isinstance(state.get("secret"), str) or not state.get("secret")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(json.dumps(state), encoding="utf-8")
            loaded = store.load_state(path)
        expect_state = copy.deepcopy(loaded)
        if secret_generated:
            expect_state.pop("secret", None)
        out.append(
            {
                "name": name,
                "text": json.dumps(state, ensure_ascii=False),
                "expect_error": False,
                "error_contains": [],
                "expect_state": expect_state,
                "expect_secret_generated": secret_generated,
            }
        )

    return _dumps(out)


def _default_model_entries() -> str:
    out = {
        "muse-alpha": store.default_model_entry("muse-alpha"),
        "gpt-5": store.default_model_entry("gpt-5"),
    }
    return _dumps(out)


# --- linkparser goldens (P2.1 T2) -------------------------------------------

_LINK_FIXTURES_DIR = ROOT / "tests" / "fixtures" / "links"
_LINK_FIXTURE_NAMES = (
    "vmess",
    "vless",
    "ss",
    "ssr",
    "trojan",
    "hysteria2",
    "tuic",
    "duplicates",
    "subscriptions",
    "unsupported",
    "name_collision",
)


def _link_fixture_text(name: str) -> str:
    return (_LINK_FIXTURES_DIR / f"{name}.txt").read_text(encoding="utf-8")


def _b64_url(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")


def _vmess_link(payload: dict[str, Any]) -> str:
    return "vmess://" + _b64_url(json.dumps(payload, sort_keys=True))


def _ssr_link(port: str) -> str:
    inner_pw = _b64_url("FAKEssrPw099")
    body = (
        f"bad-ssr.example.com:{port}:origin:aes-256-cfb:plain:{inner_pw}"
        f"/?remarks={_b64_url('bad-ssr')}"
    )
    return "ssr://" + _b64_url(body)


def _error_kind_name(exc: linkparser.LinkParseError) -> str:
    return "unsupported_scheme" if isinstance(exc, linkparser.UnsupportedScheme) else "invalid_link"


def _parse_line_case(name: str, line: str) -> dict[str, Any]:
    try:
        link = linkparser.parse_line(line)
    except linkparser.LinkParseError as exc:
        return {
            "name": name,
            "input": line,
            "expect_error": True,
            "error": {
                "kind": _error_kind_name(exc),
                "scheme": exc.scheme,
                "line": exc.line,
                "message": str(exc),
            },
            "result": None,
        }
    if link.kind == "subscription":
        result: dict[str, Any] = {
            "kind": link.kind,
            "scheme": link.scheme,
            "url": link.url,
            "proxy": None,
            "proxy_keys": None,
        }
    else:
        proxy = dict(link.proxy or {})
        result = {
            "kind": link.kind,
            "scheme": link.scheme,
            "url": None,
            "proxy": proxy,
            "proxy_keys": list(proxy.keys()),
        }
    return {
        "name": name,
        "input": line,
        "expect_error": False,
        "error": None,
        "result": result,
    }


def _linkparser_parse_line_cases() -> str:
    cases: list[dict[str, Any]] = []
    for fixture in _LINK_FIXTURE_NAMES:
        for lineno, line in enumerate(_link_fixture_text(fixture).splitlines(), start=1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            cases.append(_parse_line_case(f"{fixture}_line{lineno}", line))

    bad_vmess_base = {
        "v": "2",
        "ps": "bad-vmess",
        "add": "bad-vmess.example.com",
        "port": "443",
        "id": "00000000-0000-4000-8000-000000000099",
        "aid": "0",
        "scy": "auto",
        "net": "tcp",
    }
    extra: list[tuple[str, str]] = [
        ("ss_plain_2022", "ss://2022-blake3-aes-256-gcm:FAKEssPw03@ss-c.example.com:8391#ss-c"),
        ("hysteria2_default_port", "hysteria2://FAKEhy2Pw05@hy2-c.example.com/?sni=sni.example.com#hy2-c"),
        ("snell_unsupported", "snell://FAKEsnellPw@snell.example.com:8388#snell-node"),
        (
            "hysteria_v1_unsupported",
            "hysteria://hy1.example.com:443?auth=FAKEauthPw&peer=sni.example.com#hy1",
        ),
        (
            "vless_port_out_of_range",
            "vless://00000000-0000-4000-8000-000000000098@v.example.com:99999#bad-port",
        ),
        (
            "vless_port_text",
            "vless://00000000-0000-4000-8000-000000000098@v.example.com:notaport#bad-port",
        ),
        ("ss_port_out_of_range", "ss://YWVzLTI1Ni1nY206RkFLRXNzUHcwMQ==@s.example.com:99999#bad-port"),
        ("ss_port_text", "ss://YWVzLTI1Ni1nY206RkFLRXNzUHcwMQ==@s.example.com:notaport#bad-port"),
        ("trojan_port_out_of_range", "trojan://FAKEtrojanPw09@t.example.com:99999?sni=sni.example.com#bad-port"),
        ("trojan_port_text", "trojan://FAKEtrojanPw09@t.example.com:notaport?sni=sni.example.com#bad-port"),
        ("hysteria2_port_out_of_range", "hysteria2://FAKEhy2Pw09@hy2.example.com:99999#bad-port"),
        (
            "vmess_bad_aid",
            _vmess_link({**bad_vmess_base, "aid": "abc"}),
        ),
        (
            "vmess_bad_port",
            _vmess_link({**bad_vmess_base, "port": "notaport"}),
        ),
        ("vmess_non_object", "vmess://" + _b64_url("[]")),
        ("ssr_port_zero", _ssr_link("0")),
        ("ssr_port_65536", _ssr_link("65536")),
        ("ssr_port_99999", _ssr_link("99999")),
        ("ssr_port_65535_ok", _ssr_link("65535")),
        ("ssr_port_1_ok", _ssr_link("1")),
        ("no_scheme_text", "this line has no scheme at all"),
        ("host_port_text", "example.com:443"),
        ("missing_scheme", "://missing-scheme"),
        ("empty_input", ""),
        ("whitespace_input", "   "),
        ("newline_input", "\n"),
        ("comment_single", "# 只是注释"),
        ("uppercase_subscription", "HTTPS://sub.example.com/x?token=FAKETOKEN000000"),
        ("uppercase_unsupported", "SNELL://snell.example.com:8388"),
        (
            "vless_ws_path_only",
            "vless://00000000-0000-4000-8000-000000000041@vless-ws.example.com:443"
            "?encryption=none&security=tls&sni=sni.example.com&type=ws&path=%2Fpath-only#vl-path",
        ),
        (
            "vless_ws_host_only",
            "vless://00000000-0000-4000-8000-000000000042@vless-ws.example.com:443"
            "?encryption=none&security=tls&sni=sni.example.com&type=ws&host=host.example.com#vl-host",
        ),
        (
            "vless_grpc_transport",
            "vless://00000000-0000-4000-8000-000000000043@vless-grpc.example.com:443"
            "?encryption=none&security=tls&sni=sni.example.com&type=grpc&serviceName=svc#vl-grpc",
        ),
        (
            "ss_plugin_v2ray",
            "ss://YWVzLTI1Ni1nY206RkFLRXNzUHcwMQ==@ss-d.example.com:8389/"
            "?plugin=v2ray-plugin%3Btls%3Bhost%3Dexample.com#ss-d",
        ),
        (
            "ss_plugin_obfs_host_only",
            "ss://YWVzLTI1Ni1nY206RkFLRXNzUHcwMQ==@ss-e.example.com:8389/"
            "?plugin=obfs-local%3Bobfs-host%3Dhost.example.com#ss-e",
        ),
        (
            "trojan_insecure_not_mapped",
            "trojan://FAKEtrojanPw03@trojan-c.example.com:443?sni=sni.example.com&insecure=1#trojan-c",
        ),
    ]
    for name, line in extra:
        cases.append(_parse_line_case(name, line))
    return _dumps(cases)


def _parse_lines_expect(text: str) -> dict[str, Any]:
    result = linkparser.parse_text(text)
    proxies = [dict(proxy) for proxy in result.proxies]
    return {
        "proxies": proxies,
        "proxy_keys": [list(proxy.keys()) for proxy in result.proxies],
        "subscriptions": list(result.subscriptions),
        "duplicates": [
            {
                "key": event.key,
                "name": event.name,
                "first_line": event.first_line,
                "line": event.line,
            }
            for event in result.duplicates
        ],
        "errors": [
            {
                "kind": _error_kind_name(exc),
                "scheme": exc.scheme,
                "line": exc.line,
                "message": str(exc),
            }
            for exc in result.errors
        ],
    }


def _linkparser_parse_lines_cases() -> str:
    cases: list[dict[str, Any]] = []
    for fixture in _LINK_FIXTURE_NAMES:
        cases.append(
            {
                "name": f"fixture_{fixture}",
                "text": _link_fixture_text(fixture),
                "expect": _parse_lines_expect(_link_fixture_text(fixture)),
            }
        )

    extra_texts: list[tuple[str, str]] = []
    extra_texts.append(
        ("crlf_vmess", _link_fixture_text("vmess").replace("\n", "\r\n"))
    )
    extra_texts.append(
        (
            "comments_and_blanks",
            "# 注释行\n\n   \n"
            "trojan://FAKEtrojanPw01@trojan-a.example.com:443?sni=sni.example.com#c-ok\n"
            "# 又一条注释\n",
        )
    )
    extra_texts.append(("empty_text", ""))
    extra_texts.append(("only_blank_lines", "\n\n   \n"))
    extra_texts.append(
        (
            "no_scheme_mix",
            "this line has no scheme at all\nexample.com:443\n://missing-scheme\n",
        )
    )

    good_trojan = "trojan://FAKEtrojanPw01@trojan-a.example.com:443?sni=sni.example.com#ok-good"
    bad_port = "vless://00000000-0000-4000-8000-000000000098@v.example.com:99999#bad-port"
    bad_text_port = "ss://YWVzLTI1Ni1nY206RkFLRXNzUHcwMQ==@s.example.com:notaport#bad-port"
    bad_aid = _vmess_link(
        {
            "v": "2",
            "ps": "bad-vmess",
            "add": "bad-vmess.example.com",
            "port": "443",
            "id": "00000000-0000-4000-8000-000000000099",
            "aid": "abc",
            "scy": "auto",
            "net": "tcp",
        }
    )
    bad_ssr = _ssr_link("99999")
    extra_texts.append(
        (
            "value_errors_mix",
            "\n".join(["# 注释行", good_trojan, bad_port, bad_text_port, bad_aid, "", bad_ssr]) + "\n",
        )
    )

    sub1 = "https://sub.example.com/api/v1/client/subscribe?token=FAKETOKENnotreal000000"
    sub2 = "https://sub3.example.com/x?token=FAKETOKEN3"
    extra_texts.append(
        (
            "subscription_dedup",
            "\n".join([sub1, "# between", sub1, sub2, sub2]) + "\n",
        )
    )
    extra_texts.append(
        (
            "mixed_batch",
            "\n".join(
                [
                    "# mixed batch",
                    sub1,
                    "socks5://FAKEsocksUser:FAKEsocksPw@socks.example.com:1080#socks5-node",
                    "trojan://FAKEdupPw01@dup.example.com:443?sni=sni.example.com#dup-trojan-first",
                    "trojan://FAKEdupPw01@dup.example.com:443?sni=sni.example.com#dup-trojan-again",
                    "vless://00000000-0000-4000-8000-000000000011@vless-ws.example.com:443"
                    "?encryption=none&security=tls&sni=sni.example.com&type=ws&host=cdn.example.com"
                    "&path=%2Fvless-ws-path&alpn=h2%2Chttp%2F1.1#vless-ws-tls",
                    "",
                    good_trojan,
                    sub2,
                ]
            )
            + "\n",
        )
    )
    extra_texts.append(
        (
            "name_collision_and_default_name",
            "trojan://FAKEnamePw01@name-a.example.com:443?sni=sni.example.com#shared-name\n"
            "trojan://FAKEnamePw02@name-b.example.com:443?sni=sni.example.com#shared-name\n"
            "trojan://FAKEnamePw03@name-c.example.com:443?sni=sni.example.com#shared-name\n"
            "trojan://FAKEnamePw04@name-e.example.com:8443#\n",
        )
    )
    for name, text in extra_texts:
        cases.append({"name": name, "text": text, "expect": _parse_lines_expect(text)})
    return _dumps(cases)


# --- genconfig goldens (P2.1 T3) -------------------------------------------

def _node_ss() -> dict[str, Any]:
    return {
        "name": "node-a",
        "type": "ss",
        "server": "example.com",
        "port": 443,
        "cipher": "aes-128-gcm",
        "password": "test-secret",
    }


def _node_vmess() -> dict[str, Any]:
    return {
        "name": "node-b",
        "type": "vmess",
        "server": "vm.example.com",
        "port": 8443,
        "uuid": "test-uuid",
        "alterId": 0,
        "cipher": "auto",
        "tls": True,
        "servername": "sni.example.com",
        "alpn": ["h2", "http/1.1"],
        "network": "ws",
        "ws-opts": {"path": "/ws-path", "headers": {"Host": "cdn.example.com"}},
    }


def _genconfig_cases() -> list[dict[str, Any]]:
    """Golden scenarios for GenerateConfig/RenderYAML (dict order is meaningful)."""
    cases: list[dict[str, Any]] = []

    def add(
        name: str,
        bindings: dict[str, Any],
        nodes: list[Any],
        subscriptions: list[Any],
        secret: str,
        enhanced_mode: str = "fake-ip",
        ports: dict[str, int] | None = None,
    ) -> None:
        cases.append(
            {
                "name": name,
                "config": {
                    "bindings": bindings,
                    "nodes": nodes,
                    "subscriptions": subscriptions,
                },
                "state": {"secret": secret},
                "ports": ports,
                "enhanced_mode": enhanced_mode,
            }
        )

    add("minimal", {"muse": {"node": ""}}, [], [], "00" * 32)
    add("zero_bindings", {}, [_node_ss()], [], "ab" * 32)
    add(
        "single_node_single_binding",
        {"muse": {"node": "node-a"}},
        [_node_ss()],
        ["https://example.com/sub1"],
        "ab" * 32,
        enhanced_mode="redir-host",
    )
    add(
        "multi_nodes_multi_bindings",
        {
            "muse": {"node": "node-a"},
            "work": {"node": "pool:auto"},
            "中文-组": {"node": "node-b"},
        },
        [_node_ss(), _node_vmess()],
        ["https://example.com/sub1", "https://example.com/sub2"],
        "ab" * 32,
    )
    add(
        "special_char_binding",
        {
            "work: edge": {"node": ""},
            "quote'name": {"node": ""},
        },
        [],
        [],
        "00" * 32,
    )
    add(
        "ports_override",
        {"muse": {"node": "node-a"}, "work": {"node": "pool:auto"}},
        [_node_ss()],
        [],
        "ab" * 32,
        ports={"muse": 7999, "work": 8000},
    )
    add(
        "mihomo_override",
        {"muse": {"node": "real-node"}},
        [
            {
                "name": "wrapper-name",
                "_mihomo": {
                    "name": "real-node",
                    "type": "trojan",
                    "server": "t.example.com",
                    "port": 443,
                    "password": "pw",
                    "sni": "sni.example.com",
                },
            }
        ],
        [],
        "ab" * 32,
    )
    add(
        "quoted_scalars",
        {"muse": {"node": "node-q"}},
        [
            {
                "name": "中文 节点",
                "type": "ss",
                "server": "example.com",
                "port": 443,
                "cipher": "00",
                "password": "a: b",
                "plugin": "obfs",
                "plugin-opts": {"mode": "http", "host": "cdn.example.com"},
            }
        ],
        ["https://example.com/sub?token=a&x=1"],
        "ab" * 32,
    )
    add(
        "zero_nodes_multi_bindings",
        {"alpha": {"node": ""}, "beta": {"node": ""}},
        [],
        [],
        "ab" * 32,
        enhanced_mode="redir-host",
    )
    return cases


_GENCONFIG_CASES = _genconfig_cases()


def _genconfig_cases_json() -> str:
    return json.dumps(_GENCONFIG_CASES, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


def _genconfig_yaml(case: dict[str, Any]) -> str:
    cfg = genconfig.generate_config(
        copy.deepcopy(case["config"]),
        copy.deepcopy(case["state"]),
        ports=case["ports"],
        enhanced_mode=case["enhanced_mode"],
    )
    return genconfig.render_yaml(cfg)


# Fixture generators: path (relative to repo root) -> text producer.
# Later phases (P2.1 T3) append configgen fixtures here.
GENERATORS: list[tuple[str, Any]] = [
    ("go/internal/store/testdata/default_config.json", _default_config),
    ("go/internal/store/testdata/validate_cases.json", _validate_cases),
    ("go/internal/store/testdata/save_state_cases.json", _save_state_cases),
    ("go/internal/store/testdata/load_state_cases.json", _load_state_cases),
    ("go/internal/store/testdata/default_model_entries.json", _default_model_entries),
    ("go/internal/linkparser/testdata/parse_line_cases.json", _linkparser_parse_line_cases),
    ("go/internal/linkparser/testdata/parse_lines_cases.json", _linkparser_parse_lines_cases),
    ("go/internal/genconfig/testdata/cases.json", _genconfig_cases_json),
]
GENERATORS.extend(
    (
        f"go/internal/genconfig/testdata/{case['name']}.yaml",
        (lambda case=case: _genconfig_yaml(case)),
    )
    for case in _GENCONFIG_CASES
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify fixtures are up to date without writing anything",
    )
    args = parser.parse_args(argv)

    failures: list[str] = []
    for rel_path, producer in GENERATORS:
        target = ROOT / rel_path
        text = producer()
        if args.check:
            if not target.exists():
                failures.append(f"missing: {rel_path}")
                continue
            current = target.read_text(encoding="utf-8")
            if current != text:
                failures.append(f"out of date: {rel_path}")
            else:
                print(f"ok: {rel_path}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"wrote: {rel_path}")

    if failures:
        for item in failures:
            print(item, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
