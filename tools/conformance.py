#!/usr/bin/env python3
"""conformance-harness P0.2：语言无关黑盒契约运行器（T1：--base 模式 + 只读探针组）。

纯 stdlib（http.client / json / argparse / importlib.util），不引入第三方依赖；
schema 校验器复用 `tools/export_contract.py` 的 `validate()` / `load_schemas()`
（importlib 按路径加载，不复制校验器）。

用法：
  python3 tools/conformance.py --base http://127.0.0.1:8100
  python3 tools/conformance.py --base http://127.0.0.1:8100 --only health,v1_models
  python3 tools/conformance.py --base http://127.0.0.1:8100 --json-out /tmp/conf-base.json
  python3 tools/conformance.py --base URL --timeout 10

约定：
  - 每个探针一行 `PASS id` / `FAIL id (原因...)`，末尾 `SUMMARY total=N passed=N failed=N`。
  - 退出码：0 = 全部通过；1 = 有探针失败；2 = 用法/清单错误（probes.json 非法等）。
  - `--impl python` / `--cmd TEMPLATE` 在 Todo 2 实装，本版只接受 `--base`。
"""
from __future__ import annotations

import argparse
import http.client
import importlib.util
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
PROBES_PATH = ROOT / "contracts" / "conformance" / "probes.json"
EXPORT_CONTRACT_PATH = ROOT / "tools" / "export_contract.py"

# T1 已实现的 expect 检查键；其余（etag/gzip/sse）留给 Todo 2 的故障注入/头语义探针。
SUPPORTED_EXPECT = frozenset({"status", "schema", "schema_items", "keys", "fields", "object"})
# 这些 expect 键意味着响应体不是 JSON，跳过隐含的 json 检查。
NON_JSON_EXPECT = frozenset({"sse", "gzip"})


