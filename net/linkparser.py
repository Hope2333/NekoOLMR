"""7 协议分享链接 → mihomo ``proxies`` 字典列表（解析 / 去重 / 订阅分流 / 导出 YAML）。

本模块是 **todo 5 的绿测产物**：实现由 :mod:`tests.test_linkparser`（72 例，随红测 commit
固化）钉死。**纯解析，不发任何网络请求，不读 store，不碰磁盘**；运行时依赖仅 stdlib + PyYAML。

本模块**刻意不 import** ``nekorouter.log``（todo 5 的依赖只有 todo 1 与 todo 3）：
去重事件以返回值 :attr:`ParseResult.duplicates` 暴露，由调用方（todo 14 链接导入页）决定怎么呈现。

---------------------------------------------------------------------------
逐协议字段映射表（URI 侧 → mihomo 侧）
---------------------------------------------------------------------------
下面每行左半是**分享链接怎么写**（输入），右半是**写进 mihomo ``proxies`` 的字段名**（输出）。
取证出处见下一节。**字段名一律照抄取证来源，不靠记忆发明。**

vmess    输入 ``vmess://base64(JSON)``；JSON 键 ``v/ps/add/port/id/aid/scy/net/type/host/path/tls/sni/alpn``
         输出 ``type=vmess``, ``uuid←id``, ``alterId←int(aid)``, ``cipher←scy``, ``network←net``,
         ``tls←bool(tls)``, ``servername←sni``【注意：**不是** ``sni``】, ``alpn←split(",", alpn)``,
         ``ws-opts{path←path, headers.Host←host}``

vless     输入 ``vless://<uuid>@host:port?encryption=…&security=tls&sni=…&type=ws&host=…&path=…&flow=…&alpn=…``
         输出 ``type=vless``, ``uuid←userinfo``, ``network←type``, ``tls←(security==tls)``,
         ``servername←sni``【**不是** ``sni``】, ``flow←flow``, ``alpn``, ``ws-opts{path, headers.Host}``

ss        输入 SIP002 ``ss://<userinfo>@host:port/?plugin=…#tag``；
          ``userinfo`` = base64url(``method:password``)，或明文 ``method:password``（2022-blake3 系列必须明文）
         输出 ``type=ss``, ``cipher←method``, ``password``, ``plugin``, ``plugin-opts{mode, host}``

ssr       输入 ``ssr://base64url(host:port:protocol:method:obfs:base64url(password)/?obfsparam=&protoparam=&remarks=&group=)``
          （载荷带不带 ``=`` padding 都要接受；内层 password 亦为 base64url）
         输出 ``type=ssr``, ``cipher←method``, ``password←dec(password)``, ``protocol``,
         ``protocol-param``, ``obfs``, ``obfs-param``

trojan    输入 ``trojan://<password>@host:port?sni=…&alpn=…&type=ws&host=…&path=…#tag``
         输出 ``type=trojan``, ``password``, ``sni``【trojan 系列用 ``sni``】, ``alpn``,
         ``network``, ``ws-opts{path, headers.Host}``

hysteria2 输入 ``hysteria2://<password>@host[:port]/?sni=…&insecure=1&obfs=salamander&obfs-password=…&alpn=…``
          （端口可省略，官方语义默认 443）
         输出 ``type=hysteria2``, ``password``, ``sni``, **``skip-cert-verify←(insecure==1)``**
         【mihomo 没有 ``insecure`` 字段，必须做这个**映射**，不能原样透传】, ``obfs``, ``obfs-password``, ``alpn``

tuic      输入 ``tuic://<uuid>:<password>@host:port?sni=…&alpn=…&congestion_control=…&udp_relay_mode=…``
         输出 ``type=tuic``, ``uuid``, ``password``, ``sni``, ``alpn``,
         ``udp-relay-mode←udp_relay_mode``, ``congestion-controller←congestion_control``

非 7 协议  ``http://`` / ``https://`` 归 ``subscriptions``（不抓取，只归集）；
         其余 ``<scheme>://`` 抛 :class:`UnsupportedScheme`。

---------------------------------------------------------------------------
取证出处（**完整 URL**：代码注释不经 ``log.sanitize_line()`` 过滤
——过滤只作用于日志通道与证据落盘通道，故此处保留可点击的完整形态）
---------------------------------------------------------------------------
mihomo 侧字段（写入 ``proxies`` 的键名）——官方 wiki 与上游源码结构体 yaml tag 双重取证：

- Common Fields（``name``/``type``/``server``/``port`` 必填；``name`` **Must be unique**）
  https://wiki.metacubex.one/en/config/proxies/
- 逐协议页：https://wiki.metacubex.one/en/config/proxies/vmess/ ｜
  https://wiki.metacubex.one/en/config/proxies/vless/ ｜
  https://wiki.metacubex.one/en/config/proxies/ss/ ｜
  https://wiki.metacubex.one/en/config/proxies/ssr/ ｜
  https://wiki.metacubex.one/en/config/proxies/trojan/ ｜
  https://wiki.metacubex.one/en/config/proxies/hysteria2/ ｜
  https://wiki.metacubex.one/en/config/proxies/tuic/ ｜
  https://wiki.metacubex.one/en/config/proxies/transport/（``ws-opts`` 的 path / headers）
- 源码二次复核（结构体 tag 即解析器实际认的键名，Meta 分支）：
  https://raw.githubusercontent.com/MetaCubeX/mihomo/Meta/adapter/outbound/vmess.go（``servername``）
  https://raw.githubusercontent.com/MetaCubeX/mihomo/Meta/adapter/outbound/vless.go（``servername``）
  https://raw.githubusercontent.com/MetaCubeX/mihomo/Meta/adapter/outbound/trojan.go（``sni``）
  https://raw.githubusercontent.com/MetaCubeX/mihomo/Meta/adapter/outbound/hysteria2.go（``sni`` + ``skip-cert-verify``）
  https://raw.githubusercontent.com/MetaCubeX/mihomo/Meta/adapter/outbound/tuic.go（``sni``）
  https://raw.githubusercontent.com/MetaCubeX/mihomo/Meta/adapter/outbound/shadowsocks.go（``plugin`` / ``plugin-opts``）
  https://raw.githubusercontent.com/MetaCubeX/mihomo/Meta/adapter/outbound/shadowsocksr.go（``protocol`` / ``obfs`` 等）

URI 侧字段（分享链接的写法）：

- v2rayN：https://raw.githubusercontent.com/2dust/v2rayN/master/v2rayN/ServiceLib/Handler/Fmt/VmessFmt.cs
  （及同目录 ``VLESSFmt.cs`` / ``ShadowsocksFmt.cs`` / ``TrojanFmt.cs`` / ``TuicFmt.cs`` /
  ``Hysteria2Fmt.cs`` / ``BaseFmt.cs``）
- Shadowsocks SIP002：https://shadowsocks.org/doc/sip002.html
- hysteria 官方分享链接生成：https://raw.githubusercontent.com/apernet/hysteria/master/app/cmd/client.go
  的 ``URI()``；子命令 https://raw.githubusercontent.com/apernet/hysteria/master/app/cmd/share.go
- SSR 链接解析：https://raw.githubusercontent.com/tindy2013/subconverter/master/src/parser/subparser.cpp
  的 ``explodeSSR()``

**两个最易错的映射（均为实证，非推理）**：

1. vmess / vless 的 TLS SNI 在 mihomo 侧叫 **``servername``**。
   ``vmess.go`` / ``vless.go`` 中 ``grep -i sni`` 命中数为 **0**（既无字段也无别名），
   写 ``sni`` 会被静默忽略、TLS 握手缺 SNI。URI 侧的 JSON/query 键才叫 ``sni``。
2. hysteria2 的 URI 参数 ``insecure=1`` → mihomo 字段 **``skip-cert-verify: true``**。
   ``Hysteria2Option`` 结构体里没有 ``insecure``。

**U1 已由推断升级为确证**：ss 的 ``plugin`` 名字映射。
mihomo ``shadowsocks.go`` 里是字面比较 ``if option.Plugin == "obfs"``，
且 ``grep -n 'obfs-local|simple-obfs' shadowsocks.go`` **零命中**（mihomo 不认 SIP002 的
``obfs-local`` 名字）；而 SIP002 示例用的正是 ``obfs-local;obfs=http;obfs-host=…``。
故 ``obfs-local`` / ``simple-obfs`` → mihomo ``obfs`` 是**两端均已取证的翻译关系**，
``plugin-opts`` 的键为 ``mode``（只接受 ``tls`` / ``http``）与 ``host``
（源码 ``simpleObfsOption`` 用 ``TagName: "obfs"`` 解码 ``mode`` / ``host``）。

---------------------------------------------------------------------------
未覆盖 / 不约束（刻意不做，勿当成遗漏）
---------------------------------------------------------------------------
- trojan 的 ``allowInsecure`` / tuic 的 ``allow_insecure`` → ``skip-cert-verify``：
  有旁证（v2rayN 二者皆写入其 ``AllowInsecure``）但**未取证到 mihomo 侧的确切语义**，
  故**不处理、也不约束**（不写该字段）。
- vless 的 ``fp`` → mihomo ``client-fingerprint``：未覆盖。
- ssr 的 ``group``：已解析但不映射（mihomo ``ssr`` 结构体无 group 字段）。
- ``udp`` 字段：本模块**不设置**（mihomo 默认为 false）；是否为节点开启由后续 todo 决定。
- ``ss-opts``（trojan-go）/ ``reality-opts`` / ``shadow-tls-opts`` / ``smux`` 等高级字段：未覆盖。
- mihomo 对**未知键**的处理未实测，故本模块只写取证到的键，调用方不得依赖「多写会被忽略」。
- ``proxies[].name`` 冲突时的**后缀形态**刻意不钉死（只要唯一即可）。

---------------------------------------------------------------------------
使用示例
---------------------------------------------------------------------------
::

    from net.linkparser import parse_text, emit_yaml

    result = parse_text(text)            # 批量：错误/重复都收集，不中断
    result.proxies                       # 去重后的 mihomo proxy dict 列表
    result.subscriptions                 # http(s):// 订阅 URL
    result.duplicates                    # DuplicateEvent(key, name, first_line, line)
    result.errors                        # LinkParseError 实例（含 .scheme / .line）
    emit_yaml(result.proxies)            # 供 netd（todo 6）并入 run/mihomo.yaml 的 proxies 段

行号约定：所有 ``line`` / ``first_line`` 都是**所解析文本的物理行号，1-based，注释行与空行计入**。
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import parse_qs, unquote, urlparse

import yaml

__all__ = [
    "SUPPORTED_SCHEMES",
    "SUBSCRIPTION_SCHEMES",
    "LinkParseError",
    "UnsupportedScheme",
    "InvalidLink",
    "Link",
    "DuplicateEvent",
    "ParseResult",
    "parse_line",
    "parse_lines",
    "parse_text",
    "emit_yaml",
]

#: 本工具解析的 7 个协议（也是 mihomo 的 ``type`` 取值——7 者恰好同名）
SUPPORTED_SCHEMES: tuple[str, ...] = ("vmess", "vless", "ss", "ssr", "trojan", "hysteria2", "tuic")

#: 订阅链接的方案：归 ``subscriptions``，**不抓取**
SUBSCRIPTION_SCHEMES: tuple[str, ...] = ("http", "https")

#: hysteria2 的 URI scheme 允许省略端口，官方语义默认 443
_HYSTERIA2_DEFAULT_PORT = 443

#: ss 的 SIP002 plugin 名 → mihomo plugin 名（mihomo 只认 ``obfs``，见模块头注释 U1）
_SS_PLUGIN_ALIASES = {
    "obfs-local": "obfs",
    "simple-obfs": "obfs",  # SIP002 文档里 "simple-obfs" 是笔误写法，v2rayN 亦归一为 obfs-local
}

#: ssr 载荷主体：host:port:protocol:method:obfs:base64url(password)
_SSR_BODY_RE = re.compile(r"^(\S+):(\d+?):(\S+?):(\S+?):(\S+?):(\S+)$")


# --- 异常族 -----------------------------------------------------------------


class LinkParseError(ValueError):
    """分享链接解析错误基类。

    ``scheme``：识别到的协议名（可能为空串）；``line``：原始输入行。
    两个属性都可供 TUI（todo 14）逐行定位展示。
    """

    def __init__(self, message: str, *, scheme: str = "", line: str = "") -> None:
        super().__init__(message)
        self.scheme = scheme
        self.line = line


class UnsupportedScheme(LinkParseError):
    """``<scheme>://`` 形态，但 scheme 不属于本工具支持的 7 协议。"""


