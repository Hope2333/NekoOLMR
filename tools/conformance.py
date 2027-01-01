#!/usr/bin/env python3
"""conformance-harness P0.2：语言无关黑盒契约运行器（T1：--base；T2：沙盒 + 故障注入；T3：SSE 帧边界 + 头语义）。

纯 stdlib（http.client / json / argparse / importlib.util / http.server），不引入第三方依赖；
schema 校验器复用 `tools/export_contract.py` 的 `validate()` / `load_schemas()`
（importlib 按路径加载，不复制校验器）。

用法：
  python3 tools/conformance.py --base http://127.0.0.1:8100
  python3 tools/conformance.py --base http://127.0.0.1:8100 --only health,v1_models
  python3 tools/conformance.py --base http://127.0.0.1:8100 --json-out /tmp/conf-base.json
  python3 tools/conformance.py --base URL --timeout 10
  python3 tools/conformance.py --impl python [--port 8199] [--keep]
  python3 tools/conformance.py --cmd "olmr-gateway --config {registry} --port {port}" [--port 8199]

约定：
  - 每个探针一行 `PASS id` / `FAIL id (原因...)`，末尾 `SUMMARY total=N passed=N failed=N`。
  - 退出码：0 = 全部通过；1 = 有探针失败；2 = 用法/清单错误（probes.json 非法等）。
  - `--base` 模式跳过 `sandbox_only: true` 的故障探针（只读组），跳过数计入 summary.skipped。
  - `--impl python|rust` / `--cmd` 启动隔离沙盒（临时 HOME/state + mock 上游），退出时清理进程与目录。
"""
from __future__ import annotations

import argparse
import gzip
import http.client
import importlib.util
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
PROBES_PATH = ROOT / "contracts" / "conformance" / "probes.json"
REGISTRY_TEMPLATE_PATH = ROOT / "contracts" / "conformance" / "registry.json"
EXPORT_CONTRACT_PATH = ROOT / "tools" / "export_contract.py"
DEFAULT_PORT = 8199
HEALTH_WAIT_S = 60.0

