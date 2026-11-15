#!/usr/bin/env python3
"""Registry fingerprint snapshot (registry-provider-teams, todo 1).

Reads gateway/registry.json (read-only) and, for every model, extracts
{backend, base_url, key_path, proxy, upstream_model, ctx} (missing -> null)
plus a per-model sha256 over the canonical JSON of those 6 fields
(json.dumps, sort_keys, ensure_ascii=False, encoded utf-8).

Writes .omo/evidence/registry-provider-teams/registry-before.json:
  {"ts": <iso>, "count": N,
   "models": {name: {6 fields, "sha256"}}, "aggregate_sha256": ...}

aggregate_sha256 = sha256 over the newline-joined per-model digests, in
sorted model-name order (canonical, independent of JSON key order).

key_path is stored as the path string only; the key file is never read.

CLI:
  (no args)              write the snapshot
  --check                recompute and assert the evidence file still matches
                          (read-only, idempotent); exit 0 ok / 1 mismatch
  --compare FILE         recompute and assert FILE (a previously written
                          snapshot) still matches; exit 0 ok / 1 mismatch
  --expect-aggregate H   assert the recomputed aggregate digest equals H
                         (H may be the full digest or a prefix); exit 0/1

Pure stdlib, no network access.
"""
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REG_PATH = ROOT / "gateway" / "registry.json"
OUT_PATH = ROOT / ".omo" / "evidence" / "registry-provider-teams" / "registry-before.json"
FIELDS = ("backend", "base_url", "key_path", "proxy", "upstream_model", "ctx")


def compute():
    reg = json.loads(REG_PATH.read_text(encoding="utf-8"))
    models = {}
    for name, entry in reg.get("models", {}).items():
        models[name] = {f: entry.get(f) for f in FIELDS}
    shas = {n: hashlib.sha256(json.dumps(r, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
             for n, r in models.items()}
    agg = hashlib.sha256("\n".join(shas[n] for n in sorted(shas)).encode("utf-8")).hexdigest()
    return models, shas, agg


def snapshot():
    models, shas, agg = compute()
    payload = {
        "ts": datetime.now().astimezone().isoformat(),
        "count": len(models),
        "models": {n: {**models[n], "sha256": shas[n]} for n in sorted(models)},
        "aggregate_sha256": agg,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT_PATH.relative_to(ROOT)}: count={len(models)} aggregate_sha256={agg}")
    return 0


def verify(stored, label):
    models, shas, agg = compute()
    problems = []
    if stored.get("count") != len(models):
        problems.append(f"count: stored={stored.get('count')} computed={len(models)}")
    if stored.get("aggregate_sha256") != agg:
        problems.append(f"aggregate_sha256: stored={stored.get('aggregate_sha256')} computed={agg}")
    stored_models = stored.get("models", {})
    for n in sorted(set(stored_models) | set(models)):
        stored_rec = {k: stored_models.get(n, {}).get(k) for k in FIELDS + ("sha256",)}
        computed_rec = {**models.get(n, {}), "sha256": shas.get(n)}
        if stored_rec != computed_rec:
            problems.append(f"model {n!r}: stored={stored_rec} computed={computed_rec}")
    if problems:
        print(f"{label}: MISMATCH ({len(problems)} problem(s))", file=sys.stderr)
        for p in problems[:20]:
            print("  -", p, file=sys.stderr)
        return 1
    print(f"{label}: OK count={len(models)} aggregate_sha256={agg}")
    return 0


def check():
    if not OUT_PATH.exists():
        print(f"--check: evidence file missing ({OUT_PATH.relative_to(ROOT)}); run without args first", file=sys.stderr)
        return 1
    stored = json.loads(OUT_PATH.read_text(encoding="utf-8"))
    return verify(stored, "--check")


def compare(path_str):
    path = Path(path_str)
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    if not path.exists():
        print(f"--compare: snapshot file missing ({path})", file=sys.stderr)
        return 1
    stored = json.loads(path.read_text(encoding="utf-8"))
    return verify(stored, f"--compare {path_str}")


def expect_aggregate(hex_str):
    _, _, agg = compute()
    target = hex_str.lower()
    ok = agg == target or agg.startswith(target)
    print(f"--expect-aggregate {target}: computed={agg} -> {'OK' if ok else 'MISMATCH'}")
    return 0 if ok else 1


def main(argv):
    if "--check" in argv:
        return check()
    if "--compare" in argv:
        i = argv.index("--compare")
        if i + 1 >= len(argv):
            print("--compare requires a snapshot file path", file=sys.stderr)
            return 2
        return compare(argv[i + 1])
    if "--expect-aggregate" in argv:
        i = argv.index("--expect-aggregate")
        if i + 1 >= len(argv):
            print("--expect-aggregate requires a digest (or prefix)", file=sys.stderr)
            return 2
        return expect_aggregate(argv[i + 1])
    return snapshot()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
