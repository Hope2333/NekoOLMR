#!/home/miao/.venvs/oxr/bin/python
"""multi_tools.py — NekoOLMR multi-modal processing layer (OCR -> Multi-Tools).

Sits alongside ocr.py: OCR tools (ocr_paddle/oxr/pvl/batch) stay for large-batch
document->text work; this module adds the language-model-paired side:

  look        "multi-looker": image(s) + prompt -> LLM text.
              Default backend is the local OXR VLM (fast, free); `model=` can
              select a gateway vision model (see config look_model/fallback_model,
              e.g. the configured flash vision model, gemini-flash, ...)
              for higher quality.
  nl_process  natural-language processing (text -> text via an LLM).
              RESERVABLE: contract fixed now, wired to gateway chat/completions.
  ml_process  machine-language processing (structured / code payload -> result).
              RESERVED: stub that validates/parses the payload and returns a
              reserved marker; no model call until wired to structured output.

Contract (matches ocr.py):
  * import-safe; ocr_* and multi_* functions are callable directly.
  * JSON-serializable return dicts; errors raised as OcrEngineError.
  * config keys are optional; defaults keep things running without config edits.
"""
from __future__ import annotations

import base64
import contextlib
import json
import os
import shutil
import subprocess
import tempfile
import time

try:  # 包模式 / 脚本模式都能导入共享 HTTP 客户端
    from ._http import requests
except ImportError:
    from _http import requests

from ocr import (
    OcrEngineError,
    CONFIG_PATH,
    load_config,
    _gw_base,
    _safe_json,
    _mime,
    IMG_TIMEOUT_S,
    MAX_REF_IMAGES,
)

_DEFAULTS = {
    "look_oxr_timeout_s": 25,     # 本地 OXR VLM（冷启动需加载权重）
    "look_gateway_timeout_s": 40,  # 网关视觉模型兜底（agnes 慢，宁可早失败也别卡死）
    "nl_timeout_s": 120,
    "probe_timeout_s": 8,
    "max_image_side": 1568,       # 超过则等比缩放，显著降低 base64 体积
    "image_jpeg_quality": 85,
}

# ------------------------------------------------------------------ 模态设置（T5，热生效）
#
# 配置真源（D1）：gateway/registry.json 的 `settings` 里 mt_* 键（网关 UI 写入）。
# P4 三层降级：registry 解析失败/缺失 → ocr/config.json → 内置 _SPEC_DEFAULTS。
# 每次调用都读文件（毫秒级），进程不缓存 —— 改 registry 立即生效（热生效）。

# 键表镜像 gateway/gateway.py 的 _SETTINGS_SPEC（P1：一律枚举/夹紧，禁自由文本）。
_SPEC_DEFAULTS: dict = {
    # mt_img
    "img_mode": "compressed",
    "img_format": "WEBP",
    "img_container": "auto",
    "img_encoder": "auto",
    "img_size_mode": "ratio",
    "img_bitrate_kbps": 512,
    "img_ratio_pct": 70,
    "img_original_max_mib": 20,
    "img_max_side": 1568,
    # mt_video
    "vid_frame_mode": "fps",
    "vid_fps": 4,
    "vid_frames": 24,
    "vid_container": "mp4",
    "vid_encoder": "h264",
    "vid_size_mode": "ratio",
    "vid_bitrate_kbps": 2048,
    "vid_ratio_pct": 70,
    "vid_source_max_mib": 256,
    "vid_process_timeout_s": 300,
    # mt_gen
    "gen_img_size": "1024x1024",
    "gen_img_n": 1,
    "gen_img_model": "inherit",
    "gen_edit_model": "inherit",
    "gen_vid_duration": 4,
    "gen_vid_fps": 24,
    "gen_vid_resolution": "720p",
}

# (键 → (类型, 选项集 | (lo, hi)))；P1 白名单与夹紧。
_SPEC_SCHEMA: dict = {
    "img_mode": ("enum", {"compressed", "original"}),
    "img_format": ("enum", {"JPEG", "PNG", "WEBP"}),
    "img_container": ("enum", {"auto", "jpeg", "png", "webp"}),
    "img_encoder": ("enum", {"auto", "ffmpeg", "pil"}),
    "img_size_mode": ("enum", {"bitrate", "ratio"}),
    "img_bitrate_kbps": ("int", (16, 8192)),
    "img_ratio_pct": ("int", (10, 100)),
    "img_original_max_mib": ("int", (4, 64)),
    "img_max_side": ("int", (256, 4096)),
    "vid_frame_mode": ("enum", {"fps", "frames"}),
    "vid_fps": ("int", (1, 60)),
    "vid_frames": ("int", (1, 256)),
    "vid_container": ("enum", {"mp4", "webm", "mkv"}),
    "vid_encoder": ("enum", {"h264", "h265", "vp9", "av1"}),
    "vid_size_mode": ("enum", {"bitrate", "ratio"}),
    "vid_bitrate_kbps": ("int", (128, 20000)),
    "vid_ratio_pct": ("int", (10, 100)),
    "vid_source_max_mib": ("int", (16, 4096)),
    "vid_process_timeout_s": ("int", (10, 3600)),
    "gen_img_size": ("enum", {"512x512", "768x768", "1024x1024", "1024x1536", "1536x1024", "2048x2048"}),
    "gen_img_n": ("int", (1, 4)),
    "gen_img_model": ("str", None),   # inherit 或 registry image_models 的 id（网关写侧校验）
    "gen_edit_model": ("str", None),
    "gen_vid_duration": ("int", (1, 30)),
    "gen_vid_fps": ("int", (8, 60)),
    "gen_vid_resolution": ("enum", {"480p", "720p", "1080p"}),
}

# registry 缺失某键时，可回退的 ocr/config.json 旧键。
_CONFIG_ALIASES = {
    "img_max_side": "max_image_side",
    "img_ratio_pct": "image_jpeg_quality",  # 旧键无压制比；仅作引导默认
    "vid_process_timeout_s": "paddle_timeout_s",
}


