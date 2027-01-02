"""gateway.refusal — 拒答 / 内容过滤（refusal / content_filter）检测（纯 stdlib，无 I/O）。

用于网关在「HTTP 200 但内容是审核拦截/拒答」或「上游 400 安全检查未通过」时
触发自动重试（见 gateway.gateway 的 REFUSAL_RETRY 接线）。

依据 SenseNova API 文档：
- OpenAI Chat/Completions：`finish_reason` 枚举含 `content_filter`（内容被合规审核拦截）；
  `choices[].message.refusal` 非空。
- Anthropic Messages：`stop_reason == "refusal"`；content block `type == "refusal"`。
- Gemini：`promptFeedback.blockReason` 非空；`candidates[].finishReason` ∈ 安全类枚举。
- OpenAI Responses：`status == "incomplete"` 且 `incomplete_details.reason == "content_filter"`；
  `status == "failed"` 的 error；`output[].content[].type == "refusal"`。
- HTTP 错误体：`failed_precondition_error`（前置条件不满足，含安全检查未通过）、
  `content_filter` 等。
- 短文本拒答句式（如「作为一个人工智能语言模型，我还没学习如何回答这个问题…」、
  「The response was blocked by the provider's content filter」）。

注意：纯文本匹配仅作用于「短回复」（归一化后 ≤ MAX_REFUSAL_TEXT 字符），避免
长文中引用这些句子被误判为拒答。
"""

from __future__ import annotations

from typing import Any

MAX_REFUSAL_TEXT = 400

TEXT_MARKERS = (
    "作为一个人工智能语言模型",
    "我还没学习如何回答这个问题",
    "我还没学会如何回答这个问题",
    "blocked by the provider's content filter",
    "blocked by the provider’s content filter",
)

# OpenAI finish_reason / Gemini finishReason 的安全拦截枚举
BLOCKED_FINISH = frozenset(
    {
        "content_filter",
        "content-filter",
        "refusal",
        "SAFETY",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
        "RECITATION",
        "IMAGE_SAFETY",
        "IMAGE_PROHIBITED_CONTENT",
    }
)

# 错误体（仅用在 error 对象 / HTTP 错误文本）里的安全检查标记
SAFETY_ERROR_MARKERS = (
    "content_filter",
    "content-filter",
    "content filter",
    "failed_precondition_error",
    "安全检查",
    "内容审核",
    "合规审核",
)


def _norm(text: str) -> str:
    return "".join(text.split())


def refused_text(text: Any) -> str | None:
    """短文本拒答句式匹配：命中返回 marker，否则 None。长文（>400 归一化字符）不判。"""
    if not isinstance(text, str) or not text:
        return None
    t = _norm(text)
    if not t or len(t) > MAX_REFUSAL_TEXT:
        return None
    for m in TEXT_MARKERS:
        if _norm(m) in t:
            return m
    return None


def is_safety_error(text: Any) -> str | None:
    """错误体里是否含安全检查类标记（content_filter / failed_precondition_error / 安全检查…）。"""
    if not isinstance(text, str) or not text:
        return None
    low = text.lower()
    for m in SAFETY_ERROR_MARKERS:
        if m.lower() in low:
            return m
    return None


def _texts_from(data: dict[str, Any]) -> list[str]:
    """提取响应体中的全部文本片段（多方言）。"""
    out: list[str] = []
    # OpenAI chat / completions
    choices = data.get("choices")
    if isinstance(choices, list):
        for ch in choices:
            if not isinstance(ch, dict):
                continue
            msg = ch.get("message")
            if isinstance(msg, dict):
                c = msg.get("content")
                if isinstance(c, str):
                    out.append(c)
                elif isinstance(c, list):
                    for b in c:
                        if isinstance(b, dict) and isinstance(b.get("text"), str):
                            out.append(b["text"])
            t = ch.get("text")
            if isinstance(t, str):
                out.append(t)
    # Anthropic
    content = data.get("content")
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and isinstance(b.get("text"), str):
                out.append(b["text"])
    # Gemini
    candidates = data.get("candidates")
    if isinstance(candidates, list):
        for cand in candidates:
            if not isinstance(cand, dict):
                continue
            cc = cand.get("content")
            if isinstance(cc, dict):
                for p in cc.get("parts") or []:
                    if isinstance(p, dict) and isinstance(p.get("text"), str):
                        out.append(p["text"])
    # OpenAI Responses
    ot = data.get("output_text")
    if isinstance(ot, str):
        out.append(ot)
    output = data.get("output")
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            for c in item.get("content") or []:
                if isinstance(c, dict) and isinstance(c.get("text"), str):
                    out.append(c["text"])
    return out


