#!/usr/bin/env python3
"""PaddleOCR-VL 0.9B VLM service (transformers engine, GPU).
OpenAI-compatible /v1/chat/completions + /ocr + /health. Lazy load + idle unload/exit like the OXR server.
Usage: PVL_PORT=8094 python pvl_server.py   (or systemd socket-activated on fd=3)
"""
import os, sys, time, base64, json, threading

# torch 延迟导入：空闲退出后重启的进程只占几十 MB，真正有请求时才热载。
torch = None
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
import uvicorn

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)
from neko_config import resolve_file  # noqa: E402

PORT = int(os.environ.get("PVL_PORT", "8094"))
HOST = os.environ.get("PVL_HOST", "127.0.0.1")
# 模型权重目录：env PVL_MODEL_DIR > 仓内 weights/pvl-model 软链 > 上级 weights/ 兜底
_MD = resolve_file("pvl-model", "PVL_MODEL_DIR", default=os.path.join(_REPO, "weights", "pvl-model"))
MD = _MD
DEVICE = os.environ.get("PVL_DEVICE", "cuda")
IDLE_UNLOAD = float(os.environ.get("PVL_IDLE_UNLOAD", "120"))
IDLE_EXIT = float(os.environ.get("PVL_IDLE_EXIT", "300"))
MAX_NEW_TOKENS = int(os.environ.get("PVL_MAX_NEW_TOKENS", "1024"))

_state = {"model": None, "proc": None, "active": 0, "last_used": time.monotonic(), "loading": None, "served": False}
_lock = threading.Lock()
# 单飞加载锁：重加载只由一个线程做，并发请求等同一结果；加载期间不持有 _lock。
_load_lock = threading.Lock()
app = FastAPI(title="pvl-serve", version="1.0")


def _load():
    global torch
    import torch as _torch  # noqa: PLC0415

    torch = _torch
    from transformers import AutoProcessor, AutoModelForImageTextToText  # noqa: PLC0415
    if _state["model"] is not None:
        return
    print(f"[pvl] loading {MD} -> {DEVICE}", flush=True)
    t0 = time.monotonic()
    proc = AutoProcessor.from_pretrained(MD)
    model = AutoModelForImageTextToText.from_pretrained(
        MD, torch_dtype=torch.bfloat16, device_map=DEVICE,
    )
    model.eval()
    _state["model"], _state["proc"] = model, proc
    _state["served"] = True
    print(f"[pvl] ready in {time.monotonic()-t0:.1f}s, "
          f"params={sum(p.numel() for p in model.parameters())/1e6:.1f}M", flush=True)


def _trim_heap():
    try:
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


def _ensure_loaded():
    """确保模型已加载：检查/置位在 _lock 内，重加载在锁外，并发请求单飞。"""
    with _lock:
        if _state["model"] is not None:
            return
    with _load_lock:
        with _lock:
            if _state["model"] is not None:
                return
        _load()
        with _lock:
            _state["last_used"] = time.monotonic()


def _unload():
    with _lock:
        if _state["model"] is None:
            return
        _state["model"] = _state["proc"] = None
    if torch is not None and torch.cuda.is_available():
        torch.cuda.empty_cache()
    _trim_heap()
    print(f"[pvl] idle {IDLE_UNLOAD:.0f}s, GPU released", flush=True)


def _watch_idle():
    while True:
        time.sleep(15)
        idle = time.monotonic() - _state["last_used"]
        if _state["model"] is not None and _state["active"] == 0 and idle > IDLE_UNLOAD:
            _unload()
        if _state["served"] and _state["model"] is None and IDLE_EXIT > 0 and idle > IDLE_EXIT:
            print(f"[pvl] idle {idle:.0f}s, exiting so the CUDA context is freed", flush=True)
            os._exit(0)


threading.Thread(target=_watch_idle, daemon=True, name="pvl-idle").start()


def _extract_images(content):
    out = []
    for part in content:
        if isinstance(part, dict) and part.get("type") == "image_url":
            url = part["image_url"]["url"] if isinstance(part["image_url"], dict) else part["image_url"]
            if url.startswith("data:"):
                _, b64 = url.split(",", 1)
                from PIL import Image
                import io
                out.append(Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB"))
            else:
                raise HTTPException(400, "remote image URLs not supported; use data: URLs or /ocr")
    return out


def _infer(images, prompt, max_new_tokens):
    while True:
        _ensure_loaded()
        with _lock:
            if _state["model"] is None:  # 极端竞态：刚加载完就被空闲卸载，重来
                continue
            _state["active"] += 1
            try:
                messages = [{"role": "user", "content": [
                    {"type": "image", "image": im} for im in images
                ] + [{"type": "text", "text": prompt}]}]
                proc, model = _state["proc"], _state["model"]
                inputs = proc.apply_chat_template(messages, tokenize=True, add_generation_prompt=True,
                                                  return_dict=True, return_tensors="pt")
                inputs = {k: v.to(model.device) if torch.is_tensor(v) else v for k, v in inputs.items()}
                with torch.inference_mode():
                    out = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
                text = proc.batch_decode(out[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True)[0]
                _state["last_used"] = time.monotonic()
                return text
            finally:
                _state["active"] -= 1


@app.get("/health")
def health():
    return {"ok": True, "loaded": _state["model"] is not None, "device": DEVICE, "port": PORT,
            "idle_unload_s": IDLE_UNLOAD, "idle_exit_s": IDLE_EXIT}


@app.post("/ocr")
def ocr(body: dict):
    """{'image': '<base64 png>'} -> {'markdown': ...}"""
    b64 = body.get("image") or (body.get("image_url") or "").split(",", 1)[-1]
    if not b64:
        raise HTTPException(400, "need 'image' (base64) or 'image_url' (data: URL)")
    from PIL import Image
    import io
    img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
    prompt = body.get("prompt", "Please convert to markdown.")
    t0 = time.monotonic()
    md = _infer([img], prompt, int(body.get("max_new_tokens", MAX_NEW_TOKENS)))
    return {"markdown": md, "seconds": round(time.monotonic() - t0, 2)}


@app.post("/v1/chat/completions")
def chat(body: dict):
    msgs = body.get("messages") or []
    if not msgs:
        raise HTTPException(400, "empty messages")
    images = []
    prompt = ""
    for m in msgs:
        c = m.get("content")
        if isinstance(c, str):
            prompt += c
        elif isinstance(c, list):
            images += _extract_images(c)
            prompt += "".join(p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") == "text")
    if not images:
        raise HTTPException(400, "PVL is a vision model: include an image (data: URL) in the message content")
    text = _infer(images, prompt or "Please convert to markdown.",
                  int(body.get("max_tokens", body.get("max_new_tokens", MAX_NEW_TOKENS))))
    return JSONResponse({
        "id": "chatcmpl-pvl", "object": "chat.completion", "created": int(time.time()),
        "model": body.get("model", "pvl"),
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
    })


@app.get("/v1/models")
def models():
    return {"data": [{"id": "pvl", "object": "model", "owned_by": "local"}]}


if __name__ == "__main__":
    use_fd = os.environ.get("LISTEN_FDS") == "1"
    print(f"[pvl] configured port={PORT} device={DEVICE} model={MD} fd_activation={use_fd}", flush=True)
    if use_fd:
        uvicorn.run(app, fd=3, log_level="warning")
    else:
        uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
