"""multi-tools 模态配置（mt_*）消费与热生效的回归测试（不联网）。"""
import base64
import importlib
import json
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ocr"))
mt = importlib.import_module("multi_tools")


def S(**over):
    """构造完整 mt_* 设置 dict（_SPEC_DEFAULTS + 覆盖）。"""
    return {**mt._SPEC_DEFAULTS, **over}


@pytest.fixture
def reg(tmp_path, monkeypatch):
    """把 registry 指向临时文件；reg(settings) 写入，reg.write_text(raw) 写原始内容。"""
    path = tmp_path / "registry.json"
    monkeypatch.setenv("NEKO_REGISTRY", str(path))

    def write(settings):
        path.write_text(json.dumps({"settings": settings}), encoding="utf-8")
        return path

    write.path = path
    write.write_text = path.write_text
    return write


def _png(tmp_path, size=64, name="img.png"):
    from PIL import Image
    p = tmp_path / name
    Image.new("RGB", (size, size), "#336699").save(p, "PNG")
    return str(p)


# ---------------------------------------------------------------- 三层降级 / 热生效

def test_registry_missing_falls_back_to_config(reg, tmp_path):
    # registry 文件不存在 → 回退 cfg（旧键别名 max_image_side）→ 默认
    s = mt._settings({"max_image_side": 800})
    assert s["img_max_side"] == 800
    assert s["img_format"] == "WEBP"          # config 无此键 → 内置默认（高压 WebP）


def test_registry_parse_fail_falls_back(reg):
    reg.write_text("{ not valid json", encoding="utf-8")  # 半写/损坏
    s = mt._settings({"max_image_side": 700})
    assert s["img_max_side"] == 700            # 解析失败不抛，降级到 config
    assert s["img_mode"] == "compressed"       # 再降级到内置默认


def test_three_layer_chain(reg):
    reg({"img_mode": "original"})              # 第1层 registry
    s = mt._settings({"max_image_side": 900})  # 第2层 config（别名）
    assert s["img_mode"] == "original"         # registry 命中
    assert s["img_max_side"] == 900            # config 命中
    assert s["img_format"] == "WEBP"           # 第3层内置默认（高压 WebP）


def test_settings_hot_effect(reg):
    reg({"img_mode": "original"})
    assert mt._settings({})["img_mode"] == "original"
    reg({"img_mode": "compressed"})            # 改文件，不重启
    assert mt._settings({})["img_mode"] == "compressed"


def test_out_of_range_value_clamped(reg):
    reg({"img_ratio_pct": 500})                # 越界 → _coerce 夹紧到 100
    assert mt._settings({})["img_ratio_pct"] == 100


# ---------------------------------------------------------------- _image_data_url

def test_original_passthrough(tmp_path):
    pytest.importorskip("PIL")
    p = _png(tmp_path)
    url = mt._image_data_url(p, S(img_mode="original", img_original_max_mib=20))
    assert url.startswith("data:image/png;base64,")
    raw = base64.b64decode(url.split(",", 1)[1])
    assert raw == open(p, "rb").read()         # 原字节直传，未转码