def _registry_path() -> str:
    """定位 registry.json：env（显式指定，缺失也照用→触发降级）> config > 仓内默认。"""
    env = os.environ.get("NEKO_REGISTRY") or os.environ.get("GATEWAY_REGISTRY")
    if env:
        return env
    try:
        cfg = load_config()
    except Exception:
        cfg = {}
    cand = cfg.get("registry_path") if isinstance(cfg, dict) else None
    if cand and os.path.isfile(str(cand)):
        return str(cand)
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "gateway", "registry.json")


def _read_registry_settings() -> dict | None:
    """读 registry.settings；文件缺失/半写/解析失败 → None（触发下一层降级）。"""
    try:
        with open(_registry_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    saved = data.get("settings")
    return saved if isinstance(saved, dict) else None


def _coerce(key: str, value):
    """按 _SPEC_SCHEMA 校验/夹紧；非法返回 None（交给下一层降级）。"""
    spec = _SPEC_SCHEMA.get(key)
    if spec is None:
        return value
    kind, arg = spec
    if kind == "enum":
        return value if isinstance(value, str) and value in arg else None
    if kind == "int":
        try:
            v = int(float(value))
        except (TypeError, ValueError):
            return None
        return max(arg[0], min(arg[1], v))
    return value if isinstance(value, str) and value else None


def _settings(cfg: dict | None = None) -> dict:
    """解析全部 mt_* 设置（热生效：每次调用重读 registry，不缓存）。

    每键独立三层降级：registry.settings → cfg/ocr/config.json（含旧键别名）→ _SPEC_DEFAULTS。
    """
    try:
        base_cfg = cfg if cfg is not None else load_config()
    except Exception:
        base_cfg = {}
    base_cfg = base_cfg if isinstance(base_cfg, dict) else {}
    saved = _read_registry_settings() or {}
    out: dict = {}
    for key, default in _SPEC_DEFAULTS.items():
        v = _coerce(key, saved.get(key)) if key in saved else None
        if v is None:
            alias = _CONFIG_ALIASES.get(key, key)
            if alias in base_cfg:
                v = _coerce(key, base_cfg.get(alias))
        out[key] = default if v is None else v
    return out


def _cfg_int(cfg: dict | None, key: str, lo: int = 1, hi: int = 600) -> int:
    try:
        v = int(float((cfg or {}).get(key, _DEFAULTS.get(key))))
    except (TypeError, ValueError):
        v = _DEFAULTS.get(key, 60)
    return max(lo, min(hi, v))


def _timeout(cfg: dict | None, key: str) -> float:
    """超时秒数：cfg 显式值优先（旧语义），否则按 _settings() 三层解析。"""
    if isinstance(cfg, dict) and key in cfg:
        return float(_cfg_int(cfg, key, 1, 600))
    s = _settings(cfg)
    try:
        v = int(float(s.get(key, _DEFAULTS.get(key, 60))))
    except (TypeError, ValueError):
        v = _DEFAULTS.get(key, 60)
    return float(max(1, min(600, v)))


DEFAULT_LOOK_BACKEND = "oxr"  # local OXR VLM first (free, fast)
DEFAULT_NL_MODEL = "sensenova-6.9-flash"


def _look_fallback_model(cfg: dict) -> str:
    """解析 look 的兜底视觉模型：显式 model > config.look_model > config.fallback_model。"""
    return cfg.get("look_model") or cfg.get("fallback_model") or ""


_MIME_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png", "PNG"),
    (b"\xff\xd8\xff", "image/jpeg", "JPEG"),
    (b"GIF87a", "image/gif", "GIF"),
    (b"GIF89a", "image/gif", "GIF"),
)


def _probe_mime(raw: bytes, path: str = "") -> tuple[str, str | None]:
    """按字节魔数探测真实格式 → (mime, PIL 格式名)；未知回退扩展名。"""
    for magic, mime, fmt in _MIME_MAGIC:
        if raw.startswith(magic):
            return mime, fmt
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp", "WEBP"
    if len(raw) >= 2 and raw[:2] == b"BM":
        return "image/bmp", "BMP"
    return _mime(path), None


def _encode_pil(img, fmt: str, quality: int) -> bytes:
    """把 PIL 图像编码为 fmt（JPEG/PNG/WEBP）字节；quality 仅 JPEG/WEBP 生效。"""
    import io
    buf = io.BytesIO()
    if fmt == "PNG":
        # 降色近似控制体积（bitrate 模式兜底）
        img = img.convert("P", palette=1 << 8, dither=1) if img.mode == "RGB" else img
        img.save(buf, "PNG", optimize=True)
    else:
        img = img.convert("RGB") if img.mode != "RGB" else img
        img.save(buf, fmt, quality=int(quality), optimize=True)
    return buf.getvalue()


def _target_bytes(s: dict, duration_s: float = 1.0) -> int | None:
    """bitrate 模式的目标体积：kbps × 秒 / 8 → 字节。"""
    if s.get("img_size_mode") != "bitrate":
        return None
    kbps = int(s["img_bitrate_kbps"])
    return max(1024, int(kbps * 1000 / 8 * max(0.1, duration_s)))


def _img_target_side(s: dict) -> tuple[int, int]:
    """共享缩放/质量计算（PIL 与 ffmpeg 两条路径同一套语义，避免分叉）。

    返回 (target_side, quality)：
    - ratio 模式：img_ratio_pct 是**保留比例（线性维度）**，70 → 长边保留 70%（面积≈49%），
      越小压得越狠；target_side = img_max_side × ratio。
    - bitrate 模式：ratio 滑条不生效（二选一严格），仅用 img_max_side 兜底边长上限，
      体积由质量二分/降色控制。非选中滑条一律不读取。
    quality 起点跟随 ratio（非 bitrate 模式即最终质量；bitrate 模式仅作搜索起点）。
    """
    side = int(s["img_max_side"])
    if s.get("img_size_mode") == "ratio":
        ratio = int(s["img_ratio_pct"])
        scale = max(0.01, ratio / 100.0)
    else:
        ratio = 100
        scale = 1.0
    target_side = max(1, int(side * scale))
    quality = max(10, min(95, ratio))
    return target_side, quality


