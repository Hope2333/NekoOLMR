#!/usr/bin/env python3
"""modelsync.py — enrich gateway/registry.json model metadata from the opencode model catalog.

Fact source: ~/.cache/opencode/models.json (opencode / models.dev catalog).
Shape: {providerId: {id, env, npm, api, name, doc, models: {modelId: {id, name, ...}}}}

Contract (GAP-10 / plan todo 14):
  * ONLY add/update. Never delete or rename any model in registry["models"].
  * v2 registry（有 ``providers`` 键）：online 模型的真源是 provider 子条目覆盖差量；
    enrich 写入子条目（及顶层派生镜像），保证网关重载后仍生效。
  * Never touch non-model top-level keys (default, idle_seconds, port_pool,
    image_models, online_groups, templates) nor per-model boundary fields
    (backend, base_url, key_path, proxy, model_prefix, group, tiers, prefer, upstream_model, id, kind, note).
  * Match order per model id: (1) exact modelId across all providers ->
    (2) canonical_model_id equal -> (3) normalized alias (lowercase, strip -latest / date suffix).
  * On hit write: ctx(=limit.context), ctx_source="models.dev", max_output(=limit.output),
    canonical_model_id, reasoning, tool_call, attachment, modalities, cost.
  * On miss keep original values and write ctx_source="local".
  * Idempotent: running --apply then --dry-run yields changes: 0.

stdlib only. No network.
"""

from __future__ import annotations

import argparse
import copy
import datetime as _dt
import json
import os
import re
import sys
import tempfile

DEFAULT_CATALOG = os.path.expanduser("~/.cache/opencode/models.json")
DEFAULT_REGISTRY = "gateway/registry.json"
EVIDENCE_DIFF = ".omo/evidence/nekorouter-merge/modelsync-diff.json"

# fields we are allowed to write into each model entry (whitelist)
ENRICH_FIELDS = (
    "ctx",
    "ctx_source",
    "max_output",
    "canonical_model_id",
    "reasoning",
    "tool_call",
    "attachment",
    "modalities",
    "cost",
)

_CTX_SOURCE_REMOTE = "models.dev"
_CTX_SOURCE_LOCAL = "local"