class InvalidLink(LinkParseError):
    """不是分享链接（无 ``://``）、编码损坏、或缺少必需字段。"""


# --- 结果类型 ---------------------------------------------------------------


@dataclass(frozen=True)
class Link:
    """单行解析结果：``kind == "proxy"`` 时用 :attr:`proxy`，``"subscription"`` 时用 :attr:`url`。"""

    kind: str
    proxy: Mapping[str, Any] | None = None
    url: str | None = None
    scheme: str = ""


@dataclass(frozen=True)
class DuplicateEvent:
    """去重事件：``key`` 重复时被跳过（供 todo 14 链接导入页做"去重提示"）。

    ``key`` 形如 ``f"{type}:{server}:{port}"``；``name`` 是被跳过节点的名字；
    ``first_line`` 是首次出现的物理行号，``line`` 是本次重复的物理行号。
    """

    key: str
    name: str
    first_line: int
    line: int


@dataclass
class ParseResult:
    """批量解析结果。四类产物彼此独立：错误与重复都**不中断**其余行的解析。"""

    proxies: list[dict[str, Any]] = field(default_factory=list)
    subscriptions: list[str] = field(default_factory=list)
    duplicates: list[DuplicateEvent] = field(default_factory=list)
    errors: list[LinkParseError] = field(default_factory=list)

    def to_yaml(self) -> str:
        """:func:`emit_yaml` 的便捷入口（供 netd 直接取用）。"""
        return emit_yaml(self.proxies)


