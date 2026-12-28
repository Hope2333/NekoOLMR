#!/usr/bin/env python3
"""NekoRouter 插件：OpenCode(Zen) 反代 + 管理面状态。

移植自私有仓 `Hope2333/nekorouter`（`gateway/forward.py`）的要点：
- canonical 头矩阵：Authorization / User-Agent（完整 opencode/ai-sdk/runtime 格式）/
  x-opencode-client / x-opencode-project；入站鉴权/UA/会话头一律剥离。
- 免费模型（`*-free` / `big-pickle`）出站统一 Bearer public（匿名 lane）。
- 上游 base 默认 `https://opencode.ai/zen/v1`，可配置；代理默认本机 7890。
- 流式透传（text/event-stream），非流式整流后返回。

本模块不 import gateway（纯逻辑 + httpx），便于单测与复用。
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

try:
    from gateway.notify import url_public_allowed  # noqa: E402
except ModuleNotFoundError as _ntf_mnfe:  # noqa: F821
    if _ntf_mnfe.name not in ("gateway", "gateway.notify", "notify"):
        raise
    from notify import url_public_allowed  # type: ignore[no-redef]  # noqa: E402

META = {
    "id": "nekorouter",
    "name": "NekoRouter",
    "version": "1.0.0",
    "description": "高级网络控制 + OpenCode(Zen) 反代（/zen/v1/*）",
    "page": "nr",
}

DEFAULTS: dict[str, Any] = {
    "upstream_base": "https://opencode.ai/zen/v1",
    "api_key": "public",
    "proxy": "http://127.0.0.1:7890",
    "opencode_version": "1.18.30",
    "timeout_s": 300,
    "free_only": True,
}

_STATS: dict[str, Any] = {
    "requests": 0,
    "errors": 0,
    "last_ms": 0,
    "last_status": 0,
    "last_ts": 0.0,
    "last_error": "",
    "models_cache": [],
    "models_ts": 0.0,
}


def cfg_of(reg_data: dict[str, Any]) -> dict[str, Any]:
    """读取插件配置（合并默认 + 类型收敛）。"""
    plugins = reg_data.get("plugins") if isinstance(reg_data, dict) else None
    entry = plugins.get(META["id"]) if isinstance(plugins, dict) else None
    raw = dict(entry or {})
    conf = dict(raw.get("config") or {})
    out = {**DEFAULTS, **{k: v for k, v in conf.items() if k in DEFAULTS}}
    out["timeout_s"] = _int_range(out.get("timeout_s"), 1, 3600, DEFAULTS["timeout_s"])
    out["free_only"] = _as_bool(out.get("free_only"), True)
    for key in ("upstream_base", "proxy", "opencode_version", "api_key"):
        out[key] = str(out.get(key) or "").strip()
    return out


def sanitize_config(patch: dict[str, Any]) -> dict[str, Any]:
    """校验并归一化配置补丁；非法值抛 ValueError。"""
    out: dict[str, Any] = {}
    if "upstream_base" in patch:
        base = str(patch["upstream_base"] or "").strip().rstrip("/")
        if not (base.startswith("http://") or base.startswith("https://")):
            raise ValueError("upstream_base 必须是 http(s) URL")
        if len(base) > 300:
            raise ValueError("upstream_base 过长")
        if not url_public_allowed(base):
            raise ValueError("upstream_base 不允许指向私网/回环/元数据地址")
        out["upstream_base"] = base
    if "proxy" in patch:
        proxy = str(patch["proxy"] or "").strip()
        if proxy and not (proxy.startswith("http://") or proxy.startswith("https://") or proxy.startswith("socks5://")):
            raise ValueError("proxy 必须是 http(s)/socks5 URL 或留空")
        if len(proxy) > 200:
            raise ValueError("proxy 过长")
        out["proxy"] = proxy
    if "api_key" in patch:
        key = str(patch["api_key"] or "").strip()
        if len(key) > 200 or "\n" in key or "\r" in key:
            raise ValueError("api_key 非法")
        out["api_key"] = key or "public"
    if "opencode_version" in patch:
        ver = str(patch["opencode_version"] or "").strip()
        if not ver or len(ver) > 40 or not all(c.isalnum() or c in ".-_" for c in ver):
            raise ValueError("opencode_version 非法")
        out["opencode_version"] = ver
    if "timeout_s" in patch:
        out["timeout_s"] = _int_range(patch["timeout_s"], 1, 3600, DEFAULTS["timeout_s"])
    if "free_only" in patch:
        out["free_only"] = _as_bool(patch["free_only"], True)
    return out


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return default


def _int_range(value: Any, lo: int, hi: int, default: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _ua(cfg: dict[str, Any]) -> str:
    ver = cfg.get("opencode_version") or DEFAULTS["opencode_version"]
    return f"opencode/{ver} ai-sdk/provider-utils/4.0.23 runtime/bun/1.3.14"


def canonical_headers(cfg: dict[str, Any], *, model: str | None = None, inbound_auth: str | None = None) -> dict[str, str]:
    """出站头（免费模型 Bearer public；其它用配置 api_key，绝不转发入站 Authorization）。"""
    if model and is_free_model(model):
        auth = "Bearer public"
    else:
        auth = f"Bearer {cfg.get('api_key') or 'public'}"
    if not auth.lower().startswith("bearer "):
        auth = f"Bearer {auth}"
    return {
        "Authorization": auth,
        "User-Agent": _ua(cfg),
        "x-opencode-client": "cli",
        "x-opencode-project": "global",
    }


def is_free_model(model: str | None) -> bool:
    name = (model or "").strip()
    return name.endswith("free") or name == "big-pickle"


def _proxy(cfg: dict[str, Any]) -> str | None:
    proxy = str(cfg.get("proxy") or "").strip()
    return proxy or None


def upstream_url(cfg: dict[str, Any], tail: str, query: str = "") -> str:
    base = str(cfg.get("upstream_base") or DEFAULTS["upstream_base"]).rstrip("/")
    rest = tail.lstrip("/")
    # 客户端按 OpenAI 习惯请求 /zen/v1/...；若上游 base 已含 /v1，去掉重复段
    if base.endswith("/v1") and rest.startswith("v1/"):
        rest = rest[3:]
    url = f"{base}/{rest}" if rest else base
    if query:
        url = f"{url}?{query}"
    return url


async def fetch_models(cfg: dict[str, Any]) -> dict[str, Any]:
    """拉取上游模型列表（带 canonical 两头）。"""
    if not url_public_allowed(cfg.get("upstream_base") or DEFAULTS["upstream_base"]):
        return {"ok": False, "status": 0, "ms": 0, "error": "upstream_base 不允许（私网/回环/元数据地址）"}
    url = upstream_url(cfg, "models")
    t0 = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=30.0, proxy=_proxy(cfg)) as client:
            resp = await client.get(url, headers=canonical_headers(cfg))
        ms = int((time.monotonic() - t0) * 1000)
        if resp.status_code >= 400:
            return {"ok": False, "status": resp.status_code, "ms": ms, "error": resp.text[:300]}
        data = resp.json()
        items = data.get("data") if isinstance(data, dict) else data
        rows = []
        for item in items or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            mid = str(item["id"])
            rows.append(
                {
                    "id": mid,
                    "name": str(item.get("name") or mid),
                    "owned_by": str(item.get("owned_by") or ""),
                    "free": is_free_model(mid),
                    "ctx": item.get("context_length") or item.get("context_window") or 0,
                }
            )
        _STATS["models_cache"] = rows
        _STATS["models_ts"] = time.time()
        return {"ok": True, "status": resp.status_code, "ms": ms, "count": len(rows), "models": rows}
    except Exception as exc:  # noqa: BLE001
        ms = int((time.monotonic() - t0) * 1000)
        return {"ok": False, "status": 0, "ms": ms, "error": f"{type(exc).__name__}: {exc}"[:300]}


async def open_upstream(
    cfg: dict[str, Any],
    *,
    method: str,
    tail: str,
    body: bytes,
    content_type: str,
    query: str,
    model: str | None,
    inbound_auth: str | None,
) -> tuple[httpx.AsyncClient, httpx.Response]:
    """发起上游请求（流式 send，调用方负责关闭 client/response）。"""
    if not url_public_allowed(cfg.get("upstream_base") or DEFAULTS["upstream_base"]):
        raise ValueError("upstream_base 不允许（私网/回环/元数据地址）")
    url = upstream_url(cfg, tail, query)
    headers = canonical_headers(cfg, model=model, inbound_auth=inbound_auth)
    if content_type:
        headers["Content-Type"] = content_type
    timeout = httpx.Timeout(float(cfg.get("timeout_s") or DEFAULTS["timeout_s"]), connect=30.0)
    client = httpx.AsyncClient(timeout=timeout, proxy=_proxy(cfg))
    try:
        request = client.build_request(method, url, headers=headers, content=body or None)
        response = await client.send(request, stream=True)
    except Exception:
        await client.aclose()
        raise
    _STATS["requests"] += 1
    _STATS["last_status"] = response.status_code
    return client, response


def stats_view(cfg: dict[str, Any]) -> dict[str, Any]:
    return {
        "requests": _STATS["requests"],
        "errors": _STATS["errors"],
        "last_ms": _STATS["last_ms"],
        "last_status": _STATS["last_status"],
        "last_ts": _STATS["last_ts"],
        "last_error": _STATS["last_error"],
        "models": list(_STATS["models_cache"]),
        "models_ts": _STATS["models_ts"],
        "upstream": {
            "base": cfg.get("upstream_base"),
            "proxy": cfg.get("proxy") or "",
            "api_key": "public" if (cfg.get("api_key") or "") == "public" else "set",
            "opencode_version": cfg.get("opencode_version"),
            "timeout_s": cfg.get("timeout_s"),
        },
    }


def note_result(status: int, ms: int, error: str = "") -> None:
    _STATS["last_ms"] = ms
    _STATS["last_status"] = status
    _STATS["last_ts"] = time.time()
    _STATS["last_error"] = error[:300] if error else ""
    if status >= 400 or error:
        _STATS["errors"] += 1


def model_from_body(body: bytes) -> str | None:
    try:
        data = json.loads(body or b"{}")
    except Exception:  # noqa: BLE001
        return None
    if isinstance(data, dict):
        model = data.get("model")
        return str(model) if model else None
    return None