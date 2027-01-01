#!/usr/bin/env python3
"""Export registry goldens for the Go port from gateway/registry.json +
gateway/registry.py (read-only on the production registry).

Usage:
  python3 tools/export_registry_goldens.py --write
  python3 tools/export_registry_goldens.py --check   # exit 1 on drift / schema error

Outputs (go/internal/registry/testdata/):
  registry.input.json           copy of gateway/registry.json
  registry.saved.expected.json  bytes produced by Python Registry.save() after the
                                meta.json op sequence on a temp copy
  registry.meta.json            version_before/version_after/ops/backup_pattern
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SRC = ROOT / "gateway" / "registry.json"
SCHEMA = ROOT / "contracts" / "schemas" / "registry.schema.json"
TESTDATA = ROOT / "go" / "internal" / "registry" / "testdata"
OUT_INPUT = TESTDATA / "registry.input.json"
OUT_EXPECTED = TESTDATA / "registry.saved.expected.json"
OUT_META = TESTDATA / "registry.meta.json"

OPS = [
    {
        "op": "add-model",
        "name": "t1-golden-local",
        "cfg": {
            "backend": "llama",
            "host": "127.0.0.1",
            "port": "18099",
            "model": "t1-golden",
            "note": "T1 golden add",
        },
    },
    {
        "op": "update-model",
        "name": "t1-golden-local",
        "cfg": {
            "backend": "llama",
            "host": "127.0.0.1",
            "port": "18099",
            "model": "t1-golden",
            "note": "T1 golden update",
        },
    },
    {"op": "remove-model", "name": "t1-golden-local"},
    {"op": "set-tool-mode", "mode": "passthrough"},
    {"op": "set-default", "name": "bonsai-2b"},
]


def _apply_op(reg, op: dict) -> None:
    kind = op["op"]
    if kind == "add-model":
        reg.add_model(op["name"], op["cfg"])
    elif kind == "update-model":
        reg.update_model(op["name"], op["cfg"])
    elif kind == "remove-model":
        reg.remove_model(op["name"])
    elif kind == "set-default":
        name = op["name"]
        if name not in reg.models():
            raise ValueError(f"set-default: unknown model {name}")
        reg.data["default"] = name
    elif kind == "set-tool-mode":
        mode = op["mode"]
        if mode not in ("inject", "passthrough", "none"):
            raise ValueError("mode 须为 inject|passthrough|none")
        reg.data["tool_mode"] = mode
    else:
        raise ValueError(f"unknown op {kind!r}")
    reg.save()


def render() -> tuple[bytes, bytes, bytes]:
    from gateway import registry as regmod

    input_bytes = SRC.read_bytes()
    with tempfile.TemporaryDirectory() as td:
        work = Path(td) / "registry.json"
        work.write_bytes(input_bytes)
        reg = regmod.load(str(work))
        version_before = reg.version
        for op in OPS:
            _apply_op(reg, op)
        version_after = reg.version
        expected_bytes = work.read_bytes()
    meta = {
        "version_before": version_before,
        "version_after": version_after,
        "ops": OPS,
        "backup_pattern": "registry.json.bak-<YYYYMMDD-HHMMSS>",
    }
    meta_bytes = (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return input_bytes, expected_bytes, meta_bytes


def _validate_expected(expected_bytes: bytes) -> list[str]:
    sys.path.insert(0, str(ROOT / "tools"))
    import export_contract  # local stdlib-based validate()

    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    value = json.loads(expected_bytes.decode("utf-8"))
    return list(export_contract.validate(schema, value) or [])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--write", action="store_true", help="写 goldens 到 go/internal/registry/testdata")
    ap.add_argument("--check", action="store_true", help="重算并逐字节比对 + schema 校验（漂移 exit 1）")
    args = ap.parse_args()
    if not (args.write or args.check):
        ap.print_help()
        return 2
    input_bytes, expected_bytes, meta_bytes = render()
    errors = _validate_expected(expected_bytes)
    if errors:
        print("registry.saved.expected.json 不符合 contracts/schemas/registry.schema.json:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1
    if args.write:
        TESTDATA.mkdir(parents=True, exist_ok=True)
        OUT_INPUT.write_bytes(input_bytes)
        OUT_EXPECTED.write_bytes(expected_bytes)
        OUT_META.write_bytes(meta_bytes)
        meta = json.loads(meta_bytes)
        print(
            f"wrote {TESTDATA.relative_to(ROOT)}: input={len(input_bytes)}B "
            f"expected={len(expected_bytes)}B ops={len(meta['ops'])} "
            f"version {meta['version_before']}->{meta['version_after']} (schema ok)"
        )
    if args.check:
        problems = []
        for path, content in (
            (OUT_INPUT, input_bytes),
            (OUT_EXPECTED, expected_bytes),
            (OUT_META, meta_bytes),
        ):
            if not path.exists():
                problems.append(f"missing {path.relative_to(ROOT)}")
            elif path.read_bytes() != content:
                problems.append(f"DRIFT {path.relative_to(ROOT)}")
        if problems:
            for p in problems:
                print(p, file=sys.stderr)
            return 1
        print("registry goldens OK (input/saved/meta byte-identical, schema ok)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
