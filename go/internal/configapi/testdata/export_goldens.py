#!/usr/bin/env python3
"""Generate golden JSON for go/internal/{bluegraph,configapi} tests from the Python source.

Usage (from repo root):
    ~/.venvs/neko-test/bin/python go/internal/configapi/testdata/export_goldens.py

Reads gateway/bluegraph.py and gateway/config_api.py (read-only) and writes:
    go/internal/bluegraph/testdata/goldens.json
    go/internal/configapi/testdata/goldens.json
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "gateway"))

import bluegraph  # noqa: E402
import config_api  # noqa: E402

BG_OUT = os.path.join(REPO, "go", "internal", "bluegraph", "testdata", "goldens.json")
CF_OUT = os.path.join(REPO, "go", "internal", "configapi", "testdata", "goldens.json")


def dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write("\n")


def bg_cases():
    cases = []
    for k in ("instant", "accelerate", "hedged", "backoff", "off", "unknown-x"):
        try:
            out = {"ok": True, "graph": bluegraph.preset_graph(k)}
        except Exception as exc:  # pragma: no cover
            out = {"ok": False, "error": str(exc)}
        cases.append({"name": "preset:" + k, "kind": "preset", "key": k, "expect": out})

    graphs = {
        "valid_trigger_action": {
            "nodes": [
                {"id": "t", "type": "trigger", "props": {"classes": ["rate_limit"]}},
                {"id": "a", "type": "action", "props": {"kind": "retry", "wait_ms": 50}},
            ],
            "edges": [{"from": "t:out", "to": "a:in"}],
        },
        "empty_graph": {"nodes": [], "edges": []},
        "missing_trigger": {
            "nodes": [{"id": "a", "type": "action", "props": {"kind": "stop"}}],
            "edges": [],
        },
        "unknown_node_type": {
            "nodes": [{"id": "x", "type": "weird", "props": {}}],
            "edges": [],
        },
        "cycle": {
            "nodes": [
                {"id": "t", "type": "trigger", "props": {}},
                {"id": "c", "type": "condition", "props": {"attempt_gt": 1}},
            ],
            "edges": [
                {"from": "t:out", "to": "c:in"},
                {"from": "c:out", "to": "t:in"},
            ],
        },
        "unknown_class": {
            "nodes": [
                {"id": "t", "type": "trigger", "props": {"classes": ["nope"]}},
                {"id": "a", "type": "action", "props": {"kind": "stop"}},
            ],
            "edges": [{"from": "t:out", "to": "a:in"}],
        },
        "unknown_action": {
            "nodes": [
                {"id": "t", "type": "trigger", "props": {}},
                {"id": "a", "type": "action", "props": {"kind": "explode"}},
            ],
            "edges": [{"from": "t:out", "to": "a:in"}],
        },
        "hedge_budget_modifiers": {
            "nodes": [
                {"id": "t", "type": "trigger", "props": {}},
                {"id": "h", "type": "hedge", "props": {"n": 3, "delay_ms": 250}},
                {"id": "b", "type": "budget", "props": {"max_wall_s": 30, "max_waves": 5}},
            ],
            "edges": [],
        },
        "limits_modifier": {
            "nodes": [
                {"id": "t", "type": "trigger", "props": {}},
                {"id": "l", "type": "limits", "props": {"rpm": 60, "concurrency": 2}},
            ],
            "edges": [],
        },
        "condition_filter": {
            "nodes": [
                {"id": "t", "type": "trigger", "props": {"classes": ["server"]}},
                {"id": "c", "type": "condition", "props": {"attempt_gt": 2}},
                {"id": "a", "type": "action", "props": {"kind": "next_provider"}},
            ],
            "edges": [
                {"from": "t:out", "to": "c:in"},
                {"from": "c:out", "to": "a:in"},
            ],
        },
        "bad_edge_ref": {
            "nodes": [{"id": "t", "type": "trigger", "props": {}}],
            "edges": [{"from": "t:out", "to": "ghost:in"}],
        },
        "dup_node_id": {
            "nodes": [
                {"id": "t", "type": "trigger", "props": {}},
                {"id": "t", "type": "action", "props": {"kind": "stop"}},
            ],
            "edges": [],
        },
    }
    for name, g in graphs.items():
        rec = {"name": "graph:" + name, "kind": "graph", "graph": g}
        clean, err = bluegraph.validate_graph(g)
        rec["validate_error"] = err
        rec["clean"] = clean
        if err is None:
            try:
                out = bluegraph.compile_graph(clean)
                rec["compile"] = {"ok": True, "out": out}
            except Exception as exc:
                rec["compile"] = {"ok": False, "error": str(exc)}
        else:
            rec["compile"] = None
        cases.append(rec)
    return cases


def cf_complete_cases():
    texts = [
        ("empty", "", 0),
        ("open_obj", '{"re', 5),
        ("retry_key", '{"retry": {"', 13),
        ("retry_hedge", '{"retry": {"hedge": {"', 23),
        ("retry_on", '{"retry": {"on": {"rate_limit": [{"', 36),
        ("top_level_preset", '{"preset": "in', 14),
        ("trigger_props", '{"graph": {"nodes": [{"type": "trigger", "props": {"', 53),
        ("node_field", '{"graph": {"nodes": [{"', 24),
        ("limits", '{"limits": {"', 13),
        ("ctx_range", '{"ctx_range": [0, ', 18),
        ("after_doc", '{"retry": {"max": 3}}', 22),
        ("nested_doc", '{"retry": {"hedge": {"n": 2, "delay_ms": 100}}}', 46),
    ]
    out = []
    for name, text, pos in texts:
        out.append({"name": name, "text": text, "pos": pos, "expect": config_api.complete(text, pos)})
    return out


def cf_lint_cases():
    texts = [
        ("valid_empty", "{}"),
        ("valid_retry", '{"retry": {"max": 3, "hedge": {"n": 2, "delay_ms": 100}}}'),
        ("bad_json", '{"retry": '),
        ("unknown_key", '{"retry": {"bogus_key": 1}}'),
        ("bad_hedge_n", '{"retry": {"hedge": {"n": 9}}}'),
        ("bad_hedge_delay", '{"retry": {"hedge": {"n": 2, "delay_ms": -5}}}'),
        ("bad_on_class", '{"retry": {"on": {"nope": [{"kind": "retry"}]}}}'),
        ("bad_action_kind", '{"retry": {"on": {"server": [{"kind": "explode"}]}}}'),
        ("bad_limits", '{"limits": {"rpm": -1}}'),
        ("bad_ctx_range", '{"ctx_range": [5, 2]}'),
        ("graph_ok", '{"graph": {"nodes": [{"id": "t", "type": "trigger", "props": {}}, {"id": "a", "type": "action", "props": {"kind": "stop"}}], "edges": [{"from": "t:out", "to": "a:in"}]}}'),
        ("graph_bad", '{"graph": {"nodes": [], "edges": []}}'),
        ("trailing_garbage", '{} xyz'),
    ]
    out = []
    for name, text in texts:
        out.append({"name": name, "text": text, "expect": config_api.lint(text)})
    return out


def main():
    cf = {
        "schema": config_api.schema_view(),
        "handbooks": [
            {"key": k, "expect": config_api.handbook(k)}
            for k in ("", "retry", "retry.max", "retry.hedge", "retry.hedge.n",
                      "retry.on", "retry.on.rate_limit", "limits", "limits.rpm",
                      "ctx_range", "notify", "notify.events", "notify.webhook",
                      "graph", "graph.nodes", "label", "unknown.x", "retry.nope")
        ],
        "completes": cf_complete_cases(),
        "lints": cf_lint_cases(),
    }
    dump(BG_OUT, {"cases": bg_cases()})
    dump(CF_OUT, cf)
    print("wrote", BG_OUT)
    print("wrote", CF_OUT)


if __name__ == "__main__":
    main()
