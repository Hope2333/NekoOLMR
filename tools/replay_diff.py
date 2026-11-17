#!/usr/bin/env python3
"""M1 差分回放 golden 工具（仅 Python 侧自洽，不写 Rust/Go、不切流）。

离线：不连上游/不连网络。用真实数据面构造函数（policy.classify /
PolicyEngine.actions_for / bluegraph.compile_graph / gateway 错误形状构造函数）
对 5 类故障语料产出结构化 golden 报告。同输入逐字节一致。

用法：
  python tools/replay_diff.py [--out .omo/evidence/quality-design-uplift/replay-golden.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from gateway import policy  # noqa: E402
from gateway.bluegraph import compile_graph, preset_graph  # noqa: E402
from gateway.gateway import (  # noqa: E402
    _authored_budget_exhausted,
    _authored_local_rate_limit,
    _authored_upstream_error,
    error_payload,
)

# 故障语料（固定，不随机、不含时间戳）。每类给定：上报 status/body/exc 标记 + 描述。
FAULT_CORPORA: list[dict[str, Any]] = [
    {"name": "persistent_429", "status": 429, "body": '{"error":"rate limit exceeded"}', "exc": None,
     "description": "持续 429（rate_limit），ignore_retry_after + 无限立即重试"},
    {"name": "server_500", "status": 500, "body": '{"error":"internal error"}', "exc": None,
     "description": "持续 500（server），网关自撰 503 不透传"},
    {"name": "timeout", "status": 0, "body": "", "exc": "ConnectionError",
     "description": "连接层超时（timeout，status=0 + exc）"},
    {"name": "mid_stream_cut", "status": 0, "body": "", "exc": "StreamConsumedError",
     "description": "首字节后断流（连接层异常→timeout 类；SSE 帧边界为半截）"},
    {"name": "slow_first_byte", "status": 0, "body": "", "exc": "ReadTimeout",
     "description": "慢速首字节（ReadTimeout→timeout 类；首字节前允许重试/对冲）"},
]

MAX_ATTEMPTS = 6  # 固定模拟上限，保证 golden 确定性（accelerate 的 max=-1 无限不进入报告）
PROVIDER = "replay-provider"
UPSTREAM = "replay-upstream"


def _simulate_actions(cls: str, retry_cfg: dict, attempts: int) -> dict[str, Any]:
    """用真实 PolicyEngine 按固定 attempts 上限推演动作序列，返回确定性计数。"""
    engine = policy.PolicyEngine({"retry": retry_cfg, "model": "m", "id": PROVIDER})
    trace: list[list[str]] = []
    retries = 0
    terminals: list[str] = []
    for i in range(attempts):
        acts = engine.actions_for(cls, attempt=i, pinned=False)
        kinds = [a.get("kind") for a in acts]
        trace.append(kinds)
        if "retry" in kinds:
            retries += 1
        for k in kinds:
            if k in ("next_provider", "stop", "blacklist_model"):
                terminals.append(k)
        if "stop" in kinds or "next_provider" in kinds or "blacklist_model" in kinds:
            break
    return {"attempts": attempts, "retry_decisions": retries, "trace": trace,
            "terminals": terminals[:1]}


def _error_shape(cls: str, name: str, upstream: str, body_text: str, attempts: int) -> dict:
    """真实错误构造函数产出 error.type 与关键字段（不含 wall_s 等非确定值）。"""
    resp = _authored_upstream_error(cls, name, upstream, body_text, attempts)
    payload = json.loads(resp.content)["error"]
    return {
        "type": payload["type"],
        "status": resp.status_code,
        "class": payload["neko"]["class"],
        "attempts": payload["neko"]["attempts"],
        "message": payload["message"],
    }


def _sse_frames(kind: str) -> dict:
    """SSE 帧边界（字符偏移），取自网关真实标记；mid_stream_cut 为半截无 [DONE]。"""
    if kind == "mid_stream_cut":
        frames = ["data: {\"choices\":[{\"delta\":{\"content\":\"hi\"}}]}\n\n", "data: {\"choices\":[{\"delta\":{\"content\":\"w\"}}"]
    else:
        frames = [
            "event: message_start\ndata: {\"type\":\"message_start\"}\n\n",
            'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n',
            "data: [DONE]\n\n",
        ]
    bounds: list[int] = []
    pos = 0
    for f in frames:
        bounds.append(pos)
        pos += len(f)
    return {"frames": frames, "boundaries": bounds, "complete": frames[-1].endswith("data: [DONE]\n\n")}


def build_golden() -> dict[str, Any]:
    """构造完整 golden 报告（纯函数，无 I/O、无网络、无时间依赖）。"""
    compiled, cerr = compile_graph(preset_graph("accelerate"))
    if cerr:
        raise RuntimeError(f"compile_graph failed: {cerr}")
    retry_cfg = compiled["retry"]
    samples: list[dict[str, Any]] = []
    for corpus in FAULT_CORPORA:
        exc = None
        if corpus["exc"]:
            exc = type(corpus["exc"], (Exception,), {})(corpus["exc"])
        cls = policy.classify(corpus["status"], corpus["body"], exc)
        sim = _simulate_actions(cls, retry_cfg, MAX_ATTEMPTS)
        err = _error_shape(cls, PROVIDER, UPSTREAM, corpus["body"], MAX_ATTEMPTS)
        samples.append({
            "name": corpus["name"],
            "description": corpus["description"],
            "input": {"status": corpus["status"], "body": corpus["body"], "exc": corpus["exc"]},
            "class": cls,
            "attempts": sim["attempts"],
            "waves": sim["retry_decisions"],
            "action_trace": sim["trace"],
            "terminal": sim["terminals"][0] if sim["terminals"] else None,
            "error": err,
            "sse": _sse_frames(corpus["name"]),
        })
    # 辅助形状（契约里另两个 error.type）
    local = _authored_local_rate_limit(PROVIDER, 5.0)
    budget = _authored_budget_exhausted("rate_limit", PROVIDER, UPSTREAM, 3, 95.2, 120, 12)
    aux = {
        "local_rate_limit": {"type": json.loads(local.content)["error"]["type"],
                             "retry_after": local.headers.get("Retry-After")},
        "budget_exhausted": {"type": json.loads(budget.content)["error"]["type"],
                             "retry_after": budget.headers.get("Retry-After")},
    }
    return {
        "schema": "olmr-replay-golden-v1",
        "frozen_at": "2026-11-17",
        "preset": "accelerate",
        "compiled_retry": retry_cfg,
        "max_attempts": MAX_ATTEMPTS,
        "samples": samples,
        "aux_error_types": aux,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", help="写 golden JSON 到文件")
    args = ap.parse_args()
    text = json.dumps(build_golden(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        print(f"wrote {p}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
