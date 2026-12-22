#!/home/miao/.venvs/oxr/bin/python
"""mcp_server.py — NekoOLMR Multi-Tools: stdio MCP server over local OCR + multimodal lanes.

Protocol: JSON-RPC 2.0, one JSON object per line on stdin/stdout (no external SDK).
Stdout carries JSON-RPC responses ONLY; diagnostics go to stderr.

Handled methods:
  initialize, notifications/initialized (no reply), tools/list, tools/call, ping
  unknown method -> JSON-RPC error -32601

OCR lane (large-batch doc->text) — logic in ocr.py:
  ocr_paddle {files: array<string> (required)}
  ocr_oxr    {files: array<string> (required), output_formats?: string}
  ocr_pvl    {files: array<string> (required), prompt?: string, max_new_tokens?: number}
  ocr_batch  {dir: string (required), engine: enum[paddle|oxr|pvl] (required),
              glob?: string, workers?: number, out_dir?: string, recursive?: boolean}
  ocr_engines {}
Image lane (text/img -> img) — logic in ocr.py:
  img_gen    {prompt: string (required), model?: string, n?: number, size?: string, out_dir?: string}
  img_edit   {files: array<string> (required, 1-5 abs image paths), prompt: string (required),
              model?: string, size?: string, out_path?: string}
Multi-modal lane (language-model-paired) — logic in multi_tools.py:
  look         {files: array<string> (required, 1-5 images), prompt?: string,
                model?: string (=> gateway), backend?: enum[oxr|gateway]}   multi-looker
  nl_process   {text: string (required), instruction?: string, model?: string}  reserved NL
  ml_process   {data: any (required), task?: string, model?: string}          reserved ML
  multi_engines {}                                                            multi-lane health
  look_video   {files: array<string> (required, videos), prompt?: string, model?: string,
                frames?: number, fps?: number, out_dir?: string}             video -> LM text
  vid_gen      {prompt: string (required), model?: string, duration?: number, ratio?: string,
                image_url?: string}                                          text/image -> video
  vid_status   {video_id: string (required), model?: string,
                wait_s?: integer (0-600), poll_interval?: number (0.2-30)}   video job status
  media_models {}                                                            registry image/video models
  settings_get {}                                                            gateway UI settings (read)
  settings_set {changes: object (required)}                                  gateway UI settings (write)

Engine logic is NOT duplicated here: ocr.py and multi_tools.py (same directory) are
imported as modules and their functions are reused directly.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ocr  # noqa: E402  (import-safe module from the same directory)
import multi_tools  # noqa: E402  (multi-modal lane: look / nl_process / ml_process)

PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "ocr_paddle",
        "description": ("Run PaddleOCR (PP-OCRv4) on image/PDF files; read-only, returns per-file text lines.\n\n"
                        "Uses an isolated venv worker. Returns per-file results with lines "
                        "[{text,score,box}], joined text, and n_lines. Requires absolute file paths."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "files": {"type": "array", "items": {"type": "string"},
                          "description": "Absolute paths of files to OCR."},
            },
            "required": ["files"],
        },
    },
    {
        "name": "ocr_oxr",
        "description": ("Run the OXR document-parse pipeline on files; read-only, returns per-file markdown.\n\n"
                        "output_formats defaults to 'markdown'. Returns elapsed time and error isolation "
                        "per file. Requires absolute file paths."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "files": {"type": "array", "items": {"type": "string"},
                          "description": "Absolute paths of files to OCR."},
                "output_formats": {"type": "string", "description": "Output format(s), default 'markdown'."},
            },
            "required": ["files"],
        },
    },
    {
        "name": "ocr_pvl",
        "description": ("Run PaddleOCR-VL (0.9B VLM) on image files; read-only, returns per-file markdown.\n\n"
                        "Best for full-page document parsing (no separate layout stage). prompt defaults to "
                        "'Please convert to markdown.'; max_new_tokens caps generation (default 1024). "
                        "Requires absolute image paths."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "files": {"type": "array", "items": {"type": "string"},
                          "description": "Absolute paths of image files to OCR."},
                "prompt": {"type": "string",
                           "description": "Instruction for the VLM (default 'Please convert to markdown.')"},
                "max_new_tokens": {"type": "number",
                                   "description": "Generation cap (default 1024)."},
            },
            "required": ["files"],
        },
    },
    {
        "name": "ocr_batch",
        "description": ("Batch-OCR a directory with the chosen engine (paddle|oxr|pvl); writes per-file results.\n\n"
                        "Uses ThreadPoolExecutor with per-file exception isolation. Appends one JSON line "
                        "per file to a manifest; optionally writes <basename>.md files to out_dir. dir is "
                        "walked non-recursively unless recursive=true. glob is comma-separated "
                        "(e.g. '*.png,*.jpg,*.pdf'). workers defaults from config per engine."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "dir": {"type": "string", "description": "Directory to walk (non-recursive by default)."},
                "engine": {"type": "string", "enum": ["paddle", "oxr", "pvl"],
                           "description": "Engine to use: 'paddle', 'oxr', or 'pvl'."},
                "glob": {"type": "string", "description": "Comma-separated globs, e.g. '*.png,*.jpg,*.pdf'."},
                "workers": {"type": "number", "description": "Parallel workers (default from config per engine)."},
                "out_dir": {"type": "string", "description": "If set, write <basename>.md per ok file."},
                "recursive": {"type": "boolean", "description": "Walk subdirectories too."},
            },
            "required": ["dir", "engine"],
        },
    },
    {
        "name": "ocr_engines",
        "description": ("Report reachability/health of all OCR engines; read-only, no arguments.\n\n"
                        "Checks OXR docparse, OXR VLM, model gateway, and PaddleOCR."),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "img_gen",
        "description": ("Generate images via the local NekoOLMR gateway (POST /v1/images/generations).\n\n"
                        "prompt required; model defaults to image_gen_model from config "
                        "(fallback 'agnes-image-2.5-flash'). Result items carry a remote url "
                        "and/or b64_json; with out_dir set, each image is saved locally under "
                        "that directory and the saved path is returned."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Text prompt for image generation."},
                "model": {"type": "string", "description": "Gateway image model (default from config)."},
                "n": {"type": "number", "description": "Number of images (default 1)."},
                "size": {"type": "string", "description": "Size hint, e.g. '512x512' or a provider size token."},
                "out_dir": {"type": "string", "description": "If set, save generated images here."},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "img_edit",
        "description": ("Image-to-image edit via the local NekoOLMR gateway (POST /v1/images/edits).\n\n"
                        "Sends 1-5 absolute input image paths as reference images plus a text prompt. "
                        "model defaults to image_edit_model from config (fallback 'sensenova-u1.6-lite'). "
                        "The first result is saved to out_path (default: <first_input>.edit.png beside it)."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "files": {"type": "array", "items": {"type": "string"},
                          "description": "Absolute paths of 1-5 reference images."},
                "prompt": {"type": "string", "description": "Edit instruction."},
                "model": {"type": "string", "description": "Gateway image model (default from config)."},
                "size": {"type": "string", "description": "Size hint."},
                "out_path": {"type": "string", "description": "Where to save the result image."},
            },
            "required": ["files", "prompt"],
        },
    },
    {
        "name": "look",
        "description": ("multi-looker: image(s) + prompt -> language-model text.\n\n"
                        "Default backend is the local OXR VLM (fast, free). Pass model= "
                        "(e.g. a gateway vision model like agnes-3.0-flash) to route through the "
                        "gateway chat/completions instead. backend may force 'oxr' or 'gateway'. "
                        "1-5 absolute image paths; multi-image results are concatenated."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "files": {"type": "array", "items": {"type": "string"},
                          "description": "Absolute paths of 1-5 images to look at."},
                "prompt": {"type": "string", "description": "What to look for / do with the image(s)."},
                "model": {"type": "string", "description": "Gateway vision model (sets backend=gateway)."},
                "backend": {"type": "string", "enum": ["oxr", "gateway"],
                            "description": "Forced backend (default: oxr, or gateway when model set)."},
            },
            "required": ["files"],
        },
    },
    {
        "name": "nl_process",
        "description": ("Natural-language processing: text -> LLM text (reserved NL lane).\n\n"
                        "Wired to gateway chat/completions; optional `instruction` becomes the system "
                        "message. Returns reserved=true. model defaults to nl_model from config."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Input text to process."},
                "instruction": {"type": "string", "description": "Optional instruction/system prompt."},
                "model": {"type": "string", "description": "Gateway NL model (default from config)."},
            },
            "required": ["text"],
        },
    },
    {
        "name": "ml_process",
        "description": ("Machine-language processing: structured/code payload -> result (RESERVED).\n\n"
                        "Currently a stub: validates/normalizes `data` (dict/list/JSON string), reports its "
                        "shape, and returns reserved=true, wired=false. `task` is accepted for forward-"
                        "compatibility; model-backed machine-language output not wired yet."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "data": {"description": "Structured payload (object/array) or a JSON string."},
                "task": {"type": "string", "description": "Reserved task tag (e.g. 'repair','schema-check')."},
                "model": {"type": "string", "description": "Reserved: model for machine-language output."},
            },
            "required": ["data"],
        },
    },
    {
        "name": "multi_engines",
        "description": ("Health report for the multi-tools lane: OXR VLM (look), gateway chat (NL + gateway "
                        "look) reachability, plus which NL/look default models are configured. Read-only."),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "look_video",
        "description": ("Video understanding: extract frames from video file(s) and send up to 5 evenly "
                        "sampled frames to the multi-looker (look), returning the language-model text.\n\n"
                        "Per-file isolation: one bad video does not fail the rest. frames/fps override "
                        "the mt_video settings (vid_frames/vid_fps) for this call only. Requires "
                        "absolute video paths; needs ffmpeg for frame extraction."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "files": {"type": "array", "items": {"type": "string"},
                          "description": "Absolute paths of video files."},
                "prompt": {"type": "string", "description": "What to ask about the video."},
                "model": {"type": "string",
                          "description": "Gateway vision model (routes look through the gateway)."},
                "frames": {"type": "number", "description": "Override vid_frames for this call."},
                "fps": {"type": "number", "description": "Override vid_fps for this call."},
                "out_dir": {"type": "string", "description": "Where extracted frames are written."},
            },
            "required": ["files"],
        },
    },
    {
        "name": "vid_gen",
        "description": ("Generate a video via the local NekoOLMR gateway (POST /v1/videos).\n\n"
                        "prompt required; model defaults to 'agnes-video-2.5'. duration defaults to "
                        "the gen_vid_duration setting; explicit duration wins. ratio and image_url "
                        "(image-to-video) are passed through when given. Returns the gateway JSON "
                        "(typically a job id; poll with vid_status (wait_s) to wait for the result)."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Text prompt for video generation."},
                "model": {"type": "string", "description": "Gateway video model (default agnes-video-2.5)."},
                "duration": {"type": "number", "description": "Duration in seconds (default from settings)."},
                "ratio": {"type": "string", "description": "Aspect ratio, e.g. '16:9'."},
                "image_url": {"type": "string", "description": "Reference image URL/data-URL (image-to-video)."},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "vid_status",
        "description": ("Poll a video generation job (GET /v1/videos/{video_id}?model=...).\n\n"
                        "model defaults to 'agnes-video-2.5'. With wait_s > 0 it polls every "
                        "poll_interval seconds until a terminal state or the timeout; a timed-out "
                        "poll still returns the last payload plus timed_out: true. Read-only."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "video_id": {"type": "string", "description": "Job id returned by vid_gen."},
                "model": {"type": "string", "description": "Gateway video model (default agnes-video-2.5)."},
                "wait_s": {"type": "integer", "minimum": 0, "maximum": 600,
                           "description": "Poll up to N seconds until terminal (0 = single check)."},
                "poll_interval": {"type": "number", "minimum": 0.2, "maximum": 30,
                                  "description": "Seconds between polls (default 2.0, min 0.2)."},
            },
            "required": ["video_id"],
        },
    },
    {
        "name": "media_models",
        "description": ("List media models registered in gateway/registry.json.\n\n"
                        "Returns image/video model ids (sorted) plus per-id provider, upstream_model "
                        "and kind. Missing/broken registry yields empty lists, never an error."),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "settings_get",
        "description": "Read the gateway UI settings (GET /api/ui/settings). Read-only.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "settings_set",
        "description": ("Update gateway UI settings (POST /api/ui/settings with {changes}).\n\n"
                        "`changes` is an object of key -> value; the gateway validates/enforces the "
                        "settings schema and returns the resulting settings."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "changes": {"type": "object", "description": "Settings key -> value changes."},
            },
            "required": ["changes"],
        },
    },
]


def _tool_call(name: str, args: dict) -> dict:
    """Dispatch one tools/call. Returns the result dict; raises on fatal failure."""
    args = args or {}
    if name == "ocr_paddle":
        files = args.get("files")
        if not files:
            raise ValueError("ocr_paddle: 'files' (non-empty array) is required")
        return ocr.ocr_paddle(files)
    if name == "ocr_oxr":
        files = args.get("files")
        if not files:
            raise ValueError("ocr_oxr: 'files' (non-empty array) is required")
        return ocr.ocr_oxr(files, output_formats=args.get("output_formats") or "markdown")
    if name == "ocr_pvl":
        files = args.get("files")
        if not files:
            raise ValueError("ocr_pvl: 'files' (non-empty array) is required")
        return ocr.ocr_pvl(
            files,
            prompt=args.get("prompt") or "Please convert to markdown.",
            max_new_tokens=args.get("max_new_tokens"),
        )
    if name == "ocr_batch":
        directory = args.get("dir")
        if not directory:
            raise ValueError("ocr_batch: 'dir' is required")
        engine = args.get("engine")
        if engine not in ("paddle", "oxr", "pvl"):
            raise ValueError("ocr_batch: 'engine' must be 'paddle', 'oxr', or 'pvl'")
        return ocr.ocr_batch(
            directory, engine,
            glob=args.get("glob"),
            workers=args.get("workers"),
            out_dir=args.get("out_dir"),
            recursive=bool(args.get("recursive")),
        )
    if name == "ocr_engines":
        return ocr.ocr_engines()
    if name == "img_gen":
        prompt = args.get("prompt")
        if not prompt:
            raise ValueError("img_gen: 'prompt' is required")
        # 走 multi_tools 包装：并入 gen_img_size/gen_img_n/gen_img_model 默认（显式优先）
        return multi_tools.img_gen(
            prompt,
            model=args.get("model"),
            n=args.get("n"),
            size=args.get("size"),
            out_dir=args.get("out_dir"),
        )
    if name == "img_edit":
        files = args.get("files")
        prompt = args.get("prompt")
        if not files:
            raise ValueError("img_edit: 'files' (non-empty array) is required")
        if not prompt:
            raise ValueError("img_edit: 'prompt' is required")
        # 走 multi_tools 包装：并入 gen_edit_model 默认（显式优先）
        return multi_tools.img_edit(
            files, prompt,
            model=args.get("model"),
            size=args.get("size"),
            out_path=args.get("out_path"),
        )
    if name == "look":
        files = args.get("files")
        if not files:
            raise ValueError("look: 'files' (non-empty array) is required")
        return multi_tools.look(
            files,
            prompt=args.get("prompt"),
            model=args.get("model"),
            backend=args.get("backend"),
        )
    if name == "nl_process":
        text = args.get("text")
        if not text:
            raise ValueError("nl_process: 'text' is required")
        return multi_tools.nl_process(
            text,
            instruction=args.get("instruction"),
            model=args.get("model"),
        )
    if name == "ml_process":
        if "data" not in args:
            raise ValueError("ml_process: 'data' is required")
        return multi_tools.ml_process(
            args.get("data"),
            task=args.get("task"),
            model=args.get("model"),
        )
    if name == "multi_engines":
        return multi_tools.multi_engines()
    if name == "look_video":
        files = args.get("files")
        if not files:
            raise ValueError("look_video: 'files' (non-empty array) is required")
        return multi_tools.look_video(
            files,
            prompt=args.get("prompt") or "Describe this video in detail.",
            model=args.get("model"),
            frames=args.get("frames"),
            fps=args.get("fps"),
            out_dir=args.get("out_dir"),
        )
    if name == "vid_gen":
        prompt = args.get("prompt")
        if not prompt:
            raise ValueError("vid_gen: 'prompt' is required")
        return multi_tools.vid_gen(
            prompt,
            model=args.get("model"),
            duration=args.get("duration"),
            ratio=args.get("ratio"),
            image_url=args.get("image_url"),
        )
    if name == "vid_status":
        video_id = args.get("video_id")
        if not video_id:
            raise ValueError("vid_status: 'video_id' is required")
        return multi_tools.vid_status(
            video_id,
            model=args.get("model"),
            wait_s=args.get("wait_s") or 0,
            poll_interval=args.get("poll_interval"),
        )
    if name == "media_models":
        return multi_tools.media_models()
    if name == "settings_get":
        return multi_tools.settings_get()
    if name == "settings_set":
        changes = args.get("changes")
        if not isinstance(changes, dict):
            raise ValueError("settings_set: 'changes' (object) is required")
        return multi_tools.settings_set(changes)
    raise ValueError(f"unknown tool: {name}")


def _result(rid, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _error(rid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def handle(req: dict):
    """Return a JSON-RPC response dict, or None for notifications (no reply)."""
    method = req.get("method") or ""
    rid = req.get("id")
    params = req.get("params") or {}

    # JSON-RPC 2.0: a request carries a method AND an id; a message with a method
    # but NO id is a notification and must never get a reply. Make the precedence
    # explicit (previously `A or B and C` — `and` binds tighter, silently swallowing
    # id-less non-notification requests) and drop the per-method whitelist.
    is_notif = "method" in req and "id" not in req
    if is_notif:
        return None  # notification -> no reply

    if method == "initialize":
        return _result(rid, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "multi-tools", "version": "2.1"},
        })
    if method == "tools/list":
        return _result(rid, {"tools": TOOLS})
    if method == "ping":
        return _result(rid, {})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        try:
            result = _tool_call(name, arguments)
            text = json.dumps(result, ensure_ascii=False, default=str)
            return _result(rid, {"content": [{"type": "text", "text": text}], "isError": False})
        except Exception as exc:  # fatal for this call (config/engine/validation)
            sys.stderr.write(f"[mcp] tools/call {name!r} failed: {exc}\n")
            sys.stderr.flush()
            text = json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                              ensure_ascii=False)
            return _result(rid, {"content": [{"type": "text", "text": text}], "isError": True})
    return _error(rid, -32601, f"Method not found: {method}")


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError as exc:
            sys.stdout.write(json.dumps(_error(None, -32700, f"parse error: {exc}")) + "\n")
            sys.stdout.flush()
            continue
        if not isinstance(req, dict):
            continue
        resp = handle(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