# --- 通用工具 ---------------------------------------------------------------


def _b64_to_text(token: str) -> str:
    """URL-safe base64 解码为 UTF-8 文本；容忍缺失的 ``=`` padding（真实链接两种形态都有）。"""
    padded = token + "=" * (-len(token) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
        raise InvalidLink("base64 载荷无法解码为文本") from exc


def _userinfo(parsed) -> str:
    """``urlparse`` 的结果对象**没有** ``userinfo`` 属性——从 netloc 的最后一个 ``@`` 之前取。"""
    netloc = parsed.netloc
    if "@" not in netloc:
        return ""
    return unquote(netloc.rpartition("@")[0])


def _query(raw: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(raw, keep_blank_values=True).items()}


def _split_alpn(value: str) -> list[str]:
    """URI 侧的 ``alpn`` 是逗号串；mihomo 侧 ``ALPN`` 是 ``[]string``。"""
    return [part.strip() for part in value.split(",") if part.strip()]


def _apply_transport(proxy: dict[str, Any], network: str, host: str, path: str) -> None:
    """写入 ``network``，并在 ws 且有 host/path 时写入 ``ws-opts``。"""
    proxy["network"] = network
    if network != "ws" or not (host or path):
        return
    opts: dict[str, Any] = {}
    if path:
        opts["path"] = path
    if host:
        opts["headers"] = {"Host": host}
    proxy["ws-opts"] = opts


def _unique_name(base: str, used: set[str]) -> str:
    """mihomo 要求 ``proxies[].name`` 唯一；``base`` 已被占用时加数字后缀。

    后缀形态（``-2`` / ``-3`` / …）**不在红测契约内**，只保证唯一性与可识别前缀。
    """
    if base not in used:
        return base
    index = 2
    while f"{base}-{index}" in used:
        index += 1
    return f"{base}-{index}"


# --- 逐协议解析 -------------------------------------------------------------


def _parse_vmess(raw: str, line: str) -> dict[str, Any]:
    payload = raw[len("vmess://") :]
    try:
        data = json.loads(_b64_to_text(payload))
    except InvalidLink as exc:
        raise InvalidLink(f"vmess 载荷不是合法 base64/UTF-8：{exc}", scheme="vmess", line=line) from exc
    except json.JSONDecodeError as exc:
        raise InvalidLink("vmess 载荷 base64 解码后不是合法 JSON", scheme="vmess", line=line) from exc
    if not isinstance(data, dict):
        raise InvalidLink("vmess 载荷 JSON 根必须是对象", scheme="vmess", line=line)

    server = str(data.get("add") or "")
    port_text = str(data.get("port") or "")
    uuid = str(data.get("id") or "")
    if not server or not uuid or not port_text.isdigit():
        raise InvalidLink("vmess 缺 add(server) / port / id(uuid)", scheme="vmess", line=line)

    proxy: dict[str, Any] = {
        "name": str(data.get("ps") or ""),
        "type": "vmess",
        "server": server,
        "port": int(port_text),
        "uuid": uuid,
        "alterId": int(str(data.get("aid") or 0) or 0),
        "cipher": str(data.get("scy") or "auto"),
    }
    if str(data.get("tls") or ""):
        proxy["tls"] = True
    if str(data.get("sni") or ""):
        # 取证：vmess.go 的 tag 是 `proxy:"servername"`，写 sni 会被静默忽略
        proxy["servername"] = str(data["sni"])
    if str(data.get("alpn") or ""):
        proxy["alpn"] = _split_alpn(str(data["alpn"]))
    _apply_transport(
        proxy,
        str(data.get("net") or "tcp"),
        str(data.get("host") or ""),
        str(data.get("path") or ""),
    )
    return proxy


def _parse_vless(raw: str, line: str) -> dict[str, Any]:
    parsed = urlparse(raw)
    uuid = unquote(parsed.username or "")
    if not uuid or not parsed.hostname or not parsed.port:
        raise InvalidLink("vless 缺 uuid / server / port", scheme="vless", line=line)
    query = _query(parsed.query)

    proxy: dict[str, Any] = {
        "name": unquote(parsed.fragment),
        "type": "vless",
        "server": parsed.hostname,
        "port": parsed.port,
        "uuid": uuid,
    }
    if query.get("security") == "tls":
        proxy["tls"] = True
    if query.get("sni"):
        # 取证：vless.go 同样只有 `proxy:"servername"`，没有 sni
        proxy["servername"] = query["sni"]
    if query.get("flow"):
        proxy["flow"] = query["flow"]
    if query.get("alpn"):
        proxy["alpn"] = _split_alpn(query["alpn"])
    _apply_transport(proxy, query.get("type") or "tcp", query.get("host", ""), query.get("path", ""))
    return proxy


def _parse_ss(raw: str, line: str) -> dict[str, Any]:
    parsed = urlparse(raw)
    if not parsed.hostname or not parsed.port:
        raise InvalidLink("ss 缺 server / port", scheme="ss", line=line)

    userinfo = _userinfo(parsed)
    if ":" in userinfo:
        # 明文形态（SIP002 要求 2022-blake3 系列必须这样写；其余客户端也常这么做）
        cipher, password = userinfo.split(":", 1)
    else:
        decoded = _b64_to_text(userinfo)
        if ":" not in decoded:
            raise InvalidLink("ss userinfo 不是 method:password 形态", scheme="ss", line=line)
        cipher, password = decoded.split(":", 1)
    if not cipher or not password:
        raise InvalidLink("ss 缺 cipher / password", scheme="ss", line=line)

    proxy: dict[str, Any] = {
        "name": unquote(parsed.fragment),
        "type": "ss",
        "server": parsed.hostname,
        "port": parsed.port,
        "cipher": cipher,
        "password": password,
    }
    plugin = _query(parsed.query).get("plugin", "")
    if plugin:
        proxy.update(_ss_plugin(plugin))
    return proxy


def _ss_plugin(plugin: str) -> dict[str, Any]:
    """SIP002 ``plugin=名字;参数…`` → mihomo ``plugin`` + ``plugin-opts``。

    SIP003 用分号分隔并以 ``\\`` 转义；此处只需覆盖 ``obfs-local`` 与 ``v2ray-plugin``
    （mihomo 只认 ``obfs`` / ``v2ray-plugin`` / …，见模块头注释 U1）。
    """
    parts = [part for part in plugin.split(";") if part]
    vendor = parts[0]
    args = parts[1:]
    mihomo_vendor = _SS_PLUGIN_ALIASES.get(vendor, vendor)

    opts: dict[str, Any] = {}
    for arg in args:
        if "=" in arg:
            key, _, value = arg.partition("=")
            opts[key] = value.replace("\\=", "=").replace("\\,", ",").replace("\\\\", "\\")
        else:
            opts[arg] = True

    if mihomo_vendor == "obfs":
        # SIP003 的 obfs 参数名是 obfs/obfs-host；mihomo 的是 mode/host
        normalized: dict[str, Any] = {}
        if "obfs" in opts:
            normalized["mode"] = opts["obfs"]
        if "obfs-host" in opts:
            normalized["host"] = opts["obfs-host"]
        if "host" in opts:
            normalized.setdefault("host", opts["host"])
        if "mode" in opts:
            normalized.setdefault("mode", opts["mode"])
        opts = normalized

    return {"plugin": mihomo_vendor, "plugin-opts": opts}


def _parse_ssr(raw: str, line: str) -> dict[str, Any]:
    decoded = _b64_to_text(raw[len("ssr://") :])
    body, _, query_text = decoded.partition("/?")
    match = _SSR_BODY_RE.match(body)
    if not match:
        raise InvalidLink(
            "ssr 载荷缺少 host:port:protocol:method:obfs:password 六段结构", scheme="ssr", line=line
        )
    server, port, protocol, method, obfs, password = match.groups()
    if not server or not port.isdigit() or not 1 <= int(port) <= 65535:
        raise InvalidLink("ssr 的 server / port 非法", scheme="ssr", line=line)

    query = _query(query_text)
    remarks = _b64_to_text(query["remarks"]) if query.get("remarks") else ""
    proxy: dict[str, Any] = {
        "name": remarks,
        "type": "ssr",
        "server": server,
        "port": int(port),
        "cipher": method,
        "password": _b64_to_text(password),
        "protocol": protocol,
        "obfs": obfs,
    }
    # 参数名两种写法都接受：subconverter 用 obfsparam/protoparam，本仓语料用 obfs-param/protocol-param
    obfs_param = query.get("obfs-param") or query.get("obfsparam")
    if obfs_param:
        proxy["obfs-param"] = _b64_to_text(obfs_param)
    protocol_param = query.get("protocol-param") or query.get("protoparam")
    if protocol_param:
        proxy["protocol-param"] = _b64_to_text(protocol_param)
    return proxy


def _parse_trojan(raw: str, line: str) -> dict[str, Any]:
    parsed = urlparse(raw)
    password = unquote(parsed.password or "") or unquote(parsed.username or "")
    if not password or not parsed.hostname or not parsed.port:
        raise InvalidLink("trojan 缺 password / server / port", scheme="trojan", line=line)
    query = _query(parsed.query)

    proxy: dict[str, Any] = {
        "name": unquote(parsed.fragment),
        "type": "trojan",
        "server": parsed.hostname,
        "port": parsed.port,
        "password": password,
    }
    if query.get("sni"):
        # 取证：trojan.go 的 tag 是 `proxy:"sni"`（与 vmess/vless 相反）
        proxy["sni"] = query["sni"]
    if query.get("alpn"):
        proxy["alpn"] = _split_alpn(query["alpn"])
    _apply_transport(proxy, query.get("type") or "tcp", query.get("host", ""), query.get("path", ""))
    return proxy


def _parse_hysteria2(raw: str, line: str) -> dict[str, Any]:
    parsed = urlparse(raw)
    password = unquote(parsed.password or "") or unquote(parsed.username or "")
    if not password or not parsed.hostname:
        raise InvalidLink("hysteria2 缺 password / server", scheme="hysteria2", line=line)
    query = _query(parsed.query)

    proxy: dict[str, Any] = {
        "name": unquote(parsed.fragment),
        "type": "hysteria2",
        "server": parsed.hostname,
        # URI scheme 允许省略端口，官方语义默认 443
        "port": parsed.port or _HYSTERIA2_DEFAULT_PORT,
        "password": password,
    }
    if query.get("sni"):
        proxy["sni"] = query["sni"]
    if query.get("insecure") == "1":
        # 取证：Hysteria2Option 没有 insecure 字段，mihomo 侧叫 skip-cert-verify
        proxy["skip-cert-verify"] = True
    if query.get("obfs"):
        proxy["obfs"] = query["obfs"]
    if query.get("obfs-password"):
        proxy["obfs-password"] = query["obfs-password"]
    if query.get("alpn"):
        proxy["alpn"] = _split_alpn(query["alpn"])
    return proxy


def _parse_tuic(raw: str, line: str) -> dict[str, Any]:
    parsed = urlparse(raw)
    uuid = unquote(parsed.username or "")
    password = unquote(parsed.password or "")
    if not uuid or not password or not parsed.hostname or not parsed.port:
        raise InvalidLink("tuic 缺 uuid / password / server / port", scheme="tuic", line=line)
    query = _query(parsed.query)

    proxy: dict[str, Any] = {
        "name": unquote(parsed.fragment),
        "type": "tuic",
        "server": parsed.hostname,
        "port": parsed.port,
        "uuid": uuid,
        "password": password,
    }
    if query.get("sni"):
        proxy["sni"] = query["sni"]
    if query.get("alpn"):
        proxy["alpn"] = _split_alpn(query["alpn"])
    if query.get("udp_relay_mode"):
        proxy["udp-relay-mode"] = query["udp_relay_mode"]
    if query.get("congestion_control"):
        proxy["congestion-controller"] = query["congestion_control"]
    return proxy


_PARSERS = {
    "vmess": _parse_vmess,
    "vless": _parse_vless,
    "ss": _parse_ss,
    "ssr": _parse_ssr,
    "trojan": _parse_trojan,
    "hysteria2": _parse_hysteria2,
    "tuic": _parse_tuic,
}


# --- 公共入口 ---------------------------------------------------------------


def parse_line(line: str) -> Link:
    """解析单行。返回 :class:`Link`；畸形抛异常（不吞错）。

    - 7 协议 → ``Link(kind="proxy", proxy=…)``
    - ``http://`` / ``https://`` → ``Link(kind="subscription", url=…)``
    - 其它 ``<scheme>://`` → :class:`UnsupportedScheme`
    - 无 ``://`` / scheme 为空 / 形态残缺 → :class:`InvalidLink`

    注意「是否非 7 协议」的判据必须是**是否含 ``://`` 分隔符**：
    ``urllib.parse`` 会把 ``example.com:443`` 识别成 scheme ``example.com``，
    若按「scheme 非空」判断就会把裸文本误报成 ``UnsupportedScheme``。
    本函数只负责解析**一条链接**，故空行/注释行同样抛 :class:`InvalidLink`
    （批量场景由 :func:`parse_lines` 先行跳过）。
    """
    raw = line.strip()
    if "://" not in raw:
        raise InvalidLink("不是分享链接（缺少 scheme:// 前缀）", line=line)
    try:
        scheme = urlparse(raw).scheme.lower()
    except ValueError as exc:
        raise InvalidLink(f"链接格式非法：{exc}", line=line) from exc
    if not scheme:
        raise InvalidLink("不是分享链接（scheme 为空）", line=line)
    if scheme in SUBSCRIPTION_SCHEMES:
        return Link(kind="subscription", url=raw, scheme=scheme)
    if scheme not in SUPPORTED_SCHEMES:
        raise UnsupportedScheme(
            f"不支持的协议 {scheme!r}；本工具仅解析 {'/'.join(SUPPORTED_SCHEMES)}",
            scheme=scheme,
            line=line,
        )
    try:
        proxy = _PARSERS[scheme](raw, line)
    except LinkParseError:
        raise
    except ValueError as exc:
        raise InvalidLink(
            f"{scheme} 链接字段值非法：{exc}", scheme=scheme, line=line
        ) from exc
    return Link(kind="proxy", proxy=proxy, scheme=scheme)


def _is_skippable(line: str) -> bool:
    """空行与 ``#`` 注释行：静默跳过（语料文件头、用户粘贴的订阅文本都可能带）。"""
    stripped = line.strip()
    return not stripped or stripped.startswith("#")


def parse_lines(lines: Iterable[str]) -> ParseResult:
    """逐行解析：错误逐行收集、重复跳过并记事件，**都不中断其余行**。

    行号按传入序列的**物理位置**计数（1-based，注释行与空行计入），与用户看到的原文一致。
    """
    result = ParseResult()
    first_seen: dict[str, int] = {}
    used_names: set[str] = set()

    for index, line in enumerate(lines, start=1):
        if _is_skippable(line):
            continue
        try:
            link = parse_line(line)
        except (LinkParseError, ValueError) as exc:
            if not isinstance(exc, LinkParseError):
                exc = InvalidLink(f"链接解析失败：{exc}", line=line)
            if not exc.line:
                exc.line = line
            result.errors.append(exc)
            continue

        if link.kind == "subscription":
            if link.url not in result.subscriptions:
                result.subscriptions.append(link.url)
            continue

        proxy = dict(link.proxy or {})
        base_name = str(proxy.get("name") or "") or f"{proxy['type']}-{proxy['server']}:{proxy['port']}"
        name = _unique_name(base_name, used_names)
        key = f"{proxy['type']}:{proxy['server']}:{proxy['port']}"

        if key in first_seen:
            result.duplicates.append(
                DuplicateEvent(key=key, name=name, first_line=first_seen[key], line=index)
            )
            continue

        proxy["name"] = name
        used_names.add(name)
        first_seen[key] = index
        result.proxies.append(proxy)

    return result


def parse_text(text: str) -> ParseResult:
    """解析整段文本（按行拆分；CRLF 与 LF 等价）。"""
    return parse_lines(text.splitlines())


def emit_yaml(proxies: Sequence[Mapping[str, Any]]) -> str:
    """把 proxies 渲染为可并入 mihomo 配置的 ``proxies:`` YAML 段（供 todo 6 netd）。

    契约：以 ``proxies:`` 开头；``yaml.safe_load`` 往返后与输入逐字段等价；同一输入
    逐字节确定性；``allow_unicode=True`` 使中文节点名不被转义成 ``\\uXXXX``。
    缩进/引号风格不属契约（故调用方不应依赖具体排版）。
    """
    return yaml.safe_dump(
        {"proxies": [dict(proxy) for proxy in proxies]},
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    )
