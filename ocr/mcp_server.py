#!/home/miao/.venvs/oxr/bin/python
"""mcp_server.py — minimal stdio MCP server exposing the local OCR engines.

Protocol: JSON-RPC 2.0, one JSON object per line on stdin/stdout (no external SDK).
Stdout carries JSON-RPC responses ONLY; diagnostics go to stderr.

Handled methods:
  initialize, notifications/initialized (no reply), tools/list, tools/call, ping
  unknown method -> JSON-RPC error -32601

Tools (five):
  ocr_paddle {files: array<string> (required)}
  ocr_oxr    {files: array<string> (required), output_formats?: string}
  ocr_pvl    {files: array<string> (required), prompt?: string, max_new_tokens?: number}
  ocr_batch  {dir: string (required), engine: enum[paddle|oxr|pvl] (required),
              glob?: string, workers?: number, out_dir?: string, recursive?: boolean}
  ocr_engines {}

Engine logic is NOT duplicated here: ocr.py (same directory) is imported as a
module and its ocr_* functions are reused directly.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ocr  # noqa: E402  (import-safe module from the same directory)

PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "ocr_paddle",
        "description": ("Run PaddleOCR (PP-OCRv4, isolated venv worker) on image/PDF files. "
                        "Returns per-file results with lines [{text,score,box}], joined text, and n_lines."),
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
        "description": ("Run the OXR document-parse pipeline on files; returns per-file markdown "
                        "(output_formats defaults to 'markdown') with elapsed time and error isolation."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "files": {"type": "array", "items": {"type": "string"}},
                "output_formats": {"type": "string", "description": "Output format(s), default 'markdown'."},
            },
            "required": ["files"],
        },
    },
    {
        "name": "ocr_pvl",
        "description": ("Run PaddleOCR-VL (0.9B VLM, whole-page) on image files; returns per-file "
                        "markdown. Best for full-page document parsing (no separate layout stage)."),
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
        "description": ("Batch-OCR a directory with the chosen engine: ThreadPoolExecutor, "
                        "per-file exception isolation, appends one JSON line per file to a manifest, "
                        "optionally writes <basename>.md files to out_dir."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "dir": {"type": "string", "description": "Directory to walk (non-recursive by default)."},
                "engine": {"type": "string", "enum": ["paddle", "oxr", "pvl"]},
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
        "description": "Report reachability/health of all engines: OXR docparse, OXR VLM, model gateway, PaddleOCR.",
        "inputSchema": {"type": "object", "properties": {}},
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
        return ocr.ocr_pvl(files, prompt=args.get("prompt") or "Please convert to markdown.")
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

    if method.startswith("notifications/") or "id" not in req and method not in (
            "initialize", "tools/list", "tools/call", "ping"):
        return None  # notifications never get a reply

    if method == "initialize":
        return _result(rid, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "ocr-tools", "version": "1.0"},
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