def _compress_image(raw: bytes, s: dict) -> bytes:
    """PIL 压缩路径（img_mode=compressed）：缩放 + 编码。P1 枚举已在 _settings 校验。"""
    from PIL import Image
    import io
    img = Image.open(io.BytesIO(raw))
    img.load()
    fmt = str(s["img_format"]).upper()
    target_side, quality = _img_target_side(s)
    if max(img.size) > target_side:
        img.thumbnail((target_side, target_side), Image.LANCZOS)
    # 非 bitrate 模式下质量跟随压制比；bitrate 模式由目标体积二分决定（quality 仅作起点）。
    target = _target_bytes(s)
    if target is None:
        return _encode_pil(img, fmt, quality)
    # bitrate 语义：目标体积 = kbps × 1s / 8（单帧）。JPEG/WebP 二分质量；PNG 降色。
    if fmt == "PNG":
        out = _encode_pil(img, "PNG", quality)
        for colors in (256, 128, 64, 32, 16, 8, 4):
            if len(out) <= target or img.mode != "RGB":
                break
            buf = io.BytesIO()
            img.convert("P", palette=Image.Palette.ADAPTIVE,
                        dither=Image.Dither.FLOYDSTEINBERG, colors=colors).save(buf, "PNG", optimize=True)
            out = buf.getvalue()
        return out
    lo, hi = 5, 95
    best = _encode_pil(img, fmt, hi)
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = _encode_pil(img, fmt, mid)
        if len(cand) <= target:
            best, lo = cand, mid + 1
        else:
            hi = mid - 1
    return best


def _ffmpeg_encode_once(ffmpeg: str, path: str, fmt: str, target_side: int,
                        quality: int, timeout: float = 10.0) -> bytes:
    """单次 ffmpeg 编码到 stdout（image2pipe）。fmt 已由调用方归一（JPEG/PNG/WEBP）。"""
    vf = (f"scale='min({target_side},iw)':'min({target_side},ih)'"
          f":force_original_aspect_ratio=decrease")
    if fmt == "WEBP":
        # 高压 WebP：libwebp + 最高压缩级别 + 质量档
        codec = ["-c:v", "libwebp", "-compression_level", "6", "-quality", str(int(quality))]
    elif fmt == "PNG":
        codec = ["-c:v", "png", "-compression_level", "9", "-pred", "mixed"]
    else:  # JPEG（mjpeg）：quality 10..95 → qscale 31..2（线性整数，越大质量越高）
        qscale = max(2, min(31, int(round(31 - (int(quality) - 10) * 29 / 85))))
        codec = ["-c:v", "mjpeg", "-q:v", str(qscale)]
    args = [ffmpeg, "-y", "-loglevel", "error", "-i", path,
            "-vf", vf, *codec, "-f", "image2pipe", "-"]
    r = subprocess.run(args, capture_output=True, timeout=timeout)
    if r.returncode != 0 or not r.stdout:
        msg = r.stderr.decode("utf-8", "replace").strip()[:300] or "ffmpeg 编码失败"
        raise RuntimeError(msg)
    return r.stdout


def _encode_ffmpeg(path: str, s: dict) -> bytes | None:
    """用 ffmpeg 编码（高压 WebP/JPEG/PNG）；无 ffmpeg 或失败 → None（调用方回落 PIL）。

    缩放/质量与 PIL 路径共用 _img_target_side（同一套语义）。
    bitrate 模式：对同一输入多次编码二分质量，取 ≤target 的最大质量（最终再编一次取结果）；
    最多约 7 次 spawn，可接受。JPEG/WebP 按质量调；PNG 无质量档 → 单次。
    """
    ffmpeg = _ffmpeg_tools().get("ffmpeg")
    if not ffmpeg:
        return None
    fmt = str(s["img_format"]).upper()
    target_side, quality = _img_target_side(s)
    target = _target_bytes(s)
    try:
        if target is None:
            return _ffmpeg_encode_once(ffmpeg, path, fmt, target_side, quality)
        if fmt == "PNG":
            # Round11 P2-2：PNG 无质量档，bitrate 模式下 ffmpeg 单次全质量会远超目标 → 交回 PIL 降色路径
            return None
        lo, hi = 5, 95
        best = _ffmpeg_encode_once(ffmpeg, path, fmt, target_side, hi)
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = _ffmpeg_encode_once(ffmpeg, path, fmt, target_side, mid)
            if len(cand) <= target:
                best, lo = cand, mid + 1
            else:
                hi = mid - 1
        return best
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return None


def _encode_image(path: str, raw: bytes, s: dict) -> bytes:
    """编码分派：auto/ffmpeg 优先 ffmpeg（无则回落 PIL），pil 保持旧行为。"""
    enc = str(s["img_encoder"])
    if enc not in ("auto", "ffmpeg", "pil"):
        raise OcrEngineError(f"multi_tools: 非法图像编码器 {enc!r}（允许 auto/ffmpeg/pil）")
    if enc in ("auto", "ffmpeg"):
        data = _encode_ffmpeg(path, s)
        if data is not None:
            return data
        # 无 ffmpeg / 编码失败 → 回落 PIL（auto 与 ffmpeg 均回落，保持兼容不抛）
    return _compress_image(raw, s)