# --------------------------------------------------------------------------- #
# 复用 export_contract 的单源校验器
# --------------------------------------------------------------------------- #
def _load_contract_module() -> Any:
    spec = importlib.util.spec_from_file_location("neko_export_contract", EXPORT_CONTRACT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载校验器模块：{EXPORT_CONTRACT_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _schema_key(schemas: dict[str, dict[str, Any]], name: str) -> str:
    """schema 名（如 `overview`）→ load_schemas() 的键（`overview.schema.json`）。"""
    key = name if name in schemas else f"{name}.schema.json"
    if key not in schemas:
        raise KeyError(f"未知 schema 引用：{name!r}（可用：{sorted(schemas)}）")
    return key


def _dotted_get(value: Any, path: str) -> Any:
    """按点分路径取值（支持数组下标，如 `error.type`、`models.0.name`）。"""
    cur = value
    for token in path.split("."):
        if isinstance(cur, list):
            cur = cur[int(token)]
        elif isinstance(cur, dict):
            cur = cur[token]
        else:
            raise KeyError(f"路径 {path!r} 在 {type(cur).__name__} 处断开（段 {token!r}）")
    return cur


def _strict_eq(actual: Any, expected: Any) -> bool:
    """类型敏感的相等比较（True 与 1 不相等）。"""
    if isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is type(expected) and actual == expected
    if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
        return actual == expected
    return type(actual) is type(expected) and actual == expected


# --------------------------------------------------------------------------- #
# 探针清单加载与形状校验
# --------------------------------------------------------------------------- #
def load_probes(path: Path = PROBES_PATH) -> list[dict[str, Any]]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("version") != 1:
        raise ValueError(f"{path}: 顶层须为对象且 version==1")
    probes = doc.get("probes")
    if not isinstance(probes, list) or not probes:
        raise ValueError(f"{path}: probes 须为非空数组")
    seen: set[str] = set()
    for idx, probe in enumerate(probes):
        where = f"{path}: probes[{idx}]"
        if not isinstance(probe, dict):
            raise ValueError(f"{where} 须为对象")
        for key in ("id", "method", "path", "expect"):
            if key not in probe:
                raise ValueError(f"{where} 缺少字段 {key!r}")
        pid = probe["id"]
        if not isinstance(pid, str) or not pid:
            raise ValueError(f"{where}.id 须为非空字符串")
        if pid in seen:
            raise ValueError(f"{where}.id 重复：{pid!r}")
        seen.add(pid)
        expect = probe["expect"]
        if not isinstance(expect, dict) or "status" not in expect:
            raise ValueError(f"{where}.expect 须为对象且含 status")
        unknown = sorted(set(expect) - SUPPORTED_EXPECT)
        if unknown:
            raise ValueError(f"{where}.expect 含 T1 未实现的检查键：{unknown}")
    return probes


# --------------------------------------------------------------------------- #
# HTTP（http.client，保留原始字节）
# --------------------------------------------------------------------------- #
def http_call(
    base: str,
    probe: dict[str, Any],
    timeout: float,
) -> tuple[int, dict[str, str], bytes]:
    """发一次请求，返回 (status, headers_lower, raw_body)。不自动解码 gzip。"""
    u = urlsplit(base)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError(f"--base 不是合法 http(s) URL：{base!r}")
    port = u.port or (443 if u.scheme == "https" else 80)
    prefix = u.path.rstrip("/")
    target = prefix + probe["path"]
    method = str(probe["method"]).upper()
    headers: dict[str, str] = {"Accept": "*/*", "Connection": "close"}
    body = probe.get("body")
    data: bytes | None = None
    if body is not None:
        if isinstance(body, str):
            data = body.encode("utf-8")
        else:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
    for k, v in (probe.get("headers") or {}).items():
        headers[str(k)] = str(v)
    conn_cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(u.hostname, port, timeout=timeout)
    try:
        conn.request(method, target, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, raw
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 探针执行
# --------------------------------------------------------------------------- #
def run_probe(
    probe: dict[str, Any],
    base: str,
    schemas: dict[str, dict[str, Any]],
    validate: Any,
    timeout: float,
) -> dict[str, Any]:
    pid = probe["id"]
    expect = probe["expect"]
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    try:
        status, headers, raw = http_call(base, probe, timeout)
    except Exception as exc:  # 网络/超时/连接拒绝
        add("transport", False, f"{type(exc).__name__}: {exc}")
        return {
            "id": pid, "method": str(probe["method"]).upper(), "path": probe["path"],
            "ok": False, "status": None, "checks": checks,
        }

    add("status", status == expect["status"], "" if status == expect["status"] else
        f"期望 {expect['status']}，实际 {status}")

    body: Any = None
    json_ok = True
    json_detail = ""
    try:
        body = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        json_ok = False
        json_detail = f"响应体不是合法 JSON（{type(exc).__name__}: {exc}）"
    if not (NON_JSON_EXPECT & set(expect)):
        add("json", json_ok, json_detail)

    if "schema" in expect:
        name = expect["schema"]
        try:
            key = _schema_key(schemas, name)
            errors = validate(schemas[key], body) if json_ok else ["响应体不是 JSON"]
            add(f"schema:{name}", not errors, "; ".join(errors[:5]))
        except Exception as exc:
            add(f"schema:{name}", False, str(exc))

    for item in expect.get("schema_items") or []:
        spath = item["path"]
        sname = item["schema"]
        label = f"schema_items:{spath}:{sname}"
        try:
            key = _schema_key(schemas, sname)
            arr = _dotted_get(body, spath) if json_ok else None
            if not isinstance(arr, list):
                add(label, False, f"{spath} 不是数组（实际 {type(arr).__name__}）")
                continue
            errors = []
            for idx, elem in enumerate(arr):
                for err in validate(schemas[key], elem):
                    errors.append(f"{spath}[{idx}]: {err}")
            add(label, not errors, "; ".join(errors[:5]))
        except Exception as exc:
            add(label, False, str(exc))

    if "keys" in expect:
        missing = []
        if not isinstance(body, dict):
            missing = list(expect["keys"])
        else:
            missing = [k for k in expect["keys"] if k not in body]
        add("keys", not missing, "" if not missing else f"缺少顶层键 {missing}")

    if "fields" in expect:
        bad = []
        for dotted, wanted in expect["fields"].items():
            try:
                actual = _dotted_get(body, dotted)
            except Exception as exc:
                bad.append(f"{dotted}: {exc}")
                continue
            if not _strict_eq(actual, wanted):
                bad.append(f"{dotted}: 期望 {wanted!r}，实际 {actual!r}")
        add("fields", not bad, "; ".join(bad))

    if "object" in expect:
        actual = body.get("object") if isinstance(body, dict) else None
        wanted = expect["object"]
        add("object", _strict_eq(actual, wanted), "" if _strict_eq(actual, wanted) else
            f"object 期望 {wanted!r}，实际 {actual!r}")

    ok = all(c["ok"] for c in checks)
    return {
        "id": pid, "method": str(probe["method"]).upper(), "path": probe["path"],
        "ok": ok, "status": status, "checks": checks,
    }


def _fail_reason(result: dict[str, Any]) -> str:
    parts = [f"{c['name']}: {c['detail']}" if c["detail"] else c["name"]
             for c in result["checks"] if not c["ok"]]
    return "; ".join(parts)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="conformance.py",
        description="NekoOLMR 黑盒契约一致性运行器（T1：--base 模式 + 只读探针组）",
    )
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("--base", metavar="URL", help="已跑实例的基地址，如 http://127.0.0.1:8100")
    target.add_argument("--impl", choices=["python"], help="（Todo 2）启动隔离沙盒中的内置实现")
    target.add_argument("--cmd", metavar="TEMPLATE", help="（Todo 2）启动实现的命令模板")
    p.add_argument("--only", metavar="ID1,ID2", help="只跑指定探针（逗号分隔）")
    p.add_argument("--json-out", metavar="PATH", help="把 JSON 报告写到该路径")
    p.add_argument("--timeout", type=float, default=10.0, metavar="N", help="每个探针的超时秒（默认 10）")
    p.add_argument("--probes", metavar="PATH", default=str(PROBES_PATH), help="探针清单路径（默认 contracts/conformance/probes.json）")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.impl or args.cmd:
        print("conformance.py: --impl / --cmd 由 Todo 2 实装，本轮只支持 --base", file=sys.stderr)
        return 2
    try:
        probes = load_probes(Path(args.probes))
    except Exception as exc:
        print(f"conformance.py: 探针清单错误：{exc}", file=sys.stderr)
        return 2

    if args.only:
        wanted = [s.strip() for s in args.only.split(",") if s.strip()]
        known = {p["id"] for p in probes}
        unknown = [w for w in wanted if w not in known]
        if unknown:
            print(f"conformance.py: --only 含未知探针 id：{unknown}", file=sys.stderr)
            return 2
        probes = [p for p in probes if p["id"] in set(wanted)]

    contract = _load_contract_module()
    schemas = contract.load_schemas()
    validate = contract.validate

    started_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    results: list[dict[str, Any]] = []
    t0 = time.monotonic()
    for probe in probes:
        res = run_probe(probe, args.base, schemas, validate, args.timeout)
        results.append(res)
        if res["ok"]:
            print(f"PASS {res['id']}")
        else:
            print(f"FAIL {res['id']} ({_fail_reason(res)})")
        sys.stdout.flush()
    elapsed = time.monotonic() - t0

    total = len(results)
    passed = sum(1 for r in results if r["ok"])
    failed = total - passed
    summary = {"total": total, "passed": passed, "failed": failed}
    print(f"SUMMARY total={total} passed={passed} failed={failed}")

    report = {
        "impl": "base",
        "base": args.base,
        "started_at": started_at,
        "probes": results,
        "summary": summary,
    }
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    _ = elapsed
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
