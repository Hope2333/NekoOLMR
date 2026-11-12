#!/home/miao/.venvs/oxr/bin/python
"""ocr.py — CLI + importable wrapper around two local OCR engines.

Engines:
  * OXR document-parse (http://127.0.0.1:8000) — multipart POST /v1/parse/sync
  * OXR VLM (http://127.0.0.1:8090) — OpenAI-compatible chat/completions, model "oxr"
  * PaddleOCR — invoked ONLY via subprocess to paddle_worker.py in its own venv
    (this module never imports paddle; the worker does the heavy lifting).

Subcommands:
  engines                          reachability report for all engines (JSON)
  paddle FILE...                   PaddleOCR on files (JSON {engine,results})
  oxr FILE...                      OXR document-parse on files (JSON {engine,results})
  batch DIR --engine paddle|oxr    walk DIR, ThreadPoolExecutor, per-file isolation,
                                   append JSONL manifest, optional --out-dir <basename>.md
  vlm IMAGE --prompt '...'         OXR VLM image Q&A (base64 data-URL content block)

Contract:
  * stdout carries valid JSON only; diagnostics go to stderr.
  * Exit 0 on normal runs (per-file failures are recorded inside the JSON).
  * Exit 2 on fatal config errors (missing config, missing toolchain paths).

Import-safe: argparse and CLI entry live under `if __name__ == "__main__"`;
mcp_server.py imports the ocr_* functions directly.
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import fnmatch
import json
import mimetypes
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

CONFIG_PATH = Path(__file__).resolve().parent / "config.json"
DEFAULT_TIMEOUT_S = 300
PADDLE_SUBPROCESS_TIMEOUT_S = 900
PADDLE_SELFCHECK_TIMEOUT_S = 600

# Default batch filter when --glob is not given: common OCR-able media types.
MEDIA_GLOBS = ("*.png", "*.jpg", "*.jpeg", "*.pdf", "*.tif", "*.tiff", "*.bmp", "*.webp", "*.gif")


class OcrConfigError(Exception):
    """Fatal: configuration missing or broken."""


class OcrEngineError(Exception):
    """Fatal for this call: whole engine invocation failed (not a per-file failure)."""


# ---------------------------------------------------------------- config


def load_config() -> dict:
    if not CONFIG_PATH.is_file():
        raise OcrConfigError(f"config not found: {CONFIG_PATH}")
    with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    for key in ("oxr_docparse", "oxr_vlm", "paddle_python", "paddle_worker"):
        if not cfg.get(key):
            raise OcrConfigError(f"config missing required key: {key!r}")
    return cfg


def _eprint(msg: str) -> None:
    print(msg, file=sys.stderr)


def _mime(path: str) -> str:
    return mimetypes.guess_type(path)[0] or "application/octet-stream"


def _last_json(text: str):
    """Parse the worker's stdout, tolerating stray non-JSON log lines."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except (ValueError, TypeError):
                continue
    return None


# ---------------------------------------------------------------- paddle


def _run_paddle_worker(cfg: dict, files=None, selfcheck: bool = False,
                       timeout: int = PADDLE_SUBPROCESS_TIMEOUT_S) -> dict:
    py, worker = Path(cfg["paddle_python"]), Path(cfg["paddle_worker"])
    if not py.is_file():
        raise OcrConfigError(f"paddle python interpreter missing: {py}")
    if not worker.is_file():
        raise OcrConfigError(f"paddle worker missing: {worker}")
    cmd = [str(py), str(worker), "--version", str(cfg.get("paddle_version", "PP-OCRv4"))]
    if selfcheck:
        cmd.append("--selfcheck")
    cmd.extend(str(f) for f in (files or []))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise OcrEngineError(f"paddle worker timed out after {timeout}s") from exc
    data = _last_json(proc.stdout)
    if data is None:
        tail = (proc.stderr or proc.stdout or "").strip()[-500:]
        raise OcrEngineError(f"paddle worker exit={proc.returncode}, no JSON on stdout; stderr tail: {tail}")
    if not data.get("ok"):
        raise OcrEngineError(f"paddle worker fatal: {data.get('error')}")
    return data


