#!/usr/bin/env python3
"""gateway/policy.py（todo 6）：错误分类 + 重试动作矩阵。

纯 stdlib 模块，不 import gateway.gateway（无 fastapi/httpx 依赖），
系统 python3 亦可通过。
"""

from __future__ import annotations

import inspect
import json

import pytest

from gateway.policy import (
    DEFAULT_POLICY,
    ERROR_CLASSES,
    MODERATION_MARKERS,
    RATE_LIMIT_MARKERS,
    PolicyEngine,
    classify,
)


# 1. classify 表 ---------------------------------------------------------------

@pytest.mark.parametrize(
    "status,body,exc,expected",
    [
        (429, "", None, "rate_limit"),
        (500, "internal error", None, "server"),
        (503, "RPS limit exceeded", None, "rate_limit"),
        (401, "", None, "auth"),
        (403, "", None, "auth"),
        (404, "model not found", None, "model_missing"),
        (400, "bad request", None, "bad_request"),
        (400, "content policy violated", None, "moderation"),
        (418, "", None, "other"),
        (0, "", TimeoutError("connect timeout"), "timeout"),
        (0, "", ConnectionResetError("reset"), "timeout"),
    ],
)
def test_classify_table(status, body, exc, expected):
    assert classify(status, body, exc) == expected


def test_classify_http_status_wins_over_exc():
    # status 为合法 HTTP 码时按 status 裁决（exc 只是伴随信息）
    assert classify(429, "", TimeoutError("x")) == "rate_limit"


# 2. 默认 rate_limit 退避阶梯 ---------------------------------------------------

def test_rate_limit_default_backoff_ladder():
    eng = PolicyEngine()
    assert eng.actions_for("rate_limit", attempt=0) == [{"kind": "retry", "wait_ms": 1000}]
    assert eng.actions_for("rate_limit", attempt=1) == [{"kind": "retry", "wait_ms": 2000}]
    # cap=2（max_chain 默认）：attempt=2 穷尽 → next_provider + notify
    assert eng.actions_for("rate_limit", attempt=2) == [
        {"kind": "next_provider"},
        {"kind": "notify", "event": "rate_exhausted"},
    ]


# 3. retry_after_s 覆盖退避 -----------------------------------------------------

def test_rate_limit_retry_after_override():
    eng = PolicyEngine()
    assert eng.actions_for("rate_limit", attempt=0, retry_after_s=3.0) == [
        {"kind": "retry", "wait_ms": 3000},
    ]
    # 下限 100ms
    assert eng.actions_for("rate_limit", attempt=0, retry_after_s=0.05) == [
        {"kind": "retry", "wait_ms": 100},
    ]
    # 非 rate_limit 类不受 retry_after_s 影响
    assert eng.actions_for("server", attempt=0, retry_after_s=3.0) == [
        {"kind": "retry", "wait_ms": 1000},
    ]


# 4. provider 覆盖：rate_limit 立即 stop -----------------------------------------

def test_provider_override_rate_limit_stop():
    eng = PolicyEngine({"retry": {"on": {"rate_limit": [{"kind": "stop"}]}}})
    assert eng.actions_for("rate_limit", attempt=0) == [{"kind": "stop"}]
    # 覆盖不影响其他类
    assert eng.actions_for("server", attempt=0) == [{"kind": "retry", "wait_ms": 1000}]


# 5. provider retry.max 封顶 ------------------------------------------------------

def test_provider_retry_max_caps_retries():
    eng = PolicyEngine({"retry": {"max": 1}})
    assert eng.actions_for("rate_limit", attempt=0) == [{"kind": "retry", "wait_ms": 1000}]
    assert eng.actions_for("rate_limit", attempt=1) == [
        {"kind": "next_provider"},
        {"kind": "notify", "event": "rate_exhausted"},
    ]
    assert eng.actions_for("server", attempt=0) == [{"kind": "retry", "wait_ms": 1000}]
    assert eng.actions_for("server", attempt=1) == [{"kind": "next_provider"}]


# 6. pinned：next_provider 永不返回 ----------------------------------------------

def test_pinned_never_returns_next_provider():
    eng = PolicyEngine()
    for cls in ERROR_CLASSES:
        for attempt in (0, 9):
            acts = eng.actions_for(cls, attempt=attempt, pinned=True)
            assert not any(a.get("kind") == "next_provider" for a in acts), (cls, attempt)
    # rate_limit / server 穷尽降级为 stop（notify 保留）
    assert eng.actions_for("rate_limit", attempt=9, pinned=True) == [
        {"kind": "stop"},
        {"kind": "notify", "event": "rate_exhausted"},
    ]
    assert eng.actions_for("server", attempt=9, pinned=True) == [{"kind": "stop"}]
    # 非 pinned 时 next_provider 仍在
    assert eng.actions_for("server", attempt=9)[0]["kind"] == "next_provider"


# 7. stripped：bad_request 不再 strip ---------------------------------------------

def test_bad_request_strip_once():
    eng = PolicyEngine()
    assert eng.actions_for("bad_request") == [{"kind": "strip_and_retry"}]
    assert eng.actions_for("bad_request", stripped=True) == [{"kind": "stop"}]


# 8. 终止类永不 retry ---------------------------------------------------------------

