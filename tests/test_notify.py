"""gateway.notify 单元测试（todo 8）：emit / ring 500 / list 过滤 / 已读 / 持久化 / 损坏文件 / webhook / id 唯一性。

webhook 用例用 stdlib ThreadingHTTPServer 当本地端点（同 tests/test_net_ctlclient.py
模式，随机空闲端口），绝不触真实网络；不可达用例指向已关闭端口。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from gateway.notify import NotifyStore, make_store


def _emit_n(store: NotifyStore, n: int) -> list[dict]:
    return [store.emit("upstream_error", "warn", "prov-x", "model-x", f"msg-{i}") for i in range(n)]


# --------------------------------------------------------------------------- #
# 1. emit 形状
# --------------------------------------------------------------------------- #


def test_emit_shape(tmp_path):
    s = NotifyStore(path=str(tmp_path / "n.jsonl"))
    item = s.emit("upstream_error", "warn", "openai", "gpt-x", "boom")
    assert re.fullmatch(r"ntf_[0-9a-f]{8}", item["id"])
    datetime.fromisoformat(item["ts"])  # ts 可解析
    assert item["kind"] == "upstream_error"
    assert item["severity"] == "warn"
    assert item["provider"] == "openai"
    assert item["model"] == "gpt-x"
    assert item["message"] == "boom"
    assert item["read"] is False
    assert s.unread_count() == 1


def test_constructor_does_no_io(tmp_path):
    p = tmp_path / "sub" / "n.jsonl"
    s = NotifyStore(path=str(p))
    assert not p.exists()
    s.list(limit=10)  # 读缺失文件 → 空 ring，不建文件
    assert not p.exists()
    s.unread_count()
    assert not p.exists()
    s.emit("e", "warn", "p", "m", "first")
    assert p.exists()


# --------------------------------------------------------------------------- #
# 2. ring 500
# --------------------------------------------------------------------------- #


def test_ring_keeps_newest_500(tmp_path):
    p = str(tmp_path / "n.jsonl")
    s = NotifyStore(path=p)
    items = _emit_n(s, 505)
    with open(p, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    assert len(lines) == 500  # 文件恰 500 行
    stored = {json.loads(l)["id"] for l in lines}
    for gone in items[:5]:  # 最旧 5 条消失
        assert gone["id"] not in stored
    assert items[-1]["id"] in stored  # 最新在
    # 内存 ring 也 500，且最新在前
    newest = s.list(limit=500)
    assert len(newest) == 500
    assert newest[0]["id"] == items[-1]["id"]
    assert {i["id"] for i in newest} == stored


# --------------------------------------------------------------------------- #
# 3. list 过滤
# --------------------------------------------------------------------------- #


def test_list_filters(tmp_path):
    s = NotifyStore(path=str(tmp_path / "n.jsonl"))
    a = s.emit("e", "warn", "p", "m", "a")
    b = s.emit("e", "warn", "p", "m", "b")
    c = s.emit("e", "warn", "p", "m", "c")
    s.mark_read(a["id"])
    # 最新在前
    assert [i["id"] for i in s.list(limit=10)] == [c["id"], b["id"], a["id"]]
    # limit
    assert [i["id"] for i in s.list(limit=2)] == [c["id"], b["id"]]
    assert s.list(limit=0) == []
    # unread_only
    assert [i["id"] for i in s.list(unread_only=True, limit=10)] == [c["id"], b["id"]]
    # since（排他）：远过去 ts → 全含；远未来 ts → 全滤掉
    assert len(s.list(since="2000-01-01T00:00:00+00:00", limit=10)) == 3
    assert s.list(since="9999-01-01T00:00:00+00:00", limit=10) == []
    # since 非法值 → 不过滤、不崩
    assert len(s.list(since="not-a-timestamp", limit=10)) == 3


# --------------------------------------------------------------------------- #
# 4. mark_read 未知 id / read_all
# --------------------------------------------------------------------------- #


def test_mark_read_unknown_and_read_all(tmp_path):
    s = NotifyStore(path=str(tmp_path / "n.jsonl"))
    assert s.mark_read("ntf_" + "f" * 8) is False
    items = _emit_n(s, 3)
    assert s.mark_read(items[0]["id"]) is True
    assert s.unread_count() == 2
    assert s.read_all() == 2  # 只计新标记的
    assert s.unread_count() == 0
    assert s.read_all() == 0
    # 已读 id 再 mark_read → 仍是 True（id 存在）
    assert s.mark_read(items[0]["id"]) is True


# --------------------------------------------------------------------------- #
# 5. 持久化跨实例
# --------------------------------------------------------------------------- #


def test_persistence_across_instances(tmp_path):
    p = str(tmp_path / "n.jsonl")
    a = NotifyStore(path=p)
    for i in range(3):
        a.emit("e", "warn", "p", "m", f"msg-{i}")
    b = NotifyStore(path=p)
    items = b.list(limit=10)
    assert len(items) == 3
    assert {i["message"] for i in items} == {"msg-0", "msg-1", "msg-2"}
    assert b.unread_count() == 3


# --------------------------------------------------------------------------- #
# 6. 损坏文件 → 干净重启
# --------------------------------------------------------------------------- #


def test_corrupted_file_clean_start(tmp_path):
    p = tmp_path / "n.jsonl"
    p.write_text("not json\n{{{corrupt\n", encoding="utf-8")
    s = NotifyStore(path=str(p))
    assert s.list(limit=10) == []
    assert s.unread_count() == 0
    item = s.emit("e", "warn", "p", "m", "after-corruption")
    assert s.list(limit=10) == [item]  # 旧损坏内容不复活

    p.write_bytes(b"\x00\x01\x02")  # 纯二进制 junk
    s2 = NotifyStore(path=str(p))
    assert s2.list(limit=10) == []
    assert s2.unread_count() == 0

    p.write_text("[1,2,3]\n", encoding="utf-8")  # 合法 JSON 但非 dict
    s3 = NotifyStore(path=str(p))
    assert s3.list(limit=10) == []


# --------------------------------------------------------------------------- #
# 7. webhook（本地 ThreadingHTTPServer，同 ctlclient 模式）
# --------------------------------------------------------------------------- #


class _HookHandler(BaseHTTPRequestHandler):
    captured: list[dict] = []

    def log_message(self, *args) -> None:  # 静音访问日志
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        _HookHandler.captured.append(
            {
                "path": self.path,
                "headers": dict(self.headers.items()),
                "body": json.loads(raw) if raw else None,
            }
        )
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")


@pytest.fixture()
def hook_server():
    _HookHandler.captured = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _HookHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", _HookHandler.captured
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_webhook_posts_all_six_fields(tmp_path, hook_server, monkeypatch):
    import gateway.notify as _n
    monkeypatch.setattr(_n, "url_public_allowed", lambda u: True)
    base, captured = hook_server
    s = NotifyStore(path=str(tmp_path / "n.jsonl"))
    s.emit("upstream_error", "error", "openai", "gpt-x", "first")
    s.emit("upstream_error", "warn", "openai", "gpt-x", "second")
    ok = asyncio.run(s.webhook(base))
    assert ok is True
    assert len(captured) == 1
    req = captured[0]
    assert req["path"] == "/"
    assert req["headers"].get("Content-Type") == "application/json"
    body = req["body"]
    for field in ("kind", "severity", "provider", "model", "message", "ts"):
        assert field in body
    assert body["message"] == "second"  # POST 的是最新一条
    assert body["severity"] == "warn"
    assert body["kind"] == "upstream_error"


def test_webhook_empty_ring_posts_nothing(hook_server):
    base, captured = hook_server
    s = NotifyStore(path="/nonexistent-gateway-notify-dir/n.jsonl")
    assert asyncio.run(s.webhook(base)) is False
    assert captured == []


def test_webhook_closed_port_never_raises(tmp_path, capsys, monkeypatch):
    import gateway.notify as _n
    monkeypatch.setattr(_n, "url_public_allowed", lambda u: True)
    s = NotifyStore(path=str(tmp_path / "n.jsonl"))
    s.emit("e", "warn", "p", "m", "x")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()  # 端口已关 → 连接必然被拒
    ok = asyncio.run(s.webhook(f"http://127.0.0.1:{port}"))
    assert ok is False  # 失败被吞掉，不抛异常
    assert "webhook" in capsys.readouterr().err  # stderr 留痕一行


def test_webhook_blocks_private_and_metadata_targets(tmp_path, hook_server, monkeypatch):
    import gateway.notify as _n
    base, captured = hook_server
    s = NotifyStore(path=str(tmp_path / "n.jsonl"))
    s.emit("e", "warn", "p", "m", "x")
    posted = []
    monkeypatch.setattr(_n.NotifyStore, "_post", staticmethod(lambda url, body: posted.append(url)))
    for bad in (
        base,
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1:1/hook",
        "http://[::1]:8080/hook",
        "http://10.1.2.3/hook",
        "http://192.168.1.5/hook",
        "http://localhost:9000/hook",
        "http://metadata.google.internal/",
        "ftp://example.com/hook",
    ):
        assert asyncio.run(s.webhook(bad)) is False, bad
    assert posted == []
    assert captured == []
    assert _n.url_public_allowed("https://example.com/hook") is True
    assert _n.url_public_allowed("http://2130706433/") is False


# --------------------------------------------------------------------------- #
# 8. 确定性：emit 两次 id 不同
# --------------------------------------------------------------------------- #


def test_emit_ids_unique(tmp_path):
    s = NotifyStore(path=str(tmp_path / "n.jsonl"))
    i1 = s.emit("e", "warn", "p", "m", "same")
    i2 = s.emit("e", "warn", "p", "m", "same")
    assert i1["id"] != i2["id"]


def test_make_store_respects_env(monkeypatch, tmp_path):
    target = str(tmp_path / "env-n.jsonl")
    monkeypatch.setenv("GATEWAY_NOTIFY_STATE", target)
    s = make_store()
    assert s.path == target
    assert not os.path.exists(target)  # make_store 不建文件