def _image_data_url(path: str, s: dict | None = None) -> str:
    """图片 → data URL，按 mt_img 设置处理（热生效）。

    img_mode=original   不缩放不转码，原字节直传；超过 img_original_max_mib 硬拒绝（P3）。
    img_mode=compressed 缩放 + 按 img_format 编码，img_size_mode 二选一控制体积（D2）。
    """
    s = s or _settings()
    raw = open(path, "rb").read()
    mode = s["img_mode"]
    mime, _fmt = _probe_mime(raw, path)
    if mode == "original":
        limit = int(s["img_original_max_mib"]) * 1024 * 1024
        if len(raw) > limit:
            raise OcrEngineError(
                f"multi_tools: 原图 {path} 体积 {len(raw) / 1048576:.1f} MiB 超过上限 "
                f"{s['img_original_max_mib']} MiB（img_mode=original 不静默降级；"
                f"请改 img_mode=compressed 或调大 img_original_max_mib）"
            )
        return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
    try:
        from PIL import Image  # noqa: F401  (编码前置探测)
        data = _encode_image(path, raw, s)
        fmt = str(s["img_format"]).upper()
        container = str(s["img_container"])
        out_mime = mime if container == "auto" else f"image/{container}"
        if fmt == "JPEG":
            out_mime = "image/jpeg"
        elif fmt == "PNG":
            out_mime = "image/png"
        elif fmt == "WEBP":
            out_mime = "image/webp"
        return f"data:{out_mime};base64,{base64.b64encode(data).decode('ascii')}"
    except OcrEngineError:
        raise
    except Exception:
        # 无 PIL / 解码失败 → 原字节直传（保持旧行为）
        return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _data_url(path: str, cfg: dict | None = None) -> str:
    """兼容旧引用：等价 _image_data_url(path, _settings(cfg))。"""
    return _image_data_url(path, _settings(cfg))


# ---------------------------------------------------------------- look (multi-looker)

# 兼容旧引用（值由 config 驱动，这里只是默认值快照）
LOOK_OXR_TIMEOUT_S = _DEFAULTS["look_oxr_timeout_s"]
LOOK_TIMEOUT_S = _DEFAULTS["look_gateway_timeout_s"]
NL_TIMEOUT_S = _DEFAULTS["nl_timeout_s"]

_OXR_FAIL_UNTIL = 0.0        # OXR 连续失败后的熔断截止时刻
_OXR_COOLDOWN_S = 60.0       # 熔断时长


def look(files, prompt: str = "Describe this image in detail.", model: str | None = None,
         backend: str | None = None, cfg: dict | None = None) -> dict:
    """multi-looker: send image(s) + text prompt to a language model, return its text.

    backend='oxr'    -> local OXR VLM (model ignored; fast/free, good default).
    backend='gateway'-> gateway chat/completions with `model` (vision-capable LM).
    backend=None     -> 读 cfg.look_backend 默认：'gateway' 直接走网关；
                        'oxr'（默认）本地 OXR 优先、失败自动回落网关（默认
                        look_model / fallback_model）。

    files: 1-5 absolute image paths. Returns per-file isolation like ocr tools.
    """
    global _OXR_FAIL_UNTIL
    cfg = cfg or load_config()
    # 默认 backend 由 cfg.look_backend 决定（此前该键无读者，是死配置）。
    if backend is None and model is None and \
            str(cfg.get("look_backend") or "").strip().lower() == "gateway":
        backend = "gateway"
    files = [str(f) for f in (files or [])]
    if not files:
        raise OcrEngineError("look: at least one image is required")
    if len(files) > MAX_REF_IMAGES:
        raise OcrEngineError(f"look: at most {MAX_REF_IMAGES} images")

    # Resolve backend.
    want_gateway = backend == "gateway" or (backend is None and model is not None)
    if want_gateway:
        return _look_gateway(files, prompt, model, cfg)
    # 熔断：OXR 最近一次失败（典型是 GPU 被 T1 占满导致 OOM）后 60s 内直接走网关，
    # 省掉每次必失败的本地推理等待。
    if backend is None and time.time() < _OXR_FAIL_UNTIL:
        gw = _look_gateway(files, prompt, model, cfg)
        gw["note"] = "oxr_vlm recently failed, using gateway (circuit open)"
        return gw
    out = _look_oxr(files, prompt, cfg)
    # OXR VLM failed (unreachable or HTTP error) -> fall back to the gateway lane.
    if backend is None and out.get("ok") is False:
        _OXR_FAIL_UNTIL = time.time() + _OXR_COOLDOWN_S
        gw = _look_gateway(files, prompt, model, cfg)
        gw["note"] = f"oxr_vlm failed ({str(out.get('error'))[:80]}), fell back to gateway"
        return gw
    return out


def _look_oxr(files, prompt: str, cfg: dict) -> dict:
    base = str(cfg.get("oxr_vlm", "")).rstrip("/")
    url = f"{base}/chat/completions"
    t0 = time.time()
    rec: dict = {"engine": "multi_look", "backend": "oxr_vlm", "model": "oxr",
                 "files": files, "ok": False, "elapsed_s": None, "text": None, "error": None}
    for f in files:
        try:
            import os
            if not os.path.isfile(f):
                rec["error"] = f"image not found: {f}"
                rec["elapsed_s"] = round(time.time() - t0, 3)
                return rec
        except Exception:
            pass
    # OXR VLM single-image path reuses ocr.ocr_vlm for one file; multi: concat prompts.
    from ocr import ocr_vlm
    if len(files) == 1:
        one = ocr_vlm(files[0], prompt or "Describe this image in detail.", cfg=cfg,
                      timeout=_timeout(cfg, "look_oxr_timeout_s"))
        rec.update({k: one.get(k) for k in ("ok", "text", "error", "elapsed_s")})
        rec["backend"] = "oxr_vlm"
        return rec
    # Multi-image: send each, collect texts (serial; local VLM).
    texts = []
    all_ok = True
    for f in files:
        one = ocr_vlm(f, prompt or "Describe this image in detail.", cfg=cfg,
                      timeout=_timeout(cfg, "look_oxr_timeout_s"))
        all_ok = all_ok and bool(one.get("ok"))
        texts.append(f"[{f}]\n{one.get('text') or one.get('error')}")
    rec["ok"] = all_ok
    rec["text"] = "\n\n".join(texts)
    rec["elapsed_s"] = round(time.time() - t0, 3)
    if not all_ok:
        rec["error"] = "one or more images failed"
    return rec