def ocr_paddle(files, cfg: dict | None = None) -> dict:
    """Run PaddleOCR (via the worker subprocess) on each file; per-file isolation inside the worker."""
    cfg = cfg or load_config()
    files = [str(f) for f in (files or [])]
    data = _run_paddle_worker(cfg, files)
    return {
        "engine": "paddle",
        "version": data.get("version"),
        "ocr_version": data.get("ocr_version"),
        "results": data.get("results", []),
    }


# ---------------------------------------------------------------- OXR docparse


def _oxr_parse_one(cfg: dict, path: str, output_formats: str) -> dict:
    rec: dict = {"file": str(path), "ok": False, "elapsed_s": None,
                 "markdown": None, "text_chars": 0, "error": None}
    p = Path(path)
    if not p.is_file():
        rec["error"] = f"file not found: {path}"
        return rec
    t0 = time.time()
    try:
        with open(p, "rb") as fh:
            payload = {"api_key": "local", "output_formats": output_formats or "markdown"}
            r = requests.post(cfg["oxr_docparse"], files={"file": (p.name, fh, _mime(str(p)))},
                              data=payload, timeout=DEFAULT_TIMEOUT_S)
        rec["elapsed_s"] = round(time.time() - t0, 3)
        try:
            body = r.json()
        except ValueError:
            rec["error"] = f"HTTP {r.status_code}: non-JSON response"
            return rec
        data = body.get("data") or {}
        err = data.get("error")
        code_ok = body.get("code", 0) in (0, None)
        if r.status_code != 200 or not code_ok or err:
            rec["error"] = err or body.get("message") or f"HTTP {r.status_code}"
            return rec
        result = data.get("result")
        if isinstance(result, dict):
            md = result.get("markdown")
            if md is None:
                outputs = result.get("outputs")
                if isinstance(outputs, dict):
                    md = outputs.get("markdown")
            if md is None:
                md = next((v for k, v in result.items()
                            if k in ("markdown_text", "md") and isinstance(v, str)), None)
            if md is None:
                md = json.dumps(result, ensure_ascii=False)
        elif result is not None:
            md = str(result)
        else:
            md = ""
        rec["markdown"] = md
        rec["text_chars"] = len(md)
        rec["ok"] = True
        if body.get("warnings"):
            rec["warnings"] = body["warnings"]
    except requests.RequestException as exc:
        rec["elapsed_s"] = round(time.time() - t0, 3)
        rec["error"] = f"request failed: {exc}"
    return rec


def ocr_oxr(files, output_formats: str = "markdown", cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    files = [str(f) for f in (files or [])]
    results = [_oxr_parse_one(cfg, f, output_formats) for f in files]
    return {"engine": "oxr", "output_formats": output_formats, "results": results}


# ---------------------------------------------------------------- OXR VLM


def ocr_vlm(image, prompt: str, cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    p = Path(image)
    if not p.is_file():
        raise OcrEngineError(f"image not found: {image}")
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    url = f"{str(cfg['oxr_vlm']).rstrip('/')}/chat/completions"
    payload = {
        "model": "oxr",
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt or "Describe this image."},
                {"type": "image_url", "image_url": {"url": f"data:{_mime(str(p))};base64,{b64}"}},
            ],
        }],
    }
    t0 = time.time()
    try:
        r = requests.post(url, json=payload, timeout=DEFAULT_TIMEOUT_S)
        body: dict = {}
        try:
            body = r.json()
        except ValueError:
            pass
        elapsed = round(time.time() - t0, 3)
        if r.status_code != 200 or "choices" not in body:
            return {"engine": "oxr_vlm", "model": "oxr", "ok": False, "elapsed_s": elapsed,
                    "text": None, "error": body.get("error") or f"HTTP {r.status_code}: {r.text[:300]}"}
        text = (body["choices"][0].get("message") or {}).get("content") or ""
        return {"engine": "oxr_vlm", "model": "oxr", "ok": True, "elapsed_s": elapsed, "text": text}
    except requests.RequestException as exc:
        return {"engine": "oxr_vlm", "model": "oxr", "ok": False,
                "elapsed_s": round(time.time() - t0, 3), "text": None,
                "error": f"request failed: {exc}"}