def detect(data: Any) -> dict[str, Any] | None:
    """检测非流式响应体（200 的正常响应 / 已解析的错误体）。

    返回 `{"kind": ..., "detail": ...}` 或 None。
    kind ∈ error / finish_reason / refusal / stop_reason / refusal_block /
           prompt_block / incomplete / text。
    """
    if data is None:
        return None
    if isinstance(data, str):
        m = is_safety_error(data)
        if m:
            return {"kind": "error", "detail": m}
        m = refused_text(data)
        if m:
            return {"kind": "text", "detail": m}
        return None
    if not isinstance(data, dict):
        return None

    err = data.get("error")
    if isinstance(err, dict):
        msg = str(err.get("message") or "")
        blob = " ".join(str(err.get(k) or "") for k in ("type", "code", "message"))
        m = is_safety_error(blob) or is_safety_error(msg)
        if m:
            return {"kind": "error", "detail": m}

    choices = data.get("choices")
    if isinstance(choices, list):
        for ch in choices:
            if not isinstance(ch, dict):
                continue
            fr = ch.get("finish_reason")
            if isinstance(fr, str) and fr in BLOCKED_FINISH:
                return {"kind": "finish_reason", "detail": fr}
            msg = ch.get("message")
            if isinstance(msg, dict) and msg.get("refusal"):
                return {"kind": "refusal", "detail": "message.refusal"}

    if data.get("stop_reason") == "refusal":
        return {"kind": "stop_reason", "detail": "refusal"}
    content = data.get("content")
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") == "refusal":
                return {"kind": "refusal_block", "detail": "content[].refusal"}

    pf = data.get("promptFeedback")
    if isinstance(pf, dict) and pf.get("blockReason"):
        return {"kind": "prompt_block", "detail": str(pf.get("blockReason"))}
    candidates = data.get("candidates")
    if isinstance(candidates, list):
        for cand in candidates:
            if isinstance(cand, dict):
                fr = cand.get("finishReason")
                if isinstance(fr, str) and fr in BLOCKED_FINISH:
                    return {"kind": "finish_reason", "detail": fr}

    idet = data.get("incomplete_details")
    if data.get("status") == "incomplete" and isinstance(idet, dict) and idet.get("reason") == "content_filter":
        return {"kind": "incomplete", "detail": "content_filter"}
    output = data.get("output")
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            for c in item.get("content") or []:
                if isinstance(c, dict) and c.get("type") == "refusal":
                    return {"kind": "refusal_block", "detail": "output[].refusal"}

    for t in _texts_from(data):
        m = refused_text(t)
        if m:
            return {"kind": "text", "detail": m}
    return None


def text_delta(obj: Any) -> str:
    """提取单个流式 chunk / event 的文本增量（多方言）。"""
    if not isinstance(obj, dict):
        return ""
    # OpenAI chat chunk
    choices = obj.get("choices")
    if isinstance(choices, list) and choices:
        ch = choices[0]
        if isinstance(ch, dict):
            d = ch.get("delta")
            if isinstance(d, dict):
                c = d.get("content")
                if isinstance(c, str):
                    return c
                if isinstance(c, list):
                    return "".join(b.get("text", "") for b in c
                                   if isinstance(b, dict) and isinstance(b.get("text"), str))
            t = ch.get("text")
            if isinstance(t, str):
                return t
    # Anthropic
    if obj.get("type") == "content_block_delta":
        d = obj.get("delta")
        if isinstance(d, dict) and isinstance(d.get("text"), str):
            return d["text"]
    # Gemini
    candidates = obj.get("candidates")
    if isinstance(candidates, list):
        out = []
        for cand in candidates:
            if isinstance(cand, dict):
                cc = cand.get("content")
                if isinstance(cc, dict):
                    for p in cc.get("parts") or []:
                        if isinstance(p, dict) and isinstance(p.get("text"), str):
                            out.append(p["text"])
        return "".join(out)
    # Responses events
    if obj.get("type") == "response.output_text.delta" and isinstance(obj.get("delta"), str):
        return obj["delta"]
    return ""