def test_original_over_limit_rejects(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image
    big = tmp_path / "big.png"
    Image.frombytes("RGB", (800, 800), os.urandom(800 * 800 * 3)).save(big, "PNG")
    assert big.stat().st_size > 1024 * 1024    # >1 MiB
    with pytest.raises(mt.OcrEngineError) as ei:
        mt._image_data_url(str(big), S(img_mode="original", img_original_max_mib=1))
    assert "img_original_max_mib" in str(ei.value)   # 明确中文错误，不静默降级


def test_compressed_format_three_values(tmp_path):
    pytest.importorskip("PIL")
    p = _png(tmp_path)
    for fmt, prefix in (("JPEG", "data:image/jpeg;base64,"),
                        ("PNG", "data:image/png;base64,"),
                        ("WEBP", "data:image/webp;base64,")):
        url = mt._image_data_url(p, S(img_mode="compressed", img_format=fmt))
        assert url.startswith(prefix), f"{fmt} -> {url[:40]}"


def test_ratio_bitrate_exclusive(tmp_path):
    pytest.importorskip("PIL")
    p = _png(tmp_path, size=200)
    base = dict(img_mode="compressed", img_format="JPEG", img_max_side=400,
                img_encoder="auto", img_container="auto")
    # ratio 模式：bitrate 滑条不生效
    r_lo = mt._image_data_url(p, S(img_size_mode="ratio", img_ratio_pct=50, img_bitrate_kbps=16, **base))
    r_hi = mt._image_data_url(p, S(img_size_mode="ratio", img_ratio_pct=50, img_bitrate_kbps=8192, **base))
    assert r_lo == r_hi
    # bitrate 模式：ratio 滑条不生效
    b_lo = mt._image_data_url(p, S(img_size_mode="bitrate", img_bitrate_kbps=64, img_ratio_pct=10, **base))
    b_hi = mt._image_data_url(p, S(img_size_mode="bitrate", img_bitrate_kbps=64, img_ratio_pct=100, **base))
    assert b_lo == b_hi


# ---------------------------------------------------------------- img_gen / img_edit (gen_*)

def test_gen_defaults_passthrough(reg, monkeypatch):
    import ocr
    captured = {}
    monkeypatch.setattr(ocr, "img_gen", lambda prompt, **kw: captured.update(kw) or {"ok": True})
    reg({"gen_img_n": 3, "gen_img_size": "512x512", "gen_img_model": "m-1"})
    mt.img_gen("a cat", cfg={})
    assert captured["model"] == "m-1"
    assert captured["n"] == 3
    assert captured["size"] == "512x512"


def test_gen_explicit_wins(reg, monkeypatch):
    import ocr
    captured = {}
    monkeypatch.setattr(ocr, "img_gen", lambda prompt, **kw: captured.update(kw) or {"ok": True})
    reg({"gen_img_n": 3, "gen_img_size": "512x512", "gen_img_model": "m-1"})
    mt.img_gen("a cat", model="explicit-m", n=2, size="2048x2048", cfg={})
    assert captured["model"] == "explicit-m"
    assert captured["n"] == 2
    assert captured["size"] == "2048x2048"


def test_gen_inherit_model(reg, monkeypatch):
    import ocr
    captured = {}
    monkeypatch.setattr(ocr, "img_gen", lambda prompt, **kw: captured.update(kw) or {"ok": True})
    reg({"gen_img_model": "inherit"})          # inherit → 交给下层默认（None）
    mt.img_gen("x", cfg={})
    assert captured["model"] is None


def test_edit_default_model(reg, monkeypatch):
    import ocr
    captured = {}
    monkeypatch.setattr(ocr, "img_edit", lambda images, prompt, **kw: captured.update(kw) or {"ok": True})
    reg({"gen_edit_model": "edit-m"})
    mt.img_edit(["a.png"], "blend", cfg={})
    assert captured["model"] == "edit-m"


# ---------------------------------------------------------------- video 参数拼装（纯函数）

def test_video_frame_args_fps_mode():
    args = mt._video_frame_args("in.mp4", "out_%04d.jpg", S(vid_frame_mode="fps", vid_fps=6,
                                                           vid_size_mode="ratio", vid_ratio_pct=50))
    assert "-r" in args and args[args.index("-r") + 1] == "6"
    assert any("scale=iw*0.5000" in a for a in args)


def test_video_frame_args_frames_mode():
    args = mt._video_frame_args("in.mp4", "out_%04d.jpg", S(vid_frame_mode="frames", vid_frames=24,
                                                           vid_size_mode="bitrate"))
    assert "-frames:v" in args and args[args.index("-frames:v") + 1] == "24"
    assert "scale=iw:ih" in args                # bitrate 模式不缩放