# --------------------------------------------------------------------------- #
# catalog access
# --------------------------------------------------------------------------- #
def load_catalog(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _canonical_prefix(entry: dict) -> str | None:
    cid = entry.get("canonical_model_id")
    if isinstance(cid, str) and "/" in cid:
        return cid.split("/", 1)[0]
    return None


def pick_entry(hits: dict) -> tuple[str, dict]:
    """Deterministically choose one catalog entry among {providerId: entry}.

    The upstream/first-party provider is the one that other providers' canonical_model_id
    points at (e.g. many providers list canonical 'google/gemini-3.5-flash' while the
    first-party 'google' provider itself has canonical_model_id=None). We take the modal
    canonical prefix across the hits and prefer that providerId; fall back to providers
    whose canonical carries that prefix, then plain alphabetical.
    """
    if not hits:
        raise ValueError("pick_entry called with no hits")
    if len(hits) == 1:
        return next(iter(hits.items()))

    prefix_counts: dict[str, int] = {}
    for entry in hits.values():
        pfx = _canonical_prefix(entry)
        if pfx:
            prefix_counts[pfx] = prefix_counts.get(pfx, 0) + 1
    if not prefix_counts:
        return min(hits.items(), key=lambda kv: kv[0])

    target = sorted(prefix_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]

    own = [(pid, e) for pid, e in hits.items() if pid == target]
    if own:
        return min(own, key=lambda kv: kv[0])
    ref = [(pid, e) for pid, e in hits.items() if _canonical_prefix(e) == target]
    if ref:
        return min(ref, key=lambda kv: kv[0])
    return min(hits.items(), key=lambda kv: kv[0])


def build_indexes(catalog: dict) -> dict:
    """Index the catalog by exact modelId and by canonical_model_id."""
    exact: dict[str, dict[str, dict]] = {}
    canonical: dict[str, dict[str, dict]] = {}
    for pid, prov in catalog.items():
        models = prov.get("models") or {}
        for mid, entry in models.items():
            if not isinstance(entry, dict):
                continue
            exact.setdefault(mid, {})[pid] = entry
            cid = entry.get("canonical_model_id")
            if isinstance(cid, str) and cid:
                canonical.setdefault(cid, {})[pid] = entry
    return {"exact": exact, "canonical": canonical}


_DATE_SUFFIX = re.compile(r"-\d{6,8}$")  # e.g. -1017, -20250617


def normalize(mid: str) -> str:
    """Lowercase; strip a trailing -latest and trailing date suffixes."""
    s = mid.strip().lower()
    if s.endswith("-latest"):
        s = s[: -len("-latest")]
    s = _DATE_SUFFIX.sub("", s)
    return s


def match_model(model_id: str, indexes: dict) -> tuple[str | None, dict]:
    """Return (step, hits) where step in {exact, canonical, alias} or (None, {}) on miss."""
    exact = indexes["exact"]
    canonical = indexes["canonical"]

    # (1) exact modelId across all providers
    if model_id in exact and exact[model_id]:
        return "exact", exact[model_id]

    # (2) canonical_model_id equal — match on the model portion after the slash too,
    #     so registry key 'kimi-k3' matches canonical 'moonshotai/kimi-k3'.
    direct = canonical.get(model_id)
    if direct:
        return "canonical", direct
    tail_hits = {
        pid: e
        for cid, hits in canonical.items()
        if cid.split("/", 1)[-1] == model_id
        for pid, e in hits.items()
    }
    if tail_hits:
        return "canonical", tail_hits

    # (3) normalized alias
    norm = normalize(model_id)
    if norm != model_id:
        if norm in exact and exact[norm]:
            return "alias", exact[norm]
        tail_norm = {
            pid: e
            for cid, hits in canonical.items()
            if normalize(cid.split("/", 1)[-1]) == norm
            for pid, e in hits.items()
        }
        if tail_norm:
            return "alias", tail_norm

    return None, {}


def entry_to_fields(entry: dict) -> dict:
    """Extract the whitelisted enrichment fields from a catalog entry."""
    limit = entry.get("limit") or {}
    out: dict = {}
    ctx = limit.get("context")
    if ctx is not None:
        out["ctx"] = ctx
    out["ctx_source"] = _CTX_SOURCE_REMOTE
    mo = limit.get("output")
    if mo is not None:
        out["max_output"] = mo
    for src, dst in (
        ("canonical_model_id", "canonical_model_id"),
        ("reasoning", "reasoning"),
        ("tool_call", "tool_call"),
        ("attachment", "attachment"),
        ("modalities", "modalities"),
        ("cost", "cost"),
    ):
        if src in entry:
            out[dst] = entry.get(src)
    return out


def compute_target(model_id: str, current: dict, indexes: dict) -> tuple[dict, dict]:
    """Compute the target field values for one registry model.

    Returns (target_fields, info). target_fields is a dict of ONLY the fields to set.
    info describes the match (step, provider) for the diff.
    """
    step, hits = match_model(model_id, indexes)
    if step is None:
        # miss: keep original values, mark ctx_source local
        target = {"ctx_source": _CTX_SOURCE_LOCAL}
        return target, {"matched": False, "step": None, "provider": None}

    pid, entry = pick_entry(hits)
    target = entry_to_fields(entry)
    # a hit must always carry the models.dev source
    target["ctx_source"] = _CTX_SOURCE_REMOTE
    return target, {"matched": True, "step": step, "provider": pid}


# --------------------------------------------------------------------------- #
# sync engine
# --------------------------------------------------------------------------- #
_V2_META_KEYS = ("id", "models", "enabled", "provider_group")


def _is_v2(registry: dict) -> bool:
    return isinstance(registry.get("providers"), dict)


def effective_models(registry: dict) -> dict:
    """Return the model view the gateway would see after ``_rebuild_mirror()``.

    v1（无 ``providers``）直接返回顶层 ``models``。v2 下顶层 ``models`` 只是派生镜像：
    非 online 条目留在顶层，online 条目由启用的 provider 基座 + 子条目覆盖合并而来。
    """
    models = registry.get("models") or {}
    if not _is_v2(registry):
        return models
    out: dict = {}
    for name, cfg in models.items():
        if str((cfg or {}).get("backend") or "").lower() != "online":
            out[name] = cfg
    for provider in (registry.get("providers") or {}).values():
        if not isinstance(provider, dict):
            continue
        if not bool(provider.get("enabled", True)):
            continue
        base = {
            k: v for k, v in provider.items()
            if k not in _V2_META_KEYS and v is not None
        }
        for child, override in (provider.get("models") or {}).items():
            merged = dict(base)
            merged.update(override or {})
            out[child] = merged
    return out


def _find_child_override(registry: dict, model_id: str) -> dict | None:
    """v2 下找到包含 model_id 的 provider 子条目 dict（可原地修改）。"""
    for provider in (registry.get("providers") or {}).values():
        if not isinstance(provider, dict):
            continue
        children = provider.get("models") or {}
        if model_id in children and isinstance(children[model_id], dict):
            return children[model_id]
    return None


def build_diff(registry: dict, indexes: dict) -> dict:
    """Compute per-model diff without mutating registry. Returns the diff document."""
    models = effective_models(registry)
    per_model = []
    changes = 0
    enriched = 0

    for model_id, current in models.items():
        if not isinstance(current, dict):
            continue
        target, info = compute_target(model_id, current, indexes)
        changed_fields = {}
        for field, new_val in target.items():
            old_val = current.get(field)
            if old_val != new_val:
                changed_fields[field] = {"old": old_val, "new": new_val}
        if info["matched"]:
            enriched += 1
        if changed_fields:
            changes += 1
        per_model.append(
            {
                "model": model_id,
                "matched": info["matched"],
                "step": info["step"],
                "provider": info["provider"],
                "ctx_source": target.get("ctx_source"),
                "ctx_old": current.get("ctx"),
                "ctx_new": target.get("ctx", current.get("ctx")),
                "changed_fields": changed_fields,
            }
        )

    return {
        "changes": changes,
        "enriched": enriched,
        "total_models": len(models),
        "models": per_model,
    }


def apply_diff(registry: dict, diff: dict) -> dict:
    """Return a deep-copied registry with the diff applied (add/update only).

    v2 下 online 模型的 source of truth 是 provider 子条目覆盖差量：改动同时写入
    顶层镜像（使其与文件一致）与包含该模型的 provider 子条目，保证网关
    ``_rebuild_mirror()`` 重载后 enrich 仍然生效。非 online 模型只在顶层。
    """
    new_reg = copy.deepcopy(registry)
    v2 = _is_v2(new_reg)
    models = new_reg.get("models") or {}
    for entry in diff["models"]:
        model_id = entry["model"]
        changes = entry["changed_fields"]
        if not changes:
            continue
        current = models.get(model_id)
        if isinstance(current, dict):
            for field, ch in changes.items():
                current[field] = ch["new"]
        if v2:
            override = _find_child_override(new_reg, model_id)
            if override is not None:
                for field, ch in changes.items():
                    override[field] = ch["new"]
    return new_reg


def _atomic_write(path: str, writer) -> None:
    """同目录 temp + fsync + ``os.replace``；崩溃不破坏既有文件，读者看不到半截。

    ``writer(fh)`` 负责把内容写进临时文件句柄。Mirrors net/store.py's
    ``_atomic_write`` pattern.
    """
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=directory, prefix=f".{os.path.basename(path)}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            writer(fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_text_atomic(path: str, text: str) -> None:
    """原子写文本（备份文件等），失败不留下半截备份。"""
    _atomic_write(path, lambda fh: fh.write(text))


def write_json(path: str, data: dict) -> None:
    """原子写 JSON（同目录 temp + ``os.replace``）。"""
    def _dump(fh) -> None:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    _atomic_write(path, _dump)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Enrich registry.json from opencode catalog.")
    ap.add_argument("--catalog", default=DEFAULT_CATALOG)
    ap.add_argument("--registry", default=DEFAULT_REGISTRY)
    ap.add_argument("--dry-run", action="store_true", help="print diff + write evidence, no writes")
    ap.add_argument("--apply", action="store_true", help="backup then write enriched registry")
    args = ap.parse_args(argv)

    if not args.dry_run and not args.apply:
        ap.error("one of --dry-run / --apply is required")

    try:
        catalog = load_catalog(args.catalog)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"modelsync: cannot read catalog {args.catalog}: {exc}", file=sys.stderr)
        return 1
    try:
        with open(args.registry, "r", encoding="utf-8") as fh:
            registry = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"modelsync: cannot read registry {args.registry}: {exc}", file=sys.stderr)
        return 1

    indexes = build_indexes(catalog)
    diff = build_diff(registry, indexes)

    # per-model diff to stdout
    for entry in diff["models"]:
        mark = "ENRICH" if entry["matched"] else "local "
        step = entry["step"] or "-"
        changed = ",".join(sorted(entry["changed_fields"].keys())) or "(no change)"
        print(f"[{mark}] {entry['model']:<28} step={step:<9} provider={entry['provider'] or '-':<14} {changed}")

    print(
        f"\nsummary: total_models={diff['total_models']} "
        f"enriched={diff['enriched']} changes={diff['changes']}"
    )

    if args.dry_run:
        write_json(EVIDENCE_DIFF, diff)
        print(f"dry-run: wrote diff -> {EVIDENCE_DIFF}")
        return 0

    # --apply
    ts = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = f"{args.registry}.bak-{ts}"
    with open(args.registry, "r", encoding="utf-8") as fh:
        original_text = fh.read()
    write_text_atomic(backup_path, original_text)
    print(f"apply: backup -> {backup_path}")

    new_registry = apply_diff(registry, diff)
    write_json(args.registry, new_registry)
    print(f"apply: wrote {args.registry} (changes={diff['changes']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