# ---------------------------------------------------------------- batch


def _collect_files(dir_path: Path, patterns, recursive: bool) -> list[str]:
    if not dir_path.is_dir():
        raise OcrEngineError(f"not a directory: {dir_path}")
    pats = [p.strip() for p in (patterns or []) if p.strip()] or list(MEDIA_GLOBS)
    it = dir_path.rglob("*") if recursive else dir_path.glob("*")
    files = [p for p in it if p.is_file()]
    if pats:
        files = [p for p in files if any(fnmatch.fnmatch(p.name, pat) for pat in pats)]
    return sorted(str(p) for p in files)


def _md_name(f: str) -> str:
    p = Path(f)
    stem = p.stem if p.suffix else p.name
    return f"{stem}.md"


def ocr_batch(dir_path, engine, glob=None, workers=None, out_dir=None,
              recursive: bool = False, manifest=None, cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    dir_path = Path(dir_path)
    engine = (engine or "").lower()
    if engine not in ("paddle", "oxr", "pvl"):
        raise OcrEngineError(f"unsupported engine: {engine}")
    files = _collect_files(dir_path, (glob or "").split(",") if glob else None, recursive)

    default_workers = int(cfg.get(f"max_workers_{engine}", 1) or 1)
    workers = int(workers) if workers else default_workers
    workers = max(1, workers)

    manifest_path = Path(manifest) if manifest else dir_path / "ocr_manifest.jsonl"
    out_dir_path = Path(out_dir) if out_dir else None
    if out_dir_path is not None:
        out_dir_path.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    recs: list[dict] = []

    if engine == "paddle":
        # Balance the file list across N chunks; each chunk runs in one worker
        # subprocess (avoids re-importing paddle N times) driven by a thread.
        chunks = [files[i::workers] for i in range(workers)]
        chunks = [c for c in chunks if c]

        def _chunk_task(chunk):
            data = _run_paddle_worker(cfg, chunk)
            out = []
            for rec in data.get("results", []):
                f = rec.get("file")
                if rec.get("ok") and out_dir_path is not None:
                    (out_dir_path / _md_name(f)).write_text((rec.get("text") or "") + "\n",
                                                             encoding="utf-8")
                out.append({"file": f, "ok": bool(rec.get("ok")), "n_lines": rec.get("n_lines", 0),
                            "lines": rec.get("lines", []), "error": rec.get("error")})
            return out

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(_chunk_task, c): c for c in chunks}
            for fut in concurrent.futures.as_completed(futs):
                chunk = futs[fut]
                try:
                    got = fut.result()
                except Exception as exc:  # isolate: mark every file in this chunk failed
                    _eprint(f"[batch] paddle chunk failed ({len(chunk)} files): {exc}")
                    got = [{"file": f, "ok": False, "n_lines": 0, "lines": [],
                           "error": f"paddle chunk failed: {exc}"} for f in chunk]
                for g in got:
                    g["elapsed_s"] = round(time.time() - t0, 3)
                recs.extend(got)
    elif engine == "pvl":
        for f in files:  # serial: single GPU VLM service
            one = ocr_pvl([f], cfg=cfg)
            r = one["results"][0]
            if r.get("ok") and out_dir_path is not None and r.get("markdown") is not None:
                (out_dir_path / _md_name(r["file"])).write_text(r["markdown"], encoding="utf-8")
            r.setdefault("elapsed_s", round(time.time() - t0, 3))
            recs.append(r)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(_oxr_parse_one, cfg, f, "markdown"): f for f in files}
            for fut in concurrent.futures.as_completed(futs):
                r = fut.result()
                if r.get("ok") and out_dir_path is not None and r.get("markdown") is not None:
                    (out_dir_path / _md_name(r["file"])).write_text(r["markdown"], encoding="utf-8")
                r.setdefault("elapsed_s", round(time.time() - t0, 3))
                recs.append(r)
        recs.sort(key=lambda r: r["file"])
    # JSONL manifest: one line per file, appended.
    ok_count = 0
    with manifest_path.open("a", encoding="utf-8") as fh:
        for rec in recs:
            line = {"ts": datetime.now(timezone.utc).isoformat(), "engine": engine,
                    "file": rec.get("file"), "ok": bool(rec.get("ok")),
                    "elapsed_s": rec.get("elapsed_s"), "error": rec.get("error")}
            if rec.get("n_lines") is not None:
                line["n_lines"] = rec["n_lines"]
            if rec.get("text_chars") is not None:
                line["text_chars"] = rec["text_chars"]
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
            ok_count += 1 if rec.get("ok") else 0

    return {
        "engine": engine,
        "total": len(recs),
        "ok": ok_count,
        "failed": len(recs) - ok_count,
        "elapsed_s": round(time.time() - t0, 3),
        "manifest": str(manifest_path),
        "out_dir": str(out_dir_path) if out_dir_path else None,
        "files": [r.get("file") for r in recs],
    }