def _text_of(content):
    """content 可能是字符串，也可能是 [{type:text,text:...}, ...] 分片数组。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict):
                if part.get("type") in (None, "text") and part.get("text"):
                    parts.append(str(part["text"]))
            elif isinstance(part, str):
                parts.append(part)
        return "\n".join(parts) if parts else None
    return None


def _look_gateway(files, prompt: str, model: str | None, cfg: dict) -> dict:
    gw = _gw_base(cfg)
    model = model or _look_fallback_model(cfg)
    s = _settings(cfg)  # 热生效：一次调用内只读一次 registry
    content = [{"type": "text", "text": prompt or "Describe these images in detail."}]
    for f in files:
        import os
        if not os.path.isfile(f):
            raise OcrEngineError(f"look: image not found: {f}")
        content.append({"type": "image_url", "image_url": {"url": _image_data_url(f, s)}})
    payload = {"model": model, "messages": [{"role": "user", "content": content}]}
    t0 = time.time()
    try:
        r = requests.post(f"{gw}/chat/completions", json=payload, timeout=_timeout(cfg, "look_gateway_timeout_s"))
        elapsed = round(time.time() - t0, 3)
    except requests.RequestException as exc:
        return {"engine": "multi_look", "backend": "gateway", "model": model, "files": files,
                "ok": False, "elapsed_s": round(time.time() - t0, 3), "text": None,
                "error": f"gateway chat unreachable: {exc}"}
    body = _safe_json(r)
    text = None
    choices = body.get("choices") or []
    if choices:
        text = _text_of((choices[0].get("message") or {}).get("content"))
    ok = r.status_code == 200 and text is not None
    rec = {"engine": "multi_look", "backend": "gateway", "model": model, "files": files,
           "ok": ok, "elapsed_s": elapsed, "text": text, "error": None}
    if not ok:
        rec["error"] = body.get("error") or f"HTTP {r.status_code}: {r.text[:300]}"
    return rec


# ---------------------------------------------------------------- nl_process (reserved)

def nl_process(text: str, instruction: str | None = None, model: str | None = None,
               cfg: dict | None = None) -> dict:
    """Natural-language processing (text -> text) via an LLM.

    RESERVABLE: the contract is fixed now (text in, optional instruction, LLM text out);
    wired to gateway chat/completions so it is usable today, flagged reserved=True so
    callers know this is the NL lane (as opposed to OCR bulk or look).
    """
    if not text:
        raise OcrEngineError("nl_process: 'text' is required")
    cfg = cfg or load_config()
    gw = _gw_base(cfg)
    model = model or cfg.get("nl_model") or DEFAULT_NL_MODEL
    messages = []
    if instruction:
        messages.append({"role": "system", "content": instruction})
    messages.append({"role": "user", "content": text})
    payload = {"model": model, "messages": messages}
    t0 = time.time()
    try:
        r = requests.post(f"{gw}/chat/completions", json=payload, timeout=_timeout(cfg, "nl_timeout_s"))
        elapsed = round(time.time() - t0, 3)
    except requests.RequestException as exc:
        raise OcrEngineError(f"gateway NL unreachable (elapsed={round(time.time() - t0, 3)}s): {exc}")
    body = _safe_json(r)
    text_out = None
    choices = body.get("choices") or []
    if choices:
        text_out = (choices[0].get("message") or {}).get("content")
    ok = r.status_code == 200 and text_out is not None
    return {
        "engine": "multi_nl", "reserved": True, "model": model,
        "ok": ok, "elapsed_s": elapsed, "text": text_out,
        "error": (None if ok else (body.get("error") or f"HTTP {r.status_code}: {r.text[:300]}")),
        "input_chars": len(text),
    }


# ---------------------------------------------------------------- ml_process (reserved stub)

def ml_process(data, task: str | None = None, model: str | None = None,
               cfg: dict | None = None) -> dict:
    """Machine-language processing (structured / code payload -> result).

    RESERVED INTERFACE (not yet wired to a model):
      * validates/normalizes `data` (accepts dict/list/JSON string),
      * parses JSON when possible and reports its shape,
      * returns reserved=True with a clear 'not wired' marker.
    A later revision will call a model with structured/JSON output for `task`
    (e.g. code repair, schema transform) and fill 'result'.

    `task` (e.g. "repair", "schema-check", "transform") is accepted now so callers
    can adopt the signature; unknown tasks are still reserved.
    """
    cfg = cfg if cfg is not None else load_config()
    normalized = data
    parsed = None
    if isinstance(data, str):
        try:
            parsed = json.loads(data)
            normalized = parsed
        except (ValueError, TypeError):
            parsed = None  # not JSON; keep raw string
    shape = "scalar"
    if isinstance(normalized, dict):
        shape = f"dict[{len(normalized)}]"
    elif isinstance(normalized, list):
        shape = f"list[{len(normalized)}]"
    return {
        "engine": "multi_ml", "reserved": True, "wired": False,
        "task": task, "model": model, "ok": True,
        "normalized": normalized if shape != "scalar" or not isinstance(normalized, str) else None,
        "data_shape": shape, "parsed_json": parsed is not None,
        "result": None,
        "note": "ml_process is a reserved interface: parse/shape only; "
                 "model-backed machine-language output not wired yet.",
    }


# ---------------------------------------------------------------- multi_engines

def _probe_gateway(cfg: dict):
    """网关探活：优先 /health（毫秒级），不可用时退回极小的 chat 请求。"""
    base = str(cfg.get("gateway") or "").rstrip("/")
    root = base[:-3] if base.endswith("/v1") else base
    t = _timeout(cfg, "probe_timeout_s")
    try:
        return requests.get(f"{root}/health", timeout=t)
    except requests.RequestException:
        return requests.post(f"{base}/chat/completions", timeout=t, json={
            "model": cfg.get("nl_model") or DEFAULT_NL_MODEL,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
        })


def multi_engines(cfg: dict | None = None) -> dict:
    """Health report for the multi-tools lane: OXR VLM (look), gateway NL, gateway look model.

    Extends ocr.ocr_engines() with the language-model-paired endpoints.
    """
    cfg = cfg or load_config()
    out: dict = {"engines": {}, "config_path": str(CONFIG_PATH)}
    # OXR VLM (look default backend).
    rec = {"url": f"{str(cfg.get('oxr_vlm','')).rstrip('/')}/models", "ok": False,
           "has_oxr_model": False, "note": None}
    try:
        r = requests.get(f"{str(cfg.get('oxr_vlm','')).rstrip('/')}/models", timeout=10)
        ids = [m.get("id") for m in r.json().get("data", [])]
        rec.update(ok=r.status_code == 200, models=ids, has_oxr_model="oxr" in ids)
    except (requests.RequestException, ValueError) as exc:
        rec["note"] = f"unreachable: {exc}"
    out["engines"]["oxr_vlm_look"] = rec
    # Gateway chat/completions (NL + gateway look).
    rec = {"url": f"{_gw_base(cfg)}/chat/completions", "reachable": False,
           "note": None, "nl_default_model": cfg.get("nl_model") or DEFAULT_NL_MODEL,
           "look_default_model": _look_fallback_model(cfg)}
    try:
        r = _probe_gateway(cfg)
        rec["reachable"] = r.status_code < 500
        rec["note"] = f"POST -> HTTP {r.status_code} (route alive)" if rec["reachable"] \
            else f"POST -> HTTP {r.status_code}"
    except requests.RequestException as exc:
        rec["note"] = f"unreachable: {type(exc).__name__}: {exc}"
    out["engines"]["gateway_chat"] = rec
    out["reserved"] = {"ml_process": "parse/shape only; model wiring pending"}
    return out


# ---------------------------------------------------------------- video (mt_video)
#
# D4：视频处理优先 ffmpeg；无 ffmpeg 时回退为抽帧（PNG/JPEG 序列，复用图像参数）。
# P5：ffmpeg 探测结果进程内缓存（一次探测多次复用，不每次 which）。
# P7：抽帧前先探体积（vid_source_max_mib）与时长（ffprobe），整段处理有超时
#     （vid_process_timeout_s），防止 MCP 调用挂死。

_FFMPEG_CACHE: dict = {}  # {"ffmpeg": path|None, "ffprobe": path|None}


def _ffmpeg_tools() -> dict:
    """探测 ffmpeg/ffprobe（P5：进程内缓存；无则回退 None）。"""
    if "ffmpeg" not in _FFMPEG_CACHE:
        _FFMPEG_CACHE["ffmpeg"] = shutil.which("ffmpeg")
        _FFMPEG_CACHE["ffprobe"] = shutil.which("ffprobe")
    return dict(_FFMPEG_CACHE)


def _ffprobe_duration(path: str, timeout: float = 15.0) -> float | None:
    """ffprobe 探时长（秒）；失败/无 ffprobe → None。"""
    tools = _ffmpeg_tools()
    if not tools.get("ffprobe"):
        return None
    try:
        r = subprocess.run(
            [tools["ffprobe"], "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=timeout,
        )
        if r.returncode != 0:
            return None
        return float(r.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _video_frame_args(src: str, out_pattern: str, s: dict) -> list[str]:
    """纯函数：按 mt_video 设置拼 ffmpeg 抽帧参数（可单测，不真跑 ffmpeg）。

    vid_frame_mode=fps    → 按 vid_fps 抽帧；
    vid_frame_mode=frames → 按 vid_frames 均分抽帧（-vf fps 推导：frames/duration，
                            由调用方传入 duration；无 duration 时退化为 -frames:v 上限）。
    vid_size_mode=ratio   → 按 vid_ratio_pct 缩放（长边保留比例）。
    """
    fps = int(s["vid_fps"])
    frames = int(s["vid_frames"])
    ratio = int(s["vid_ratio_pct"]) / 100.0
    vf = f"scale=iw*{ratio:.4f}:ih*{ratio:.4f}" if s.get("vid_size_mode") == "ratio" else "scale=iw:ih"
    args = ["-i", src]
    if s.get("vid_frame_mode") == "frames":
        # 均分：每 duration/frames 秒一帧 → 用 fps 表达更稳（fps=frames/duration）
        args += ["-vf", vf, "-frames:v", str(frames)]
    else:
        args += ["-vf", vf, "-r", str(fps)]
    return args + [out_pattern]


def _video_frames(path: str, cfg: dict | None = None, out_dir: str | None = None) -> dict:
    """按 mt_video 设置抽帧（P5/P7）；无 ffmpeg → 回退标注（degraded），不抛。"""
    s = _settings(cfg)
    src = str(path)
    if not os.path.isfile(src):
        raise OcrEngineError(f"video: 文件不存在 {src}")
    # P7：体积硬上限
    size_bytes = os.path.getsize(src)
    cap = int(s["vid_source_max_mib"]) * 1024 * 1024
    if size_bytes > cap:
        raise OcrEngineError(
            f"video: 源文件 {size_bytes / 1048576:.1f} MiB 超过 vid_source_max_mib="
            f"{s['vid_source_max_mib']} MiB（请先转码/裁剪，不做静默降级）"
        )
    tools = _ffmpeg_tools()
    out: dict = {"engine": "multi_video", "mode": "frames", "ok": False,
                 "frames": [], "note": None, "ffmpeg": bool(tools.get("ffmpeg"))}
    if not tools.get("ffmpeg"):
        # D4 回退：无 ffmpeg 无法抽帧 → 明确标注，调用方自行处理。
        out["note"] = "未找到 ffmpeg：视频抽帧不可用（已降级）；请安装 ffmpeg 或改走图像路径"
        out["degraded"] = True
        return out
    duration = _ffprobe_duration(src, timeout=float(s["vid_process_timeout_s"]))
    tmp = tempfile.mkdtemp(prefix="mt_vid_", dir=out_dir or None)
    pattern = os.path.join(tmp, "frame_%04d.jpg")
    args = _video_frame_args(src, pattern, s)
    timeout = float(s["vid_process_timeout_s"])
    try:
        r = subprocess.run([tools["ffmpeg"], "-y", "-loglevel", "error", *args],
                           capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            out["note"] = f"ffmpeg 抽帧失败：{r.stderr.strip()[:300]}"
            return out
    except subprocess.SubprocessError as exc:
        out["note"] = f"ffmpeg 抽帧超时/异常：{exc}"
        return out
    frames = sorted(os.path.join(tmp, f) for f in os.listdir(tmp) if f.endswith(".jpg"))
    out.update(ok=bool(frames), frames=frames, out_dir=tmp, duration_s=duration,
               size_mib=round(size_bytes / 1048576, 2))
    if not frames:
        out["note"] = "ffmpeg 未产出帧（空视频/解码失败）"
    return out


# ---------------------------------------------------------------- img_gen / img_edit (mt_gen)
#
# 把 gen_* 默认并入 payload：显式参数 > gen_* 设置 > 网关默认。
# 直接委托 ocr.img_gen / ocr.img_edit（保持签名与返回一致），只补 gen_* 默认。

def _gen_default(key: str, s: dict) -> str | None:
    """取 gen_* 值；inherit/None → None（交给网关/ocr 默认）。"""
    v = s.get(key)
    return None if v in (None, "inherit") else v


def img_gen(prompt: str, model: str | None = None, n=None, size: str | None = None,
            out_dir: str | None = None, cfg: dict | None = None) -> dict:
    """文生图：并入 gen_img_size/gen_img_n/gen_img_model 默认（显式参数优先）。"""
    from ocr import img_gen as _ocr_img_gen
    s = _settings(cfg)
    model = model or _gen_default("gen_img_model", s)
    n = int(n) if n is not None else int(s["gen_img_n"])
    size = size or s["gen_img_size"]
    return _ocr_img_gen(prompt, model=model, n=n, size=size, out_dir=out_dir, cfg=cfg)


def img_edit(images, prompt: str, model: str | None = None, size: str | None = None,
             out_path: str | None = None, cfg: dict | None = None) -> dict:
    """图生图：并入 gen_edit_model 默认（显式参数优先）。"""
    from ocr import img_edit as _ocr_img_edit
    s = _settings(cfg)
    model = model or _gen_default("gen_edit_model", s)
    size = size or None  # 编辑不强制 gen_img_size（保持原图尺寸，除非显式给）
    return _ocr_img_edit(images, prompt, model=model, size=size, out_path=out_path, cfg=cfg)


# ---------------------------------------------------------------- look_video (video -> LM text)
#
# 视频 → 抽帧（_video_frames）→ 均匀取最多 5 帧 → look() 得文本。
# frames/fps 显式参数只做本次调用的临时覆盖（不写 registry/配置文件）。

_VIDEO_LOOK_MAX_FRAMES = 5


def _pick_frames(frames, limit: int = _VIDEO_LOOK_MAX_FRAMES) -> list:
    """从帧序列里均匀取最多 limit 帧（索引 round(i*(n-1)/(limit-1))，去重保序）。"""
    n = len(frames)
    if n <= limit:
        return list(frames)
    idx: list = []
    for i in range(limit):
        j = int(round(i * (n - 1) / (limit - 1)))
        if j not in idx:
            idx.append(j)
    return [frames[j] for j in idx]


def _settings_override(frames=None, fps=None):
    """临时覆盖 vid_frames/vid_fps（只作用于本次抽帧，不改盘）。

    通过包裹模块级 _read_registry_settings 实现：_video_frames 内部会经
    _settings(cfg) 重新读 registry，覆盖必须插在那一层才生效。
    """
    if frames is None and fps is None:
        return contextlib.nullcontext()

    @contextlib.contextmanager
    def _cm():
        orig = globals()["_read_registry_settings"]

        def patched():
            base = dict(orig() or {})
            if frames is not None:
                base["vid_frames"] = frames
            if fps is not None:
                base["vid_fps"] = fps
            return base

        globals()["_read_registry_settings"] = patched
        try:
            yield
        finally:
            globals()["_read_registry_settings"] = orig

    return _cm()


def look_video(files, prompt: str = "Describe this video in detail.", model: str | None = None,
               frames: int | None = None, fps: int | None = None,
               out_dir: str | None = None, cfg: dict | None = None) -> dict:
    """视频理解：抽帧后均匀取最多 5 帧交给 look（multi-looker），返回 LM 文本。

    逐文件隔离（单个视频失败不影响其余）。frames/fps 给出时临时覆盖 mt_video
    的 vid_frames/vid_fps（仅本次调用，不写盘）。
    """
    files = [str(f) for f in (files or [])]
    if not files:
        raise OcrEngineError("look_video: at least one video is required")
    cfg = cfg or load_config()
    results = []
    with _settings_override(frames, fps):
        for path in files:
            rec: dict = {"video": path, "ok": False, "frames_total": 0, "frames_used": 0,
                         "text": None, "note": None, "degraded": False}
            try:
                vf = _video_frames(path, cfg, out_dir)
            except OcrEngineError as exc:
                rec["note"] = str(exc)
                results.append(rec)
                continue
            frames_all = vf.get("frames") or []
            rec["frames_total"] = len(frames_all)
            rec["degraded"] = bool(vf.get("degraded"))
            if not vf.get("ok") or not frames_all:
                rec["note"] = vf.get("note") or "no frames extracted"
                results.append(rec)
                continue
            selected = _pick_frames(frames_all)
            rec["frames_used"] = len(selected)
            try:
                lk = look(selected, prompt, model=model, cfg=cfg)
            except OcrEngineError as exc:
                rec["note"] = str(exc)
                results.append(rec)
                continue
            rec["ok"] = bool(lk.get("ok"))
            rec["text"] = lk.get("text")
            if not rec["ok"]:
                rec["note"] = lk.get("error") or "look failed"
            if vf.get("note"):
                rec["note"] = rec["note"] or vf.get("note")
            results.append(rec)
    ok_count = sum(1 for r in results if r.get("ok"))
    return {"engine": "multi_video_look", "ok": ok_count == len(results),
            "total": len(results), "ok_count": ok_count, "results": results}


# ---------------------------------------------------------------- vid_gen / vid_status (mt_vid)

DEFAULT_VIDEO_MODEL = "agnes-video-2.5"


def _gw_root(cfg: dict) -> str:
    """网关根地址（config.gateway 常带 /v1；/v1/videos 与 /api/ui/* 都挂在根上）。"""
    base = _gw_base(cfg)
    return base[:-3] if base.endswith("/v1") else base


def vid_gen(prompt: str, model: str | None = None, duration=None, ratio: str | None = None,
            image_url: str | None = None, extra: dict | None = None,
            cfg: dict | None = None) -> dict:
    """文生视频（/v1/videos）：duration 缺省取 mt_gen 的 gen_vid_duration（显式优先）。"""
    if not prompt:
        raise OcrEngineError("vid_gen: 'prompt' is required")
    cfg = cfg or load_config()
    s = _settings(cfg)
    body: dict = {"model": model or DEFAULT_VIDEO_MODEL, "prompt": prompt}
    body["duration"] = duration if duration is not None else int(s["gen_vid_duration"])
    if ratio:
        body["ratio"] = ratio
    if image_url:
        body["image_url"] = image_url
    if isinstance(extra, dict):
        for k, v in extra.items():
            if k not in ("model", "prompt"):
                body[k] = v
    url = f"{_gw_root(cfg)}/v1/videos"
    r = requests.post(url, json=body, timeout=120)
    if not (200 <= r.status_code < 300):
        raise OcrEngineError(f"videos API HTTP {r.status_code}: {r.text[:300]}")
    return _safe_json(r)


_VIDEO_TERMINAL_WORDS = ("success", "complete", "done", "fail", "error", "cancel")
_VIDEO_ACTIVE_WORDS = ("running", "queued", "pending", "processing")


def _video_terminal(payload) -> bool:
    """纯函数：payload 是否已到终态（status 命中终态词，或 url 出现且 status 非进行中）。"""
    if not isinstance(payload, dict):
        return False
    status = str(payload.get("status") or "").lower()
    if any(w in status for w in _VIDEO_TERMINAL_WORDS):
        return True
    return bool(payload.get("url")) and not any(w in status for w in _VIDEO_ACTIVE_WORDS)


def vid_status(video_id: str, model: str | None = None, wait_s=0, poll_interval=2.0,
               cfg: dict | None = None) -> dict:
    """查询视频任务状态（GET /v1/videos/{id}?model=...）。

    wait_s > 0 时按 poll_interval（最小 0.2s）轮询，直到终态或超时；超时未终态
    也正常返回并加 `timed_out: True`。返回最后一次 payload + polls/wait_s/elapsed_s。
    """
    if not video_id:
        raise OcrEngineError("vid_status: 'video_id' is required")
    from urllib.parse import quote
    cfg = cfg or load_config()
    url = f"{_gw_root(cfg)}/v1/videos/{quote(str(video_id), safe="")}?model={model or DEFAULT_VIDEO_MODEL}"
    try:
        wait = max(0.0, float(wait_s or 0))
    except (TypeError, ValueError):
        wait = 0.0
    try:
        interval = max(0.2, float(poll_interval if poll_interval is not None else 2.0))
    except (TypeError, ValueError):
        interval = 2.0
    started = time.monotonic()
    polls = 0
    payload: dict = {}
    while True:
        r = requests.get(url, timeout=60)
        if not (200 <= r.status_code < 300):
            raise OcrEngineError(f"videos API HTTP {r.status_code}: {r.text[:300]}")
        payload = _safe_json(r)
        polls += 1
        elapsed = time.monotonic() - started
        if _video_terminal(payload) or elapsed >= wait:
            break
        time.sleep(min(interval, max(0.0, wait - elapsed)))
    out = dict(payload)
    out["polls"] = polls
    out["wait_s"] = wait
    out["elapsed_s"] = round(time.monotonic() - started, 3)
    if wait > 0 and not _video_terminal(payload):
        out["timed_out"] = True
    return out


# ---------------------------------------------------------------- media_models / settings (UI)

def _registry_models(kind: str) -> dict:
    """读 registry 的 image_models / video_models 段；文件缺失/坏 → {}（不抛）。"""
    try:
        with open(_registry_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    seg = data.get(kind)
    return seg if isinstance(seg, dict) else {}


def _model_details(seg: dict) -> dict:
    out = {}
    for mid, spec in seg.items():
        spec = spec if isinstance(spec, dict) else {}
        out[str(mid)] = {
            "provider": spec.get("provider"),
            "upstream_model": spec.get("upstream_model"),
            "kind": spec.get("kind"),
        }
    return out


def media_models(cfg: dict | None = None) -> dict:
    """汇总 registry 的 image_models / video_models（只读；缺失不抛）。"""
    images = _registry_models("image_models")
    videos = _registry_models("video_models")
    return {"ok": True,
            "image": sorted(images),
            "video": sorted(videos),
            "image_details": _model_details(images),
            "video_details": _model_details(videos)}


def settings_get(cfg: dict | None = None) -> dict:
    """读网关 UI 设置（GET /api/ui/settings）。"""
    cfg = cfg or load_config()
    r = requests.get(f"{_gw_root(cfg)}/api/ui/settings", timeout=60)
    if not (200 <= r.status_code < 300):
        raise OcrEngineError(f"settings API HTTP {r.status_code}: {r.text[:300]}")
    return _safe_json(r)


def settings_set(changes, cfg: dict | None = None) -> dict:
    """写网关 UI 设置（POST /api/ui/settings，body={"changes": changes}）。"""
    if not isinstance(changes, dict):
        raise OcrEngineError("settings_set: 'changes' must be an object")
    cfg = cfg or load_config()
    r = requests.post(f"{_gw_root(cfg)}/api/ui/settings", json={"changes": changes}, timeout=60)
    if not (200 <= r.status_code < 300):
        raise OcrEngineError(f"settings API HTTP {r.status_code}: {r.text[:300]}")
    return _safe_json(r)
