#!/usr/bin/env python3
"""PaddleOCR worker — runs INSIDE ~/.venvs/ocr (paddle installed).

Usage:
  python paddle_worker.py [--version PP-OCRv4] [--lang ch] file1 file2 ...
  python paddle_worker.py --selfcheck

Always prints a single JSON object to stdout:
  {"ok": true, "engine": "paddleocr", "version": "...", "results": [...]}
or
  {"ok": false, "error": "..."}
"""
import argparse
import json
import os
import sys
import traceback

_ENGINE = None
_VERSION = None


def _build(lang: str, version: str):
    # PaddlePaddle 3.x on this CPU hits
    # "ConvertPirAttribute2RuntimeAttribute not support [pir::ArrayAttribute<pir::DoubleAttribute>]"
    # inside the oneDNN instruction path; disabling mkldnn works around it.
    os.environ.setdefault("FLAGS_use_mkldnn", "0")
    from paddleocr import PaddleOCR

    kwargs = dict(lang=lang, ocr_version=version, use_doc_orientation_classify=False,
                  use_doc_unwarping=False, use_textline_orientation=False,
                  enable_mkldnn=False)
    try:
        return PaddleOCR(**kwargs)
    except TypeError:
        kwargs.pop("ocr_version", None)
        try:
            return PaddleOCR(**kwargs)
        except TypeError:
            return PaddleOCR(lang=lang)


def _extract(res):
    """Normalise PaddleOCR 2.x/3.x result into lines[{text,score,box}]."""
    lines = []

    def walk(obj):
        if obj is None:
            return
        if isinstance(obj, (list, tuple)):
            for x in obj:
                walk(x)
            return
        # 2.x: [ [box, (text, score)], ... ]
        if isinstance(obj, dict):
            for key in ("rec_texts", "texts", "rec_text"):
                if key in obj:
                    texts = obj[key]
                    scores = obj.get("rec_scores") or obj.get("scores") or []
                    polys = obj.get("rec_polys") or obj.get("dt_polys") or obj.get("boxes") or []
                    for i, t in enumerate(texts):
                        sc = float(scores[i]) if i < len(scores) else 0.0
                        box = polys[i].tolist() if i < len(polys) and hasattr(polys[i], "tolist") else (
                            polys[i] if i < len(polys) else None)
                        lines.append({"text": str(t), "score": sc, "box": box})
                    return
            # 3.x object dumped via .json = {"res": {...}}
            if "res" in obj:
                walk(obj["res"])
                return
            for k in ("data", "result", "ocr_res"):
                if k in obj:
                    walk(obj[k])
            return
        if isinstance(obj, (list, tuple)) and len(obj) == 2:
            box, payload = obj
            if isinstance(payload, (list, tuple)) and len(payload) == 2 and isinstance(payload[0], str):
                try:
                    sc = float(payload[1])
                except Exception:
                    sc = 0.0
                b = box.tolist() if hasattr(box, "tolist") else box
                lines.append({"text": payload[0], "score": sc, "box": b})
                return
        if hasattr(obj, "json"):
            try:
                walk(obj.json)
                return
            except Exception:
                pass
        if hasattr(obj, "__dict__") and not isinstance(obj, type(sys)):
            d = {k: v for k, v in obj.__dict__.items() if not k.startswith("_")}
            if d:
                walk(d)

    walk(res)
    return lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--version", default=os.environ.get("PADDLE_OCR_VERSION", "PP-OCRv4"))
    ap.add_argument("--lang", default="ch")
    ap.add_argument("--selfcheck", action="store_true")
    a = ap.parse_args()

    try:
        import paddleocr
        ver = getattr(paddleocr, "__version__", "?")
        eng = _build(a.lang, a.version)
        if a.selfcheck:
            print(json.dumps({"ok": True, "engine": "paddleocr", "version": ver,
                              "ocr_version": a.version, "ready": True}, ensure_ascii=False))
            return 0
        out = []
        for path in a.files:
            rec = {"file": path}
            try:
                if not os.path.exists(path):
                    raise FileNotFoundError(path)
                res = eng.predict(path)
                lines = _extract(res)
                rec.update(ok=True, lines=lines, text="\n".join(l["text"] for l in lines),
                           n_lines=len(lines))
            except Exception as exc:  # isolate per-file failure
                rec.update(ok=False, error=f"{type(exc).__name__}: {exc}")
            out.append(rec)
        print(json.dumps({"ok": True, "engine": "paddleocr", "version": ver,
                          "ocr_version": a.version, "results": out}, ensure_ascii=False))
        return 0
    except Exception:
        print(json.dumps({"ok": False, "engine": "paddleocr",
                          "error": traceback.format_exc(limit=3)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