# ---------------------------------------------------------------- PVL (PaddleOCR-VL 0.9B VLM)


def ocr_pvl(files, prompt: str = "Please convert to markdown.", cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    url = f"{str(cfg['pvl_ocr']).rstrip('/')}"
    out: dict = {"engine": "pvl", "url": url, "results": []}
    for f in files:
        p = Path(f)
        if not p.is_file():
            out["results"].append({"file": str(f), "ok": False, "markdown": None,
                                   "error": f"image not found: {f}"})
            continue
        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
        t0 = time.time()
        try:
            r = requests.post(url, json={"image": b64, "prompt": prompt},
                              timeout=DEFAULT_TIMEOUT_S)
            body: dict = {}
            try:
                body = r.json()
            except ValueError:
                pass
            rec = {"file": str(f), "ok": r.status_code == 200 and "markdown" in body,
                   "markdown": body.get("markdown"),
                   "elapsed_s": round(time.time() - t0, 3)}
            if not rec["ok"]:
                rec["error"] = body.get("detail") or f"HTTP {r.status_code}: {r.text[:300]}"
            out["results"].append(rec)
        except requests.RequestException as exc:
            out["results"].append({"file": str(f), "ok": False, "markdown": None,
                                   "elapsed_s": round(time.time() - t0, 3),
                                   "error": f"request failed: {exc}"})
    okn = sum(1 for r in out["results"] if r.get("ok"))
    out["total"] = len(out["results"])
    out["ok"] = okn
    return out


# ---------------------------------------------------------------- engines report


def ocr_engines(cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    out: dict = {"engines": {}, "config_path": str(CONFIG_PATH)}

    # OXR docparse: try GET /health on the origin, fall back to POSTing the parse
    # route (a FastAPI 4xx JSON validation answer proves the route is alive).
    base = cfg["oxr_docparse"].split("/", 3)
    origin = "/".join(base[:3])
    rec = {"url": cfg["oxr_docparse"], "reachable": False, "status": None, "note": None}
    health_ok = False
    try:
        r = requests.get(f"{origin}/health", timeout=10)
        if r.status_code == 200:
            health_ok = True
            rec.update(reachable=True, status=200, note="GET /health -> 200")
        else:
            rec["status"] = r.status_code
    except requests.RequestException:
        pass
    if not health_ok:
        try:
            r = requests.post(cfg["oxr_docparse"], data={"api_key": "local"}, timeout=10)
            rec["status"] = r.status_code
            rec["reachable"] = True
            rec["note"] = f"POST parse root -> HTTP {r.status_code} (route alive; file field missing)"
        except requests.RequestException as exc:
            rec["note"] = f"unreachable: {type(exc).__name__}: {exc}"
    out["engines"]["oxr_docparse"] = rec

    # OXR VLM (OpenAI-compatible /models).
    rec = {"url": f"{str(cfg['oxr_vlm']).rstrip('/')}/models", "ok": False,
           "models": [], "has_oxr_model": False, "note": None}
    try:
        r = requests.get(f"{str(cfg['oxr_vlm']).rstrip('/')}/models", timeout=10)
        ids = [m.get("id") for m in r.json().get("data", [])]
        rec.update(ok=r.status_code == 200, models=ids, has_oxr_model="oxr" in ids)
    except (requests.RequestException, ValueError) as exc:
        rec["note"] = f"unreachable: {exc}"
    out["engines"]["oxr_vlm"] = rec

    # Gateway model count.
    rec = {"url": f"{str(cfg['gateway']).rstrip('/')}/models", "ok": False,
           "model_count": 0, "models": [], "note": None}
    try:
        r = requests.get(f"{str(cfg['gateway']).rstrip('/')}/models", timeout=10)
        data = r.json().get("data", [])
        rec.update(ok=r.status_code == 200, model_count=len(data),
                   models=[m.get("id") for m in data])
    except (requests.RequestException, ValueError) as exc:
        rec["note"] = f"unreachable: {exc}"
    out["engines"]["gateway"] = rec

    # PaddleOCR via worker selfcheck (isolated venv subprocess).
    rec = {"ok": False, "version": None, "ocr_version": None, "error": None}
    try:
        data = _run_paddle_worker(cfg, selfcheck=True, timeout=PADDLE_SELFCHECK_TIMEOUT_S)
        rec.update(ok=bool(data.get("ready", True)), version=data.get("version"),
                   ocr_version=data.get("ocr_version"))
    except (OcrConfigError, OcrEngineError, subprocess.SubprocessError) as exc:
        rec["error"] = str(exc)
    out["engines"]["paddle"] = rec
    return out


# ---------------------------------------------------------------- CLI


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ocr", description="Local OCR engine wrapper (OXR + PaddleOCR).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("engines", help="engine reachability report (JSON)")

    p = sub.add_parser("paddle", help="run PaddleOCR worker on files")
    p.add_argument("files", nargs="+")

    p = sub.add_parser("oxr", help="run OXR document-parse on files")
    p.add_argument("files", nargs="+")
    p.add_argument("--output-formats", default="markdown")

    p = sub.add_parser("pvl", help="run PaddleOCR-VL VLM on files")
    p.add_argument("files", nargs="+")
    p.add_argument("--prompt", default="Please convert to markdown.")

    p = sub.add_parser("batch", help="batch-OCR a directory")
    p.add_argument("dir")
    p.add_argument("--engine", required=True, choices=["paddle", "oxr", "pvl"])
    p.add_argument("--glob", default=None, help="comma-separated globs (default: media extensions)")
    p.add_argument("--workers", type=int, default=None)
    p.add_argument("--out-dir", default=None)
    p.add_argument("--manifest", default=None, help="default <dir>/ocr_manifest.jsonl")
    p.add_argument("--recursive", action="store_true")

    p = sub.add_parser("vlm", help="OXR VLM image Q&A")
    p.add_argument("image")
    p.add_argument("--prompt", required=True)

    a = ap.parse_args(argv)
    try:
        if a.cmd == "engines":
            out = ocr_engines()
        elif a.cmd == "paddle":
            out = ocr_paddle(a.files)
        elif a.cmd == "oxr":
            out = ocr_oxr(a.files, a.output_formats)
        elif a.cmd == "batch":
            out = ocr_batch(a.dir, a.engine, glob=a.glob, workers=a.workers, out_dir=a.out_dir,
                            recursive=a.recursive, manifest=a.manifest)
        elif a.cmd == "pvl":
            out = ocr_pvl(a.files, a.prompt)
        else:  # vlm
            out = ocr_vlm(a.image, a.prompt)
    except OcrConfigError as exc:
        _eprint(f"FATAL config: {exc}")
        print(json.dumps({"ok": False, "error": f"config: {exc}"}, ensure_ascii=False))
        return 2
    except OcrEngineError as exc:
        _eprint(f"FATAL engine: {exc}")
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(out, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
