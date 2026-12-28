#!/usr/bin/env python3
"""Export golden fixtures from the Python ``net`` implementation for Go tests.

This script only reads the existing Python implementation (``net/store.py`` and,
in later phases, ``net/linkparser.py`` / ``net/configgen.py``) and writes JSON
fixtures under ``go/internal/store/testdata/``. It never touches tracked Python
files.

Usage (run with the project test venv):
    ~/.venvs/neko-test/bin/python tools/export_net_goldens.py
    ~/.venvs/neko-test/bin/python tools/export_net_goldens.py --check

``--check`` regenerates the fixtures in memory and exits non-zero when any file
is missing or differs byte-for-byte. It writes nothing.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from net import store  # noqa: E402


def _dumps(value: Any) -> str:
    """Canonical JSON text used for goldens (sorted keys, UTF-8, indent 2)."""
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _default_config() -> str:
    return _dumps(store.DEFAULT_CONFIG)


def _validate_case(name: str, config: Any) -> dict[str, Any]:
    try:
        store.validate_config(config)
    except store.ConfigError as exc:
        return {"name": name, "config": config, "error": str(exc)}
    return {"name": name, "config": config, "error": None}


def _validate_cases() -> str:
    base = store.DEFAULT_CONFIG

    def cfg(**overrides: Any) -> dict[str, Any]:
        out = copy.deepcopy(base)
        out.update(overrides)
        return out

    cases: list[dict[str, Any]] = []
    cases.append(_validate_case("default_ok", copy.deepcopy(base)))

    cases.append(_validate_case("missing_sections", {}))

    c = cfg()
    c["router"]["listen"] = ""
    cases.append(_validate_case("router_listen_empty", c))

    c = cfg()
    c["router"]["listen"] = "0.0.0.0"
    cases.append(_validate_case("router_listen_nonloopback", c))

    c = cfg()
    c["router"]["port"] = 0
    c["router"]["retry"] = 11
    c["router"]["passthrough_session_header"] = "yes"
    cases.append(_validate_case("router_port_retry_bool", c))

    c = cfg()
    c["bindings"]["direct"] = {"node": ""}
    cases.append(_validate_case("bindings_reserved_direct", c))

    c = cfg()
    c["bindings"]["muse"]["node"] = "direct"
    cases.append(_validate_case("bindings_node_direct", c))

    c = cfg()
    c["bindings"]["muse"]["node"] = "direct|muse"
    cases.append(_validate_case("bindings_chain_direct_not_last", c))

    c = cfg()
    c["bindings"]["muse"]["node"] = "pool:auto||direct"
    cases.append(_validate_case("bindings_chain_empty_segment", c))

    c = cfg()
    c["bindings"]["muse"]["node"] = 123
    cases.append(_validate_case("bindings_node_not_string", c))

    c = cfg()
    c["bindings"]["muse"] = {}
    cases.append(_validate_case("bindings_missing_node", c))

    c = cfg()
    c["bindings"] = []
    cases.append(_validate_case("bindings_not_map", c))

    c = cfg()
    c["models"] = {"gpt-x": {"enabled": "yes", "binding": "nope"}}
    cases.append(_validate_case("models_bad_entry", c))

    c = cfg()
    c["models"] = {"gpt-x": {"enabled": True, "binding": "direct"}}
    cases.append(_validate_case("models_direct_ok", c))

    c = cfg()
    c["models"] = {"muse-1": {"enabled": True, "binding": "muse"}}
    cases.append(_validate_case("models_muse_ok", c))

    c = cfg()
    c["models"] = {"gpt-x": {"binding": "direct"}}
    cases.append(_validate_case("models_missing_enabled", c))

    c = cfg()
    c["nodes"] = [1, {"name": "n"}]
    c["subscriptions"] = [1, "http://example.test/sub"]
    cases.append(_validate_case("nodes_and_subscriptions_bad", c))

    c = cfg()
    c["health"]["probe_interval"] = 0
    c["health"]["pool_size"] = "5"
    c["health"]["ip_ttl"] = 0
    c["health"]["free_tier_rotate_ttl"] = 0
    c["health"]["muse_probe"] = "always"
    cases.append(_validate_case("health_bad", c))

    c = cfg()
    del c["privacy"]["https_only"]
    c["privacy"]["body_variation"] = "x"
    del c["privacy"]["redact_logs"]
    cases.append(_validate_case("privacy_bad", c))

    c = cfg()
    c["logging"]["level"] = "TRACE"
    c["logging"]["file"] = "yes"
    c["logging"]["max_bytes"] = 0
    c["logging"]["backups"] = -1
    cases.append(_validate_case("logging_bad", c))

    c = cfg()
    c["notify"]["enabled"] = 1
    c["notify"]["available_floor"] = 0
    c["notify"]["morgue_min_group"] = 1
    c["notify"]["gate3_failures"] = 0
    c["notify"]["cooldown"] = -1
    c["notify"]["heartbeat_max_age"] = 0
    c["notify"]["morgue_ratio"] = 2.0
    cases.append(_validate_case("notify_bad", c))

    c = cfg()
    del c["notify"]
    cases.append(_validate_case("notify_missing", c))

    c = cfg(custom={"x": 1})
    cases.append(_validate_case("unknown_section_allowed", c))

    c = cfg(api_keys="oops")
    cases.append(_validate_case("api_keys_not_validated", c))

    cases.append(_validate_case("root_not_map", []))

    return _dumps(cases)


def _save_state_cases() -> str:
    states: list[tuple[str, dict[str, Any]]] = [
        (
            "minimal",
            {"msg_seq": 0, "secret": "a" * 64},
        ),
        (
            "full_unicode_nested",
            {
                "msg_seq": 12,
                "secret": "0123456789abcdef" * 4,
                "usage": {"models": {"muse-1": 3}, "bindings": {"muse": 2}},
                "sessions": {
                    "sess-1": {
                        "msg_seq": 12,
                        "note": "中文备注",
                        "tags": ["甲", "乙"],
                        "active": True,
                        "extra": None,
                        "ratio": 0.5,
                    }
                },
                "自定义段": {"键": "值"},
            },
        ),
    ]
    out = []
    for name, state in states:
        out.append(
            {
                "name": name,
                "state": state,
                "expected_text": json.dumps(
                    state, ensure_ascii=False, indent=2, sort_keys=True
                )
                + "\n",
            }
        )
    return _dumps(out)


def _load_state_cases() -> str:
    raw_cases: list[tuple[str, str, list[str]]] = [
        ("empty", "", ["运行时状态文件为空"]),
        ("bad_json", "{not json", ["运行时状态解析失败"]),
        ("root_not_map", "[]", ["运行时状态根必须是映射"]),
        (
            "negative_msg_seq",
            json.dumps({"msg_seq": -1, "secret": "x"}),
            ["state.msg_seq 必须是非负整数（msg_seq 单调递增），实际是 -1"],
        ),
        (
            "float_msg_seq",
            json.dumps({"msg_seq": 1.5, "secret": "x"}),
            ["state.msg_seq 必须是非负整数（msg_seq 单调递增），实际是 1.5"],
        ),
        (
            "bool_msg_seq",
            json.dumps({"msg_seq": True, "secret": "x"}),
            ["state.msg_seq 必须是非负整数（msg_seq 单调递增），实际是 True"],
        ),
    ]
    out = []
    for name, text, error_contains in raw_cases:
        out.append(
            {
                "name": name,
                "text": text,
                "expect_error": True,
                "error_contains": error_contains,
                "expect_state": None,
                "expect_secret_generated": False,
            }
        )

    success_inputs: list[tuple[str, dict[str, Any]]] = [
        ("missing_fields_keeps_secret", {"secret": "abc"}),
        ("missing_secret_generated", {"msg_seq": 3}),
        (
            "missing_usage_and_sessions",
            {"msg_seq": 5, "secret": "keep-me", "extra": {"keep": True}},
        ),
    ]
    for name, state in success_inputs:
        secret_generated = not isinstance(state.get("secret"), str) or not state.get("secret")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(json.dumps(state), encoding="utf-8")
            loaded = store.load_state(path)
        expect_state = copy.deepcopy(loaded)
        if secret_generated:
            expect_state.pop("secret", None)
        out.append(
            {
                "name": name,
                "text": json.dumps(state, ensure_ascii=False),
                "expect_error": False,
                "error_contains": [],
                "expect_state": expect_state,
                "expect_secret_generated": secret_generated,
            }
        )

    return _dumps(out)


def _default_model_entries() -> str:
    out = {
        "muse-alpha": store.default_model_entry("muse-alpha"),
        "gpt-5": store.default_model_entry("gpt-5"),
    }
    return _dumps(out)


# Fixture generators: path (relative to repo root) -> text producer.
# Later phases (P2.1 T2/T3) append linkparser/configgen fixtures here.
GENERATORS: list[tuple[str, Any]] = [
    ("go/internal/store/testdata/default_config.json", _default_config),
    ("go/internal/store/testdata/validate_cases.json", _validate_cases),
    ("go/internal/store/testdata/save_state_cases.json", _save_state_cases),
    ("go/internal/store/testdata/load_state_cases.json", _load_state_cases),
    ("go/internal/store/testdata/default_model_entries.json", _default_model_entries),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify fixtures are up to date without writing anything",
    )
    args = parser.parse_args(argv)

    failures: list[str] = []
    for rel_path, producer in GENERATORS:
        target = ROOT / rel_path
        text = producer()
        if args.check:
            if not target.exists():
                failures.append(f"missing: {rel_path}")
                continue
            current = target.read_text(encoding="utf-8")
            if current != text:
                failures.append(f"out of date: {rel_path}")
            else:
                print(f"ok: {rel_path}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"wrote: {rel_path}")

    if failures:
        for item in failures:
            print(item, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
