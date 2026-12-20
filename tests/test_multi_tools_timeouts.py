"""multi-tools 超时/缩放/熔断的回归测试（不联网）。"""
import base64
import importlib.util
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ocr"))
mt = importlib.import_module("multi_tools")


def test_timeout_prefers_cfg_and_clamps():
    assert mt._timeout({"look_oxr_timeout_s": 30}, "look_oxr_timeout_s") == 30
    assert mt._timeout({"look_oxr_timeout_s": 0}, "look_oxr_timeout_s") == 1      # 下限
    assert mt._timeout({"look_oxr_timeout_s": 9999}, "look_oxr_timeout_s") == 600  # 上限
    assert mt._timeout({}, "look_oxr_timeout_s") == mt._DEFAULTS["look_oxr_timeout_s"]


def test_text_of_handles_string_parts_and_none():
    assert mt._text_of("hello") == "hello"
    assert mt._text_of([{"type": "text", "text": "a"}, {"text": "b"}]) == "a\nb"
    assert mt._text_of([{"type": "image", "url": "x"}]) is None
    assert mt._text_of(None) is None


def test_data_url_downscales_large_image(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image
    p = tmp_path / "big.png"
    Image.new("RGB", (3200, 2000), "#ffffff").save(p)
    url = mt._data_url(str(p), {"max_image_side": 800, "image_jpeg_quality": 80})
    assert url.startswith("data:image/webp;base64,")   # 默认格式已改高压 WebP
    raw = base64.b64decode(url.split(",", 1)[1])
    assert Image.open(__import__("io").BytesIO(raw)).size[0] <= 800


def test_oxr_failure_opens_circuit(monkeypatch, tmp_path):
    mt._OXR_FAIL_UNTIL = 0.0
    calls = {"oxr": 0, "gw": 0}

    def fake_oxr(files, prompt, cfg):
        calls["oxr"] += 1
        return {"ok": False, "error": "boom", "text": None, "backend": "oxr_vlm"}

    def fake_gw(files, prompt, model, cfg):
        calls["gw"] += 1
        return {"ok": True, "text": "gw", "backend": "gateway"}

    monkeypatch.setattr(mt, "_look_oxr", fake_oxr)
    monkeypatch.setattr(mt, "_look_gateway", fake_gw)
    p = tmp_path / "x.png"
    p.write_bytes(b"not-an-image")
    a = mt.look([str(p)], "hi", cfg={"look_backend": "oxr"})
    b = mt.look([str(p)], "hi", cfg={"look_backend": "oxr"})
    assert a["ok"] and "fell back" in a["note"]
    assert b["ok"] and "circuit open" in b["note"]
    assert calls == {"oxr": 1, "gw": 2}      # 第二次不再试 OXR
    mt._OXR_FAIL_UNTIL = 0.0