def test_terminal_classes_never_retry():
    eng = PolicyEngine()
    for cls in ("auth", "moderation", "other"):
        for attempt in (0, 1, 2, 9):
            acts = eng.actions_for(cls, attempt=attempt)
            assert not any(a.get("kind") == "retry" for a in acts), (cls, attempt)
    assert eng.actions_for("auth") == [
        {"kind": "stop"},
        {"kind": "notify", "event": "auth_fail"},
    ]
    assert eng.actions_for("moderation") == [
        {"kind": "stop"},
        {"kind": "notify", "event": "moderation"},
    ]
    assert eng.actions_for("other") == [
        {"kind": "stop"},
        {"kind": "notify", "event": "upstream_error"},
    ]


# 9. 模拟：429,429,200 → 恰好 2 次 retry，waits [1000,2000]，成功 -------------------

def test_simulation_429_429_200():
    eng = PolicyEngine({"id": "p1", "model": "m1"})
    upstream = [429, 429, 200]
    retried: list[int] = []
    outcome = "exhausted"
    for attempt, status in enumerate(upstream):
        if status == 200:
            outcome = "success"
            break
        acts = eng.actions_for(classify(status), attempt=attempt)
        assert [a["kind"] for a in acts] == ["retry"], (attempt, acts)
        retried.append(acts[0]["wait_ms"])
    assert retried == [1000, 2000]
    assert len(retried) == 2
    assert outcome == "success"


# 10. 穷尽：全部 provider 失败 → 终端含 stop，notifications 含预期事件 -------------

def test_exhaustion_all_providers_fail():
    providers = ("p1", "p2")
    events: list[str] = []
    engines = []
    for pid in providers:
        eng = PolicyEngine({"id": pid, "model": "m1"})
        for attempt in (0, 1):  # 链内两次重试
            acts = eng.actions_for("rate_limit", attempt=attempt)
            assert acts[0]["kind"] == "retry"
        last = pid == providers[-1]
        terminal = eng.actions_for("rate_limit", attempt=2, pinned=last)
        kinds = [a["kind"] for a in terminal]
        if last:
            assert "stop" in kinds  # 无下一家 → 终端 stop（网关自撰 503）
        else:
            assert "next_provider" in kinds
        events.extend(n["event"] for n in eng.notifications)
        engines.append(eng)
    assert events == ["rate_exhausted", "rate_exhausted"]
    assert all(n["ts"] == 0 and n["error_class"] == "rate_limit" for e in engines for n in e.notifications)


# 11. on_blacklist 钩子：model_missing 触发一次，重入不重复 -----------------------

def test_on_blacklist_fires_once():
    calls: list[tuple] = []
    eng = PolicyEngine(
        {"id": "p1", "model": "m1"},
        on_blacklist=lambda model, provider: calls.append((model, provider)),
    )
    acts = eng.actions_for("model_missing")
    assert acts == [{"kind": "blacklist_model"}, {"kind": "next_provider"}]
    assert calls == [("m1", "p1")]
    # 重入（第二次 model_missing）不重触发
    eng.actions_for("model_missing", attempt=1)
    assert calls == [("m1", "p1")]
    # pinned 时同样只触发一次，且 next_provider 降级 stop
    calls.clear()
    assert eng.actions_for("model_missing", pinned=True) == [
        {"kind": "blacklist_model"},
        {"kind": "stop"},
    ]
    assert calls == []


# 12. 确定性：两引擎同输入 → 字节级一致 --------------------------------------------

def test_determinism_byte_identical():
    def drive(cfg: dict | None) -> bytes:
        eng = PolicyEngine(cfg, on_blacklist=lambda m, p: None)
        out: list = []
        for cls in ERROR_CLASSES:
            out.append(eng.actions_for(cls, attempt=0))
            out.append(eng.actions_for(cls, attempt=3, pinned=True, stripped=True))
            out.append(eng.actions_for("rate_limit", attempt=1, retry_after_s=2.5))
        out.append(eng.notifications)
        return json.dumps(out, sort_keys=True).encode()

    cfg = {"id": "p1", "model": "m1", "retry": {"max": 1, "on": {"rate_limit": [{"kind": "stop"}]}}}
    assert drive(cfg) == drive(cfg)
    assert drive({"retry": {}}) == drive(None)


# 结构不变量 -----------------------------------------------------------------------

def test_default_policy_shape():
    assert set(DEFAULT_POLICY) == set(ERROR_CLASSES)
    for cls, seq in DEFAULT_POLICY.items():
        assert isinstance(seq, list) and seq, cls
        # 每类序列至少含一个终止动作（stop / next_provider / strip_and_retry）
        terminal = {a["kind"] for a in seq if a["kind"] in ("stop", "next_provider", "strip_and_retry")}
        assert terminal, cls
    assert RATE_LIMIT_MARKERS == (
        "rps", "rate", "throttl", "too many", "quota", "cooldown", "retry-after", "tpm",
    )
    assert MODERATION_MARKERS == (
        "content policy", "content_filter", "safety", "moderation", "inappropriate",
    )


def test_module_is_pure_stdlib():
    import ast

    import gateway.policy as p

    # 模块实际 import 的包必须是纯 stdlib（future / collections.abc / typing）
    tree = ast.parse(inspect.getsource(p))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    assert imported <= {"__future__", "collections.abc", "typing"}, imported
    for banned in ("fastapi", "httpx", "uvicorn", "aiohttp", "gateway.gateway"):
        assert banned not in imported
    # 动作列表互不共享（可安全修改返回值）
    eng = PolicyEngine()
    a = eng.actions_for("rate_limit")
    b = eng.actions_for("rate_limit")
    a.append({"kind": "bogus"})
    assert a != b
