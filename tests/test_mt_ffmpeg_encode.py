"""mt_img 上传压缩走 ffmpeg 高压 WebP/JPEG 的回归测试（需 ffmpeg，不联网）。

覆盖：ffmpeg 高压 WebP 省流量、JPEG 路径、auto 优先 ffmpeg、无 ffmpeg 回落 PIL、
ratio 缩放生效、bitrate 目标体积、默认格式=WEBP。
"""
import base64
import importlib
import pathlib
import shutil
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ocr"))
mt = importlib.import_module("multi_tools")

pytest.importorskip("PIL")
HAVE_FFMPEG = bool(shutil.which("ffmpeg"))
needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG, reason="系统无 ffmpeg")


def S(**over):
    return {**mt._SPEC_DEFAULTS, **over}


def _gradient(tmp_path, size=(800, 600), name="grad.jpg"):
    """生成渐变测试图（高质量 JPEG 原图）。"""
    from PIL import Image
    w, h = size
    im = Image.new("RGB", (w, h))
    px = im.load()
    for y in range(h):
        for x in range(w):
            px[x, y] = (x % 256, y % 256, (x * y) % 256)
    p = tmp_path / name
    im.save(p, "JPEG", quality=95)
    return str(p)


def _bytes_of(url):
    return base64.b64decode(url.split(",", 1)[1])


# ---------------------------------------------------------------- 默认值

def test_default_format_is_webp():
    assert mt._SPEC_DEFAULTS["img_format"] == "WEBP"
    assert mt._SPEC_DEFAULTS["img_encoder"] == "auto"
    assert "ffmpeg" in mt._SPEC_SCHEMA["img_encoder"][1]


# ---------------------------------------------------------------- 省流量实证

@needs_ffmpeg
def test_ffmpeg_webp_smaller_than_original(tmp_path):
    p = _gradient(tmp_path)
    orig = pathlib.Path(p).stat().st_size
    url = mt._image_data_url(p, S(img_mode="compressed", img_format="WEBP",
                                  img_encoder="ffmpeg", img_size_mode="ratio",
                                  img_ratio_pct=70, img_max_side=1568))
    assert url.startswith("data:image/webp;base64,")
    assert len(_bytes_of(url)) < orig          # 高压 WebP 比原 JPEG 小（省流量）


@needs_ffmpeg
def test_ffmpeg_jpeg_path(tmp_path):
    p = _gradient(tmp_path)
    orig = pathlib.Path(p).stat().st_size
    url = mt._image_data_url(p, S(img_mode="compressed", img_format="JPEG",
                                  img_encoder="ffmpeg", img_size_mode="ratio",
                                  img_ratio_pct=70, img_max_side=1568))
    assert url.startswith("data:image/jpeg;base64,")
    assert len(_bytes_of(url)) < orig


@needs_ffmpeg
def test_auto_prefers_ffmpeg(tmp_path, monkeypatch):
    called = {"ffmpeg": False}
    real = mt._encode_ffmpeg

    def spy(path, s):
        called["ffmpeg"] = True
        return real(path, s)

    monkeypatch.setattr(mt, "_encode_ffmpeg", spy)
    p = _gradient(tmp_path)
    mt._image_data_url(p, S(img_mode="compressed", img_format="WEBP", img_encoder="auto"))
    assert called["ffmpeg"] is True


def test_auto_falls_back_to_pil_without_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setattr(mt, "_FFMPEG_CACHE", {"ffmpeg": None, "ffprobe": None})
    p = _gradient(tmp_path)
    url = mt._image_data_url(p, S(img_mode="compressed", img_format="WEBP", img_encoder="auto"))
    assert url.startswith("data:image/webp;base64,")   # PIL 回落仍成功


# ---------------------------------------------------------------- 缩放 / 体积

@needs_ffmpeg
def test_ffmpeg_ratio_scale(tmp_path):
    from PIL import Image
    import io
    p = _gradient(tmp_path, size=(800, 600))
    url = mt._image_data_url(p, S(img_mode="compressed", img_format="WEBP",
                                  img_encoder="ffmpeg", img_size_mode="ratio",
                                  img_ratio_pct=50, img_max_side=400))
    im = Image.open(io.BytesIO(_bytes_of(url)))
    assert max(im.size) <= 200                 # 400 × 50% = 200 长边上限


@needs_ffmpeg
def test_ffmpeg_bitrate_target(tmp_path):
    p = _gradient(tmp_path, size=(800, 600))
    target = mt._target_bytes(S(img_size_mode="bitrate", img_bitrate_kbps=128))
    assert target is not None
    url = mt._image_data_url(p, S(img_mode="compressed", img_format="JPEG",
                                  img_encoder="ffmpeg", img_size_mode="bitrate",
                                  img_bitrate_kbps=128, img_max_side=320))
    # 二分取 ≤target 的最大质量；缩放后应命中目标体积
    assert len(_bytes_of(url)) <= target
