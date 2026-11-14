"""task-18 按需 translate 探针：3 类跨方言请求打真实网关端点，抓实际 HTTP 响应。

不启服务、不打真实上游——用 fastapi TestClient + 猴补 _post_json_with_retry /
route / ensure，喂一个假 OpenAI 上游响应，观察网关出站形态与回包形态。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import gateway.gateway as gw  # noqa: E402


class FakeResp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


UPSTREAM_TOOLCALL = {
    "choices": [{
        "index": 0,
        "finish_reason": "tool_calls",
        "message": {
            "role": "assistant",
            "content": None,
            "tool_calls": [{
                "id": "call_1",
                "type": "function",
                "function": {"name": "get_weather", "arguments": "{\"city\":\"SF\"}"},
            }],
        },
    }],
    "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
}
UPSTREAM_TEXT = {
    "choices": [{
        "index": 0,
        "finish_reason": "stop",
        "message": {"role": "assistant", "content": "hi"},
    }],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}


def install():
    async def fake_post(path, payload, sid, raw_model, ctx_hint=0):
        gw.LAST_UPSTREAM = dict(payload)
        # 上游回 tool_calls 当且仅当请求带 tools
        return FakeResp(UPSTREAM_TOOLCALL if payload.get("tools") else UPSTREAM_TEXT)

    async def fake_route(raw_model, ctx_hint=0, sid=None, exclude=None):
        return "fake", (raw_model or "fake-model"), sid

    async def fake_ensure(name):
        return gw.BACKENDS.get(name)

    gw._post_json_with_retry = fake_post
    gw.route = fake_route
    gw.ensure = fake_ensure
    gw.BACKENDS["fake"] = gw.Backend("fake", {
        "base_url": "http://fake/v1", "provider": "openai", "online": False,
    })


def dump(label, req_body, resp):
    print(f"\n===== {label} =====")
    print("[request]", json.dumps(req_body, ensure_ascii=False))
    print(f"[status] {resp.status_code}")
    try:
        print("[response]", json.dumps(resp.json(), ensure_ascii=False))
    except Exception:
        print("[response.raw]", resp.text[:500])


def main():
    install()
    client = TestClient(gw.app)

    # (a) Anthropic tool_result 入站 + 上游 tool_calls 出站回包
    a_req = {
        "model": "fake-model", "max_tokens": 64,
        "tools": [{
            "name": "get_weather",
            "description": "w",
            "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}},
        }],
        "messages": [
            {"role": "user", "content": "weather?"},
            {"role": "assistant", "content": [
                {"type": "tool_use", "id": "call_1", "name": "get_weather",
                 "input": {"city": "SF"}},
            ]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "call_1", "content": "18C sunny"},
            ]},
        ],
    }
    r_a = client.post("/v1/messages", json=a_req)
    dump("(a) /v1/messages tool_use roundtrip", a_req, r_a)
    print("[upstream payload sent]", json.dumps(gw.LAST_UPSTREAM, ensure_ascii=False))

    # (b1) OpenAI image_url 入站 → /v1/chat/completions（透传，无翻译）
    b1_req = {
        "model": "fake-model",
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": "what is this"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
        ]}],
    }
    r_b1 = client.post("/v1/chat/completions", json=b1_req)
    dump("(b1) /v1/chat/completions image_url (passthrough)", b1_req, r_b1)

    # (b2) Anthropic image/source base64 入站 → /v1/messages
    b2_req = {
        "model": "fake-model", "max_tokens": 32,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": "what"},
            {"type": "image", "source": {"type": "base64",
                                          "media_type": "image/png", "data": "QUJD"}},
        ]}],
    }
    r_b2 = client.post("/v1/messages", json=b2_req)
    dump("(b2) /v1/messages image/source (anthropic→openai)", b2_req, r_b2)
    print("[upstream payload sent]", json.dumps(gw.LAST_UPSTREAM, ensure_ascii=False))

    # (c) Gemini parts 入站 → /v1beta/models/fake-model:generateContent
    c_req = {
        "contents": [{"role": "user", "parts": [
            {"text": "hi"},
            {"inlineData": {"mimeType": "image/png", "data": "QUJD"}},
        ]}],
        "generationConfig": {"maxOutputTokens": 16},
    }
    r_c = client.post("/v1beta/models/fake-model:generateContent", json=c_req)
    dump("(c) /v1beta generateContent parts", c_req, r_c)
    print("[upstream payload sent]", json.dumps(gw.LAST_UPSTREAM, ensure_ascii=False))


if __name__ == "__main__":
    main()