# expect 检查键（T3：完整 SSE 帧边界 + ETag/304 + gzip 头语义）。
SUPPORTED_EXPECT = frozenset({
    "status", "schema", "schema_items", "keys", "fields", "object", "sse", "etag_304", "gzip",
})
# expect.sse 允许的子键；`sse: true` 等价于空对象（默认 min_data_frames=1）。
SSE_CFG_KEYS = frozenset({"min_data_frames", "require_done", "require_error_frame", "allow_error_frames"})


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
            raise ValueError(f"{where}.expect 含未实现的检查键：{unknown}")
        if "sandbox_only" in probe and not isinstance(probe["sandbox_only"], bool):
            raise ValueError(f"{where}.sandbox_only 须为 bool")
        for bkey in ("etag_304", "gzip"):
            if bkey in expect and not isinstance(expect[bkey], bool):
                raise ValueError(f"{where}.expect.{bkey} 须为 bool")
        if "sse" in expect:
            sse_cfg = expect["sse"]
            if not isinstance(sse_cfg, (bool, dict)):
                raise ValueError(f"{where}.expect.sse 须为 bool 或对象")
            if isinstance(sse_cfg, dict):
                bad = sorted(set(sse_cfg) - SSE_CFG_KEYS)
                if bad:
                    raise ValueError(f"{where}.expect.sse 含未知子键：{bad}")
                mdf = sse_cfg.get("min_data_frames", 1)
                if not isinstance(mdf, int) or isinstance(mdf, bool) or mdf < 0:
                    raise ValueError(f"{where}.expect.sse.min_data_frames 须为非负整数")
                for bkey in ("require_done", "require_error_frame", "allow_error_frames"):
                    if bkey in sse_cfg and not isinstance(sse_cfg[bkey], bool):
                        raise ValueError(f"{where}.expect.sse.{bkey} 须为 bool")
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
# SSE 帧解析（T3）
# --------------------------------------------------------------------------- #
def parse_sse(raw: bytes) -> list[str]:
    """把原始 SSE 字节流按空行（`\n\n`）切帧，返回每帧 data 载荷。

    - 行尾 `\r\n` / `\r` 归一为 `\n`；`data:` 后可有一个可选空格（SSE 规范）。
    - 同一帧多条 `data:` 行按规范以 `\n` 连接；无 data 行的帧（如纯注释/event）跳过。
    - 载荷原样返回（不解析 JSON）——JSON 解析/`[DONE]` 判定由调用方按需做。
    """
    text = raw.decode("utf-8", "replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    payloads: list[str] = []
    for block in text.split("\n\n"):
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith("data:"):
                val = line[5:]
                if val.startswith(" "):
                    val = val[1:]
                data_lines.append(val)
        if data_lines:
            payloads.append("\n".join(data_lines))
    return payloads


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

    is_sse = "sse" in expect
    is_gzip = "gzip" in expect
    body: Any = None
    json_ok = True
    json_detail = ""
    if is_gzip:
        # http.client 不自动解压；原始字节用 gzip 模块解压后按 JSON 解析。
        ce = headers.get("content-encoding", "")
        add("gzip.content_encoding", "gzip" in ce.lower(), "" if "gzip" in ce.lower() else
            f"content-encoding 期望含 gzip，实际 {ce!r}")
        decompressed: bytes | None = None
        try:
            decompressed = gzip.decompress(raw)
            add("gzip.decompress", True, "解压成功")
        except Exception as exc:
            add("gzip.decompress", False, f"{type(exc).__name__}: {exc}")
        if decompressed is not None:
            try:
                body = json.loads(decompressed.decode("utf-8"))
                json_ok = True
                add("gzip.json", True, "")
            except Exception as exc:
                json_ok = False
                json_detail = f"解压后不是合法 JSON（{type(exc).__name__}: {exc}）"
                add("gzip.json", False, json_detail)
        else:
            json_ok = False
            json_detail = "gzip 解压失败"
    else:
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            json_ok = False
            json_detail = f"响应体不是合法 JSON（{type(exc).__name__}: {exc}）"
        if not is_sse:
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

    if "etag_304" in expect and expect["etag_304"]:
        # 两步：先取 ETag，再带 If-None-Match 复查 304 + 空体。
        etag = headers.get("etag", "")
        add("etag.header", bool(etag), "" if etag else "响应缺少 etag 头")
        if etag:
            probe2 = dict(probe)
            h2 = dict(probe.get("headers") or {})
            h2["If-None-Match"] = etag
            probe2["headers"] = h2
            try:
                status2, headers2, raw2 = http_call(base, probe2, timeout)
                add("etag.304_status", status2 == 304, "" if status2 == 304 else
                    f"期望 304，实际 {status2}")
                add("etag.304_empty_body", len(raw2) == 0, "" if len(raw2) == 0 else
                    f"304 响应体应为空，实际 {len(raw2)} bytes")
            except Exception as exc:
                add("etag.304_status", False, f"第二请求失败 {type(exc).__name__}: {exc}")

    if is_sse:
        sse_cfg = expect["sse"] if isinstance(expect["sse"], dict) else {}
        ct = headers.get("content-type", "")
        add("sse.content_type", "text/event-stream" in ct.lower(), "" if
            "text/event-stream" in ct.lower() else f"content-type 期望含 text/event-stream，实际 {ct!r}")
        payloads = parse_sse(raw)
        json_frames: list[Any] = []
        error_frames: list[Any] = []
        bad_payloads: list[str] = []
        for payload in payloads:
            if payload.strip() == "[DONE]":
                continue
            try:
                obj = json.loads(payload)
            except Exception as exc:
                bad_payloads.append(f"{payload[:60]!r}（{type(exc).__name__}）")
                continue
            json_frames.append(obj)
            if isinstance(obj, dict) and "error" in obj:
                error_frames.append(obj)
        add("sse.data_json", not bad_payloads, "" if not bad_payloads else
            f"data 载荷不是合法 JSON：{'; '.join(bad_payloads[:3])}")
        min_frames = int(sse_cfg.get("min_data_frames", 1))
        add("sse.min_data_frames", len(json_frames) >= min_frames,
            "" if len(json_frames) >= min_frames else
            f"JSON data 帧数 {len(json_frames)}，要求 ≥{min_frames}")
        if sse_cfg.get("require_done"):
            last_done = bool(payloads) and payloads[-1].strip() == "[DONE]"
            if last_done:
                done_detail = ""
            elif payloads:
                done_detail = f"最后一帧 data 应为 [DONE]，实际 {payloads[-1][:60]!r}"
            else:
                done_detail = "流中没有 data 帧"
            add("sse.require_done", last_done, done_detail)
        if sse_cfg.get("require_error_frame"):
            ok_err = bool(error_frames)
            add("sse.require_error_frame", ok_err, "" if ok_err else
                f"要求 error 帧但未出现（JSON data 帧 {len(json_frames)} 个）")
        allow_errors = bool(sse_cfg.get("allow_error_frames", False))
        require_errors = bool(sse_cfg.get("require_error_frame", False))
        err_ok = (not error_frames) or allow_errors or require_errors
        add("sse.error_frames", err_ok, "" if err_ok else
            f"出现 {len(error_frames)} 个未预期 error 帧：{json.dumps(error_frames[0], ensure_ascii=False)[:120]}")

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
# mock 上游（stdlib ThreadingHTTPServer，127.0.0.1:0）
# --------------------------------------------------------------------------- #
MOCK_MODES = ("ok", "429", "500", "hang", "cut", "slow")

_SSE_OK = (
    'data: {"id":"chatcmpl-conf","object":"chat.completion.chunk","created":0,'
    '"model":"conf-ok","choices":[{"index":0,"delta":{"content":"ok"},"finish_reason":null}]}\n\n'
    'data: {"id":"chatcmpl-conf","object":"chat.completion.chunk","created":0,'
    '"model":"conf-ok","choices":[{"index":0,"delta":{},"finish_reason":"stop"}],'
    '"usage":{"prompt_tokens":3,"completion_tokens":1,"total_tokens":4}}\n\n'
    'data: [DONE]\n\n'
)
_SSE_CUT = (
    'data: {"id":"chatcmpl-conf","object":"chat.completion.chunk","created":0,'
    '"model":"conf-cut","choices":[{"index":0,"delta":{"content":"par"},"finish_reason":null}]}\n\n'
)
_JSON_OK = {
    "id": "chatcmpl-conf", "object": "chat.completion", "created": 0, "model": "conf-ok",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
}


class _MockHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - 静默访问日志
        return

    # -- helpers -----------------------------------------------------------
    def _send_json(self, status: int, payload: dict[str, Any], extra: dict[str, str] | None = None) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()
        self.close_connection = True

    def _send_sse(self, text: str, *, close: bool = True) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(text.encode("utf-8"))
        self.wfile.flush()
        if close:
            self.close_connection = True

    def _send_ok(self, stream: bool) -> None:
        if stream:
            self._send_sse(_SSE_OK)
        else:
            self._send_json(200, _JSON_OK)

    def _sleep(self, seconds: float) -> None:
        stop = getattr(self.server, "stop_event", None)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if stop is not None and stop.is_set():
                return
            time.sleep(0.05)

    # -- routing -----------------------------------------------------------
    @staticmethod
    def _resolve_mode(path: str, body: dict[str, Any]) -> str | None:
        segs = urlsplit(path).path.strip("/").split("/")
        # /f/<mode>/v1/chat/completions
        if len(segs) < 2 or segs[0] != "f":
            return None
        mode = segs[1]
        if mode == "auto":
            model = str(body.get("model") or "")
            cand = model[len("conf-"):] if model.startswith("conf-") else ""
            mode = cand if cand in MOCK_MODES else "ok"
        return mode if mode in MOCK_MODES else None

    def do_GET(self) -> None:  # noqa: N802
        if urlsplit(self.path).path == "/health":
            self._send_json(200, {"status": "ok"})
            return
        self._send_json(404, {"error": {"message": "not found", "type": "invalid_request_error"}})

    def do_POST(self) -> None:  # noqa: N802
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        mode = self._resolve_mode(self.path, body)
        if mode is None:
            self._send_json(404, {"error": {"message": "unknown mock path", "type": "invalid_request_error"}})
            return
        stream = bool(body.get("stream"))
        if mode == "ok":
            self._send_ok(stream)
        elif mode == "429":
            self._send_json(429, {"error": {"message": "rate limit exceeded", "type": "rate_limit"}},
                            extra={"Retry-After": "0"})
        elif mode == "500":
            self._send_json(500, {"error": {"message": "boom", "type": "server_error"}})
        elif mode == "hang":
            self._sleep(10.0)
            self.close_connection = True
        elif mode == "cut":
            self._send_sse(_SSE_CUT)
            try:
                self.connection.close()
            except Exception:
                pass
        elif mode == "slow":
            self._sleep(0.8)
            self._send_ok(stream)


class _MockServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple[str, int], handler: type[BaseHTTPRequestHandler]) -> None:
        super().__init__(addr, handler)
        self.stop_event = threading.Event()


