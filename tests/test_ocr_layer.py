"""Task12 证据：ocr 层质量加固——超时可配 / 去硬编码 / look 回退 / MCP dispatch。

neko-test venv 无 requests → 用 sys.modules 桩注入假 requests（纯内存，不打网关/OXR）。
"""
from __future__ import annotations

import importlib
import json
import os
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ocr"))


class _FakeResp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code = status
        self._body = body if body is not None else {}
        self.text = text or json.dumps(self._body)

    def json(self):
        if isinstance(self._body, ValueError):
            raise self._body
        return self._body


class _FakeRequestException(Exception):
    pass


def _install_fake_requests():
    m = types.ModuleType("requests")
    m.RequestException = _FakeRequestException
    m.post = lambda *a, **k: _FakeResp()
    m.get = lambda *a, **k: _FakeResp()
    sys.modules["requests"] = m
    return m


@pytest.fixture(scope="module")
def ocrmod():
    fake = _install_fake_requests()
    for name in ("ocr", "multi_tools", "mcp_server", "_http"):
        sys.modules.pop(name, None)
    ocr = importlib.import_module("ocr")
    mt = importlib.import_module("multi_tools")
    mcp = importlib.import_module("mcp_server")
    return ocr, mt, mcp, fake


def test_timeout_env_configurable(ocrmod, monkeypatch):
    ocr, mt, mcp, fake = ocrmod
    # 模块加载时 IMG_TIMEOUT_S 已被 env 定；直接验证默认落在 60 且 env 可覆盖
    from ocr import _timeout_env
    assert _timeout_env("OCR_IMG_TIMEOUT_S", 60.0) == 60.0
    monkeypatch.setenv("OCR_IMG_TIMEOUT_S", "12.5")
    assert _timeout_env("OCR_IMG_TIMEOUT_S", 60.0) == 12.5
    monkeypatch.setenv("OCR_IMG_TIMEOUT_S", "bad")
    assert _timeout_env("OCR_IMG_TIMEOUT_S", 60.0) == 60.0
    # look 短超时存在且远小于旧 380
    assert mt.LOOK_OXR_TIMEOUT_S == mt._DEFAULTS["look_oxr_timeout_s"]
    assert mt.LOOK_TIMEOUT_S == mt._DEFAULTS["look_gateway_timeout_s"]
    assert mt.LOOK_OXR_TIMEOUT_S < 380


def test_no_hardcoded_fallback_in_multi_tools(ocrmod):
    ocr, mt, mcp, fake = ocrmod
    src = (ROOT / "ocr" / "multi_tools.py").read_text()
    assert "agnes-3.0-flash" not in src
    cfg = ocr.load_config()
    assert cfg.get("fallback_model")  # 字面量已迁到 config.json
    assert mt._look_fallback_model(cfg) == cfg["look_model"]


def test_look_fallback_oxr_fail_to_gateway(ocrmod, monkeypatch, tmp_path):
    ocr, mt, mcp, fake = ocrmod
    img = tmp_path / "x.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    # OXR VLM 失败
    monkeypatch.setattr(ocr, "ocr_vlm", lambda *a, **k: {"ok": False, "error": "oxr down"})
    # gateway 成功
    def fake_post(url, json=None, timeout=None, **kw):
        return _FakeResp(200, {"choices": [{"message": {"content": "from gateway"}}]})
    monkeypatch.setattr(fake, "post", fake_post)
    out = mt.look([str(img)], "what is this")
    assert out["ok"] is True
    assert out["text"] == "from gateway"
    assert "fell back to gateway" in out.get("note", "")


def test_look_gateway_timeout_returns_structured(ocrmod, monkeypatch, tmp_path):
    ocr, mt, mcp, fake = ocrmod
    img = tmp_path / "y.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    def boom(*a, **k):
        raise _FakeRequestException("timed out")
    monkeypatch.setattr(fake, "post", boom)
    out = mt._look_gateway([str(img)], "q", None, {"gateway": "http://127.0.0.1:9/v1"})
    assert out["ok"] is False
    assert "unreachable" in out["error"]
    assert out["elapsed_s"] is not None  # 不再 UnboundLocalError


def test_img_gen_timeout_returns_error_not_hang(ocrmod, monkeypatch):
    ocr, mt, mcp, fake = ocrmod
    monkeypatch.setattr(ocr, "IMG_TIMEOUT_S", 0.2)
    def slow(*a, **k):
        assert k.get("timeout") == 0.2
        raise _FakeRequestException("timeout")
    monkeypatch.setattr(fake, "post", slow)
    with pytest.raises(ocr.OcrEngineError, match="unreachable"):
        ocr.img_gen("a cat", cfg={"gateway": "http://127.0.0.1:9/v1"})


def test_ocr_pvl_passes_max_new_tokens(ocrmod, monkeypatch, tmp_path):
    ocr, mt, mcp, fake = ocrmod
    img = tmp_path / "p.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    captured = {}

    def cap(url, json=None, timeout=None, **kw):
        captured.clear()
        captured.update(json or {})
        return _FakeResp(200, {"markdown": "hi"})

    monkeypatch.setattr(fake, "post", cap)
    # 显式给出 -> 透传到 PVL 服务请求体
    res = mcp._tool_call("ocr_pvl", {"files": [str(img)], "max_new_tokens": 321})
    assert captured.get("max_new_tokens") == 321
    assert res["ok"] == 1 and res["results"][0]["markdown"] == "hi"
    # 省略 -> 不下发，交给服务端默认
    mcp._tool_call("ocr_pvl", {"files": [str(img)]})
    assert "max_new_tokens" not in captured


def test_mcp_notification_without_id_returns_none(ocrmod):
    ocr, mt, mcp, fake = ocrmod
    # 无 id 的 tools/call 是 JSON-RPC 通知 -> 不得回复
    assert mcp.handle({"jsonrpc": "2.0", "method": "tools/call",
                       "params": {"name": "ml_process", "arguments": {"data": "{}"}}}) is None
    # 有 id 的 tools/call -> 正常响应
    r = mcp.handle({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                    "params": {"name": "ml_process", "arguments": {"data": "{}"}}})
    assert r is not None and r["id"] == 9 and r["result"]["isError"] is False


def test_mcp_tools_list_and_dispatch(ocrmod):
    ocr, mt, mcp, fake = ocrmod
    r = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    names = [t["name"] for t in r["result"]["tools"]]
    assert len(names) == 17
    assert "look" in names and "ml_process" in names and "multi_engines" in names
    for extra in ("look_video", "vid_gen", "vid_status", "media_models",
                  "settings_get", "settings_set"):
        assert extra in names, extra
    # ml_process 预留标注
    ml = [t for t in r["result"]["tools"] if t["name"] == "ml_process"][0]
    assert "RESERVED" in ml["description"] and "wired=false" in ml["description"]
    # 单工具调用成功形状
    r2 = mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                     "params": {"name": "ml_process", "arguments": {"data": "{\"a\":1}"}}})
    assert r2["result"]["isError"] is False
    payload = json.loads(r2["result"]["content"][0]["text"])
    assert payload["reserved"] is True and payload["wired"] is False
    assert payload["parsed_json"] is True
    # 失败形状
    r3 = mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                     "params": {"name": "look", "arguments": {}}})
    assert r3["result"]["isError"] is True
    err = json.loads(r3["result"]["content"][0]["text"])
    assert err["ok"] is False and "error" in err
