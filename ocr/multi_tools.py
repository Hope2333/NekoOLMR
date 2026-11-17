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
import json
import time

import requests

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

LOOK_TIMEOUT_S = 60           # gateway chat for vision models (原 380s 卡 MCP stdio)
LOOK_OXR_TIMEOUT_S = 5        # 本地 OXR VLM 短超时，失败即回退 gateway（避免卡 6 分钟）
NL_TIMEOUT_S = 300
DEFAULT_LOOK_BACKEND = "oxr"  # local OXR VLM first (free, fast)
DEFAULT_NL_MODEL = "sensenova-6.8-flash"


def _look_fallback_model(cfg: dict) -> str:
    """解析 look 的兜底视觉模型：显式 model > config.look_model > config.fallback_model。"""
    return cfg.get("look_model") or cfg.get("fallback_model") or ""


def _data_url(path: str) -> str:
    with open(path, "rb") as fh:
        b64 = base64.b64encode(fh.read()).decode("ascii")
    return f"data:{_mime(path)};base64,{b64}"


# ---------------------------------------------------------------- look (multi-looker)

def look(files, prompt: str = "Describe this image in detail.", model: str | None = None,
         backend: str | None = None, cfg: dict | None = None) -> dict:
    """multi-looker: send image(s) + text prompt to a language model, return its text.

    backend='oxr'    -> local OXR VLM (model ignored; fast/free, good default).
    backend='gateway'-> gateway chat/completions with `model` (vision-capable LM).
    backend=None     -> OXR VLM if reachable, else gateway with model (default
                        look_model / fallback_model from config).

    files: 1-5 absolute image paths. Returns per-file isolation like ocr tools.
    """
    cfg = cfg or load_config()
    files = [str(f) for f in (files or [])]
    if not files:
        raise OcrEngineError("look: at least one image is required")
    if len(files) > MAX_REF_IMAGES:
        raise OcrEngineError(f"look: at most {MAX_REF_IMAGES} images")

    # Resolve backend.
    want_gateway = backend == "gateway" or (backend is None and model is not None)
    if want_gateway:
        return _look_gateway(files, prompt, model, cfg)
    out = _look_oxr(files, prompt, cfg)
    # OXR VLM failed (unreachable or HTTP error) -> fall back to the gateway lane.
    if backend is None and out.get("ok") is False:
        gw = _look_gateway(files, prompt, model, cfg)
        gw["note"] = f"oxr_vlm failed ({out.get('error')}), fell back to gateway"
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
                      timeout=LOOK_OXR_TIMEOUT_S)
        rec.update({k: one.get(k) for k in ("ok", "text", "error", "elapsed_s")})
        rec["backend"] = "oxr_vlm"
        return rec
    # Multi-image: send each, collect texts (serial; local VLM).
    texts = []
    all_ok = True
    for f in files:
        one = ocr_vlm(f, prompt or "Describe this image in detail.", cfg=cfg,
                      timeout=LOOK_OXR_TIMEOUT_S)
        all_ok = all_ok and bool(one.get("ok"))
        texts.append(f"[{f}]\n{one.get('text') or one.get('error')}")
    rec["ok"] = all_ok
    rec["text"] = "\n\n".join(texts)
    rec["elapsed_s"] = round(time.time() - t0, 3)
    if not all_ok:
        rec["error"] = "one or more images failed"
    return rec


def _look_gateway(files, prompt: str, model: str | None, cfg: dict) -> dict:
    gw = _gw_base(cfg)
    model = model or _look_fallback_model(cfg)
    content = [{"type": "text", "text": prompt or "Describe these images in detail."}]
    for f in files:
        import os
        if not os.path.isfile(f):
            raise OcrEngineError(f"look: image not found: {f}")
        content.append({"type": "image_url", "image_url": {"url": _data_url(f)}})
    payload = {"model": model, "messages": [{"role": "user", "content": content}]}
    t0 = time.time()
    try:
        r = requests.post(f"{gw}/chat/completions", json=payload, timeout=LOOK_TIMEOUT_S)
        elapsed = round(time.time() - t0, 3)
    except requests.RequestException as exc:
        return {"engine": "multi_look", "backend": "gateway", "model": model, "files": files,
                "ok": False, "elapsed_s": round(time.time() - t0, 3), "text": None,
                "error": f"gateway chat unreachable: {exc}"}
    body = _safe_json(r)
    text = None
    choices = body.get("choices") or []
    if choices:
        text = (choices[0].get("message") or {}).get("content")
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
        r = requests.post(f"{gw}/chat/completions", json=payload, timeout=NL_TIMEOUT_S)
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
        r = requests.post(f"{_gw_base(cfg)}/chat/completions", json={}, timeout=15)
        rec["reachable"] = r.status_code < 500
        rec["note"] = f"POST -> HTTP {r.status_code} (route alive)" if rec["reachable"] \
            else f"POST -> HTTP {r.status_code}"
    except requests.RequestException as exc:
        rec["note"] = f"unreachable: {type(exc).__name__}: {exc}"
    out["engines"]["gateway_chat"] = rec
    out["reserved"] = {"ml_process": "parse/shape only; model wiring pending"}
    return out
