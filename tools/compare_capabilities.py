#!/usr/bin/env python3
"""Python<->Go capability snapshot parity check (P2.4 T3).

Runs `gateway.capabilities.probe_all()` (current interpreter) and the Go CLI
`olmr-capctl capabilities --all --json` once each under a stripped PATH (an
empty temporary directory), then compares only the *shape* and degradation
`reason`s of the two snapshots:

- top-level keys == {schema_version, platform, capabilities};
- `capabilities` key sets equal (the fixed 11 ids);
- each probe has the five keys with the same JSON types;
- `reason` values are equal (available=false cases: missing binary ->
  missing_binary, non-linux platform rule -> not_supported_platform);
- `arch` compared after normalisation (x86_64/amd64/AMD64 -> amd64;
  aarch64/arm64 -> arm64);
- `os` mapped consistently (Go `windows` <-> Python `win32`).

`available` values are NOT compared: which binaries are installed differs
between hosts (e.g. ffmpeg). No network, no secrets, writes only to a
`tempfile.TemporaryDirectory`. Exits 1 on any mismatch; on success prints a
single line `compare_capabilities OK`.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOP_KEYS = {"schema_version", "platform", "capabilities"}
PROBE_KEYS = ("available", "reason", "tool_path", "version", "detail")
REASONS = {
    "missing_binary",
    "not_supported_platform",
    "timeout",
    "nonzero_exit",
    "parse_error",
    "probe_failed",
}
ARCH_NORMALIZE = {
    "x86_64": "amd64",
    "amd64": "amd64",
    "AMD64": "amd64",
    "aarch64": "arm64",
    "arm64": "arm64",
}
# Go spells the Windows OS as "windows"; Python/schema spell it "win32".
OS_GO_TO_PY = {"windows": "win32"}


def normalize_arch(value: str) -> str:
    return ARCH_NORMALIZE.get(str(value), str(value).lower())


def normalize_os_from_go(value: str) -> str:
    return OS_GO_TO_PY.get(value, value)


def default_go_bin() -> Path:
    sysname = platform.system().lower()
    goos = {"linux": "linux", "darwin": "darwin", "windows": "windows"}.get(
        sysname, sysname
    )
    goarch = normalize_arch(platform.machine())
    ext = ".exe" if goos == "windows" else ""
    return ROOT / "go" / "dist" / f"{goos}_{goarch}" / f"olmr-capctl{ext}"


def stripped_env(empty_dir: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["PATH"] = str(empty_dir)
    env["PYTHONPATH"] = str(ROOT)
    return env


def _run(cmd: list[str], env: dict[str, str], what: str) -> str:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"compare_capabilities: {what} failed to run: {exc}")
    if proc.returncode != 0:
        raise SystemExit(
            f"compare_capabilities: {what} exited {proc.returncode}\n"
            f"stdout: {proc.stdout.strip()}\nstderr: {proc.stderr.strip()}"
        )
    return proc.stdout


def python_snapshot(env: dict[str, str]) -> dict:
    snippet = (
        "import json\n"
        "from gateway import capabilities\n"
        "capabilities.clear_cache()\n"
        "print(json.dumps(capabilities.probe_all()))\n"
    )
    out = _run([sys.executable, "-c", snippet], env, "python probe_all()")
    try:
        return json.loads(out)
    except ValueError as exc:
        raise SystemExit(f"compare_capabilities: python output is not JSON: {exc}")


def go_snapshot(go_bin: Path, env: dict[str, str]) -> dict:
    if not go_bin.is_file():
        raise SystemExit(
            f"compare_capabilities: go binary not found: {go_bin}\n"
            "build it with: cd go && CGO_ENABLED=0 go build -trimpath "
            '-ldflags "-s -w" -o dist/<os>_<arch>/olmr-capctl ./cmd/olmr-capctl'
        )
    out = _run(
        [
            str(go_bin),
            "capabilities",
            "--all",
            "--json",
            "--repo-root",
            str(ROOT),
        ],
        env,
        "olmr-capctl capabilities",
    )
    try:
        return json.loads(out)
    except ValueError as exc:
        raise SystemExit(f"compare_capabilities: go output is not JSON: {exc}")


def _check_probe_shape(where: str, probe: object, errors: list[str]) -> bool:
    before = len(errors)
    if not isinstance(probe, dict):
        errors.append(f"{where}: probe is not an object")
        return False
    if set(probe) != set(PROBE_KEYS):
        errors.append(f"{where}: keys {sorted(probe)} != {sorted(PROBE_KEYS)}")
    if not isinstance(probe.get("available"), bool):
        errors.append(f"{where}: available is not bool: {type(probe.get('available')).__name__}")
    reason = probe.get("reason")
    if reason is not None and not isinstance(reason, str):
        errors.append(f"{where}: reason is not string/null: {type(reason).__name__}")
    for key in ("tool_path", "version"):
        val = probe.get(key)
        if val is not None and not isinstance(val, str):
            errors.append(f"{where}: {key} is not string/null: {type(val).__name__}")
    if not isinstance(probe.get("detail"), dict):
        errors.append(f"{where}: detail is not object")
    return len(errors) == before


def _check_reason_invariant(where: str, probe: dict, errors: list[str]) -> None:
    available = probe.get("available")
    reason = probe.get("reason")
    if available is True:
        if reason is not None:
            errors.append(f"{where}: available=true but reason={reason!r}")
    elif available is False:
        if reason not in REASONS:
            errors.append(f"{where}: available=false but reason={reason!r} not in REASONS")


def compare(py: dict, go: dict) -> list[str]:
    errors: list[str] = []

    for label, snap in (("python", py), ("go", go)):
        if not isinstance(snap, dict):
            errors.append(f"{label}: snapshot is not an object")
            return errors
        if set(snap) != TOP_KEYS:
            errors.append(f"{label}: top-level keys {sorted(snap)} != {sorted(TOP_KEYS)}")
    if errors:
        return errors

    if py.get("schema_version") != "1":
        errors.append(f"python: schema_version={py.get('schema_version')!r}, want '1'")
    if go.get("schema_version") != py.get("schema_version"):
        errors.append(
            f"schema_version mismatch: python={py.get('schema_version')!r} "
            f"go={go.get('schema_version')!r}"
        )

    py_plat = py.get("platform")
    go_plat = go.get("platform")
    if not isinstance(py_plat, dict) or set(py_plat) != {"os", "arch"}:
        errors.append(f"python: platform={py_plat!r}, want {{os, arch}}")
        py_plat = {}
    if not isinstance(go_plat, dict) or set(go_plat) != {"os", "arch"}:
        errors.append(f"go: platform={go_plat!r}, want {{os, arch}}")
        go_plat = {}

    py_os = py_plat.get("os")
    go_os = normalize_os_from_go(str(go_plat.get("os", "")))
    if py_os not in ("linux", "darwin", "win32"):
        errors.append(f"python: platform.os={py_os!r} not in linux/darwin/win32")
    if py_os != go_os:
        errors.append(
            f"platform.os mismatch: python={py_os!r} go(normalized)={go_os!r} "
            f"(go raw={go_plat.get('os')!r})"
        )
    py_arch = normalize_arch(str(py_plat.get("arch", "")))
    go_arch = normalize_arch(str(go_plat.get("arch", "")))
    if py_arch != go_arch:
        errors.append(
            f"platform.arch mismatch after normalization: python={py_plat.get('arch')!r}"
            f"->{py_arch!r} go={go_plat.get('arch')!r}->{go_arch!r}"
        )

    py_caps = py.get("capabilities")
    go_caps = go.get("capabilities")
    if not isinstance(py_caps, dict) or not isinstance(go_caps, dict):
        errors.append("capabilities is not an object on both sides")
        return errors
    if set(py_caps) != set(go_caps):
        errors.append(
            f"capabilities key set mismatch: python={sorted(py_caps)} go={sorted(go_caps)}"
        )
    if len(py_caps) != 11:
        errors.append(f"python capabilities count={len(py_caps)}, want 11")
    if len(go_caps) != 11:
        errors.append(f"go capabilities count={len(go_caps)}, want 11")

    for cid in sorted(set(py_caps) & set(go_caps)):
        p = py_caps[cid]
        g = go_caps[cid]
        before = len(errors)
        if _check_probe_shape(f"python.{cid}", p, errors):
            _check_reason_invariant(f"python.{cid}", p, errors)
        if _check_probe_shape(f"go.{cid}", g, errors):
            _check_reason_invariant(f"go.{cid}", g, errors)
        if isinstance(p, dict) and isinstance(g, dict):
            if p.get("reason") != g.get("reason"):
                errors.append(
                    f"{cid}: reason mismatch python={p.get('reason')!r} "
                    f"go={g.get('reason')!r}"
                )
        if len(errors) > before:
            # keep going; errors are already annotated per capability
            pass
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare Python and Go capability snapshots (shape + reason)."
    )
    parser.add_argument(
        "--go-bin",
        default=None,
        help="path to omlr-capctl (default: go/dist/<os>_<arch>/olmr-capctl)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 1 on any mismatch (default behaviour too; kept for scripts)",
    )
    args = parser.parse_args(argv)

    go_bin = Path(args.go_bin).resolve() if args.go_bin else default_go_bin()

    with tempfile.TemporaryDirectory(prefix="compare-capabilities-") as tmp:
        empty_dir = Path(tmp) / "empty-path"
        empty_dir.mkdir()
        env = stripped_env(empty_dir)
        py = python_snapshot(env)
        go = go_snapshot(go_bin, env)

    errors = compare(py, go)
    if errors:
        for err in errors:
            print(f"compare_capabilities: {err}", file=sys.stderr)
        print(
            f"compare_capabilities FAILED ({len(errors)} issue(s))",
            file=sys.stderr,
        )
        return 1
    print("compare_capabilities OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