# --------------------------------------------------------------------------- #
# 沙盒（临时目录 + mock 上游 + 子进程 + 退出清理）
# --------------------------------------------------------------------------- #
def _seed_metrics_state() -> dict[str, Any]:
    """最小 metrics 状态：retry_stats 带齐 metrics schema 要求的全部键。"""
    return {
        "version": 1,
        "saved_at": 0,
        "metrics": [],
        "rollup": [],
        "retry_stats": {
            "retries": 0, "hedge_wins": 0, "hedge_waves": 0, "cooldown_disabled": 0,
            "exhausted": 0, "local_limited": 0, "budget_exhausted": 0,
            "degenerate": 0, "key_rotated": 0, "transport": 0,
            "by_class": {},
        },
        "sessions": {},
    }


def _seed_fx_state(now: float) -> dict[str, Any]:
    """最小汇率快照：provider 须为字符串（billing schema 要求），fetched_at 新鲜避免自动拉取。"""
    return {
        "fetched_at": now,
        "upstream_updated_at": now,
        "provider": "conformance-mock",
        "source_url": "http://127.0.0.1:1/fx",
        "rates": {"CNY": 7.2, "EUR": 0.92, "JPY": 150.0, "HKD": 7.8, "GBP": 0.79},
    }


def _port_in_use(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def _http_ok(port: int, path: str = "/health", timeout: float = 1.0) -> bool:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", path, headers={"Connection": "close"})
        resp = conn.getresponse()
        resp.read()
        return resp.status == 200
    except Exception:
        return False
    finally:
        conn.close()


class Sandbox:
    """隔离沙盒：临时 HOME/state、mock 上游、子进程实现（--impl python/rust 或 --cmd 模板）。

    用法：
        with Sandbox(impl="python", port=8199) as sb:
            ... 用 sb.base 跑探针 ...
    退出时 SIGTERM → 5s → SIGKILL，关闭 mock 线程，删除临时目录（keep=True 可保留）。
    """

    def __init__(self, impl: str | None = None, cmd: str | None = None,
                 port: int = DEFAULT_PORT, keep: bool = False) -> None:
        if not impl and not cmd:
            raise ValueError("Sandbox 需要 impl='python'/'rust' 或 cmd 模板")
        self.impl = impl
        self.cmd = cmd
        self.port = int(port)
        self.keep = keep
        self.base = f"http://127.0.0.1:{self.port}"
        self.tmp: Path | None = None
        self.mock_port: int | None = None
        self.proc: subprocess.Popen | None = None
        self._mock: _MockServer | None = None
        self._mock_thread: threading.Thread | None = None
        self._log: Any = None

    # -- lifecycle ---------------------------------------------------------
    def __enter__(self) -> "Sandbox":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()

    def _tail_log(self, n: int = 30) -> str:
        if self.tmp is None:
            return "(无日志)"
        try:
            lines = (self.tmp / "gateway.log").read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            return "(无日志)"
        return "\n".join(lines[-n:]) if lines else "(日志为空)"

    def start(self) -> str:
        if _port_in_use(self.port):
            raise RuntimeError(f"端口 {self.port} 已被占用；用 --port 换一个空闲端口")
        self.tmp = Path(tempfile.mkdtemp(prefix="neko-conformance-"))
        home = self.tmp / "home"
        state = self.tmp / "state"
        (home / ".secrets").mkdir(parents=True)
        (state / "telemetry").mkdir(parents=True)
        (self.tmp / "outputs").mkdir()
        key_file = home / ".secrets" / "conf-key"
        key_file.write_text("sk-conf-dummy", encoding="utf-8")
        key_file.chmod(0o600)

        # mock 上游
        self._mock = _MockServer(("127.0.0.1", 0), _MockHandler)
        self.mock_port = int(self._mock.server_address[1])
        self._mock_thread = threading.Thread(
            target=self._mock.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True,
        )
        self._mock_thread.start()

        # registry：模板占位替换（最小 v2：conf-mock provider + 6 个 conf-* 模型）
        template = REGISTRY_TEMPLATE_PATH.read_text(encoding="utf-8")
        rendered = (template
                    .replace("{{MOCK_PORT}}", str(self.mock_port))
                    .replace("{{KEY_FILE}}", str(key_file)))
        json.loads(rendered)  # 渲染后须是合法 JSON
        registry_path = self.tmp / "registry.json"
        registry_path.write_text(rendered, encoding="utf-8")

        # 状态种子（metrics retry_stats / fx 快照）
        (state / "metrics.json").write_text(json.dumps(_seed_metrics_state()), encoding="utf-8")
        (state / "fx.json").write_text(json.dumps(_seed_fx_state(time.time())), encoding="utf-8")
        costs_src = ROOT / "gateway" / "model_costs.json"
        costs_dst = self.tmp / "model_costs.json"
        if costs_src.exists():
            shutil.copyfile(costs_src, costs_dst)
        else:
            costs_dst.write_text("{}\n", encoding="utf-8")

        env = os.environ.copy()
        env.update({
            "HOME": str(home),
            "GATEWAY_REGISTRY": str(registry_path),
            "GATEWAY_PORT": str(self.port),
            "GATEWAY_METRICS_STATE": str(state / "metrics.json"),
            "GATEWAY_TELEMETRY_DIR": str(state / "telemetry"),
            "NEKO_FX_STATE": str(state / "fx.json"),
            "NEKO_MODEL_COSTS_PATH": str(costs_dst),
            "NEKO_NET_DISABLED": "1",
            "NEKO_LOG_LEVEL": "ERROR",
            # 沙盒内指向网关自身 /health：ui_overview schema 要求 probes.pvl.status 为 integer，
            # 不可达地址会得 null 导致只读探针失败；这里不触碰真实 PVL。
            "NEKO_PVL_HEALTH": f"http://127.0.0.1:{self.port}/health",
            "NEKO_UPSTREAM_TIMEOUT": "2",
            "GATEWAY_OUTPUT_DIR": str(self.tmp / "outputs"),
        })

        if self.impl == "python":
            argv = [sys.executable, "gateway/gateway.py"]
        elif self.impl == "rust":
            rust_bin = ROOT / "rust" / "target" / "release" / "olmr-gateway"
            if not rust_bin.is_file():
                raise RuntimeError(
                    "rust 实现未构建：先运行 cargo build --release --manifest-path rust/Cargo.toml -p olmr-gateway"
                )
            argv = [str(rust_bin), "--config", str(registry_path), "--port", str(self.port)]
        else:
            assert self.cmd is not None
            repl = {
                "{python}": sys.executable,
                "{registry}": str(registry_path),
                "{port}": str(self.port),
                "{home}": str(home),
            }
            argv = []
            for tok in shlex.split(self.cmd):
                for k, v in repl.items():
                    tok = tok.replace(k, v)
                argv.append(tok)
            if not argv:
                raise ValueError("--cmd 模板为空")

        self._log = open(self.tmp / "gateway.log", "wb")
        self.proc = subprocess.Popen(
            argv, cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
            stdout=self._log, stderr=subprocess.STDOUT,
        )

        deadline = time.monotonic() + HEALTH_WAIT_S
        while time.monotonic() < deadline:
            rc = self.proc.poll()
            if rc is not None:
                raise RuntimeError(f"实现进程提前退出（exit {rc}）：\n{self._tail_log()}")
            if _http_ok(self.port):
                return self.base
            time.sleep(0.3)
        raise RuntimeError(f"等待 {self.base}/health 超时（{HEALTH_WAIT_S:.0f}s）：\n{self._tail_log()}")

    def stop(self) -> None:
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=5)
                except Exception:
                    pass
            except Exception:
                pass
        if self._log is not None:
            try:
                self._log.close()
            except Exception:
                pass
            self._log = None
        if self._mock is not None:
            self._mock.stop_event.set()
            try:
                self._mock.shutdown()
            except Exception:
                pass
            try:
                self._mock.server_close()
            except Exception:
                pass
            self._mock = None
        if self._mock_thread is not None:
            self._mock_thread.join(timeout=2)
            self._mock_thread = None
        if self.tmp is not None:
            if self.keep:
                print(f"KEEP sandbox dir: {self.tmp}", file=sys.stderr)
            else:
                shutil.rmtree(self.tmp, ignore_errors=True)
            self.tmp = None


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="conformance.py",
        description="NekoOLMR 黑盒契约一致性运行器（--base / --impl python|rust / --cmd 模板）",
    )
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("--base", metavar="URL", help="已跑实例的基地址，如 http://127.0.0.1:8100")
    target.add_argument("--impl", choices=["python", "rust"], help="启动隔离沙盒中的内置实现")
    target.add_argument("--cmd", metavar="TEMPLATE", help="启动实现的命令模板（{registry}/{port}/{home}/{python}）")
    p.add_argument("--only", metavar="ID1,ID2", help="只跑指定探针（逗号分隔）")
    p.add_argument("--json-out", metavar="PATH", help="把 JSON 报告写到该路径")
    p.add_argument("--timeout", type=float, default=10.0, metavar="N", help="每个探针的超时秒（默认 10）")
    p.add_argument("--probes", metavar="PATH", default=str(PROBES_PATH), help="探针清单路径（默认 contracts/conformance/probes.json）")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, metavar="N", help=f"沙盒端口（默认 {DEFAULT_PORT}）")
    p.add_argument("--keep", action="store_true", help="保留沙盒临时目录（调试用）")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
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

    skipped = 0
    if args.base:
        kept = []
        for probe in probes:
            if probe.get("sandbox_only"):
                skipped += 1
                continue
            kept.append(probe)
        probes = kept
        impl_name = "base"
    else:
        impl_name = args.impl if args.impl else "cmd"

    sandbox: Sandbox | None = None
    try:
        if args.base:
            base = args.base
        else:
            sandbox = Sandbox(impl=args.impl, cmd=args.cmd, port=args.port, keep=args.keep)
            try:
                base = sandbox.start()
            except Exception as exc:
                print(f"conformance.py: 沙盒启动失败：{exc}", file=sys.stderr)
                return 2

        started_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        results: list[dict[str, Any]] = []
        t0 = time.monotonic()
        for probe in probes:
            res = run_probe(probe, base, schemas, validate, args.timeout)
            results.append(res)
            if res["ok"]:
                print(f"PASS {res['id']}")
            else:
                print(f"FAIL {res['id']} ({_fail_reason(res)})")
            sys.stdout.flush()
        elapsed = time.monotonic() - t0
    finally:
        if sandbox is not None:
            sandbox.stop()

    total = len(results)
    passed = sum(1 for r in results if r["ok"])
    failed = total - passed
    summary: dict[str, Any] = {"total": total, "passed": passed, "failed": failed, "skipped": skipped}
    line = f"SUMMARY total={total} passed={passed} failed={failed}"
    if skipped:
        line += f" skipped={skipped}"
    print(line)

    report = {
        "impl": impl_name,
        "base": base,
        "started_at": started_at,
        "elapsed_seconds": round(elapsed, 2),
        "probes": results,
        "summary": summary,
    }
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
