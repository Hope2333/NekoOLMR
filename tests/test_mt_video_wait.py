"""vid_status wait_s 轮询 + MCP/CLI 透传（tests/test_mt_video_wait.py）。

覆盖：_video_terminal 纯函数、wait_s 多次 poll 到终态、wait_s=0 单次、
超时 timed_out、HTTP 错误 raise、MCP _tool_call 传参、CLI --wait-s 解析。
"""
import importlib
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ocr"))

mt = importlib.import_module("multi_tools")
srv = importlib.import_module("mcp_server")
import mt_cli  # noqa: E402

CFG = {"gateway": "http://gw.test/v1"}


class Resp:
    def __init__(self, payload, status_code=200):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload) if not isinstance(payload, str) else payload

    def json(self):
        return self._payload


class SeqRequests:
    """假 HTTP 客户端：get 依次返回 payloads；用尽后重复最后一个（或走 factory）。"""

    def __init__(self, payloads=None, status_code=200, factory=None):
        self.payloads = list(payloads or [])
        self.status_code = status_code
        self.factory = factory
        self.calls = []

    def get(self, url, timeout=None, **kw):
        self.calls.append({"url": url, "timeout": timeout})
        if self.factory is not None:
            payload = self.factory()
        elif len(self.payloads) > 1:
            payload = self.payloads.pop(0)
        else:
            payload = self.payloads[0]
        return Resp(payload, self.status_code)


class Clock:
    """假时钟：sleep 推进 monotonic，避免真等。"""

    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(mt.time, "monotonic", c.monotonic)
    monkeypatch.setattr(mt.time, "sleep", c.sleep)
    return c


def test_video_terminal_pure():
    assert mt._video_terminal({"status": "RUNNING"}) is False
    assert mt._video_terminal({"status": "queued"}) is False
    assert mt._video_terminal({"status": "processing"}) is False
    assert mt._video_terminal({"status": "success", "url": "u"}) is True
    assert mt._video_terminal({"status": "completed"}) is True
    assert mt._video_terminal({"status": "error"}) is True
    assert mt._video_terminal({"status": "cancelled"}) is True
    # url 出现且 status 非进行中 → 终态
    assert mt._video_terminal({"url": "http://x/v.mp4"}) is True
    assert mt._video_terminal({"status": "processing", "url": "u"}) is False
    assert mt._video_terminal(None) is False


def test_wait_polls_until_success(monkeypatch, clock):
    fake = SeqRequests([
        {"status": "running"},
        {"status": "queued"},
        {"status": "success", "url": "http://x/v.mp4"},
    ])
    monkeypatch.setattr(mt, "requests", fake)
    out = mt.vid_status("v1", wait_s=60, poll_interval=2.0, cfg=CFG)
    assert out["status"] == "success"
    assert out["polls"] == 3
    assert out["wait_s"] == 60
    assert out["elapsed_s"] == 4.0  # 两次 sleep(2)
    assert "timed_out" not in out
    assert len(fake.calls) == 3


def test_wait_zero_single_poll(monkeypatch, clock):
    fake = SeqRequests([{"status": "running"}])
    monkeypatch.setattr(mt, "requests", fake)
    out = mt.vid_status("v1", cfg=CFG)
    assert out["polls"] == 1
    assert out["wait_s"] == 0
    assert "timed_out" not in out
    assert len(fake.calls) == 1


def test_wait_timeout_marks_timed_out(monkeypatch, clock):
    fake = SeqRequests([{"status": "running"}])  # 一直 running
    monkeypatch.setattr(mt, "requests", fake)
    out = mt.vid_status("v1", wait_s=1, poll_interval=0.5, cfg=CFG)
    assert out["status"] == "running"
    assert out["timed_out"] is True
    assert out["polls"] == 3  # t=0 / 0.5 / 1.0
    assert out["elapsed_s"] == 1.0


def test_wait_interval_floor(monkeypatch, clock):
    fake = SeqRequests([{"status": "running"}])
    monkeypatch.setattr(mt, "requests", fake)
    out = mt.vid_status("v1", wait_s=1, poll_interval=0.01, cfg=CFG)  # 被夹到 0.2
    assert out["polls"] == 6  # t=0/0.2/0.4/0.6/0.8/1.0
    assert out["timed_out"] is True


def test_http_error_raises(monkeypatch):
    fake = SeqRequests([{"error": "boom"}], status_code=502)
    monkeypatch.setattr(mt, "requests", fake)
    with pytest.raises(mt.OcrEngineError):
        mt.vid_status("v1", cfg=CFG)


def test_mcp_passes_wait_args(monkeypatch):
    seen = {}

    def fake_status(video_id, model=None, wait_s=0, poll_interval=2.0, cfg=None):
        seen.update(video_id=video_id, model=model, wait_s=wait_s, poll_interval=poll_interval)
        return {"ok": True}

    monkeypatch.setattr(mt, "vid_status", fake_status, raising=False)
    out = srv._tool_call("vid_status", {"video_id": "v9", "model": "m1",
                                       "wait_s": 30, "poll_interval": 1.5})
    assert out == {"ok": True}
    assert seen == {"video_id": "v9", "model": "m1", "wait_s": 30, "poll_interval": 1.5}


def test_mcp_default_wait_zero(monkeypatch):
    seen = {}

    def fake_status(video_id, model=None, wait_s=0, poll_interval=2.0, cfg=None):
        seen.update(wait_s=wait_s, poll_interval=poll_interval)
        return {}

    monkeypatch.setattr(mt, "vid_status", fake_status, raising=False)
    srv._tool_call("vid_status", {"video_id": "v9"})
    assert seen == {"wait_s": 0, "poll_interval": None}


def test_mcp_schema_has_wait_fields():
    tool = next(t for t in srv.TOOLS if t["name"] == "vid_status")
    props = tool["inputSchema"]["properties"]
    assert props["wait_s"]["type"] == "integer"
    assert props["wait_s"]["maximum"] == 600
    assert props["poll_interval"]["type"] == "number"
    assert props["poll_interval"]["minimum"] == 0.2


def test_cli_parses_wait_s(monkeypatch, capsys):
    seen = {}

    def fake_status(video_id, **kw):
        seen.update(video_id=video_id, **kw)
        return {"ok": True}

    monkeypatch.setattr(mt, "vid_status", fake_status, raising=False)
    rc = mt_cli.main(["vid-status", "vid_123", "--model", "vm",
                      "--wait-s", "30", "--poll-interval", "1.5"])
    assert rc == 0
    assert seen == {"video_id": "vid_123", "model": "vm",
                    "wait_s": 30.0, "poll_interval": 1.5}
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_cli_vid_status_defaults_omitted(monkeypatch, capsys):
    seen = {}

    def fake_status(video_id, **kw):
        seen.update(video_id=video_id, **kw)
        return {}

    monkeypatch.setattr(mt, "vid_status", fake_status, raising=False)
    assert mt_cli.main(["vid-status", "vid_123"]) == 0
    assert seen == {"video_id": "vid_123"}
    capsys.readouterr()