def detect_chunk(obj: Any) -> dict[str, Any] | None:
    """检测单个 SSE chunk / event 是否携带拒答/内容过滤信号（不含跨 chunk 的文本累积）。"""
    if not isinstance(obj, dict):
        return None
    err = obj.get("error")
    if isinstance(err, dict):
        blob = " ".join(str(err.get(k) or "") for k in ("type", "code", "message"))
        m = is_safety_error(blob)
        if m:
            return {"kind": "error", "detail": m}
    choices = obj.get("choices")
    if isinstance(choices, list):
        for ch in choices:
            if not isinstance(ch, dict):
                continue
            fr = ch.get("finish_reason")
            if isinstance(fr, str) and fr in BLOCKED_FINISH:
                return {"kind": "finish_reason", "detail": fr}
            d = ch.get("delta")
            if isinstance(d, dict) and d.get("refusal"):
                return {"kind": "refusal", "detail": "delta.refusal"}
    if obj.get("type") == "content_block_start":
        cb = obj.get("content_block")
        if isinstance(cb, dict) and cb.get("type") == "refusal":
            return {"kind": "refusal_block", "detail": "content_block_start"}
    if obj.get("type") == "message_delta":
        d = obj.get("delta")
        if isinstance(d, dict) and d.get("stop_reason") == "refusal":
            return {"kind": "stop_reason", "detail": "refusal"}
    pf = obj.get("promptFeedback")
    if isinstance(pf, dict) and pf.get("blockReason"):
        return {"kind": "prompt_block", "detail": str(pf.get("blockReason"))}
    candidates = obj.get("candidates")
    if isinstance(candidates, list):
        for cand in candidates:
            if isinstance(cand, dict):
                fr = cand.get("finishReason")
                if isinstance(fr, str) and fr in BLOCKED_FINISH:
                    return {"kind": "finish_reason", "detail": fr}
    if obj.get("type") == "response.incomplete":
        resp = obj.get("response")
        if isinstance(resp, dict):
            idet = resp.get("incomplete_details")
            if isinstance(idet, dict) and idet.get("reason") == "content_filter":
                return {"kind": "incomplete", "detail": "content_filter"}
    if obj.get("type") == "response.failed":
        resp = obj.get("response")
        if isinstance(resp, dict):
            e = resp.get("error")
            if isinstance(e, dict):
                blob = " ".join(str(e.get(k) or "") for k in ("type", "code", "message"))
                m = is_safety_error(blob)
                if m:
                    return {"kind": "error", "detail": m}
    return None


def rewrite_finish(data: Any) -> bool:
    """把「耗尽重试后仍被拦截」的 finish_reason 改写为安全终态，避免下游把响应判成拒答中止。

    - OpenAI chat/completions: choices[].finish_reason content_filter/content-filter/refusal → "stop"
    - Gemini: candidates[].finishReason ∈ 安全枚举 → "STOP"
    返回是否发生改写。就地修改 dict。
    """
    changed = False
    if not isinstance(data, dict):
        return False
    choices = data.get("choices")
    if isinstance(choices, list):
        for ch in choices:
            if not isinstance(ch, dict):
                continue
            fr = ch.get("finish_reason")
            if isinstance(fr, str) and fr in BLOCKED_FINISH:
                ch["finish_reason"] = "stop"
                changed = True
    candidates = data.get("candidates")
    if isinstance(candidates, list):
        for cand in candidates:
            if not isinstance(cand, dict):
                continue
            fr = cand.get("finishReason")
            if isinstance(fr, str) and fr in BLOCKED_FINISH:
                cand["finishReason"] = "STOP"
                changed = True
    return changed
