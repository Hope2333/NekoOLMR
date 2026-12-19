#!/usr/bin/env python3
"""基线快照脚本：捕获生产 8100 网关的端点/UI 基准（todo 1, nekorouter-merge）。

纯 stdlib 实现。用法：
    python tools/baseline.py [--base http://127.0.0.1:8100] [--out PATH]

输出 JSON 结构：
    {
      "captured_at": ISO8601,
      "base": str,
      "targets": [ {path, method, status, elapsed_ms, body_sha256, body_head_200}, ... 12 条 ],
      "baseline_commit": git rev-parse HEAD,
      "state_probes": { "sessions": [...], "blacklist": [...] },
      "routing_fingerprints": { fn_name: sha256 | {"error": "not-found"}, ... 5 条 }
    }

失败路径：base 不可达（首个目标连接错误）→ 打印错误到 stderr，exit 1，不写 --out。
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import tempfile
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

# 12 个目标端点（全部 GET；/api/ps 与 /api/show 可能 4xx，如实记录不失败）
TARGETS = [
    "/",
    "/health",
    "/v1/models",
    "/v1beta/models",
    "/api/ps",
    "/api/tags",
    "/api/show",
    "/api/ui/overview",
    "/api/ui/metrics",
    "/ui",
    "/ui/assets/app.css",
    "/ui/assets/app.js",
]

# 需要指纹的 5 个路由函数（gateway/gateway.py）
ROUTING_FUNCS = [
    "record_model_404",
    "_model_404_blacklisted",
    "pick_online_backend",
    "session_affinity_get",
    "session_affinity_set",
]

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATEWAY_PY = os.path.join(REPO_ROOT, "gateway", "gateway.py")

# 侧信道：完整响应体（仅用于 state_probes 解析，不写入 targets 记录）
FULL_BODIES: dict[str, bytes] = {}


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch(base: str, path: str, timeout: float = 10.0) -> dict:
    """请求单个目标，返回记录 dict。连接错误向上抛（由调用方处理）。"""
    url = base.rstrip("/") + path
    start = time.monotonic()
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            status = resp.status
    except urllib.error.HTTPError as e:
        body = e.read()
        status = e.code
    elapsed_ms = round((time.monotonic() - start) * 1000.0, 1)
    FULL_BODIES[path] = body
    text = body.decode("utf-8", errors="replace")
    return {
        "path": path,
        "method": "GET",
        "status": status,
        "elapsed_ms": elapsed_ms,
        "body_sha256": sha256_hex(body),
        "body_head_200": text[:200],
    }


def git_head() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return out.stdout.strip() if out.returncode == 0 else "error"
    except Exception:
        return "error"


def extract_state_probes(overview: dict) -> dict:
    """从 /api/ui/overview 响应体提取 session/affinity 与 404-blacklist 状态。

    归一化为排序后的字符串列表：
      sessions  -> "sid|backend"
      blacklist -> "model|backend"
    类别缺失时存 []。
    """
    result: dict = {"sessions": [], "blacklist": []}

    sessions = overview.get("sessions")
    if isinstance(sessions, list):
        result["sessions"] = sorted(
            f"{e.get('sid', '')}|{e.get('backend', '')}"
            for e in sessions
            if isinstance(e, dict)
        )

    blacklist = overview.get("blacklist")
    if isinstance(blacklist, list):
        result["blacklist"] = sorted(
            f"{e.get('model', '')}|{e.get('backend', '')}"
            for e in blacklist
            if isinstance(e, dict)
        )

    return result


def routing_fingerprints() -> dict:
    """用 ast 解析 gateway/gateway.py，对 5 个函数记录源码段 sha256。"""
    result: dict = {}
    if not os.path.isfile(GATEWAY_PY):
        for name in ROUTING_FUNCS:
            result[name] = {"error": "not-found"}
        return result

    try:
        with open(GATEWAY_PY, "r", encoding="utf-8") as f:
            source = f.read()
        tree = ast.parse(source)
    except Exception:
        for name in ROUTING_FUNCS:
            result[name] = {"error": "not-found"}
        return result

    funcs = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs[node.name] = node

    for name in ROUTING_FUNCS:
        node = funcs.get(name)
        if node is None:
            result[name] = {"error": "not-found"}
            continue
        segment = ast.get_source_segment(source, node)
        if segment is None:
            result[name] = {"error": "not-found"}
            continue
        result[name] = sha256_hex(segment.encode("utf-8"))

    return result


def _atomic_write_json(path: str, data) -> None:
    """同目录 temp + fsync + os.replace：崩溃不会留下半截 baseline 文件。"""
    directory = os.path.dirname(path) or "."
    fd, tmp_name = tempfile.mkstemp(
        dir=directory, prefix=f".{os.path.basename(path)}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="NekoOLMR 生产 8100 基线快照")
    parser.add_argument("--base", default="http://127.0.0.1:8100", help="网关 base URL")
    parser.add_argument(
        "--out",
        default=".omo/evidence/nekorouter-merge/baseline.json",
        help="输出 JSON 路径",
    )
    args = parser.parse_args()

    # 首个目标：连接错误 → 直接失败，不写任何文件
    try:
        first = fetch(args.base, TARGETS[0])
    except (urllib.error.URLError, ConnectionError, OSError) as e:
        print(f"[baseline] ERROR: base unreachable at {args.base}: {e}", file=sys.stderr)
        return 1

    targets = [first]
    for path in TARGETS[1:]:
        try:
            targets.append(fetch(args.base, path))
        except (urllib.error.URLError, ConnectionError, OSError) as e:
            # 后续目标连接失败：记录为 0 状态（不中断整体快照）
            targets.append(
                {
                    "path": path,
                    "method": "GET",
                    "status": 0,
                    "elapsed_ms": 0.0,
                    "body_sha256": "",
                    "body_head_200": f"<connection-error: {e}>",
                }
            )

    # state_probes 来自 /api/ui/overview 完整响应体
    overview = {}
    ov_body = FULL_BODIES.get("/api/ui/overview")
    if ov_body:
        try:
            overview = json.loads(ov_body.decode("utf-8", errors="replace"))
        except Exception:
            overview = {}

    payload = {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "base": args.base,
        "targets": targets,
        "baseline_commit": git_head(),
        "state_probes": extract_state_probes(overview),
        "routing_fingerprints": routing_fingerprints(),
    }

    out_path = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    _atomic_write_json(out_path, payload)

    print(f"[baseline] OK: {len(targets)} targets -> {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
