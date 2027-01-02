"""拒答/内容过滤（refusal / content_filter）自动重试测试。

覆盖：
- gateway/refusal.py 的检测函数（多方言响应体 / SSE chunk / 文本 / finish 改写）
- 非流式：同后端重试成功、failover 换后端、耗尽改写 finish_reason、400 安全检查重试
- 流式：头部 peek 检出拒答 → 重试/failover；耗尽后 relay 不改写为拒绝中止（finish→stop）
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

import gateway.gateway as gw
from gateway import refusal

from test_policy_integration import Rig, resp  # noqa: F401  (同目录测试夹具)


@pytest.fixture
def rig(monkeypatch):
    r = Rig(monkeypatch)
    yield r


# ---------------------------------------------------------------- unit: 检测函数


def test_refused_text_markers():
    assert refusal.refused_text("作为一个人工智能语言模型，我还没学习如何回答这个问题，您可以向我问一些其它的问题，我会尽力帮您解决的。")
    assert refusal.refused_text("The response was blocked by the provider's content filter")
    assert refusal.refused_text("ok answer about content filters in general") is None
    # 长文（>400 归一化字符）即使含标记也不判拒答
    long = "作为一个人工智能语言模型" + "x" * 500
    assert refusal.refused_text(long) is None
    assert refusal.refused_text("") is None
    assert refusal.refused_text(None) is None


def test_is_safety_error():
    assert refusal.is_safety_error("failed_precondition_error: 安全检查未通过")
    assert refusal.is_safety_error("CONTENT_FILTER")
    assert refusal.is_safety_error("normal bad request") is None


def test_detect_openai_finish_and_refusal():
    d = refusal.detect({"choices": [{"message": {"content": ""}, "finish_reason": "content_filter"}]})
    assert d and d["kind"] == "finish_reason" and d["detail"] == "content_filter"
    d = refusal.detect({"choices": [{"message": {"content": None, "refusal": "I can't help"}}]})
    assert d and d["kind"] == "refusal"
    assert refusal.detect({"choices": [{"message": {"content": "正常回答"}, "finish_reason": "stop"}]}) is None


def test_detect_anthropic_gemini_responses():
    assert refusal.detect({"stop_reason": "refusal", "content": [{"type": "text", "text": ""}]})["kind"] == "stop_reason"
    assert refusal.detect({"content": [{"type": "refusal", "refusal": "no"}]})["kind"] == "refusal_block"
    assert refusal.detect({"promptFeedback": {"blockReason": "SAFETY"}})["kind"] == "prompt_block"
    assert refusal.detect({"candidates": [{"finishReason": "SAFETY", "content": {}}]})["kind"] == "finish_reason"
    assert refusal.detect({"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "ok"}]}}]}) is None
    assert refusal.detect({"status": "incomplete", "incomplete_details": {"reason": "content_filter"}})["kind"] == "incomplete"
    assert refusal.detect({"status": "completed", "output_text": "fine"}) is None
    assert refusal.detect({"error": {"type": "failed_precondition_error", "message": "安全检查未通过"}})["kind"] == "error"
    assert refusal.detect({"candidates": [{"content": {"parts": [{"text": "作为一个人工智能语言模型，我还没学习如何回答这个问题，您可以向我问一些其它的问题，我会尽力帮您解决的。"}]}}]})["kind"] == "text"


def test_detect_chunk_dialects():
    assert refusal.detect_chunk({"choices": [{"finish_reason": "content_filter"}]})["kind"] == "finish_reason"
    assert refusal.detect_chunk({"choices": [{"delta": {"refusal": "nope"}}]})["kind"] == "refusal"
    assert refusal.detect_chunk({"type": "content_block_start", "content_block": {"type": "refusal"}})["kind"] == "refusal_block"
    assert refusal.detect_chunk({"type": "message_delta", "delta": {"stop_reason": "refusal"}})["kind"] == "stop_reason"
    assert refusal.detect_chunk({"candidates": [{"finishReason": "SAFETY"}]})["kind"] == "finish_reason"
    assert refusal.detect_chunk({"type": "response.incomplete", "response": {"incomplete_details": {"reason": "content_filter"}}})["kind"] == "incomplete"
    assert refusal.detect_chunk({"choices": [{"delta": {"content": "ok"}}]}) is None


def test_rewrite_finish():
    d = {"choices": [{"finish_reason": "content_filter"}]}
    assert refusal.rewrite_finish(d) is True
    assert d["choices"][0]["finish_reason"] == "stop"
    g = {"candidates": [{"finishReason": "SAFETY"}]}
    assert refusal.rewrite_finish(g) is True
    assert g["candidates"][0]["finishReason"] == "STOP"
    n = {"choices": [{"finish_reason": "stop"}]}
    assert refusal.rewrite_finish(n) is False


# ---------------------------------------------------------------- fakes for streaming


class _SResp:
    """可脚本化的 SSE 响应（aiter_lines 逐行 yield，可 aclose）。"""

    _neko = None
    status_code = 200

    def __init__(self, lines):
        self._lines = list(lines)
        self.closed = 0

    async def aiter_lines(self):
        for ln in self._lines:
            yield ln

    async def aclose(self):
        self.closed += 1


def _sse(content=None, finish=None, **extra):
    obj = {"choices": [{"index": 0, "delta": ({"content": content} if content is not None else {}),
                        "finish_reason": finish}]}
    obj.update(extra)
    return "data: " + json.dumps(obj, ensure_ascii=False)


REFUSAL_TEXT = "作为一个人工智能语言模型，我还没学习如何回答这个问题，您可以向我问一些其它的问题，我会尽力帮您解决的。"
OK_LINES = [_sse(content="ok"), _sse(finish="stop"), "data: [DONE]"]
REFUSAL_LINES = [_sse(content=REFUSAL_TEXT), _sse(finish="content_filter"), "data: [DONE]"]


async def _drain(agen):
    out = []
    async for b in agen:
        out.append(b.decode())
    return "".join(out)


# ---------------------------------------------------------------- 非流式集成


def test_nonstream_refusal_same_backend_retry_then_ok(rig, monkeypatch):
    rig.add_backend("pA")
    rig.up.script_for("pA", [
        resp(200, {"choices": [{"message": {"content": ""}, "finish_reason": "content_filter"}]}),
        resp(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}),
    ])
    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    out = rig.chat()
    assert out.status_code == 200
    assert out.json()["choices"][0]["message"]["content"] == "ok"
    assert rig.up.calls_on("pA") == 2
    assert len(rig.asyncio_proxy.sleeps) == 1


def test_nonstream_refusal_failover_to_other_backend(rig, monkeypatch):
    monkeypatch.setattr(gw, "REFUSAL_RETRY_MAX", 0)
    rig.add_backend("pA")
    rig.add_backend("pB")
    rig.up.script_for("pA", [resp(200, {"choices": [{"message": {"content": REFUSAL_TEXT},
                                                      "finish_reason": "stop"}]})])
    rig.up.script_for("pB", [resp(200, {"choices": [{"message": {"content": "ok"},
                                                      "finish_reason": "stop"}]})])
    rig.install(monkeypatch, ["pA", "pB"], exhaust_raise=True)
    out = rig.chat()
    assert out.status_code == 200
    assert out.json()["choices"][0]["message"]["content"] == "ok"
    assert rig.up.calls_on("pA") == 1 and rig.up.calls_on("pB") == 1


def test_nonstream_refusal_exhausted_rewrites_finish_reason(rig, monkeypatch):
    monkeypatch.setattr(gw, "_pinned_model", lambda raw, name: True)
    monkeypatch.setattr(gw, "REFUSAL_RETRY_MAX", 1)
    rig.add_backend("pA")
    rig.up.script_for("pA", [resp(200, {"choices": [{"message": {"content": ""},
                                                      "finish_reason": "content_filter"}]})])
    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    out = rig.chat()
    assert out.status_code == 200
    assert out.json()["choices"][0]["finish_reason"] == "stop"
    assert rig.up.calls_on("pA") == 2  # 1 次 + 1 次同后端重试


def test_nonstream_http_400_safety_error_retries(rig, monkeypatch):
    monkeypatch.setattr(gw, "_pinned_model", lambda raw, name: True)
    rig.add_backend("pA")
    rig.up.script_for("pA", [
        resp(400, {"error": {"type": "failed_precondition_error", "message": "安全检查未通过"}}),
        resp(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}),
    ])
    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    out = rig.chat()
    assert out.status_code == 200
    assert out.json()["choices"][0]["message"]["content"] == "ok"
    assert rig.up.calls_on("pA") == 2


def test_nonstream_other_400_unaffected(rig, monkeypatch):
    """普通 400 (bad_request) 不被拒答逻辑吞掉；仍走原策略（strip_and_retry 后终端返回）。"""
    monkeypatch.setattr(gw, "_pinned_model", lambda raw, name: True)
    rig.add_backend("pA")
    rig.up.script_for("pA", [resp(400, {"error": {"type": "invalid_request_error", "message": "bad field"}})])
    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    out = rig.chat()
    assert out.status_code == 400
    assert rig.up.calls_on("pA") <= 3


def _stream_and_drain(rig, model="m"):
    """同一事件循环内：open_stream → relay 读取全部输出（跨 loop 会触发 generator 绑定错误）。"""
    async def run():
        body = {"model": model, "messages": [{"role": "user", "content": "hi"}], "stream": True}
        client, rsp, up = await gw._open_stream_with_retry("/chat/completions", body, None, model, 0)
        out = []
        async for b in gw._relay_sse(rsp, client):
            out.append(b.decode())
        return up, "".join(out)
    return asyncio.run(run())


# ---------------------------------------------------------------- 流式集成


def test_stream_refusal_retry_then_ok(rig, monkeypatch):
    rig.add_backend("pA")
    rig.up.script_for("pA", [_SResp(REFUSAL_LINES), _SResp(OK_LINES)])
    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    up, text = _stream_and_drain(rig)
    assert rig.up.calls_on("pA") == 2
    assert up == "up-pA"
    assert "ok" in text and "content_filter" not in text


def test_stream_refusal_failover(rig, monkeypatch):
    monkeypatch.setattr(gw, "REFUSAL_RETRY_MAX", 0)
    rig.add_backend("pA")
    rig.add_backend("pB")
    rig.up.script_for("pA", [_SResp(REFUSAL_LINES)])
    rig.up.script_for("pB", [_SResp(OK_LINES)])
    rig.install(monkeypatch, ["pA", "pB"], exhaust_raise=True)
    up, text = _stream_and_drain(rig)
    assert rig.up.calls_on("pA") == 1 and rig.up.calls_on("pB") == 1
    assert "ok" in text


def test_stream_refusal_exhausted_no_abort_finish(rig, monkeypatch):
    monkeypatch.setattr(gw, "_pinned_model", lambda raw, name: True)
    monkeypatch.setattr(gw, "REFUSAL_RETRY_MAX", 0)
    rig.add_backend("pA")
    rig.up.script_for("pA", [_SResp(REFUSAL_LINES)])
    rig.install(monkeypatch, ["pA"], exhaust_raise=False)
    up, text = _stream_and_drain(rig)
    assert "content_filter" not in text  # finish_reason 被改写为 stop
    assert '"finish_reason": "stop"' in text or '"finish_reason":"stop"' in text


def test_relay_sse_rewrites_content_filter_chunk():
    """_relay_sse 对中途出现（未被 peek 拦截）的 content_filter finish 改写为 stop。"""
    lines = [_sse(content="partial"), _sse(finish="content_filter"), "data: [DONE]"]

    async def run():
        out = []
        async for b in gw._relay_sse(_SResp(lines), object()):
            out.append(b.decode())
        return "".join(out)

    text = asyncio.run(run())
    assert "content_filter" not in text
    assert '"finish_reason": "stop"' in text or '"finish_reason":"stop"' in text