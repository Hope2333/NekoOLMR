"""gateway.notify — 站内通知存储（ring 500）+ webhook（todo 8，todo 9 接线）。

纯 stdlib + asyncio 模块：不 import fastapi/httpx/uvicorn，import 时零 I/O
（构造器与 make_store 不建目录、不读文件；只有 emit/mark_read/read_all 首次
落盘时才 makedirs/写文件）。gateway.py 可在 import 期安全地 `make_store()`。

语义
----
- 持久化：jsonl，一行一条通知；默认路径 = 环境变量 GATEWAY_NOTIFY_STATE，
  缺省 ~/.local/share/neko-olmr/gateway/notifications.jsonl；构造器参数可覆盖（测试用 tmp_path）。
- ring 500：emit 溢出后仅保留最新 500 条并重写文件（最旧丢弃）。
- 条目：{"id": "ntf_<8hex>", "ts": ISO-8601 (UTC 时区感知), "kind", "severity",
  "provider", "model", "message", "read": false}；id 取 uuid4().hex[:8]，
  与 ring 内已有条目碰撞时重新生成。
- list(since=...)：排他过滤（ts > since），最新在前；since 解析失败 → 不过滤。
- webhook(url)：async，POST 最新一条通知的 6 字段（kind/severity/provider/
  model/message/ts）；stdlib urllib（timeout=5s）经 asyncio.to_thread 执行；
  任何异常绝不抛给调用方——打印一行到 stderr 后返回 False，成功返回 True。
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import socket
import sys
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

RING_SIZE = 500
WEBHOOK_TIMEOUT_S = 5.0
# 高频 info 事件（历史遗留：hedge_win 曾逐次写入）只保留在指标里，
# 加载旧文件时丢弃，避免把 ring 挤满、淹没可操作事件。
LEGACY_DROP_KINDS = frozenset({"hedge_win"})
_WEBHOOK_FIELDS = ("kind", "severity", "provider", "model", "message", "ts")

# SSRF 私网/元数据拦截：webhook（notify）与 keys/nekorouter（gateway）共用同一套判定。
_BLOCKED_HOSTNAMES = frozenset({
    "localhost", "metadata.google.internal", "metadata.goog",
    "169.254.169.254", "100.100.100.200", "190.0.0.1", "169.254.170.2",
})


def _ip_is_public(ip: Any) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(ip.is_global) and not (
        ip.is_private or ip.is_loopback or ip.is_link_local
        or ip.is_multicast or ip.is_reserved or ip.is_unspecified
    )


def url_public_allowed(url: str) -> bool:
    """URL 安全闸：仅 http(s)，拒绝回环/私网/链路本地/元数据/保留段。

    不解析域名（避免 DNS 查询副作用与超时）；对字面 IP、IPv6、十进制/十六进制
    等 inet_aton 可解析的 IPv4 变体做判定。
    """
    try:
        parsed = urlparse(str(url or "").strip())
    except Exception:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host in _BLOCKED_HOSTNAMES or host.endswith(".localhost"):
        return False
    try:
        return _ip_is_public(ipaddress.ip_address(host))
    except ValueError:
        pass
    # 兼容 inet_aton 的宽松 IPv4 写法（如 2130706433 / 0x7f.1）
    try:
        packed = socket.inet_aton(host)
        return _ip_is_public(ipaddress.IPv4Address(packed))
    except OSError:
        return True


def parse_iso_utc(value: Any) -> datetime:
    """解析 ISO-8601 时间并统一为 UTC aware datetime；naive 视为 UTC，失败抛 ValueError。"""
    s = str(value).strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def default_state_path() -> str:
    """默认状态文件路径：GATEWAY_NOTIFY_STATE 覆盖，缺省 ~/.local/share/neko-olmr/gateway/notifications.jsonl。"""
    return os.environ.get(
        "GATEWAY_NOTIFY_STATE",
        str(Path.home() / ".local/share/neko-olmr/gateway/notifications.jsonl"),
    )


class NotifyStore:
    """ring 500 站内通知 + jsonl 持久化。构造零 I/O，首用时才读文件。"""

    def __init__(self, path: str | None = None) -> None:
        self.path = path if path is not None else default_state_path()
        self._items: list[dict] | None = None  # None = 尚未加载

    # ------------------------------------------------------------------ #
    # 内部：懒加载 / 持久化
    # ------------------------------------------------------------------ #

    def _ensure_loaded(self) -> list[dict]:
        if self._items is None:
            self._items = self._load()
        return self._items

    def _load(self) -> list[dict]:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                lines = fh.readlines()
        except OSError:  # 不存在 / 不可读 → 空 ring
            return []
        items: list[dict] = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                obj: Any = json.loads(line)
            except json.JSONDecodeError:
                # 单行截断（非原子写/进程被杀）不应清空全部历史：跳过坏行继续。
                continue
            if not isinstance(obj, dict):
                continue
            if obj.get("kind") in LEGACY_DROP_KINDS:
                continue
            items.append(obj)
        return items[-RING_SIZE:][-RING_SIZE:]

    def _persist(self) -> None:
        items = self._ensure_loaded()
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as fh:
            for item in items:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    # ------------------------------------------------------------------ #
    # 公共 API
    # ------------------------------------------------------------------ #

    def emit(self, kind: str, severity: str, provider: str, model: str, message: str) -> dict:
        """追加一条通知并落盘；ring 溢出时重写文件保留最新 500 条。"""
        items = self._ensure_loaded()
        known = {i.get("id") for i in items}
        ntf_id = "ntf_" + uuid.uuid4().hex[:8]
        while ntf_id in known:
            ntf_id = "ntf_" + uuid.uuid4().hex[:8]
        item = {
            "id": ntf_id,
            "ts": datetime.now(timezone.utc).isoformat(),
            "kind": str(kind),
            "severity": str(severity),
            "provider": str(provider),
            "model": str(model),
            "message": str(message),
            "read": False,
        }
        items.append(item)
        if len(items) > RING_SIZE:
            self._items = items[-RING_SIZE:]
        self._persist()
        return item

    def list(self, since: str | None = None, limit: int = 50, unread_only: bool = False) -> list[dict]:
        """最新在前；since=ISO ts 排他（ts > since），解析失败则不过滤。"""
        out = list(reversed(self._ensure_loaded()))
        if unread_only:
            out = [i for i in out if not i.get("read")]
        cutoff: datetime | None = None
        if since:
            try:
                cutoff = parse_iso_utc(since)
            except ValueError:
                cutoff = None
        if cutoff is not None:
            out = [i for i in out if self._ts(i) > cutoff]
        return out[: max(0, int(limit))]

    @staticmethod
    def _ts(item: dict) -> datetime:
        try:
            return parse_iso_utc(item.get("ts", ""))
        except ValueError:
            return datetime.min.replace(tzinfo=timezone.utc)

    def mark_read(self, ntf_id: str) -> bool:
        """找到则标记已读并落盘；未知 id → False。"""
        for item in self._ensure_loaded():
            if item.get("id") == ntf_id:
                if not item.get("read"):
                    item["read"] = True
                    self._persist()
                return True
        return False

    def read_all(self) -> int:
        """全部标记已读；返回本次新标记的条数。"""
        n = 0
        for item in self._ensure_loaded():
            if not item.get("read"):
                item["read"] = True
                n += 1
        if n:
            self._persist()
        return n

    def unread_count(self) -> int:
        return sum(1 for i in self._ensure_loaded() if not i.get("read"))

    # ------------------------------------------------------------------ #
    # webhook（todo 9 接线：provider.notify.webhook 非空时 emit 后 create_task）
    # ------------------------------------------------------------------ #

    async def webhook(self, url: str, event: dict | None = None) -> bool:
        """POST 指定通知（或最新一条）的 6 字段到 url；永不向调用方抛异常。
        event 显式传入时避免并发下 items[-1] 把触发它的那条吞掉。"""
        if not url_public_allowed(url):
            print(f"[gateway.notify] webhook 拒绝（私网/回环/元数据地址）: {url}", file=sys.stderr)
            return False
        item = event
        if not isinstance(item, dict):
            items = self._ensure_loaded()
            if not items:
                return False
            item = items[-1]
        body = {k: item.get(k) for k in _WEBHOOK_FIELDS}
        try:
            await asyncio.to_thread(self._post, url, body)
            return True
        except Exception as exc:  # noqa: BLE001 — 契约：绝不传播给调用方
            print(f"[gateway.notify] webhook POST {url} 失败: {exc}", file=sys.stderr)
            return False

    @staticmethod
    def _post(url: str, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=WEBHOOK_TIMEOUT_S) as resp:
            resp.read()


def make_store() -> NotifyStore:
    """gateway 模块级便利函数（todo 9 接线）：默认路径 + 零 I/O 构造。"""
    return NotifyStore()
