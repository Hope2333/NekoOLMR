#!/usr/bin/env python3
"""DeepSeek 官方平台用量快照工具（参考 platform.deepseek.com/usage）。

从 OpenCLI 浏览器登录态（opencli browser --session <name> eval）读取
platform.deepseek.com 的用量 API（get_user_summary / usage/by_api_key/cost /
usage/by_api_key/amount），归一化为快照 JSON：

    ~/.local/share/neko-olmr/gateway/deepseek-usage.json
    （或 NEKO_DEEPSEEK_USAGE_PATH / --out 指定）

用法：
    python3 tools/deepseek_usage.py                 # 刷新并写入默认快照
    python3 tools/deepseek_usage.py --days 30 --print
    python3 tools/deepseek_usage.py --session myds

前置：Chrome 已登录 platform.deepseek.com 且 opencli 浏览器桥可用
（`opencli doctor` 绿）。失败时退出码 2 并打印原因，不写坏旧快照。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

DEFAULTS = {
    "session": "dsu",
    "days": 30,
    "out": os.environ.get(
        "NEKO_DEEPSEEK_USAGE_PATH",
        os.path.expanduser("~/.local/share/neko-olmr/gateway/deepseek-usage.json"),
    ),
}

# 在页面上下文中执行：用 localStorage.userToken(JSON {value}) 作 Bearer 头。
EVAL_JS = r"""
(async () => {
  const raw = JSON.parse(localStorage.getItem("userToken") || '""');
  const tok = typeof raw === "string" ? raw : raw.value;
  const h = { Authorization: "Bearer " + tok };
  const j = async (u) => (await fetch(u, { headers: h, credentials: "include" })).json();
  const DAYS = %d;
  const tz = 28800; // GMT+8（平台默认）
  const now = Math.floor(Date.now() / 1000);
  const end = Math.floor(now / 86400) * 86400 + 86400;
  const start = end - DAYS * 86400;
  const out = {};
  out.summary = await j("/api/v0/users/get_user_summary");
  out.window = { start, end, tz };
  out.cost = await j(`/api/v0/usage/by_api_key/cost?start=${start}&end=${end}&tz=${tz}`);
  out.amount = await j(`/api/v0/usage/by_api_key/amount?start=${start}&end=${end}&tz=${tz}`);
  return JSON.stringify(out);
})()
"""


def _biz(payload) -> dict:
    """解出 {code,msg,data:{biz_code,biz_msg,biz_data}} 形状里的 biz_data。"""
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data")
    if isinstance(data, dict):
        if isinstance(data.get("biz_data"), dict):
            return data["biz_data"]
        # summary 的 biz_data 包在 data.biz_data；其它接口偶尔直接给 data
        return data
    return {}


def _money(entries, key_name: str) -> dict:
    out: dict[str, float] = {}
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        cur = str(e.get("currency") or "").upper()
        if not cur:
            continue
        try:
            out[cur] = out.get(cur, 0.0) + float(e.get(key_name) or 0)
        except (TypeError, ValueError):
            out.setdefault(cur, 0.0)
    return out


def normalize(summary_biz: dict, cost_biz: dict, amount_biz: dict, window: dict, now: int | None = None) -> dict:
    """纯函数：把三个上游响应的 biz_data 归一为快照（无密钥、无敏感 id）。"""
    now = int(now or time.time())
    wallets = summary_biz.get("normal_wallets") or []
    bonus = summary_biz.get("bonus_wallets") or []
    balances = _money(wallets, "balance")
    bonus_balances = _money(bonus, "balance")
    total_costs = _money(summary_biz.get("total_costs") or [], "amount")

    by_model: dict[str, dict] = {}
    by_key: dict[str, dict] = {}
    key_name: dict[str, str] = {}
    key_meta: dict[str, dict] = {}
    daily: dict[int, dict] = {}
    models: set[str] = set()
    currencies: set[str] = set()

    def _model_bucket(model: str, cost_cur: str | None = None) -> dict:
        m = by_model.setdefault(
            model,
            {"requests": 0, "tokens": {"response": 0, "cache_hit": 0, "cache_miss": 0},
             "cost": {}},
        )
        if cost_cur:
            m["cost"].setdefault(cost_cur, 0.0)
        return m

    def _day(ts: int) -> dict:
        d = daily.setdefault(
            ts, {"ts": ts, "requests": 0, "tokens": 0, "cost": {}}
        )
        return d

    # cost: biz_data.data = [{currency, series:[{api_key, model, buckets:[{time,cost}]}]}]
    for block in cost_biz.get("data") or []:
        if not isinstance(block, dict):
            continue
        cur = str(block.get("currency") or "").upper() or "USD"
        currencies.add(cur)
        for s in block.get("series") or []:
            if not isinstance(s, dict):
                continue
            ak = s.get("api_key") or {}
            tid = str(ak.get("tracking_id") or ak.get("id") or "?")
            name = str(ak.get("name") or "未命名")
            model = str(s.get("model") or "?")
            models.add(model)
            key_name[tid] = name
            key_meta.setdefault(tid, {
                "name": name,
                "tracking_id": tid,
                "project": str(ak.get("project_name") or ""),
                "sensitive_id": str(ak.get("sensitive_id") or ""),
                "valid": bool(ak.get("valid", True)),
            })
            k = by_key.setdefault(tid, {
                "name": name, "tracking_id": tid,
                "project": str(ak.get("project_name") or ""),
                "cost": {}, "models": {},
            })
            kb = k["models"].setdefault(model, {"requests": 0, "tokens": 0, "cost": {}})
            mb = _model_bucket(model, cur)
            total = 0.0
            for b in s.get("buckets") or []:
                try:
                    ts = int(b.get("time") or 0)
                    amt = float(b.get("cost") or 0)
                except (TypeError, ValueError):
                    continue
                if amt == 0 and ts == 0:
                    continue
                mb["cost"][cur] = mb["cost"].get(cur, 0.0) + amt
                kb["cost"][cur] = kb["cost"].get(cur, 0.0) + amt
                day = _day(ts)
                day["cost"][cur] = day["cost"].get(cur, 0.0) + amt
                total += amt
            _ = total

    # amount: 顶层 series:[{api_key, model, buckets:[{time, usage:{REQUEST, RESPONSE_TOKEN, PROMPT_CACHE_HIT_TOKEN, PROMPT_CACHE_MISS_TOKEN}}]}]
    for s in amount_biz.get("series") or []:
        if not isinstance(s, dict):
            continue
        ak = s.get("api_key") or {}
        tid = str(ak.get("tracking_id") or ak.get("id") or "?")
        name = str(ak.get("name") or "未命名")
        model = str(s.get("model") or "?")
        models.add(model)
        key_name.setdefault(tid, name)
        key_meta.setdefault(tid, {
            "name": name, "tracking_id": tid,
            "project": str(ak.get("project_name") or ""),
            "sensitive_id": str(ak.get("sensitive_id") or ""),
            "valid": bool(ak.get("valid", True)),
        })
        k = by_key.setdefault(tid, {
            "name": name, "tracking_id": tid,
            "project": str(ak.get("project_name") or ""),
            "cost": {}, "models": {},
        })
        kb = k["models"].setdefault(model, {"requests": 0, "tokens": 0, "cost": {}})
        mb = _model_bucket(model)
        for b in s.get("buckets") or []:
            u = b.get("usage") or {}
            try:
                ts = int(b.get("time") or 0)
                req = int(u.get("REQUEST") or 0)
                resp = int(u.get("RESPONSE_TOKEN") or 0)
                hit = int(u.get("PROMPT_CACHE_HIT_TOKEN") or 0)
                miss = int(u.get("PROMPT_CACHE_MISS_TOKEN") or 0)
            except (TypeError, ValueError):
                continue
            tot_tok = resp + hit + miss
            mb["requests"] += req
            mb["tokens"]["response"] += resp
            mb["tokens"]["cache_hit"] += hit
            mb["tokens"]["cache_miss"] += miss
            kb["requests"] += req
            kb["tokens"] += tot_tok
            day = _day(ts)
            day["requests"] += req
            day["tokens"] += tot_tok

    # 补齐 by_model 的 total token
    for m in by_model.values():
        t = m["tokens"]
        m["tokens"]["total"] = t["response"] + t["cache_hit"] + t["cache_miss"]

    return {
        "provider": "deepseek",
        "source": "opencli-browser:platform.deepseek.com",
        "fetched_at": now,
        "window": {
            "start": int(window.get("start") or 0),
            "end": int(window.get("end") or 0),
            "days": int(round((int(window.get("end") or 0) - int(window.get("start") or 0)) / 86400))
            if window.get("start") and window.get("end") else 30,
            "tz": "GMT+8",
            "tz_offset_s": int(window.get("tz") or 28800),
        },
        "balances": balances,
        "bonus_balances": bonus_balances,
        "total_costs": total_costs,
        "currencies": sorted(currencies) or sorted(balances.keys()) or ["CNY"],
        "models": sorted(models),
        "by_model": by_model,
        "by_api_key": list(by_key.values()),
        "daily": [daily[k] for k in sorted(daily)],
    }


def fetch_via_opencli(session: str, days: int, timeout: int = 90) -> dict:
    """用 opencli browser eval 在登录页拿数据。返回 {summary,cost,amount,window}（原始外层）。"""
    exe = shutil.which("opencli") or str(Path.home() / ".local/bin/opencli")
    if not os.path.exists(exe) and not shutil.which("opencli"):
        raise RuntimeError("opencli 未找到（~/.local/bin/opencli 不存在）")
    js = EVAL_JS % int(days)
    env = dict(os.environ)
    env["PATH"] = f"{Path.home()}/.local/bin:" + env.get("PATH", "")
    proc = subprocess.run(
        [exe, "browser", "--session", session, "eval", js],
        capture_output=True, text=True, timeout=timeout, env=env,
    )
    line = ""
    for ln in (proc.stdout or "").splitlines():
        ln = ln.strip()
        if ln.startswith("{") and '"ok"' in ln:
            line = ln
            break
    if not line:
        raise RuntimeError(f"opencli 无输出（退出码 {proc.returncode}）：{(proc.stderr or '')[:200]}")
    outer = json.loads(line)
    if not outer.get("ok"):
        raise RuntimeError(f"opencli 失败：{json.dumps(outer.get('error') or outer)[:300]}")
    data = outer.get("data")
    if isinstance(data, str):
        data = json.loads(data)
    if not isinstance(data, dict):
        raise RuntimeError("opencli 返回空数据")
    return data


def refresh(session: str, days: int, out_path: str, timeout: int = 90) -> dict:
    raw = fetch_via_opencli(session, days, timeout=timeout)
    snap = normalize(
        _biz(raw.get("summary")),
        _biz(raw.get("cost")),
        _biz(raw.get("amount")),
        raw.get("window") or {},
    )
    out = Path(os.path.expanduser(out_path))
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, out)
    return snap


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="DeepSeek 平台用量快照（经 OpenCLI 登录态）")
    ap.add_argument("--session", default=DEFAULTS["session"], help="opencli browser 会话名")
    ap.add_argument("--days", type=int, default=DEFAULTS["days"], help="回溯天数（默认 30）")
    ap.add_argument("--out", default=DEFAULTS["out"], help="快照输出路径")
    ap.add_argument("--print", action="store_true", help="打印归一化快照 JSON")
    ap.add_argument("--timeout", type=int, default=90, help="opencli 调用超时秒")
    args = ap.parse_args(argv)
    try:
        snap = refresh(args.session, max(1, min(365, args.days)), args.out, timeout=args.timeout)
    except Exception as e:  # noqa: BLE001
        print(f"deepseek_usage: {e}", file=sys.stderr)
        return 2
    if args.print:
        print(json.dumps(snap, ensure_ascii=False, indent=1))
    else:
        models = ", ".join(snap.get("models") or []) or "—"
        print(f"snapshot → {os.path.expanduser(args.out)} · models: {models} · balances: {snap.get('balances')}")
    print(f"ok {len(json.dumps(snap))} bytes", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
