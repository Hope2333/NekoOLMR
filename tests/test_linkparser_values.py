"""linkparser 数值/端口畸形输入的回归测试（审计 round13 P2-6）。

钉死三件事：
1. 单行解析中 ``urlparse`` 端口 ``ValueError`` 与 vmess ``int()`` 的 ``ValueError``
   都包成 :class:`InvalidLink`（带 scheme / line），不再逃逸原生 ValueError；
2. ``parse_lines`` 逐行收集这些错误，坏行 + 好行混合文本时好行仍被解析；
3. SSR 端口做 1..65535 校验（非只判 "0"）。
"""

from __future__ import annotations

import base64
import json

import pytest

from net.linkparser import InvalidLink, LinkParseError, parse_line, parse_lines

GOOD_TROJAN = "trojan://FAKEtrojanPw01@trojan-a.example.com:443?sni=sni.example.com#ok-good"


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")


def _vmess_link(aid: str) -> str:
    payload = {
        "v": "2",
        "ps": "bad-vmess",
        "add": "bad-vmess.example.com",
        "port": "443",
        "id": "00000000-0000-4000-8000-000000000099",
        "aid": aid,
        "scy": "auto",
        "net": "tcp",
    }
    return "vmess://" + _b64(json.dumps(payload))


def _ssr_link(port: str) -> str:
    inner_pw = _b64("FAKEssrPw099")
    body = f"bad-ssr.example.com:{port}:origin:aes-256-cfb:plain:{inner_pw}/?remarks={_b64('bad-ssr')}"
    return "ssr://" + _b64(body)


@pytest.mark.parametrize(
    "line,scheme",
    [
        ("vless://00000000-0000-4000-8000-000000000098@v.example.com:99999#bad-port", "vless"),
        ("vless://00000000-0000-4000-8000-000000000098@v.example.com:notaport#bad-port", "vless"),
        ("ss://YWVzLTI1Ni1nY206RkFLRXNzUHcwMQ==@s.example.com:99999#bad-port", "ss"),
        ("ss://YWVzLTI1Ni1nY206RkFLRXNzUHcwMQ==@s.example.com:notaport#bad-port", "ss"),
        ("trojan://FAKEtrojanPw09@t.example.com:99999?sni=sni.example.com#bad-port", "trojan"),
        ("trojan://FAKEtrojanPw09@t.example.com:notaport?sni=sni.example.com#bad-port", "trojan"),
    ],
)
def test_bad_port_valueerror_becomes_invalid_link(line, scheme):
    with pytest.raises(InvalidLink) as excinfo:
        parse_line(line)
    error = excinfo.value
    assert isinstance(error, LinkParseError)
    assert error.scheme == scheme
    assert error.line == line
    assert str(error).strip()
    assert line not in str(error), "异常信息不得回显整条链接"


def test_vmess_non_numeric_aid_becomes_invalid_link():
    line = _vmess_link("abc")
    with pytest.raises(InvalidLink) as excinfo:
        parse_line(line)
    error = excinfo.value
    assert error.scheme == "vmess"
    assert error.line == line
    assert "aid" in str(error) or "int" in str(error) or "非法" in str(error)


def test_vmess_non_numeric_port_is_invalid_link():
    payload = {
        "ps": "bad-vmess",
        "add": "bad-vmess.example.com",
        "port": "notaport",
        "id": "00000000-0000-4000-8000-000000000099",
        "aid": "0",
    }
    line = "vmess://" + _b64(json.dumps(payload))
    with pytest.raises(InvalidLink):
        parse_line(line)


@pytest.mark.parametrize("port", ["0", "65536", "99999"])
def test_ssr_port_out_of_range_is_invalid_link(port):
    line = _ssr_link(port)
    with pytest.raises(InvalidLink) as excinfo:
        parse_line(line)
    assert excinfo.value.scheme == "ssr"
    assert excinfo.value.line == line


def test_ssr_port_boundaries_accepted():
    for port in ("1", "65535"):
        link = parse_line(_ssr_link(port))
        assert link.proxy["port"] == int(port)


def test_parse_lines_collects_value_errors_and_keeps_good_lines():
    bad_port = "vless://00000000-0000-4000-8000-000000000098@v.example.com:99999#bad-port"
    bad_text_port = "ss://YWVzLTI1Ni1nY206RkFLRXNzUHcwMQ==@s.example.com:notaport#bad-port"
    bad_aid = _vmess_link("abc")
    bad_ssr = _ssr_link("99999")
    lines = [
        "# 注释行",
        GOOD_TROJAN,
        bad_port,
        bad_text_port,
        bad_aid,
        "",
        bad_ssr,
    ]
    result = parse_lines(lines)
    assert [p["name"] for p in result.proxies] == ["ok-good"]
    assert len(result.errors) == 4
    assert all(isinstance(e, InvalidLink) for e in result.errors)
    assert [e.line for e in result.errors] == [bad_port, bad_text_port, bad_aid, bad_ssr]
    assert [e.scheme for e in result.errors] == ["vless", "ss", "vmess", "ssr"]
    assert result.subscriptions == []
