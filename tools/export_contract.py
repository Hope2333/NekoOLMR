#!/usr/bin/env python3
"""contract-export P0.2：离线契约 fixtures 导出器 + 轻量 schema 校验。

纯离线（不联网）：用 stdlib + fastapi TestClient 在**隔离环境**里调用网关真实
handler（临时 HOME / 临时 registry 副本 / 禁网 / stub 掉探活与 GPU 探测），
把载荷写成 `contracts/fixtures/*.json` 与 `manifest.json`。

用法：
  ~/.venvs/neko-test/bin/python tools/export_contract.py --out contracts/fixtures
  ~/.venvs/neko-test/bin/python tools/export_contract.py --check
  ~/.venvs/neko-test/bin/python tools/export_contract.py --out /tmp/x --no-normalize-ts

约定：
  - 生产 `gateway/registry.json`（及 `gateway/model_costs.json`）运行前后 sha256
    必须不变；导出器只读它们，导入网关后把 REG/MODELS/REG_PATH/BACKENDS 换到临时副本。
  - `--normalize-ts`（默认开）：时间戳/耗时字段统一置换为 0（数值）或 "T"（字符串），
    保证两次运行逐字节一致。
  - `--check`：重新生成到临时目录，与目标目录逐字节比较，漂移则 exit 1。
  - 内置 `validate(schema, value)`：type/required/properties/items/enum/anyOf/
    additionalProperties 递归校验；每个 schema 至少被一个 fixture 校验通过。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import warnings
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = ROOT / "contracts" / "fixtures"
SCHEMAS_DIR = ROOT / "contracts" / "schemas"
ROUTES_PATH = ROOT / "contracts" / "routes.json"
PROD_REGISTRY = ROOT / "gateway" / "registry.json"
PROD_MODEL_COSTS = ROOT / "gateway" / "model_costs.json"

# 固定时间锚点（UTC 秒），让导出的载荷与运行时刻无关。
FIXED_SINCE = 1768348800.0   # 2026-01-14T00:00:00Z
FIXED_UNTIL = 1768521600.0   # 2026-01-16T00:00:00Z
FIXED_TS = 1768435200.0      # 2026-01-15T00:00:00Z（周四）
FIXED_HOLIDAY_TS = 1767232800.0  # 2026-01-01T02:00:00Z = 北京时间 10:00（元旦，deepseek-flash 空闲档）

# 注入 METRICS 的确定性样本行（模型不带 time_tiers，金额不随运行时刻变化）。
METRICS_SAMPLE_ROWS: list[dict[str, Any]] = [
    {
        "ts": FIXED_TS, "status": 200, "ms": 123.4,
        "model": "sensenova-6.9-flash", "backend": "sensenova-6.9-flash",
        "tokens_in": 1000, "tokens_out": 500, "tokens_prompt": 1000,
        "tokens_cached": 200, "tokens_cache_write": 0, "tokens_reasoning": 0,
        "online": True,
    },
    {
        "ts": FIXED_TS + 60.0, "status": 429, "ms": 45.6,
        "model": "sensenova-6.9-flash", "backend": "sensenova-6.9-flash",
        "tokens_in": 0, "tokens_out": 0, "tokens_prompt": 0,
        "tokens_cached": 0, "tokens_cache_write": 0, "tokens_reasoning": 0,
        "online": True,
    },
]

# 时间戳 / 耗时字段名：数值 → 0，字符串 → "T"（--normalize-ts）。
_TS_KEYS = frozenset({
    "ts", "since", "until", "start", "end", "fetched_at", "upstream_updated_at",
    "updated_at", "last", "last_ts", "last_call_age", "last_seen", "last_fail",
    "uptime_seconds", "age_seconds", "idle_seconds", "cooldown_seconds",
    "ms", "avg_ms", "p50_ms", "p95_ms", "max_ms", "p99_ms", "latency_ms",
    "total_ms", "duration_ms", "started_at", "ended_at", "at", "at_ts",
    "auto_at", "created_at", "last_used_at", "now",
})
_ISO_DT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
_MONTH_LABEL_RE = re.compile(r"^\d{4}-\d{2}$")
_SENSITIVE_RE = re.compile(r"api_key|sk-[A-Za-z0-9]|bearer", re.IGNORECASE)
_RETRY_COUNTER_KEYS = (
    "retries", "hedge_wins", "hedge_waves", "cooldown_disabled", "exhausted",
    "local_limited", "budget_exhausted", "degenerate", "key_rotated", "transport",
)


# --------------------------------------------------------------------------- #
# 轻量 JSON Schema 校验器（draft 2020-12 子集）
# --------------------------------------------------------------------------- #
def _type_ok(expected: str, value: Any) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def _validate_node(schema: dict[str, Any], value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(schema, dict):
        return
    if "anyOf" in schema:
        branches = schema.get("anyOf") or []
        branch_errors: list[list[str]] = []
        for sub in branches:
            sub_errors: list[str] = []
            _validate_node(sub, value, path, sub_errors)
            if not sub_errors:
                break
            branch_errors.append(sub_errors)
        else:
            errors.append(
                f"{path}: anyOf 无匹配分支（{len(branches)} 个分支均失败；"
                f"首个分支错误：{branch_errors[0][0] if branch_errors else '无'}）"
            )
            return
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} 不在 enum {schema['enum']!r}")
    expected = schema.get("type")
    if isinstance(expected, list):
        if not any(_type_ok(t, value) for t in expected):
            errors.append(f"{path}: 期望类型 {expected!r}，实际 {type(value).__name__}")
            return
    elif isinstance(expected, str) and not _type_ok(expected, value):
        errors.append(f"{path}: 期望类型 {expected}，实际 {type(value).__name__}（值 {value!r:.80}）")
        return
    if isinstance(value, dict):
        for req in schema.get("required") or []:
            if req not in value:
                errors.append(f"{path}: 缺少必需键 {req!r}")
        props = schema.get("properties") or {}
        for key, sub in props.items():
            if key in value:
                _validate_node(sub, value[key], f"{path}.{key}", errors)
        extra_schema = schema.get("additionalProperties")
        if isinstance(extra_schema, dict):
            for key, val in value.items():
                if key not in props:
                    _validate_node(extra_schema, val, f"{path}.{key}", errors)
    elif isinstance(value, list):
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(value):
                _validate_node(item_schema, item, f"{path}[{idx}]", errors)


def validate(schema: dict[str, Any], value: Any) -> list[str]:
    """校验 value 是否符合 schema，返回错误列表（空 = 通过）。"""
    errors: list[str] = []
    _validate_node(schema, value, "$", errors)
    return errors


def load_schemas() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for path in sorted(SCHEMAS_DIR.glob("*.schema.json")):
        out[path.name] = json.loads(path.read_text(encoding="utf-8"))
    return out


def validate_fixtures(
    fixtures: dict[str, Any],
    registry_copy: dict[str, Any],
    schemas: dict[str, dict[str, Any]],
) -> list[str]:
    """按 contracts/schemas/README.md 映射校验每个 fixture；每个 schema 至少校验一次。"""
    errors: list[str] = []
    covered: set[str] = set()

    def check(schema_name: str, value: Any, label: str) -> None:
        schema = schemas.get(schema_name)
        if schema is None:
            errors.append(f"{label}: 缺少 schema 文件 {schema_name}")
            return
        covered.add(schema_name)
        for err in validate(schema, value):
            errors.append(f"{label} [{schema_name}]: {err}")

    def each_item(schema_name: str, fixture_name: str, key: str | None = None) -> None:
        value = fixtures[fixture_name]
        items = value.get(key) if key else value
        if not isinstance(items, list) or not items:
            errors.append(f"{fixture_name}: 应为非空数组（{key or '顶层'}）")
            return
        for idx, item in enumerate(items):
            check(schema_name, item, f"{fixture_name}[{idx}]")

    # 直接映射（README 表）
    check("error.schema.json", fixtures["error_not_found.json"], "error_not_found.json")
    check("model-card.schema.json", fixtures["model-card.deepseek-flash.json"],
          "model-card.deepseek-flash.json")
    each_item("model-card.schema.json", "v1_models.json", "data")
    each_item("model-card.schema.json", "ui_models.json")
    check("registry.schema.json", registry_copy, "registry(临时副本)")
    check("costing.schema.json", fixtures["costing_estimate.json"], "costing_estimate.json")
    check("costing.schema.json", fixtures["costing_aggregate.json"], "costing_aggregate.json")
    check("metrics.schema.json", fixtures["ui_metrics.json"], "ui_metrics.json")
    check("analysis.schema.json", fixtures["ui_analysis.json"], "ui_analysis.json")
    check("overview.schema.json", fixtures["ui_overview.json"], "ui_overview.json")
    check("billing.schema.json", fixtures["ui_billing.json"], "ui_billing.json")
    check("settlement.schema.json", fixtures["ui_settlement.json"], "ui_settlement.json")
    check("net-status.schema.json", fixtures["api_net_status.json"], "api_net_status.json")

    missing = sorted(set(schemas) - covered)
    for name in missing:
        errors.append(f"schema {name} 未被任何 fixture 校验覆盖")
    return errors


# --------------------------------------------------------------------------- #
# 时间戳归一化 / 敏感串自检
# --------------------------------------------------------------------------- #
def normalize_value(value: Any, key: str | None = None) -> Any:
    """把时间戳/耗时字段置换为固定占位（数值 → 0，字符串 → "T"）。"""
    if key in _TS_KEYS and value is not None:
        if isinstance(value, str):
            return "T"
        return 0
    if key == "label" and isinstance(value, str) and _MONTH_LABEL_RE.match(value):
        return "T"
    if isinstance(value, str) and _ISO_DT_RE.match(value):
        return "T"
    if isinstance(value, dict):
        return {k: normalize_value(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [normalize_value(v, None) for v in value]
    return value


def find_sensitive(fixtures: dict[str, Any]) -> list[str]:
    hits: list[str] = []
    for name, value in fixtures.items():
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
        for match in _SENSITIVE_RE.finditer(text):
            hits.append(f"{name}: {match.group(0)!r}")
    return hits


# --------------------------------------------------------------------------- #
# 隔离环境：导入网关 + 临时 registry 副本 + stub 掉外呼
# --------------------------------------------------------------------------- #
class _NetStub:
    available = False

    def status(self) -> dict[str, Any]:
        return {"pid": None}


class GatewayIsolation:
    """with 块内：env 指向临时目录、gw.REG/MODELS/BACKENDS 换到临时副本、stub 外呼。"""

    _ENV_KEYS = (
        "HOME", "NEKO_NET_DISABLED", "GATEWAY_REGISTRY", "NEKO_MODEL_COSTS_PATH",
        "GATEWAY_METRICS_STATE", "GATEWAY_TELEMETRY_DIR", "NEKO_FX_STATE",
        "NEKO_LOG_LEVEL", "NEKO_PVL_HEALTH",
    )
    _ATTRS = (
        "REG_PATH", "_ORIG_REG_PATH", "REG", "MODELS", "BACKENDS",
        "METRICS", "METRICS_ROLLUP", "RETRY_STATS", "SESSION_SEEN",
        "SESSION_AFFINITY", "MODEL_BACKEND_404", "T1_HISTORY", "ONLINE_PROBE",
        "GPU_CACHE", "netlayer",
    )
    _FUNCS = ("_probe_all", "_gpu_snapshot", "_plugin_model_entries", "_fx_snapshot")

    def __enter__(self) -> "GatewayIsolation":
        self.tmp = Path(tempfile.mkdtemp(prefix="olmr-contract-"))
        (self.tmp / "home").mkdir()
        (self.tmp / "state").mkdir()
        reg_copy = self.tmp / "registry.json"
        costs_copy = self.tmp / "model_costs.json"
        shutil.copy2(PROD_REGISTRY, reg_copy)
        shutil.copy2(PROD_MODEL_COSTS, costs_copy)
        self.registry_data = json.loads(reg_copy.read_text(encoding="utf-8"))

        self._old_env = {k: os.environ.get(k) for k in self._ENV_KEYS}
        os.environ.update({
            "HOME": str(self.tmp / "home"),
            "NEKO_NET_DISABLED": "1",
            "GATEWAY_REGISTRY": str(reg_copy),
            "NEKO_MODEL_COSTS_PATH": str(costs_copy),
            "GATEWAY_METRICS_STATE": str(self.tmp / "state" / "metrics.json"),
            "GATEWAY_TELEMETRY_DIR": str(self.tmp / "state" / "telemetry"),
            "NEKO_FX_STATE": str(self.tmp / "state" / "fx.json"),
            "NEKO_LOG_LEVEL": "ERROR",
            "NEKO_PVL_HEALTH": "http://127.0.0.1:1/health",
        })
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))

        import gateway.gateway as gw  # noqa: E402  （在隔离 env 之后导入）

        self.gw = gw
        self._saved = {name: getattr(gw, name) for name in self._ATTRS}
        self._saved_funcs = {name: getattr(gw, name) for name in self._FUNCS}
        self._saved_cache = dict(gw._OVERVIEW_CACHE)
        self._saved_fx = dict(gw._FX_CACHE)

        reg = gw._registry_load(str(reg_copy))
        gw.REG_PATH = str(reg_copy)
        gw._ORIG_REG_PATH = str(reg_copy)
        gw.REG = reg
        gw.MODELS = reg.models()
        gw.BACKENDS = {name: gw.Backend(name, cfg) for name, cfg in gw.MODELS.items()}

        # 替换容器而不是原地 clear：__exit__ 可原样还原原对象。
        gw.METRICS = []
        gw.METRICS_ROLLUP = {}
        gw.RETRY_STATS = {k: 0 for k in _RETRY_COUNTER_KEYS}
        gw.RETRY_STATS["by_class"] = {}
        gw.SESSION_SEEN = {}
        gw.SESSION_AFFINITY = {}
        gw.MODEL_BACKEND_404 = {}
        gw.T1_HISTORY = type(gw.T1_HISTORY)()
        gw.ONLINE_PROBE = {}
        gw.GPU_CACHE = {}
        gw._OVERVIEW_CACHE = {"ts": -1e9, "key": None, "value": None}
        gw._FX_CACHE = {"data": None, "loaded": True, "error": None, "auto_at": 0.0}
        gw.netlayer = _NetStub()

        async def _no_probes() -> dict[str, Any]:
            return {}

        fx_rates = {"CNY": 7.2, "EUR": 0.92, "JPY": 150.0, "HKD": 7.8, "GBP": 0.79}

        def _fx_stub(force: bool = False) -> dict[str, Any]:
            return {
                "provider": "custom",
                "fetched_at": time.time(),
                "upstream_updated_at": FIXED_TS,
                "rates": dict(fx_rates),
            }

        gw._probe_all = _no_probes
        gw._gpu_snapshot = lambda: {"available": False, "error": None}
        gw._plugin_model_entries = lambda: []
        gw._fx_snapshot = _fx_stub
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        gw = self.gw
        for name, fn in self._saved_funcs.items():
            setattr(gw, name, fn)
        for name, value in self._saved.items():
            setattr(gw, name, value)
        gw._OVERVIEW_CACHE = self._saved_cache
        gw._FX_CACHE = self._saved_fx
        for key, old in self._old_env.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
        shutil.rmtree(self.tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 载荷采集
# --------------------------------------------------------------------------- #
def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _json_text(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"


def _collect_payloads(iso: GatewayIsolation) -> tuple[dict[str, Any], dict[str, Any]]:
    gw = iso.gw
    from fastapi.testclient import TestClient

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        client = TestClient(
            gw.app,
            base_url="http://127.0.0.1:8100",
            client=("127.0.0.1", 50000),
        )

    def get_json(path: str) -> Any:
        resp = client.get(path)
        if resp.status_code != 200:
            raise RuntimeError(f"GET {path} -> {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    fixtures: dict[str, Any] = {}

    # 1) 端点 fixture（空 METRICS 的稳定态）
    overview = get_json("/api/ui/overview")
    fixtures["ui_overview.json"] = overview
    fixtures["ui_models.json"] = overview["models"]

    v1_models = get_json("/v1/models")
    fixtures["v1_models.json"] = v1_models
    card = next((m for m in v1_models.get("data", []) if m.get("id") == "deepseek-flash"), None)
    if card is None:
        card = gw.model_card("deepseek-flash")
    fixtures["model-card.deepseek-flash.json"] = card

    fixtures["ui_providers.json"] = get_json("/api/ui/providers")
    fixtures["ui_billing.json"] = get_json("/api/ui/billing")
    fixtures["ui_settlement.json"] = get_json("/api/ui/settlement")

    # 2) 注入确定性样本行 → metrics / analysis
    gw.METRICS = [dict(row) for row in METRICS_SAMPLE_ROWS]
    gw.METRICS_ROLLUP = {}
    fixtures["ui_metrics.json"] = get_json(
        f"/api/ui/metrics?since={int(FIXED_SINCE)}&until={int(FIXED_UNTIL)}&bucket=3600"
    )
    fixtures["ui_analysis.json"] = get_json(
        f"/api/ui/analysis?dim=model&window=3600&since={int(FIXED_SINCE)}&until={int(FIXED_UNTIL)}"
    )
    gw.METRICS = []
    gw.METRICS_ROLLUP = {}

    # 3) 网络层降级态
    fixtures["api_net_status.json"] = get_json("/api/net/status")

    # 4) 错误体（真实构造函数输出：未知模型 404）
    fixtures["error_not_found.json"] = gw.error_payload(
        "openai", "model not found: no-such-model", 404
    )

    # 5) 离线纯函数 fixture
    rates = dict(gw._billing_cfg().get("rates") or {})
    fixtures["costing_estimate.json"] = gw._costing.estimate(
        gw.MODELS, "deepseek-flash",
        prompt_tokens=1_000_000, output_tokens=500_000, cached_tokens=200_000,
        cache_write_tokens=0, reasoning_tokens=0,
        at_ts=FIXED_HOLIDAY_TS, rates=rates,
    )
    fixtures["costing_aggregate.json"] = gw._costing.aggregate(
        gw.MODELS,
        [
            {"model": "deepseek-flash", "ts": FIXED_HOLIDAY_TS,
             "tokens_prompt": 1_000_000, "tokens_out": 500_000, "tokens_cached": 200_000},
            {"model": "gemini-2.5-flash", "ts": FIXED_TS,
             "tokens_prompt": 100_000, "tokens_out": 50_000},
        ],
        rates=rates,
    )

    import tools.check_contract as cc  # noqa: E402
    import tools.replay_diff as rd  # noqa: E402
    from gateway import token_count as tc  # noqa: E402

    report, _errs = cc.check()
    fixtures["bluegraph_compile_graph.json"] = {
        "frozen_at": report["frozen_at"],
        "current_schema_version": report["current_schema_version"],
        "preset": "accelerate",
        "compiled": report["presets_checked"].get("accelerate"),
        "presets_checked": sorted(report["presets_checked"]),
        "errors": report["errors"],
        "ok": report["ok"],
    }
    fixtures["replay_golden.json"] = rd.build_golden()

    tc_samples = [
        {"text": "hello world", "count": tc.count_text("hello world")},
        {"text": "模型上下文协议契约测试", "count": tc.count_text("模型上下文协议契约测试")},
        {"text": "你好", "count": tc.count_messages_tokens([{"role": "user", "content": "你好"}])},
    ]
    available = bool(tc.available())
    fixtures["token_count.json"] = {
        "available": available,
        "tokenizer": "deepseek_v4",
        "samples": tc_samples,
        "note": (
            "tokenizers 库不可用（neko-test venv）：仅记录可用性标记，count 为 null；"
            "在装了 tokenizers 的 venv（如 oxr）可真实计数。"
            if not available else "tokenizers 库可用：count 为真实 token 数。"
        ),
    }

    return fixtures, iso.registry_data


# --------------------------------------------------------------------------- #
# 生成 / 写出 / 比较
# --------------------------------------------------------------------------- #
def generate(out_dir: Path, normalize_ts: bool = True) -> list[str]:
    """生成全部 fixtures + manifest 到 out_dir；返回校验错误列表。"""
    prod_before = _sha256(PROD_REGISTRY)
    costs_before = _sha256(PROD_MODEL_COSTS)

    routes = json.loads(ROUTES_PATH.read_text(encoding="utf-8"))
    route_count = int(routes["count"])

    with GatewayIsolation() as iso:
        raw, registry_copy = _collect_payloads(iso)

    fixtures = {
        name: (normalize_value(value) if normalize_ts else value)
        for name, value in raw.items()
    }
    schemas = load_schemas()
    errors = validate_fixtures(fixtures, registry_copy, schemas)
    errors.extend(f"敏感串命中 {hit}" for hit in find_sensitive(fixtures))

    if _sha256(PROD_REGISTRY) != prod_before:
        errors.append("生产 gateway/registry.json sha256 在导出过程中发生变化！")
    if _sha256(PROD_MODEL_COSTS) != costs_before:
        errors.append("生产 gateway/model_costs.json sha256 在导出过程中发生变化！")
    if errors:
        return errors

    out_dir.mkdir(parents=True, exist_ok=True)
    # 清理目录内旧的 fixture（仅删本导出器管理的 *.json，不碰其他文件）
    wanted = set(fixtures) | {"manifest.json"}
    for stale in out_dir.glob("*.json"):
        if stale.name not in wanted:
            stale.unlink()
    manifest_files: dict[str, str] = {}
    for name in sorted(fixtures):
        text = _json_text(fixtures[name])
        path = out_dir / name
        path.write_text(text, encoding="utf-8")
        manifest_files[name] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    manifest = {
        "files": manifest_files,
        "schema_count": len(schemas),
        "route_count": route_count,
    }
    (out_dir / "manifest.json").write_text(_json_text(manifest), encoding="utf-8")
    return []


def check_against(target: Path, normalize_ts: bool = True) -> list[str]:
    """重新生成到临时目录，与 target 逐字节比较；返回差异列表。"""
    tmp = Path(tempfile.mkdtemp(prefix="olmr-contract-check-"))
    try:
        errors = generate(tmp, normalize_ts=normalize_ts)
        if errors:
            return errors
        diffs: list[str] = []
        fresh = {p.name: p for p in tmp.glob("*.json")}
        existing = {p.name: p for p in target.glob("*.json")} if target.exists() else {}
        for name in sorted(set(fresh) | set(existing)):
            if name not in existing:
                diffs.append(f"缺少文件：{target / name}")
            elif name not in fresh:
                diffs.append(f"多余文件：{target / name}")
            elif fresh[name].read_bytes() != existing[name].read_bytes():
                diffs.append(f"内容漂移：{target / name}")
        return diffs
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="离线契约 fixtures 导出器（不联网）")
    parser.add_argument("--out", default=str(FIXTURES_DIR), help="fixtures 输出目录")
    parser.add_argument("--check", action="store_true", help="重新生成到临时目录并与目标目录逐字节比较")
    parser.add_argument(
        "--normalize-ts",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="时间戳/耗时字段置换为固定占位（默认开；--no-normalize-ts 关闭）",
    )
    args = parser.parse_args(argv)
    target = Path(args.out)

    if args.check:
        diffs = check_against(target, normalize_ts=args.normalize_ts)
        if diffs:
            for diff in diffs:
                print(f"[check] {diff}", file=sys.stderr)
            print(f"[check] 漂移 {len(diffs)} 项：{target}", file=sys.stderr)
            return 1
        print(f"[check] OK：{target} 与重新生成结果逐字节一致")
        return 0

    errors = generate(target, normalize_ts=args.normalize_ts)
    if errors:
        for err in errors:
            print(f"[error] {err}", file=sys.stderr)
        print(f"[error] 校验失败 {len(errors)} 项", file=sys.stderr)
        return 1
    count = len(list(target.glob("*.json")))
    print(f"wrote {count} files -> {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
