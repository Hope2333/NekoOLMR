"""回归：上游 SSE 干净 EOF 不得静默截断或伪装正常结束。

背景（conformance-harness fault_cut 探针）：上游写完 1 个 chunk 后正常关闭连接
（httpx 视为 EOF，不抛异常）时：
- `_relay_sse_with_tools` 曾补发 `finish_reason:"stop"` + `[DONE]`（把截断伪装成正常完成）；
- `_relay_sse` 曾什么都不补（静默结束）。
修复后：无 finish_reason 且无 [DONE] → 补 error 帧 + [DONE]；
有 finish_reason 但缺 [DONE] → 只补 [DONE]；正常 [DONE] 流行为不变。
"""
import asyncio
import json

from gateway import gateway as gw


class _StreamResp:
    _neko = None

    def __init__(self, lines):
        self._lines = lines

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def aclose(self):
        pass


class _StreamClient:
    async def aclose(self):
        pass


def _collect(agen):
    async def run():
        out = []
        async for chunk in agen:
            out.append(chunk.decode())
        return out

    return asyncio.run(run())


def _error_frames(lines):
    out = []
    for line in lines:
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            continue
        try:
            obj = json.loads(payload)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("error"):
            out.append(obj)
    return out


CUT_LINES = [
    'data: {"id":"x","object":"chat.completion.chunk","created":0,"model":"m",'
    '"choices":[{"index":0,"delta":{"content":"par"},"finish_reason":null}]}'
]


def test_relay_sse_premature_eof_emits_error_and_done():
    joined = "".join(_collect(gw._relay_sse(_StreamResp(CUT_LINES), _StreamClient())))
    errs = _error_frames(joined.splitlines())
    assert len(errs) == 1
    assert errs[0]["error"]["type"] == "upstream_error"
    assert "upstream stream ended without [DONE]" in joined
    assert joined.rstrip().endswith("[DONE]")


def test_relay_sse_finish_without_done_appends_done_only():
    lines = [
        'data: {"choices":[{"index":0,"delta":{"content":"ok"},"finish_reason":null}]}',
        'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}',
    ]
    joined = "".join(_collect(gw._relay_sse(_StreamResp(lines), _StreamClient())))
    assert not _error_frames(joined.splitlines())
    assert "finish_reason" in joined
    assert joined.rstrip().endswith("data: [DONE]")


def test_relay_sse_done_stream_unchanged():
    lines = CUT_LINES + ["data: [DONE]"]
    joined = "".join(_collect(gw._relay_sse(_StreamResp(lines), _StreamClient())))
    assert not _error_frames(joined.splitlines())
    assert joined.count("data: [DONE]") == 1
    assert joined.rstrip().endswith("data: [DONE]")


def test_relay_sse_with_tools_premature_eof_emits_error_not_stop():
    body = {"model": "m", "messages": [{"role": "user", "content": "hi"}], "stream": True}
    joined = "".join(
        _collect(gw._relay_sse_with_tools(_StreamResp(CUT_LINES), _StreamClient(), body, None, 0))
    )
    errs = _error_frames(joined.splitlines())
    assert len(errs) == 1 and errs[0]["error"]["type"] == "upstream_error"
    assert "upstream stream ended without [DONE]" in joined
    assert '"finish_reason": "stop"' not in joined  # 不得再伪装正常收尾
    assert joined.rstrip().endswith("[DONE]")


def test_relay_sse_with_tools_normal_stream_unchanged():
    body = {"model": "m", "messages": [{"role": "user", "content": "hi"}], "stream": True}
    lines = [
        'data: {"choices":[{"index":0,"delta":{"content":"hi"},"finish_reason":null}]}',
        'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}',
        "data: [DONE]",
    ]
    joined = "".join(
        _collect(gw._relay_sse_with_tools(_StreamResp(lines), _StreamClient(), body, None, 0))
    )
    assert not _error_frames(joined.splitlines())
    assert '"finish_reason": "stop"' in joined
    assert joined.rstrip().endswith("[DONE]")
