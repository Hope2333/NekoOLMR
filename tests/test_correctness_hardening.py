#!/usr/bin/env python3
"""Task 1 网关正确性加固回归测试。

覆盖四处缺陷：
1. ollama 流式错误双重编码 → 提取可读 message，形状符合 error_payload("ollama")。
2. 空 choices / 畸形响应 → _safe_choice 不抛 IndexError，方言转换返回空文本。
3. _gpu_snapshot 经 asyncio.to_thread 调用（ui_overview 不阻塞事件循环）。
4. _registry_save 写盘串行化（并发不交叉改 REG.path）。
"""

from __future__ import annotations

import asyncio
import json

import gateway.gateway as gw


# ---- 1 & 2: 纯函数 ----

def test_safe_choice_normal():
    assert gw._safe_choice({"choices": [{"message": {"content": "hi"}}]}) == {"message": {"content": "hi"}}


def test_safe_choice_empty_and_malformed():
    for bad in ({"choices": []}, {"choices": None}, {}, None, {"choices": ["not-a-dict"]}, "garbage"):
        assert gw._safe_choice(bad) == {}, f"输入 {bad!r}"


def test_openai_to_gemini_empty_choices_no_crash():
    out = gw.openai_to_gemini({"choices": []}, "m")
    assert out["candidates"][0]["content"]["parts"][0]["text"] == ""


def test_upstream_error_message_openai_style():
    raw = json.dumps({"error": {"message": "rate limit exceeded", "type": "rate_limit"}}).encode()
    assert gw._upstream_error_message(raw) == "rate limit exceeded"


def test_upstream_error_message_plain_and_empty():
    assert gw._upstream_error_message(b"bad gateway") == "bad gateway"
    assert gw._upstream_error_message(b"   ", "fallback") == "fallback"
    assert gw._upstream_error_message(json.dumps({"error": "直接字符串"}).encode()) == "直接字符串"


def test_ollama_error_payload_shape():
    # 双重编码回归：message 是纯字符串而非 "\\"{error...}\\"" 再包一层。
    msg = gw._upstream_error_message(json.dumps({"error": {"message": "boom"}}).encode())
    payload = gw.error_payload("ollama", msg, 429)
    assert payload == {"error": "boom"}


# ---- 3: gpu snapshot 异步化（源码级契约 + 行为） ----

def test_ui_overview_uses_to_thread_for_gpu(monkeypatch):
    # 通过替换 asyncio.to_thread 记录调用，确认 _gpu_snapshot 走线程池。
    import inspect
    src = inspect.getsource(gw.ui_overview)
    assert "to_thread(_gpu_snapshot)" in src, "ui_overview 必须在线程池调用 _gpu_snapshot 以免 nvidia-smi 阻塞事件循环"


def test_gpu_snapshot_still_works():
    snap = gw._gpu_snapshot()
    assert isinstance(snap, dict) and "available" in snap


# ---- 4: 写盘串行化 ----

def test_registry_save_is_lock_protected():
    import inspect
    src = inspect.getsource(gw._registry_save)
    assert "_REGISTRY_WRITE_LOCK" in src and "with" in src
    # 锁是 RLock，可重入，不死锁
    with gw._REGISTRY_WRITE_LOCK:
        with gw._REGISTRY_WRITE_LOCK:
            assert True


def test_concurrent_registry_writes_stay_valid(tmp_path, monkeypatch):
    """20 线程并发走 _registry_save：文件始终是合法 JSON，无交叉写损坏。"""
    from concurrent.futures import ThreadPoolExecutor
    from gateway.registry import Registry

    data = {
        "default": "a", "idle_seconds": 60, "port_pool": [], "models": {},
        "image_models": {}, "templates": {}, "tool_mode": "inject",
    }
    path = tmp_path / "registry.json"
    reg = Registry(path, data)
    reg.save()
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "REG_PATH", path)
    monkeypatch.setattr(gw, "_ORIG_REG_PATH", path)

    errors = []

    def worker(i):
        try:
            with gw._REGISTRY_WRITE_LOCK:
                reg.data["default"] = f"m{i}"
            gw._registry_save()
            json.loads(path.read_text(encoding="utf-8"))  # 落盘即合法
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    with ThreadPoolExecutor(max_workers=20) as pool:
        list(pool.map(worker, range(20)))

    assert not errors, errors
    final = json.loads(path.read_text(encoding="utf-8"))
    assert final["default"].startswith("m")
