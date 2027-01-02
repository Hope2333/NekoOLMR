#!/usr/bin/env python3
"""Multi-dialect LLM gateway: one port, OpenAI / Anthropic / Ollama / Gemini shapes."""

from __future__ import annotations

import asyncio
import concurrent.futures
import inspect
import ipaddress
import ctypes
import hashlib
import json
import logging
import math
import os
import re
import shutil
import socket
import subprocess
import sys, tempfile
import threading
import contextvars
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

log = logging.getLogger("neko.gateway")


def _setup_logging() -> None:
    """配置 gateway 日志：stderr 单 handler，级别由 NEKO_LOG_LEVEL（默认 INFO）。"""
    level = getattr(logging, os.environ.get("NEKO_LOG_LEVEL", "INFO").upper(), logging.INFO)
    log.setLevel(level)
    if not any(getattr(h, "_neko_gateway", False) for h in log.handlers):
        handler = logging.StreamHandler(sys.stderr)
        handler._neko_gateway = True  # type: ignore[attr-defined]
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        log.addHandler(handler)
    log.propagate = False


_setup_logging()

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)
from neko_config import resolve_bin, resolve_file  # noqa: E402

try:
    from gateway.notify import url_public_allowed as _public_url_allowed  # noqa: E402
except ModuleNotFoundError as _ntf_mnfe:  # noqa: F821
    if _ntf_mnfe.name not in ("gateway", "gateway.notify"):
        raise
    from notify import url_public_allowed as _public_url_allowed  # type: ignore[no-redef]  # noqa: E402

try:
    from gateway.state import create_state  # noqa: E402
except ImportError:  # 脚本模式：gateway 包未建立时回落顶层模块
    from state import create_state  # type: ignore[no-redef]  # noqa: E402
# 平台能力探测层（P0.3）：脚本模式下 gateway 命名空间被遮蔽 → 回落顶层模块。
try:
    from gateway import capabilities as _capabilities  # noqa: E402
except ImportError:
    import capabilities as _capabilities  # type: ignore[no-redef]  # noqa: E402

# 可变状态容器集中在 state.py；下方仍以原模块名绑定，monkeypatch 缝零改动。
_state = create_state()

REG_PATH = resolve_file(
    "registry.json", "GATEWAY_REGISTRY", default=os.path.join(_HERE, "registry.json")
)
_ORIG_REG_PATH = REG_PATH  # 测试 seam 判定基准（REG_PATH 被改写=测试重定向）
_REGISTRY_WRITE_LOCK = _state.registry_write_lock  # 串行化并发写盘（多 UI 端点可同时改 registry）
LLAMA_BIN = resolve_bin("llama-server", "GATEWAY_LLAMA_BIN")
if not os.path.exists(LLAMA_BIN):
    log.warning(
        f"[gateway] llama-server 未找到（当前值 {LLAMA_BIN!r}）；本地档位不可用。"
        "请设置 GATEWAY_LLAMA_BIN 或把 llama-server 放入 PATH。",
    )
HOST = os.environ.get("GATEWAY_HOST", "127.0.0.1")
PORT = int(os.environ.get("GATEWAY_PORT", "8100"))
GATEWAY_NAME = os.environ.get("GATEWAY_NAME", "NekoOLMR")
# 在线 429 / RPS 退避重试策略
RETRY_CAP_SECONDS = float(os.environ.get("GATEWAY_RETRY_CAP", "30"))
RETRY_BASE_SECONDS = float(os.environ.get("GATEWAY_RETRY_BASE", "1.0"))
FAILOVER_ENABLED = os.environ.get("GATEWAY_FAILOVER", "1") not in ("0", "false", "no")
# 拒答/内容过滤自动重试（refusal / content_filter / 安全检查错误）：
# 默认开启；同后端最多重试 REFUSAL_RETRY_MAX 次，耗尽后再走 failover（若模型未钉死且 FAILOVER_ENABLED）。
REFUSAL_RETRY = os.environ.get("NEKO_REFUSAL_RETRY", "1").strip().lower() not in ("0", "false", "no", "off")
try:
    REFUSAL_RETRY_MAX = max(0, int(float(os.environ.get("NEKO_REFUSAL_RETRY_MAX", "2") or 2)))
except Exception:  # noqa: BLE001
    REFUSAL_RETRY_MAX = 2
SESSION_AFFINITY_TTL = float(os.environ.get("GATEWAY_SESSION_TTL", "300"))
# 上游 HTTP 客户端默认超时（秒）；沙盒用 NEKO_UPSTREAM_TIMEOUT=2 压缩 hang 探针。
UPSTREAM_TIMEOUT = float(os.environ.get("NEKO_UPSTREAM_TIMEOUT", "1800") or 1800)
# key_path 白名单根（resolve 后必须落在这两个目录内，防任意文件读当密钥外发）
_SECRET_PATH_ROOTS = ("~/.secrets", "~/.config/neko-olmr")


def _secret_path_allowed(path: Any) -> bool:
    """key_path 白名单：~ 展开并 resolve 后必须位于 ~/.secrets 或 ~/.config/neko-olmr 内。

    先 resolve（解析 symlink 与 ``..``）再做包含判断，任何逃出白名单的路径一律拒绝。
    """
    raw = str(path or "").strip()
    if not raw:
        return False
    try:
        resolved = Path(expand(raw)).resolve()
        for root in _SECRET_PATH_ROOTS:
            root_res = Path(expand(root)).resolve()
            if resolved == root_res or root_res in resolved.parents:
                return True
    except (OSError, ValueError, RuntimeError):
        return False
    return False


def _key_path_error(path: Any) -> str | None:
    """校验 key_path（支持分号/逗号多路径）。返回中文错误消息或 None（通过）。"""
    if path is None or str(path).strip() == "":
        return None
    for part in re.split(r"[;,]", str(path)):
        part = part.strip()
        if part and not _secret_path_allowed(part):
            return (
                f"key_path 不允许：{part}（仅允许 ~/.secrets/ 或 "
                "~/.config/neko-olmr/ 内的密钥文件）"
            )
    return None


def _cfg_key_path_error(cfg: Any) -> str | None:
    """校验 cfg 里的 key_path 与 accounts[].key_path 是否都在白名单内。"""
    if not isinstance(cfg, dict):
        return None
    err = _key_path_error(cfg.get("key_path"))
    if err:
        return err
    accs = cfg.get("accounts")
    if isinstance(accs, list):
        for acc in accs:
            if isinstance(acc, dict):
                err = _key_path_error(acc.get("key_path"))
                if err:
                    return err
    return None


def _load_api_keys(path: Any) -> list[str]:
    """从 key_path 读取 1..N 个 API key（分号分隔路径，惰性调用，绝不打印 key 本体）。

    ``key_path`` 可为单路径，或 ``~/.secrets/a;~/.secrets/b;~/.secrets/c``。
    空/缺失文件及白名单外路径被跳过；全部失败返回空列表。轮转由 Backend.rotate_key 负责。
    """
    if not path:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[;,]", str(path)):
        part = part.strip()
        if not part or part in seen:
            continue
        seen.add(part)
        if not _secret_path_allowed(part):
            continue
        try:
            with open(expand(part)) as fh:
                key = fh.read().strip()
            if key:
                out.append(key)
        except OSError:
            continue
    return out


def _load_api_key(path: Any) -> str | None:
    """兼容旧单-key 调用：返回第一个 key（多 key 用 _load_api_keys）。"""
    keys = _load_api_keys(path)
    return keys[0] if keys else None

# registry v2 加载器（t2/t5）：双模式导入仿 netctl——包模式（uvicorn/tests）走
# gateway.registry；脚本模式（python gateway/gateway.py，gateway.py 遮蔽 gateway
# 命名空间包）回落顶层 registry。仅在缺失的是被遮蔽的 package 时才回落。
try:
    from gateway.registry import Registry as _Registry  # noqa: E402
    from gateway.registry import RegistryConflict as _RegistryConflict  # noqa: E402
    from gateway.registry import RegistryMissing as _RegistryMissing  # noqa: E402
    from gateway.registry import FROZEN_FIELDS as _FROZEN_FIELDS  # noqa: E402
    from gateway.registry import load as _registry_load  # noqa: E402
except ModuleNotFoundError as _reg_mnfe:  # noqa: F821
    if _reg_mnfe.name not in ("gateway", "gateway.registry"):
        raise
    from registry import Registry as _Registry  # type: ignore[no-redef]  # noqa: E402
    from registry import RegistryConflict as _RegistryConflict  # type: ignore[no-redef]  # noqa: E402
    from registry import RegistryMissing as _RegistryMissing  # type: ignore[no-redef]  # noqa: E402
    from registry import FROZEN_FIELDS as _FROZEN_FIELDS  # type: ignore[no-redef]  # noqa: E402
    from registry import load as _registry_load  # type: ignore[no-redef]  # noqa: E402

# 提供者绕行四态（proxy_mode）纯逻辑模块，导入策略同上。
try:
    from gateway import proxy_mode as _proxy_mode  # noqa: E402
except ImportError:
    import proxy_mode as _proxy_mode  # type: ignore[no-redef]  # noqa: E402

# GP 自动编组（t13）：纯逻辑模块，导入策略同上。
# 注意：生产脚本模式（python gateway/gateway.py）下 gateway 命名空间可能被遮蔽，
# `from gateway import gp` 抛的是 **ImportError（循环导入）** 而非 ModuleNotFoundError
# ——必须接 ImportError 基类，否则服务 crash-loop（t13 事故实证）。
try:
    from gateway import gp as _gp  # noqa: E402
except ImportError:
    import gp as _gp  # type: ignore[no-redef]  # noqa: E402

# /GP/ 镜像作用域（t14）：前缀改写中间件 + GP 模型翻译；导入策略同上。
try:
    from gateway import gp_scope as _gp_scope  # noqa: E402
except ImportError:
    import gp_scope as _gp_scope  # type: ignore[no-redef]  # noqa: E402

# 蓝图节点图编译器（Blender 式）：graph JSON -> retry/limits；导入策略同上。
try:
    from gateway import bluegraph as _bluegraph  # noqa: E402
except ImportError:
    import bluegraph as _bluegraph  # type: ignore[no-redef]  # noqa: E402

# 配置编辑器辅助层（schema/handbook/completion/lint）；纯逻辑不 import gateway。
try:
    from gateway import config_api as _config_api  # noqa: E402
except ImportError:
    import config_api as _config_api  # type: ignore[no-redef]  # noqa: E402

# 退化生成保护（隐藏内置全局规则）：重复循环 -> 截断清理 -> 单次接续。
try:
    from gateway import degenerate as _degenerate  # noqa: E402
except ImportError:
    import degenerate as _degenerate  # type: ignore[no-redef]  # noqa: E402

# 拒答/内容过滤检测（200 响应里的 refusal/content_filter 与 400 安全检查错误）。
try:
    from gateway import refusal as _refusal  # noqa: E402
except ImportError:
    import refusal as _refusal  # type: ignore[no-redef]  # noqa: E402

# 遥测块存储（原始调用 / 分钟聚合，按固定块大小落盘，保留期与容量可配）。
try:
    from gateway import telemetry as _telemetry  # noqa: E402
except ImportError:
    import telemetry as _telemetry  # type: ignore[no-redef]  # noqa: E402

# 官方价估值器（理论费用 = 全价；实际花费 = 计入缓存读/写折扣；别名与上下文分档自动解析）。
try:
    from gateway import costing as _costing  # noqa: E402
except ImportError:
    import costing as _costing  # type: ignore[no-redef]  # noqa: E402

# DeepSeek V4 精确 token 计数（可选：tokenizers 库可用时启用，缺失自动回落启发式）。
try:
    from gateway import token_count as _token_count  # noqa: E402
except ImportError:
    import token_count as _token_count  # type: ignore[no-redef]  # noqa: E402

# 可选插件框架 + NekoRouter 插件（插件处理器内部做运行时门禁，启停无需重启）。
try:
    from gateway import plugins as _plugins  # noqa: E402
    from gateway import plugin_nekorouter as _nr  # noqa: E402
except ImportError:
    import plugins as _plugins  # type: ignore[no-redef]  # noqa: E402
    import plugin_nekorouter as _nr  # type: ignore[no-redef]  # noqa: E402

# 团组解析器（t12）：kind 分派（t16 起 T1 走 vram-tier 专属选档）。
try:
    from gateway import teams as _teams  # noqa: E402
except ImportError:
    import teams as _teams  # type: ignore[no-redef]  # noqa: E402

REG = _registry_load(REG_PATH)


def expand(path: Any) -> str:
    return os.path.expanduser(str(path))


# --------------------------------------------------------------------------- #
# registry schema 预留字段（todo 15）：多帐号 / 编组 / 暴露策略 —— 只接受不实现。
# 这些字段被允许写入并原样保留，但**不参与**路由决策（路由仍按 backend/
# model_prefix/resolve）。默认值仅语义（accounts=[]、exposure="group"、
# priority=0），不注入、不读取。非法值启动即报错，不静默接受。
# --------------------------------------------------------------------------- #
_RESERVED_FIELDS = ("accounts", "exposure", "priority", "canonical_model_id")


def _validate_reserved_fields(cfg: dict, name: str = "") -> str | None:
    """校验预留字段类型。返回错误消息或 None（通过）。"""
    tag = f"（模型 {name}）" if name else ""
    accounts = cfg.get("accounts")
    if accounts is not None and not isinstance(accounts, list):
        return f"accounts 须为 list（预留字段，当前忽略）{tag}"
    exposure = cfg.get("exposure")
    if exposure is not None and exposure not in ("group", "raw"):
        return f"exposure 须为 'group' 或 'raw'（预留字段，当前忽略）{tag}"
    priority = cfg.get("priority")
    if priority is not None and (not isinstance(priority, int) or isinstance(priority, bool)):
        return f"priority 须为 int（预留字段，当前忽略）{tag}"
    canonical = cfg.get("canonical_model_id")
    if canonical is not None and not isinstance(canonical, str):
        return f"canonical_model_id 须为 str（预留字段，当前忽略）{tag}"
    alias = cfg.get("alias")
    if alias is not None and not (isinstance(alias, str) or (isinstance(alias, list) and all(isinstance(a, str) for a in alias))):
        return f"alias 须为字符串或字符串数组（模型别名）{tag}"
    return None


MODELS: dict[str, Any] = REG.models()
for _mname, _mcfg in list(REG.get("models", {}).items()) + list(REG.get("image_models", {}).items()):
    _merr = _validate_reserved_fields(_mcfg, _mname)
    if _merr:
        raise ValueError(f"registry 校验失败: {_merr}")
IDLE = float(os.environ.get("GATEWAY_IDLE", REG.get("idle_seconds", 300)))
POOL = REG.get("port_pool", [8310, 8399])
ALIASES = {
    "bonsai": REG["default"],
    "default": REG["default"],
    "2b": "bonsai-2b",
    "4b": "bonsai-4b",
    "9b": "bonsai-9b",
    "27b": "bonsai-27b",
    "t1": "bonsai2-t1",
}
# 团组别名（t16）：`bonsai2-t1` 现在是 teams.T1 的别名壳，选档由团组 kind 分派。
TEAM_ALIASES = {
    "bonsai2-t1": "T1",
    "t1": "T1",
}


def _die_with_parent() -> None:
    if sys.platform.startswith("linux"):  # 非 Linux 无 prctl(PDEATHSIG)：降级「父死子不随退」no-op
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, 9)


def _account_label(cfg: dict[str, Any], backend: Any) -> str:
    """限额分桶的帐号标签：模型级 account 优先，其次后端 accounts 轮转标签。"""
    a = cfg.get("account")
    if a:
        return str(a)
    try:
        return backend.account_name() or ""
    except Exception:
        return ""


class Backend:
    def __init__(self, name: str, cfg: dict[str, Any]) -> None:
        self.name = name
        self.cfg = cfg
        self.proc: subprocess.Popen | None = None
        self.port: int | None = None
        self.last_used = time.monotonic()
        self.active = 0
        self.lock = asyncio.Lock()
        # 在线后端的 429/RPS 退避：上次触发限流时间、下次可放行时间、惰性解析的 API key
        self.rps_cooldown_until = 0.0
        self.rps_last = 0.0
        self._api_key: str | None = None
        # 多 API key（key_path 分号分隔）：_api_keys 惰性加载，_key_idx 轮转游标
        self._api_keys: list[str] | None = None
        self._key_labels: list[str] = []
        self._key_idx = 0
        # 是否以多模态（mmproj）方式加载；默认纯文本以省显存给 KV
        self.vision = False

    @property
    def static(self) -> bool:
        return self.cfg.get("backend") == "static"

    @property
    def online(self) -> bool:
        return self.cfg.get("backend") == "online"

    def alive(self) -> bool:
        # 在线后端没有本地进程；静态后端同理视为常驻
        return self.static or self.online or (self.proc is not None and self.proc.poll() is None)

    def _keys(self) -> list[str]:
        if self._api_keys is None:
            pairs = self._key_pairs()
            self._api_keys = [k for _, k in pairs]
            self._key_labels = [lbl for lbl, _ in pairs]
        return self._api_keys

    def _key_pairs(self) -> list[tuple[str, str]]:
        """[(帐号标签, key)]。cfg.accounts 优先（每帐号自有 key_path，可分号多文件）；
        缺省回退 key_path 单帐号「主」。从不打印 key 本体。"""
        pairs: list[tuple[str, str]] = []
        accts = self.cfg.get("accounts")
        if isinstance(accts, list):
            for a in accts:
                if isinstance(a, dict):
                    label = str(a.get("name") or "帐号")
                    kp = a.get("key_path") or a.get("key")
                    for k in _load_api_keys(kp):
                        pairs.append((label, k))
        if not pairs:
            for k in _load_api_keys(self.cfg.get("key_path")):
                pairs.append(("主", k))
        return pairs

    def account_name(self) -> str:
        """当前轮转游标所指帐号标签；无帐号数据返回空串。"""
        if self._api_keys is None:
            self._keys()
        labels = self._key_labels
        if not labels:
            return ""
        return labels[self._key_idx % len(labels)]

    def api_key(self) -> str | None:
        keys = self._keys()
        if not keys:
            return None
        return keys[self._key_idx % len(keys)]

    def rotate_key(self) -> bool:
        """切到下一个 API key（限流/鉴权失败时调用）。有 >1 key 才生效，返回是否切换。"""
        keys = self._keys()
        if len(keys) <= 1:
            return False
        self._key_idx = (self._key_idx + 1) % len(keys)
        return True

    def key_count(self) -> int:
        return len(self._keys())

    def headers(self) -> dict[str, str]:
        if self.online:
            headers: dict[str, str] = {}
            key = self.api_key()
            if key:
                headers["Authorization"] = f"Bearer {key}"
            return headers
        return {}

    @property
    def proxy(self) -> str | None:
        """出站代理，仅对在线后端生效。

        优先取该后端 cfg 里的 proxy，其次 GATEWAY_HTTP_PROXY 环境变量。
        本地后端一律直连（127.0.0.1 走代理只会更慢且可能失败）。
        """
        if not self.online:
            return None
        return self.cfg.get("proxy") or os.environ.get("GATEWAY_HTTP_PROXY") or None

    def base(self) -> str:
        if self.static:
            return str(self.cfg["url"]).rstrip("/")
        if self.online:
            return str(self.cfg.get("base_url", "")).rstrip("/")
        return f"http://127.0.0.1:{self.port}/v1"


BACKENDS = {name: Backend(name, cfg) for name, cfg in MODELS.items()}


# Bonsai2 T1 显卡资源路由器：按 nvidia-smi 余显存 + 在跑后端数 + 请求上下文动态选档。
# 档位显存估算（MiB，含 KV 头寸）：27b=7487, 9b=6020, 4b=4975, 2b=2780。
T1_ESTIMATES = {
    "bonsai-27b": 7487,
    "bonsai-27b-long": 7487,
    "bonsai-9b": 6020,
    "bonsai-4b": 4975,
    "bonsai-2b": 2780,
}
T1_DOWNGRADE = {
    "bonsai-27b": "bonsai-9b",
    "bonsai-27b-long": "bonsai-9b",
    "bonsai-9b": "bonsai-4b",
    "bonsai-4b": "bonsai-2b",
    "bonsai-2b": "bonsai-2b",
}


# ---- T1 二维阶梯（2026-11-28 重设计）：模型档 × 上下文档 --------------------
# 旧实现用「固定大 ctx + 拍脑袋阈值（7600/6200/4200）」：每档都按 256K 启动，
# KV 把显存吃光（9B 实测 5954 MiB，其中 KV ~2921 MiB），于是只能被迫降档，
# 余量大量浪费。新设计按「权重 + 实际需要的 KV」精确计算，让 free 用满。
#
# 实测（8188 MiB GPU，q4_0 KV，kv_unified）：
#   2b Q2_0 521 + mmproj Q8 347 = 868 MiB
#   4b Q2_0 1155 + mmproj Q8 349 = 1504 MiB
#   9b Q2_0 2438 + mmproj Q8 595 = 3033 MiB
#   27b PTQ1_0 5671 + mmproj Q8 600 = 6271 MiB
#   KV：9B@262144 实测 2921 MiB → 11.4 KiB/token（统一 KV 池）
# ---- T1 二维阶梯（实测标定：RTX 4060 8GB / Vulkan / q4_0 KV）---------------
# base_mib = 非 KV 常驻（权重 + compute，含少量桌面占用），均实测：
#   9B Q2   32K→2896, 131072→3910   => base 2576, KV 10.0 KiB/token
#   27B PTQ1 32K→6841, 65536→7449   => base 6233, KV 19.0 KiB/token
#   27B-long(FFN 下沉) 131072→7348  => base 4916, KV 19.0 KiB/token
# 4B/2B 按同架构层数/头数缩放估算（10.0 / 3.75 KiB/token）。
# mmproj 只在视觉请求时加载（多数为纯文本），其占显存见 mmproj_mib。
T1_TIERS = (
    # (档位, 最大 ctx, base_mib, kv KiB/token, mmproj_mib)
    ("bonsai-27b",      65536,  6233, 19.0, 0),
    ("bonsai-27b-long", 131072, 4916, 19.0, 0),
    ("bonsai-9b",       262144, 2576, 10.0, 595),
    ("bonsai-4b",       262144, 2104, 10.0, 349),
    ("bonsai-2b",       262144, 1468, 3.75, 347),
)
T1_WEIGHTS = {t: b for t, _m, b, _k, _p in T1_TIERS}
T1_MAX_CTX = {t: m for t, m, _b, _k, _p in T1_TIERS}
T1_KV_KIB = {t: k for t, _m, _b, k, _p in T1_TIERS}
T1_MMPROJ_MIB = {t: p for t, _m, _b, _k, p in T1_TIERS}
T1_CTX_STEPS = (8192, 32768, 131072, 262144)
T1_RESERVE_MIB = 384  # 系统/桌面/DMA 余量
T1_KV_PER_RUNNING_MIB = 128  # 每多一个并发请求的保守余量


def _t1_kv_mib(tier: str, ctx: int) -> int:
    return int(max(0, int(ctx)) * float(T1_KV_KIB.get(tier, 100.0)) / 1024)


def _t1_need_mib(tier: str, ctx: int, vision: bool = False) -> int:
    base = int(T1_WEIGHTS.get(tier, 10**9))
    if vision:
        base += int(T1_MMPROJ_MIB.get(tier, 0))
    return base + _t1_kv_mib(tier, ctx)


def _t1_ctx_for_want(want: int, max_ctx: int) -> int:
    """满足 want 的最小标准 ctx 档，且不超过该档上限（最少 8192）。"""
    want = max(8192, int(want or 0))
    for step in T1_CTX_STEPS:
        if step >= want:
            return min(step, int(max_ctx))
    return min(T1_CTX_STEPS[-1], int(max_ctx))


def _tier_plan(free_mib: int, ctx_hint: int = 0, running: int = 0, vision: bool = False) -> dict[str, Any]:
    """二维选档 + 填满显存：选最强档，再把预算剩余全部换成上下文。

    - 按实测 base + KV 预算，从强到弱找第一个「ctx 够用且放得下」的档。
    - 选定档后 ctx 取「预算能容下的最大值」（按 1024 对齐），而不是最小够用值，
      因此空闲显存几乎全部变成上下文（约 94% VRAM 利用率）。
    - vision=True 时把 mmproj 计入 base（纯文本请求不带 mmproj，省 ~600MiB）。
    """
    free = int(free_mib or 0)
    want = max(8192, int(ctx_hint or 0))
    reserve = T1_RESERVE_MIB + max(0, int(running or 0)) * T1_KV_PER_RUNNING_MIB
    budget = free - reserve
    reasons = [f"free={free}MiB want_ctx={want} running={int(running or 0)} vision={bool(vision)} budget={budget}MiB"]
    for tier, max_ctx, base, kv, mm in T1_TIERS:
        if want > max_ctx:
            continue
        if vision and int(mm) <= 0:
            continue  # 该档没有 mmproj，无法处理图像
        if tier == "bonsai-27b-long" and want <= T1_MAX_CTX["bonsai-27b"]:
            # 27b-long 靠 FFN 下沉换长度，明显更慢；只有真的需要 >64K 才用它
            continue
        base_eff = int(base) + (int(mm) if vision else 0)
        min_ctx = _t1_ctx_for_want(want, max_ctx)
        if base_eff + int(min_ctx * kv / 1024) > budget:
            reasons.append(f"{tier} min_ctx={min_ctx} need>{budget}MiB")
            continue
        room = budget - base_eff
        fit = int(room * 1024 / kv) if room > 0 else 0
        ctx = max(min_ctx, min(int(max_ctx), (fit // 1024) * 1024))
        need = base_eff + int(ctx * kv / 1024)
        while ctx > min_ctx and need > budget:
            ctx -= 1024
            need = base_eff + int(ctx * kv / 1024)
        reasons.append(f"{tier}@{ctx} base={base_eff}MiB kv={kv}KiB/t need={need}MiB <= budget")
        return {
            "tier": tier, "ctx": ctx, "need_mib": need, "free_mib": free,
            "budget_mib": budget, "want_ctx": want, "running": int(running or 0),
            "vision": bool(vision), "reasons": reasons,
        }
    # 连最小档都放不下：2b + 最小 ctx（保证可用；仍可能 OOM，由 llama 兜底报错）
    ctx = _t1_ctx_for_want(want, 262144)
    tier = "bonsai-2b"
    need = _t1_need_mib(tier, ctx, vision)
    reasons.append(f"fallback {tier}@{ctx} need={need}MiB（超预算，尽力而为）")
    return {
        "tier": tier, "ctx": ctx, "need_mib": need, "free_mib": free,
        "budget_mib": budget, "want_ctx": want, "running": int(running or 0),
        "vision": bool(vision), "reasons": reasons,
    }


def _tier_ladder(free_mib: int, running: int = 0, vision: bool = False) -> list[dict[str, Any]]:
    """总览面板用：按 _tier_plan 同一预算模型，逐档给出可容纳的最大 ctx 与需求。"""
    free = int(free_mib or 0)
    reserve = T1_RESERVE_MIB + max(0, int(running or 0)) * T1_KV_PER_RUNNING_MIB
    budget = free - reserve
    rows: list[dict[str, Any]] = []
    for tier, max_ctx, base, kv, mm in T1_TIERS:
        base_eff = int(base) + (int(mm) if vision else 0)
        min_ctx = 8192
        need_min = base_eff + int(min_ctx * kv / 1024)
        room = budget - base_eff
        if room <= 0 or need_min > budget:
            rows.append({"name": tier, "ctx": 0, "max_ctx": int(max_ctx),
                         "need_mib": need_min, "fit": False,
                         "mmproj_mib": int(mm), "note": ""})
            continue
        fit_tokens = int(room * 1024 / kv)
        ctx = max(min_ctx, min(int(max_ctx), (fit_tokens // 1024) * 1024))
        need = base_eff + int(ctx * kv / 1024)
        while ctx > min_ctx and need > budget:
            ctx -= 1024
            need = base_eff + int(ctx * kv / 1024)
        note = "需 >64K 时启用" if tier == "bonsai-27b-long" else ""
        rows.append({"name": tier, "ctx": ctx, "max_ctx": int(max_ctx),
                     "need_mib": need, "fit": need <= budget,
                     "mmproj_mib": int(mm), "note": note})
    return rows




T1_HISTORY: deque[dict[str, Any]] = deque(maxlen=120)
_T1_STATE: dict[str, Any] = {"tier": None}

# ---- 稳定选档层（t1 防抖，不改 _tier_decision 的纯快照语义）--------------------
# 背景：resolve() 每个请求都调 _pick_tier；一旦某档加载占了几 GB 显存，raw free 下降，
# 下一请求就选更低档 → 逐级螺旋下降到 2b 且无回升路径。稳定层做三件事：
#   1) 加回「当前加载档」的显存（ensure 会先 terminate 旧档再加载新档，raw free 被重复计入）；
#   2) 连续 2 票 + 冷却窗口才换档，避免抖动；
#   3) 有在飞本地请求时锁定当前档，不在请求中途换档。
T1_STABLE: dict[str, Any] = {"tier": None, "ctx": 0, "candidate": None, "votes": 0, "last_change": 0.0}
# Round12 P0-1：route() 在 async 上下文用 asyncio.to_thread 预取一次 _tier_decision，
# 把结果放进本请求的 ContextVar；_pick_tier → _tier_decision 读到预取即不再 spawn nvidia-smi
# （原实现每个 T1 请求在事件循环线程同步 subprocess.run，阻塞全站）。
_T1_DECISION_CTX: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("neko_t1_decision", default=None)


async def _prefetch_t1_decision(raw_model: str | None, ctx_hint: int) -> contextvars.Token | None:
    low = str(raw_model or "").lower()
    if low in ("bonsai2-t1", "t1"):
        d = await asyncio.to_thread(_tier_decision, ctx_hint, True)
        return _T1_DECISION_CTX.set(d)
    return None
T1_DEBOUNCE_VOTES = 2
T1_CHANGE_COOLDOWN_S = 20.0
# 全局本地启动锁：所有本地档共一把，杜绝并发 ensure 交错启动/互相 terminate 多个 llama 进程。
_LOCAL_LAUNCH_LOCK = asyncio.Lock()
T1_LADDER_ORDER = ["bonsai-2b", "bonsai-4b", "bonsai-9b", "bonsai-27b", "bonsai-27b-long"]


def _loaded_local_tier() -> str | None:
    """当前实际存活的 T1 档本地后端名（T1_ESTIMATES 的键之一），无则 None。"""
    for name in T1_ESTIMATES:
        b = BACKENDS.get(name)
        if b is not None and b.proc is not None and b.proc.poll() is None:
            return name
    return None


def _record_stable_tier(new_tier: str, decision: dict[str, Any], reason: str, previous: str | None = None, ctx: int | None = None) -> None:
    """把稳定档的实际切换记入 T1_HISTORY（供 overview 历史表展示真实换档）。"""
    if previous is None:
        previous = T1_STABLE.get("tier")
    T1_HISTORY.append({
        "ts": round(time.time(), 1),
        "tier": new_tier,
        "ctx": int(ctx if ctx is not None else (T1_STABLE.get("ctx") or 0)),
        "from": previous,
        "free_mib": int(decision.get("free_mib", 0) or 0),
        "running": int(decision.get("running", 0) or 0),
        "ctx_hint": int(decision.get("ctx_hint", 0) or 0),
        "reasons": list(decision.get("reasons") or []) + [reason],
    })
    log.info(f"[t1-stable] {previous} -> {new_tier} ctx={int(ctx if ctx is not None else (T1_STABLE.get('ctx') or 0))} ({reason})")


def _tier_for_free(free_mib: int, ctx_hint: int = 0, running: int = 0) -> str:
    """纯函数：给定可用显存/上下文/在跑数 → 档位。走二维阶梯 `_tier_plan`，
    供稳定层用「加回已加载档显存」后的 free 重算无偏档位；无 I/O、无副作用。"""
    return _tier_plan(free_mib, ctx_hint, running)["tier"]


def _tier_ctx_for_free(free_mib: int, ctx_hint: int = 0, running: int = 0) -> int:
    """纯函数：与 `_tier_for_free` 同一规划下的上下文档。"""
    return int(_tier_plan(free_mib, ctx_hint, running)["ctx"])


def _running_local_count() -> int:
    """当前存活的本地（非 static/online）后端数。"""
    return sum(
        1 for b in BACKENDS.values()
        if not b.static and not b.online and b.proc is not None and b.proc.poll() is None
    )


def _tier_decision(ctx_hint: int = 0, quiet: bool = False) -> dict[str, Any]:
    if quiet:
        pre = _T1_DECISION_CTX.get()
        if pre is not None and int(pre.get("ctx_hint", -1) or 0) == int(ctx_hint or 0):
            return pre  # Round12 P0-1：本请求已由 route() 在线程里预取，不再事件循环内 spawn
    try:
        out = _capabilities.run_cmd("gpu", [
            _capabilities._BINARIES["gpu"], "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            timeout=5)
        free = int(out.stdout.strip().splitlines()[0])
    except Exception:
        free = 0
    running = sum(
        1 for b in BACKENDS.values()
        if not b.static and not b.online and b.proc is not None and b.proc.poll() is None
    )
    if free >= 7600:
        tier = "bonsai-27b"
    elif free >= 6200:
        tier = "bonsai-9b"
    elif free >= 4200:
        tier = "bonsai-4b"
    else:
        tier = "bonsai-2b"
    reasons = [f"free={free}MiB -> {tier}"]
    if tier == "bonsai-27b" and ctx_hint > 8192:
        tier = "bonsai-27b-long"
        reasons.append(f"ctx_want={ctx_hint} > 8192 -> long")
    if running >= 2:
        tier = T1_DOWNGRADE[tier]
        reasons.append(f"running={running} >= 2 -> downgrade {tier}")
    if free < T1_ESTIMATES[tier] + 512:
        tier = T1_DOWNGRADE[tier]
        reasons.append(f"free < estimate+512 -> downgrade {tier}")
    if not quiet:
        log.info(f"[t1] free={free}MiB running={running} ctx_want={ctx_hint} -> {tier}")
    previous = _T1_STATE["tier"]
    if previous != tier:
        _T1_STATE["tier"] = tier
        if quiet:
            # 稳定层调用：raw 变化不代表实际换档，历史由 _pick_tier 的稳定档变化统一记录。
            return {"tier": tier, "free_mib": free, "running": running, "ctx_hint": ctx_hint, "reasons": reasons}
        T1_HISTORY.append({
            "ts": round(time.time(), 1),
            "tier": tier,
            "from": previous,
            "free_mib": free,
            "running": running,
            "ctx_hint": ctx_hint,
            "reasons": reasons,
        })
    return {"tier": tier, "free_mib": free, "running": running, "ctx_hint": ctx_hint, "reasons": reasons}


def _pick_tier(ctx_hint: int = 0, vision: bool = False) -> str:
    """稳定选档：在 _tier_decision 原始快照之上加防抖/加回已加载显存/在飞锁定。

    - 有在飞本地请求（任一本地后端 active>0）时锁定当前档，避免请求中途换档导致
      ensure() terminate 正在服务的进程。
    - 计算无偏 free = raw free + 当前已加载档的显存估算（ensure 加载新档前会释放旧档），
      用 _tier_for_free 重算候选档，消除「加载→free 降→再降档」的螺旋。
    - 换档需连续 T1_DEBOUNCE_VOTES 票且距上次换档 ≥ T1_CHANGE_COOLDOWN_S；冷启动直接采纳。
    """
    # quiet：raw 快照每请求都打印会误导（raw 报 2b 但实际路由用稳定档），
    # 只在实际换稳定档时打印 [t1-stable] 行 + 记历史。
    decision = _tier_decision(ctx_hint, quiet=True)
    raw_tier = decision["tier"]
    # 视觉请求而当前稳定档没有 mmproj → 能力不匹配，必须立即换到有视觉的档
    cap_mismatch = bool(
        vision
        and T1_STABLE["tier"]
        and not (MODELS.get(T1_STABLE["tier"]) or {}).get("mmproj")
    )
    # 在飞本地请求 → 锁定，不换档（能力不匹配例外：本次请求本身可能就在飞）
    in_flight = any(
        not b.static and not b.online and b.active > 0 for b in BACKENDS.values()
    )
    if in_flight and T1_STABLE["tier"] and not cap_mismatch:
        return T1_STABLE["tier"]
    loaded = _loaded_local_tier()
    candidate = raw_tier
    candidate_ctx = 8192
    running = int(decision.get("running", 0) or 0)
    if loaded and loaded in T1_WEIGHTS:
        # 加回已加载档显存：raw free 已扣除该档占用，但 ensure 会先释放它。
        # 用实测权重+KV（而非旧的大估算）重算无偏 free。
        loaded_ctx = int(T1_STABLE.get("ctx") or MODELS.get(loaded, {}).get("ctx") or 8192)
        unbiased_free = int(decision.get("free_mib", 0) or 0) + _t1_need_mib(loaded, loaded_ctx)
        run_eff = max(0, running - 1)  # 已加载档自身不计入并发余量
        plan = _tier_plan(unbiased_free, ctx_hint, run_eff, vision)
        candidate = str(plan["tier"])
        candidate_ctx = int(plan["ctx"])
        if candidate == loaded and candidate_ctx <= loaded_ctx:
            candidate_ctx = loaded_ctx  # 已加载的 ctx 已够用 → 不因小请求重启
    else:
        plan = _tier_plan(int(decision.get("free_mib", 0) or 0), ctx_hint, running, vision)
        candidate = str(plan["tier"])
        candidate_ctx = int(plan["ctx"])
    if candidate_ctx <= 0:
        candidate_ctx = 8192

    stable = T1_STABLE["tier"]
    stable_ctx = int(T1_STABLE.get("ctx") or 0)
    now = time.monotonic()
    if stable is None:
        T1_STABLE.update(tier=candidate, ctx=candidate_ctx, candidate=None, votes=0, last_change=now)
        _record_stable_tier(candidate, decision, "cold-start", previous=None, ctx=candidate_ctx)
        return candidate
    if cap_mismatch and candidate != stable:
        _record_stable_tier(candidate, decision, "vision-capability switch", previous=stable, ctx=candidate_ctx)
        T1_STABLE.update(tier=candidate, ctx=candidate_ctx, candidate=None, votes=0, last_change=now)
        return candidate
    if candidate == stable and candidate_ctx == stable_ctx:
        T1_STABLE.update(candidate=None, votes=0)
        return stable
    # 换档需连续同向票 + 冷却窗口（冷却只对「降档」生效，升档允许更快以缓解持续降级）
    going_down = T1_LADDER_ORDER.index(candidate) < T1_LADDER_ORDER.index(stable) if (
        candidate in T1_LADDER_ORDER and stable in T1_LADDER_ORDER) else False
    # ctx 扩容不算降档（同一模型重启以拿到更大上下文），不受降档冷却约束
    if going_down and candidate != stable and (now - T1_STABLE["last_change"]) < T1_CHANGE_COOLDOWN_S:
        T1_STABLE.update(candidate=None, votes=0)
        return stable
    if candidate == T1_STABLE["candidate"]:
        T1_STABLE["votes"] += 1
    else:
        T1_STABLE.update(candidate=candidate, votes=1)
    if T1_STABLE["votes"] < T1_DEBOUNCE_VOTES:
        return stable
    _record_stable_tier(candidate, decision, f"stable votes={T1_DEBOUNCE_VOTES} (cd={T1_CHANGE_COOLDOWN_S:.0f}s)", previous=stable, ctx=candidate_ctx)
    T1_STABLE.update(tier=candidate, ctx=candidate_ctx, candidate=None, votes=0, last_change=now)
    return candidate


def _pick_router_tier(name: str, cfg: dict[str, Any], ctx_hint: int = 0) -> str | None:
    """通用 Router 选档：tiers（低→高）+ 可选 prefer（优先级序）+ ctx 门槛。

    规则：按 prefer 优先、tiers 顺序取第一个 ctx 足够的档位；ctx_hint 为 0 时
    直接取首选；全不满足时退到 ctx 最大的档。规则纯配置驱动、无副作用。
    """
    tiers = [t for t in (cfg.get("tiers") or []) if t in MODELS]
    if not tiers:
        return None
    prefer = [p for p in (cfg.get("prefer") or []) if p in MODELS]
    ordered = prefer + [t for t in tiers if t not in prefer]
    if ctx_hint:
        cands = [t for t in ordered if int(MODELS[t].get("ctx") or 0) >= ctx_hint]
        if cands:
            return cands[0]
    if ordered:
        if not ctx_hint:
            return ordered[0]
        return max(ordered, key=lambda t: int(MODELS[t].get("ctx") or 0))
    return None


def _is_router_cfg(cfg: dict[str, Any]) -> bool:
    return cfg.get("backend") in ("router", "auto")


def _team_for(name: str) -> dict[str, Any] | None:
    """网关模型名/别名 → 团组视图；不是团组 → None（t16 kind 分派入口）。"""
    team_id = TEAM_ALIASES.get(name, name)
    return _teams.get_team(REG, team_id)


def resolve(name: str | None, ctx_hint: int = 0, vision: bool = False) -> str | None:
    if not name:
        return REG["default"]
    raw = str(name).strip()
    low = raw.lower()
    if raw in MODELS:
        resolved = raw
    elif low in ALIASES:
        resolved = ALIASES[low]
    else:
        # 用户可配置别名：cfg.alias（字符串或列表），精确匹配优先于模糊路径匹配
        alias_hit = None
        for key, cfg in MODELS.items():
            if any(a["id"].lower() == low for a in _alias_entries(cfg)):
                alias_hit = key
                break
        if alias_hit is not None:
            resolved = alias_hit
        else:
            resolved = None
            local_keys = [k for k in MODELS if MODELS[k].get("backend") != "online"]
            for key in local_keys:
                if low == key or low.endswith(key) or key.endswith(low):
                    resolved = key
                    break
            if resolved is None:
                for key in local_keys:
                    if low in key:
                        resolved = key
                        break
            if resolved is None:
                for key, cfg in MODELS.items():
                    if cfg.get("backend") != "online":
                        continue
                    prefixes = cfg.get("model_prefix") or []
                    if any(low.startswith(str(pfx).lower()) for pfx in prefixes):
                        return key
                return None
    team = _team_for(resolved)
    if team is not None and team.get("kind") == _teams.VRAM_TIER:
        member, _reason = _teams.select_for_kind(
            team, REG, ctx_hint=ctx_hint, health=TEAM_HEALTH, vram_selector=lambda c: _pick_tier(c, vision))
        if member is not None:
            return member["model"]
    if resolved in MODELS and _is_router_cfg(MODELS[resolved]) and resolved != "bonsai2-t1":
        tier = _pick_router_tier(resolved, MODELS[resolved], ctx_hint)
        if tier:
            log.info(f"[router] {resolved} -> {tier} (ctx_hint={ctx_hint})")
            return tier
    return resolved


def _online_fallback_name() -> str:
    preferred = os.environ.get("GATEWAY_ONLINE_FALLBACK", "sensenova-flash")
    if preferred in BACKENDS and BACKENDS[preferred].online:
        return preferred
    for name, backend in BACKENDS.items():
        if backend.online:
            return name
    return preferred


# 在线后端「模型不承载」学习黑名单：某在线后端对某模型返回 404 后，短期内不再为该模型选它。
# 纯增量——仅在真实 404 后改变选路，happy path（无 404 记录）行为完全不变。
MODEL_BACKEND_404: dict[tuple[str, str], float] = {}
MODEL_404_TTL = float(os.environ.get("GATEWAY_MODEL_404_TTL", "600"))


def record_model_404(model: str | None, backend_name: str) -> None:
    """记录 (model, backend) 一次 404，用于后续选路时避开。"""
    if not model or not backend_name:
        return
    MODEL_BACKEND_404[(str(model).strip().lower(), backend_name)] = time.monotonic()


def _model_404_blacklisted(model: str | None, backend_name: str) -> bool:
    """该 (model, backend) 是否在 404 黑名单 TTL 内。"""
    if not model:
        return False
    ts = MODEL_BACKEND_404.get((str(model).strip().lower(), backend_name))
    if ts is None:
        return False
    if time.monotonic() - ts > MODEL_404_TTL:
        MODEL_BACKEND_404.pop((str(model).strip().lower(), backend_name), None)
        return False
    return True


def pick_online_backend(
    exclude: set[str] | None = None,
    prefer: set[str] | None = None,
    model: str | None = None,
) -> str | None:
    order = [n for n in (prefer or []) if n in BACKENDS and BACKENDS[n].online]
    order += [n for n in MODELS if n in BACKENDS and BACKENDS[n].online and n not in order]
    now = time.monotonic()
    # 先跳过近期对该模型 404 的后端（纯增量：无 404 记录时此过滤为空集）
    order = [n for n in order if not _model_404_blacklisted(model, n)] + [
        n for n in order if _model_404_blacklisted(model, n)
    ]
    for name in order:
        backend = BACKENDS[name]
        if backend.online and name not in (exclude or set()) and now >= backend.rps_cooldown_until:
            return name
    for name in order:
        if name not in (exclude or set()):
            return name
    return None


SESSION_AFFINITY: dict[str, tuple[str, float]] = _state.session_affinity

#: 团组成员探活冷却（t15「立即重试」回写健康）：模型名 → 冷却结束 monotonic。
#: 探活失败置 now+TEAM_PROBE_COOLDOWN；成功清除。select_member/select_for_kind
#: 读它做冷却过滤（teams._cooling），让冷却中的成员在团组选择里被跳过。
TEAM_HEALTH: dict[str, float] = _state.team_health
TEAM_PROBE_COOLDOWN: float = 300.0


def session_affinity_get(sid: str, model: str | None = None) -> str | None:
    entry = SESSION_AFFINITY.get(sid)
    if not entry:
        return None
    name, ts = entry[0], entry[1]
    pinned_model = entry[2] if len(entry) > 2 else None
    if time.monotonic() - ts > SESSION_AFFINITY_TTL:
        SESSION_AFFINITY.pop(sid, None)
        return None
    # 换模型：旧亲和只对同一模型有效
    if model is not None and pinned_model is not None and pinned_model != model:
        SESSION_AFFINITY.pop(sid, None)
        return None
    backend = BACKENDS.get(name)
    if not backend or not backend.alive():
        return None
    return name


def session_affinity_set(sid: str, backend_name: str, model: str | None = None) -> None:
    #  affinity 记录 (backend, ts, model)；换模型时旧亲和失效（避免 m2 被钉到 m1 后端）
    SESSION_AFFINITY[sid] = (backend_name, time.monotonic(), model)
    now = time.monotonic()
    expired = [k for k, v in SESSION_AFFINITY.items() if now - v[1] > SESSION_AFFINITY_TTL]
    for k in expired:
        SESSION_AFFINITY.pop(k, None)
    # 硬上限：即便全部 fresh 也不能无界增长（与 SESSION_SEEN 同纪律）
    if len(SESSION_AFFINITY) > 4096:
        excess = len(SESSION_AFFINITY) - 4096
        for k, _v in sorted(SESSION_AFFINITY.items(), key=lambda kv: kv[1][1])[:excess]:
            SESSION_AFFINITY.pop(k, None)


# route() 每次请求的追踪打印（审计 R4#10）：默认静默，NEKO_ROUTE_LOG=1 才输出。
_ROUTE_LOG = os.environ.get("NEKO_ROUTE_LOG", "") in ("1", "true", "yes")


def _route_log(msg: str) -> None:
    if _ROUTE_LOG:
        log.info(msg)


async def route(
    raw_model: str | None,
    ctx_hint: int = 0,
    sid: str | None = None,
    exclude: set[str] | None = None,
    vision: bool = False,
) -> tuple[str, str, str | None]:
    _note_session(sid, ctx_hint)
    if sid:
        pinned = session_affinity_get(sid, raw_model)
        if pinned:
            _route_log(f"[route] sid={sid} pinned={pinned} (reuse)")
            return pinned, raw_model, sid
    _t1_tok = await _prefetch_t1_decision(raw_model, ctx_hint)
    try:
        local = resolve(raw_model, ctx_hint, vision)
    finally:
        if _t1_tok is not None:
            _T1_DECISION_CTX.reset(_t1_tok)
    if local is not None and not BACKENDS[local].online:
        upstream = local if (raw_model and raw_model.lower() in ("bonsai2-t1", "t1")) else raw_model
        if sid:
            session_affinity_set(sid, local, raw_model)
            _route_log(f"[route] sid={sid} -> {local} (local, new)")
        else:
            _route_log(f"[route] model={raw_model} -> {local} (local)")
        return local, upstream, sid
    if local is not None:
        provider_name = local
        # 别名（下游 ID）→ 本模型；mount 的 upstream_model 才是真实上游模型名
        upstream = (MODELS.get(provider_name) or {}).get("upstream_model") or raw_model
        if sid:
            session_affinity_set(sid, provider_name, raw_model)
            _route_log(f"[route] sid={sid} -> {provider_name} (online registry, new)")
        else:
            _route_log(f"[route] model={raw_model} -> {provider_name} (online registry)")
        return provider_name, upstream, sid
    prefer: set[str] = set()
    if sid:
        pinned = session_affinity_get(sid, raw_model)
        if pinned and BACKENDS[pinned].online:
            prefer.add(pinned)
    provider_name = pick_online_backend(exclude=exclude, prefer=prefer or None, model=raw_model)
    if provider_name is None:
        provider_name = _online_fallback_name()
    upstream = raw_model
    if sid:
        session_affinity_set(sid, provider_name, raw_model)
        _route_log(f"[route] sid={sid} -> {provider_name} (online fallback, new)")
    else:
        _route_log(f"[route] model={raw_model} -> {provider_name} (online fallback)")
    return provider_name, upstream, sid


METRICS_MAX = int(os.environ.get("GATEWAY_METRICS_MAX", "4000"))
METRICS: list[dict[str, Any]] = _state.metrics
METRICS_ROLLUP: dict[str, dict[str, Any]] = _state.metrics_rollup
METRICS_ROLLUP_KEEP_S = 25 * 3600  # 24h 趋势 + 余量
RETRY_STATS: dict[str, Any] = _state.retry_stats
SESSION_SEEN: dict[str, dict[str, Any]] = _state.session_seen
SESSION_SEEN_TTL = 1800.0


# ---- 死模型健康（连续失败 N 次 → 从 /v1/models 隐去）----------------------
MODEL_HEALTH: dict[str, dict[str, Any]] = _state.model_health
MODEL_HIDE_AFTER = int(os.environ.get("NEKO_MODEL_HIDE_AFTER", "3") or 3)
MODEL_HIDE_TTL_S = float(os.environ.get("NEKO_MODEL_HIDE_TTL_S", "600") or 600.0)
# 开放到局域网（设置 → 系统 → 开放到局域网）：开启后允许私网来源访问并使用 IP/.local Host
LAN_ACCESS = False
MODEL_HIDE_CLASSES = frozenset({"model_missing", "server", "timeout"})


def _note_model_ok(name: str | None) -> None:
    st = MODEL_HEALTH.get(str(name or ""))
    if st:
        st.pop("fails", None)
        st["last_ok"] = time.time()


def _note_model_fail(name: str | None, cls: str) -> None:
    key = str(name or "")
    if not key or cls not in MODEL_HIDE_CLASSES:
        return
    st = MODEL_HEALTH.setdefault(key, {})
    st["fails"] = int(st.get("fails") or 0) + 1
    st["last_fail"] = time.time()
    st["cls"] = cls


def _model_hidden(name: str) -> bool:
    default = REG.get("default") if isinstance(REG, dict) else None
    if name == default:
        return False  # 默认模型永不禁用，避免客户端整体不可用
    st = MODEL_HEALTH.get(name)
    if not st:
        return False
    if time.time() - float(st.get("last_fail") or 0.0) > MODEL_HIDE_TTL_S:
        return False
    return int(st.get("fails") or 0) >= MODEL_HIDE_AFTER


def _visible_models() -> dict[str, Any]:
    return {k: v for k, v in MODELS.items() if not _model_hidden(k)}

# 遥测落盘：重启不丢（极简 JSON，节流写，失败不影响请求路径）
METRICS_STATE = os.environ.get("GATEWAY_METRICS_STATE") or os.path.join(
    os.path.expanduser("~/.local/share/neko-olmr/gateway"), "metrics.json"
)
METRICS_FLUSH_MIN_S = float(os.environ.get("GATEWAY_METRICS_FLUSH_S", "30") or 30)
_METRICS_LAST_FLUSH = 0.0

# ---- 遥测块存储：原始调用(raw)与分钟聚合(rollup)分别落盘，保留期/容量/块大小可配 ----
TELEMETRY_DIR = os.environ.get("GATEWAY_TELEMETRY_DIR") or os.path.join(
    os.path.dirname(METRICS_STATE), "telemetry"
)
TELEM_RAW = _telemetry.BlockStore(TELEMETRY_DIR, "raw")
TELEM_ROLL = _telemetry.BlockStore(TELEMETRY_DIR, "rollup")
_TELEM_PENDING: list[dict[str, Any]] = []
_TELEM_DIRTY: set[str] = set()
_TELEM_LAST_PRUNE = 0.0
_TELEM_LOCK = threading.Lock()


def _telemetry_cfg() -> dict[str, float]:
    cfg = dict(_telemetry.DEFAULTS)
    try:
        data = getattr(REG, "data", None) or (REG if isinstance(REG, dict) else {})
        saved = (data.get("settings") or {}) if isinstance(data, dict) else {}
        for key in cfg:
            if key in saved:
                cfg[key] = float(saved[key]) if isinstance(cfg[key], float) else int(saved[key])
    except Exception:
        pass
    return cfg


def _telemetry_apply_cfg() -> None:
    cfg = _telemetry_cfg()
    block = int(cfg["telemetry_block_mib"] * _telemetry.MIB)
    TELEM_RAW.block_bytes = block
    TELEM_RAW.keep_s = float(cfg["raw_keep_s"])
    TELEM_RAW.max_bytes = int(cfg["raw_max_mib"] * _telemetry.MIB)
    TELEM_ROLL.block_bytes = block
    TELEM_ROLL.keep_s = float(cfg["rollup_keep_s"])
    TELEM_ROLL.max_bytes = int(cfg["rollup_max_mib"] * _telemetry.MIB)
    TELEM_ROLL.split_s = float(cfg.get("rollup_split_s", 0.0))
    TELEM_ROLL.xz_after_s = float(cfg.get("rollup_xz_after_s", 0.0))


def _telemetry_flush(force: bool = False) -> None:
    """把待写原始行与已闭合的分钟桶写入块存储；节流裁剪。失败静默。
    _TELEM_LOCK 保证事件循环线程的 append 与后台 flush 线程互斥。"""
    global _TELEM_LAST_PRUNE
    with _TELEM_LOCK:
        try:
            if _TELEM_PENDING:
                for row in _TELEM_PENDING:
                    TELEM_RAW.append(row)
                _TELEM_PENDING.clear()
            if _TELEM_DIRTY:
                now = time.time()
                for key in list(_TELEM_DIRTY):
                    bucket = METRICS_ROLLUP.get(key)
                    if not bucket:
                        _TELEM_DIRTY.discard(key)
                        continue
                    if now - float(bucket.get("ts") or 0) >= 120:  # 桶已闭合，落盘一次
                        TELEM_ROLL.append(dict(bucket))
                        _TELEM_DIRTY.discard(key)
            TELEM_RAW.flush()
            TELEM_ROLL.flush()
            now = time.time()
            if force or now - _TELEM_LAST_PRUNE > 600:
                _TELEM_LAST_PRUNE = now
                TELEM_RAW.prune(now)
                TELEM_ROLL.prune(now)
                if float(getattr(TELEM_ROLL, "xz_after_s", 0.0) or 0.0) > 0:
                    # 逐个压制：每轮最多压 1 个封存块，避免长时间占住 flush 线程
                    TELEM_ROLL.compress(now, max_files=1)
        except Exception:
            pass


def _telemetry_restore() -> None:
    """启动时回放块存储：原始行回填 METRICS；分钟桶回填内存窗（旧数据留在盘上供历史查询）。"""
    _telemetry_apply_cfg()
    now = time.time()
    try:
        rows = [r for r in TELEM_RAW.iter_rows(now - float(TELEM_RAW.keep_s), now)]
        if rows:
            rows.sort(key=lambda r: float(r.get("ts") or 0))
            existing = {_metric_key(r) for r in METRICS}
            for r in rows:
                k = _metric_key(r)
                if k in existing:
                    continue
                existing.add(k)
                METRICS.append(r)
            METRICS.sort(key=lambda r: float(r.get("ts") or 0))
            _dedupe_metrics()
            full = list(METRICS)  # 截断前的全量去重行
            kept = full[-METRICS_MAX:] if len(full) > METRICS_MAX else full
            evicted = full[: len(full) - len(kept)]
            METRICS[:] = kept
            # rollup 必须只装「已被挤出 METRICS」的行：先清掉全量覆盖到的分钟桶，再只回填 evicted。
            # 否则同一分钟既有保留行又在 rollup → 聚合双算（本次膨胀的第二层原因）。
            minutes: set[int] = set()
            for row in full:
                try:
                    minutes.add(int(float(row.get("ts") or 0) // 60 * 60))
                except Exception:
                    continue
            for key in [k for k in METRICS_ROLLUP if int(k) in minutes]:
                METRICS_ROLLUP.pop(key, None)
            for row in evicted:
                try:
                    _rollup_add(row)
                except Exception:
                    pass
    except Exception:
        pass
    try:
        # 旧聚合块可能含历史膨胀值（旧版重启叠加 bug）；凡 raw 覆盖到的分钟一律以 raw 重建为准，
        # 只对 raw 保留期之外的更早分钟采信块数据（避免把膨胀值重新盖回去）。
        raw_minutes: set[int] = set()
        for row in METRICS:
            try:
                raw_minutes.add(int(float(row.get("ts") or 0) // 60 * 60))
            except Exception:
                continue
        since = now - METRICS_ROLLUP_KEEP_S
        for row in TELEM_ROLL.iter_rows(since, now):
            try:
                minute = int(float(row.get("ts") or 0) // 60 * 60)
            except Exception:
                continue
            if minute in raw_minutes:
                continue
            key = str(minute)
            cur = METRICS_ROLLUP.get(key)
            if cur is None or int(row.get("n") or 0) >= int(cur.get("n") or 0):
                METRICS_ROLLUP[key] = row
    except Exception:
        pass


def _metrics_snapshot() -> dict[str, Any]:
    return {
        "version": 1,
        "saved_at": round(time.time(), 3),
        "metrics": list(METRICS)[-METRICS_MAX:],
        "rollup": list(METRICS_ROLLUP.values())[-1500:],
        "retry_stats": dict(RETRY_STATS),
        "sessions": {k: dict(v) for k, v in list(SESSION_SEEN.items())[-500:]},
    }


def _metrics_restore(path: str | None = None) -> bool:
    """启动时恢复遥测。返回是否恢复成功（失败静默，不阻塞启动）。"""
    target = path or METRICS_STATE
    try:
        with open(target, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        rows = data.get("metrics") or []
        if isinstance(rows, list):
            clean = [r for r in rows if isinstance(r, dict)][-METRICS_MAX:]
            METRICS.clear()
            METRICS.extend(clean)
        roll = data.get("rollup") or []
        if isinstance(roll, list):
            METRICS_ROLLUP.clear()
            now = time.time()
            for r in roll[-1500:]:
                if not isinstance(r, dict):
                    continue
                ts = float(r.get("ts") or 0)
                if now - ts > METRICS_ROLLUP_KEEP_S:
                    continue
                METRICS_ROLLUP[str(int(ts // 60) * 60)] = r
        stats = data.get("retry_stats") or {}
        if isinstance(stats, dict):
            for key, val in stats.items():
                if key == "by_class" and isinstance(val, dict):
                    RETRY_STATS.setdefault("by_class", {}).update(val)
                elif isinstance(val, (int, float)):
                    RETRY_STATS[key] = val
        sessions = data.get("sessions") or {}
        if isinstance(sessions, dict):
            now = time.time()
            for sid, info in sessions.items():
                if not isinstance(info, dict):
                    continue
                last = float(info.get("last") or 0)
                if now - last > SESSION_SEEN_TTL:
                    continue
                SESSION_SEEN[sid] = info
        return True
    except Exception:
        return False


_METRICS_WRITE_EXECUTOR: concurrent.futures.ThreadPoolExecutor | None = None
_METRICS_PENDING_WRITES: list[concurrent.futures.Future[bool]] = []


def _metrics_writer() -> concurrent.futures.ThreadPoolExecutor:
    """单线程写手：按提交顺序落盘，tmp+os.replace 原子写不互相踩。"""
    global _METRICS_WRITE_EXECUTOR
    if _METRICS_WRITE_EXECUTOR is None:
        _METRICS_WRITE_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="metrics-write"
        )
    return _METRICS_WRITE_EXECUTOR


def _metrics_write_and_telemetry(snapshot: dict[str, Any]) -> bool:
    try:
        os.makedirs(os.path.dirname(METRICS_STATE), exist_ok=True)
        tmp = METRICS_STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(snapshot, fh, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, METRICS_STATE)
    except Exception:
        return False
    _telemetry_flush()
    return True


def _metrics_flush(force: bool = False) -> bool:
    """节流写盘；失败静默。事件循环内把序列化/写盘交给单线程后台写手（不阻塞 loop，
    快照在调用线程按序抓取）；同步上下文（脚本/单测）直接写，落盘后立刻可读。"""
    global _METRICS_LAST_FLUSH
    now = time.monotonic()
    if not force and now - _METRICS_LAST_FLUSH < METRICS_FLUSH_MIN_S:
        return False
    _METRICS_LAST_FLUSH = now
    snapshot = _metrics_snapshot()
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return _metrics_write_and_telemetry(snapshot)
    try:
        fut = _metrics_writer().submit(_metrics_write_and_telemetry, snapshot)
    except Exception:
        return False
    _METRICS_PENDING_WRITES.append(fut)
    if len(_METRICS_PENDING_WRITES) > 16:
        del _METRICS_PENDING_WRITES[:-8]
    return True


async def _metrics_flush_drain() -> None:
    """等待已提交的后台落盘完成（lifespan 退出/测试用）。"""
    pending = [f for f in _METRICS_PENDING_WRITES if not f.done()]
    for fut in pending:
        try:
            await asyncio.wrap_future(fut)
        except Exception:
            pass



def _bump_retry(kind: str, cls: str | None = None, n: int = 1) -> None:
    try:
        RETRY_STATS[kind] = int(RETRY_STATS.get(kind, 0)) + n
        if cls:
            by = RETRY_STATS.setdefault("by_class", {})
            by[cls] = int(by.get(cls, 0)) + n
    except Exception:
        pass


def _notify_provider_label(name: str) -> str:
    """模型名 → 提供者展示名（通知/事件展示用）。传进来的不是模型名（如已直接传 provider）则原样返回。"""
    s = str(name or "")
    if not s:
        return s
    cfg = MODELS.get(s) or {}
    label = cfg.get("provider_display_name") or cfg.get("provider_display")
    return str(label) if label else s


def _emit_elastic(event: str, severity: str, provider: str, model: str | None, detail: dict) -> None:
    """Task 8：弹性事件入库。把 attempts/waves/class 等结构化字段写进通知 message，
    复用 notify 的 jsonl ring（不另建存储）。绝对 best-effort，不进请求失败路径。
    第三参兼容两种入参：模型名（Backend.name 口径，多数调用点）→ 转提供者展示名；已是提供者则原样。"""
    try:
        prov = str(provider)
        mdl = str(model or provider or "")
        bits = " ".join(f"{k}={v}" for k, v in detail.items() if v is not None)
        _notify_store().emit(event, severity, _notify_provider_label(prov), mdl, bits)
    except Exception:
        pass


# 记录本次请求的会话 ID：_record_call 用它把上游真实 prompt tokens 写回 SESSION_SEEN.max_ctx
# （估算只能靠启发式；真实 prompt tokens 是最强信号）。各协议 handler 取到 sid 后 set。
_SESSION_SID_CTX: contextvars.ContextVar[str | None] = contextvars.ContextVar("neko_session_sid", default=None)


def _note_session_prompt(sid: str | None, prompt_tokens: int) -> None:
    """用上游真实 prompt tokens 校正会话 max_ctx（best-effort，不涨 calls）。"""
    if not sid or prompt_tokens <= 0:
        return
    try:
        now = time.time()
        rec = SESSION_SEEN.get(sid)
        if not rec:
            rec = {"first": now, "calls": 0, "max_ctx": 0}
            SESSION_SEEN[sid] = rec
        rec["last"] = now
        rec["max_ctx"] = max(int(rec.get("max_ctx", 0)), int(prompt_tokens))
    except Exception:
        pass


def _note_session(sid: str | None, ctx_hint: int = 0) -> None:
    """会话上下文统计：调用次数、最近活跃、最大 ctx 需求（写侧 best-effort）。"""
    if not sid:
        return
    try:
        now = time.time()
        rec = SESSION_SEEN.get(sid)
        if not rec:
            rec = {"first": now, "calls": 0, "max_ctx": 0}
            SESSION_SEEN[sid] = rec
        rec["calls"] = int(rec.get("calls", 0)) + 1
        rec["last"] = now
        rec["max_ctx"] = max(int(rec.get("max_ctx", 0)), int(ctx_hint or 0))
        # 硬上限剪枝：先按空闲 TTL 淘汰陈旧项；若仍超限（如大量新鲜 sid），
        # 按 last 升序淘汰最旧项，防止请求方控制 X-Session-ID 造成无界增长/OOM。
        if len(SESSION_SEEN) > 500:
            stale = [k for k, v in SESSION_SEEN.items() if now - float(v.get("last", 0)) > SESSION_SEEN_TTL * 4]
            for k in stale[:100]:
                SESSION_SEEN.pop(k, None)
        if len(SESSION_SEEN) > 1000:
            oldest = sorted(SESSION_SEEN.items(), key=lambda kv: float(kv[1].get("last", 0)))
            for k, _v in oldest[:len(SESSION_SEEN) - 800]:
                SESSION_SEEN.pop(k, None)
    except Exception:
        pass


_ZERO_USAGE = {"prompt": 0, "completion": 0, "cached": 0, "cache_write": 0, "reasoning": 0}


def _extract_usage(response: Any) -> dict[str, int]:
    """唯一 usage 归一化器：prompt/completion/cached/cache_write/reasoning。

    支持四种上游形态：
    - OpenAI chat：prompt_tokens（含 cached）/completion_tokens +
      prompt_tokens_details.cached_tokens / completion_tokens_details.reasoning_tokens
    - OpenAI Responses：input_tokens/output_tokens +
      input_tokens_details.cached_tokens / output_tokens_details.reasoning_tokens
    - Anthropic：input_tokens + cache_read_input_tokens + cache_creation_input_tokens = prompt 总数；
      cached=cache_read；cache_write=cache_creation（input_tokens 本身不含缓存部分）
    - Gemini 原生：usageMetadata.promptTokenCount/candidatesTokenCount/
      cachedContentTokenCount/thoughtsTokenCount
    """
    try:
        data = response if isinstance(response, dict) else response.json()
        if not isinstance(data, dict):
            return dict(_ZERO_USAGE)
        usage = data.get("usage")
        if not isinstance(usage, dict):
            meta = data.get("usageMetadata")
            usage = meta if isinstance(meta, dict) else {}
        if not isinstance(usage, dict):
            return dict(_ZERO_USAGE)
        # Gemini 原生 usageMetadata（流式与一次性响应同形）
        if "promptTokenCount" in usage or "candidatesTokenCount" in usage:
            prompt = int(usage.get("promptTokenCount") or 0)
            cand = int(usage.get("candidatesTokenCount") or 0)
            cached = int(usage.get("cachedContentTokenCount") or 0)
            reasoning = int(usage.get("thoughtsTokenCount") or 0)
            # Round6 P1-2 语义：Gemini 的 candidatesTokenCount 不含 thoughts，
            # 但 Gemini 按 output 价对 thoughts 计费。这里把 thoughts 并入
            # completion，使 completion = 可计价输出总量；reasoning 仍单独上报。
            # 现网 gemini 模型无 reasoning 价 → costing._output_cost 按 output 价
            # 计 (cand+thoughts)；若将来配置了 reasoning 价，_output_cost 用
            # output(已含 thoughts) - reasoning 得纯 candidates，不会双重扣减。
            completion = cand + reasoning
            return {
                "prompt": max(prompt, 0), "completion": max(completion, 0),
                "cached": max(min(cached, max(prompt, 0)), 0),
                "cache_write": 0, "reasoning": max(reasoning, 0),
            }
        # Anthropic：缓存读写与 input_tokens 分离，总数需相加
        if "cache_read_input_tokens" in usage or "cache_creation_input_tokens" in usage:
            base_in = int(usage.get("input_tokens") or 0)
            cache_read = int(usage.get("cache_read_input_tokens") or 0)
            cache_write = int(usage.get("cache_creation_input_tokens") or 0)
            completion = int(usage.get("output_tokens") or 0)
            return {
                "prompt": max(base_in + cache_read + cache_write, 0),
                "completion": max(completion, 0),
                "cached": max(cache_read, 0),
                "cache_write": max(cache_write, 0),
                "reasoning": 0,
            }
        # OpenAI chat / OpenAI Responses
        pin = int(usage.get("prompt_tokens", usage.get("input_tokens")) or 0)
        pout = int(usage.get("completion_tokens", usage.get("output_tokens")) or 0)
        cached = 0
        details = usage.get("prompt_tokens_details")
        if not isinstance(details, dict):
            details = usage.get("input_tokens_details")
        if isinstance(details, dict):
            cached = int(details.get("cached_tokens") or 0)
        reasoning = 0
        rdetails = usage.get("completion_tokens_details")
        if not isinstance(rdetails, dict):
            rdetails = usage.get("output_tokens_details")
        if isinstance(rdetails, dict):
            reasoning = int(rdetails.get("reasoning_tokens") or 0)
        return {
            "prompt": max(pin, 0), "completion": max(pout, 0),
            "cached": max(min(cached, max(pin, 0)), 0),
            "cache_write": 0, "reasoning": max(reasoning, 0),
        }
    except Exception:
        return dict(_ZERO_USAGE)

STARTED_AT = time.time()


def _extract_tokens(response: Any) -> tuple[int, int]:
    """兼容旧调用：委托唯一归一化器 _extract_usage 取 (prompt, completion)。
    缺失/异常一律 (0, 0)，绝不抛。"""
    u = _extract_usage(response)
    return (u["prompt"], u["completion"])


def _metric_key(row: dict[str, Any]) -> tuple:
    """调用行的自然键（用于重启回放去重；ts 已四舍五入到毫秒）。"""
    return (
        round(float(row.get("ts") or 0), 3),
        str(row.get("backend") or ""),
        str(row.get("model") or ""),
        float(row.get("ms") or 0.0),
        int(row.get("status") or 0),
        int(row.get("tokens_in") or 0),
        int(row.get("tokens_out") or 0),
        int(row.get("tokens_cached") or 0),
        int(row.get("tokens_cache_write") or 0),
        int(row.get("tokens_reasoning") or 0),
    )


def _dedupe_metrics() -> None:
    """原地去重 METRICS（保留首次出现顺序）。重启回放/多来源合并且幂等。"""
    seen: set[tuple] = set()
    keep: list[dict[str, Any]] = []
    for row in METRICS:
        try:
            k = _metric_key(row)
        except Exception:
            continue
        if k in seen:
            continue
        seen.add(k)
        keep.append(row)
    METRICS[:] = keep


def _rollup_rebuild_rows(rows: list[dict[str, Any]]) -> None:
    """用给定原始行重建其覆盖到的分钟桶（覆盖旧桶而非叠加）。

    旧版 `_telemetry_restore` 每重启把磁盘原始行重灌并与 rollup 叠加，
    导致同一桶 n 反复累加（实测 10 次调用显示 440）。此函数保证幂等。
    """
    if not rows:
        return
    minutes: set[int] = set()
    for row in rows:
        try:
            minutes.add(int(float(row.get("ts") or 0) // 60 * 60))
        except Exception:
            continue
    for key in [k for k in METRICS_ROLLUP if int(k) in minutes]:
        METRICS_ROLLUP.pop(key, None)
    for row in rows:
        try:
            _rollup_add(row)
        except Exception:
            pass


def _rollup_rebuild_covered() -> None:
    _rollup_rebuild_rows(list(METRICS))


def _rollup_add(row: dict[str, Any]) -> None:
    """把一条原始调用归入分钟桶（24h 趋势不再因 METRICS_MAX 丢历史）。"""
    ts = float(row.get("ts") or 0)
    key = str(int(ts // 60) * 60)
    e = METRICS_ROLLUP.get(key)
    if e is None:
        e = {
            "ts": int(ts // 60) * 60, "n": 0, "errors": 0,
            "ms_sum": 0.0, "ms_max": 0.0, "ms": [],
            "tokens_in": 0, "tokens_out": 0, "tokens_cached": 0, "tokens_prompt": 0,
            "tokens_cache_write": 0, "tokens_reasoning": 0,
            "cost_usd_sum": 0.0, "cost_theo_usd_sum": 0.0, "priced_n": 0,
            "cost_n": 0, "cost_by_tier": {}, "cost_by_cur": {},
            "status": {"ok": 0, "rate_limited": 0, "client_error": 0, "server_error": 0},
            "by_backend": {}, "cache_by_model": {}, "by_model": {},
        }
        METRICS_ROLLUP[key] = e
    e.setdefault("by_model", {})  # 兼容旧 rollup（无该键）
    # 旧桶缺复合 token / 费用快照键时补 0（兼容）
    e.setdefault("tokens_cache_write", 0)
    e.setdefault("tokens_reasoning", 0)
    e.setdefault("cost_usd_sum", 0.0)
    e.setdefault("cost_theo_usd_sum", 0.0)
    e.setdefault("priced_n", 0)
    e.setdefault("cost_n", 0)
    e.setdefault("cost_by_tier", {})
    e.setdefault("cost_by_cur", {})
    e["n"] += 1
    st = int(row.get("status") or 0)
    if st >= 400:
        e["errors"] += 1
    ms = float(row.get("ms") or 0)
    e["ms_sum"] += ms
    e["ms_max"] = max(float(e["ms_max"]), ms)
    if len(e["ms"]) < 64:  # 分位采样，防单桶膨胀
        e["ms"].append(round(ms, 1))
    for k in ("tokens_in", "tokens_out", "tokens_cached", "tokens_prompt",
              "tokens_cache_write", "tokens_reasoning"):
        e[k] += int(row.get(k) or 0)
    # 费用快照累加（记录时已折算 USD）；仅当行带快照时累加并计入 cost_n，
    # 无快照的旧行不进 cost_n → 桶级 has_cost=False，aggregate 回退 estimate 现算。
    if "cost_usd" in row or "cost_theo_usd" in row:
        try:
            _cu = float(row.get("cost_usd") or 0.0)
            _ct = float(row.get("cost_theo_usd") or 0.0)
            e["cost_n"] += 1
            e["cost_usd_sum"] += _cu
            e["cost_theo_usd_sum"] += _ct
            if int(row.get("cost_priced") or 0):
                e["priced_n"] += 1
            _tier = row.get("cost_time_tier") or "标准"
            _tb = e["cost_by_tier"].get(_tier)
            if _tb is None:
                _tb = {"usd": 0.0, "theo": 0.0, "priced": 0, "calls": 0}
                e["cost_by_tier"][_tier] = _tb
            _tb["usd"] += _cu
            _tb["theo"] += _ct
            _tb["calls"] += 1
            if int(row.get("cost_priced") or 0):
                _tb["priced"] += 1
            # 原生币种结算桶（按定价币种累计原生金额与折算 USD，供 by_currency）。
            _cur = str(row.get("cost_currency") or "USD") or "USD"
            try:
                _rate = float(row.get("cost_rate") or 1.0)
            except (TypeError, ValueError):
                _rate = 1.0
            if not (_rate > 0):
                _rate = 1.0
            try:
                _nat = float(row.get("cost_native") if row.get("cost_native") is not None else _cu * _rate)
                _nat_t = float(row.get("cost_theo_native") if row.get("cost_theo_native") is not None else _ct * _rate)
            except (TypeError, ValueError):
                _nat, _nat_t = _cu * _rate, _ct * _rate
            _cbs = e["cost_by_cur"]
            _cb = _cbs.get(_cur)
            if _cb is None:
                _cb = {"usd": 0.0, "theo": 0.0, "native": 0.0, "theo_native": 0.0,
                       "priced": 0, "calls": 0}
                _cbs[_cur] = _cb
            _cb["usd"] += _cu
            _cb["theo"] += _ct
            _cb["native"] += _nat
            _cb["theo_native"] += _nat_t
            _cb["calls"] += 1
            if int(row.get("cost_priced") or 0):
                _cb["priced"] += 1
        except (TypeError, ValueError):
            pass
    if st < 400:
        e["status"]["ok"] += 1
    elif st == 429:
        e["status"]["rate_limited"] += 1
    elif st < 500:
        e["status"]["client_error"] += 1
    else:
        e["status"]["server_error"] += 1
    be = str(row.get("backend") or "?")
    e["by_backend"][be] = e["by_backend"].get(be, 0) + 1
    c = int(row.get("tokens_cached") or 0)
    if c > 0:
        model = str(row.get("model") or "?")
        e["cache_by_model"][model] = e["cache_by_model"].get(model, 0) + c
    model = str(row.get("model") or "?")
    bm = e["by_model"].get(model)
    if bm is None:
        bm = {"n": 0, "in": 0, "out": 0, "cached": 0, "prompt": 0, "cw": 0, "rs": 0}
        e["by_model"][model] = bm
    bm.setdefault("cw", 0)  # 兼容旧桶（缺字段按 0）
    bm.setdefault("rs", 0)
    bm["n"] += 1
    bm["in"] += int(row.get("tokens_in") or 0)
    bm["out"] += int(row.get("tokens_out") or 0)
    bm["cached"] += int(row.get("tokens_cached") or 0)
    bm["prompt"] += int(row.get("tokens_prompt") or 0)
    bm["cw"] += int(row.get("tokens_cache_write") or 0)
    bm["rs"] += int(row.get("tokens_reasoning") or 0)
    if len(_TELEM_DIRTY) < 10000:
        with _TELEM_LOCK:
            _TELEM_DIRTY.add(key)


def _rollup_prune() -> None:
    cutoff = time.time() - METRICS_ROLLUP_KEEP_S
    for key in [k for k, v in METRICS_ROLLUP.items() if float(v.get("ts") or 0) < cutoff]:
        METRICS_ROLLUP.pop(key, None)


def _compact_metrics(overflow: int) -> None:
    """最旧的溢出部分压进分钟桶，而不是直接丢弃（修复 1500 条后趋势断档）。"""
    if overflow <= 0:
        return
    batch = METRICS[:overflow]
    del METRICS[:overflow]
    for row in batch:
        try:
            _rollup_add(row)
        except Exception:
            pass
    _rollup_prune()


def _record_call(name: str, upstream: str | None, response: Any, t0: float,
                 requested: str | None = None, tool: str | None = None) -> Any:
    """Best-effort call ledger for the WebUI. Never raises into the request path."""
    try:
        u = _extract_usage(response)
        if u.get("prompt"):
            _note_session_prompt(_SESSION_SID_CTX.get(), int(u["prompt"]))
        entry = {
            "ts": round(time.time(), 3),
            "backend": name,
            "model": upstream,
            "requested": requested,
            "tool": tool,
            "status": int(getattr(response, "status_code", 0) or 0),
            "ms": round((time.monotonic() - t0) * 1000.0, 1),
            "online": bool(BACKENDS[name].online) if name in BACKENDS else False,
            "tokens_in": u["prompt"],
            "tokens_out": u["completion"],
            "tokens_cached": u["cached"],
            "tokens_prompt": u["prompt"],
            "tokens_cache_write": u["cache_write"],
            "tokens_reasoning": u["reasoning"],
        }
        # 记录时费用快照（历史不可变）：用当前币种/汇率折算成 USD 写入行。
        # 旧数据无此字段时 aggregate 回退 estimate 现算（见 costing.aggregate）。
        try:
            _ce = _costing.estimate(
                MODELS, upstream,
                prompt_tokens=u["prompt"], output_tokens=u["completion"],
                cached_tokens=u["cached"], cache_write_tokens=u["cache_write"],
                reasoning_tokens=u["reasoning"],
                rates=_billing_cfg().get("rates"),
            )
            entry["cost_usd"] = float(_ce.get("actual_usd") or 0.0)
            entry["cost_theo_usd"] = float(_ce.get("theoretical_usd") or 0.0)
            entry["cost_priced"] = 1 if _ce.get("priced") else 0
            entry["cost_time_tier"] = _ce.get("time_tier")
            # 原生币种结算快照：记录时定价币种/汇率/原生金额，历史不可变。
            entry["cost_currency"] = str(_ce.get("currency") or "USD")
            entry["cost_rate"] = float(_ce.get("currency_rate") or 1.0)
            entry["cost_native"] = float(_ce.get("actual_native") or 0.0)
            entry["cost_theo_native"] = float(_ce.get("theoretical_native") or 0.0)
        except Exception:
            pass
        METRICS.append(entry)
        if len(_TELEM_PENDING) < 5000:
            with _TELEM_LOCK:
                _TELEM_PENDING.append(entry)
        if len(METRICS) > METRICS_MAX:
            _compact_metrics(len(METRICS) - METRICS_MAX)
        _metrics_flush()
    except Exception:
        pass
    return response


def _pick_port() -> int:
    taken = {b.port for b in BACKENDS.values() if b.port}
    for candidate in range(POOL[0], POOL[1] + 1):
        if candidate in taken:
            continue
        with socket.socket() as sock:
            try:
                sock.bind((HOST, candidate))
                return candidate
            except OSError:
                continue
    raise RuntimeError("no free backend port")


def _needs_vision(payload: dict[str, Any]) -> bool:
    """请求是否含图像输入（决定是否需要 mmproj）。多数请求是纯文本，不加载 mmproj 省显存。"""
    def _img(part: Any) -> bool:
        return isinstance(part, dict) and part.get("type") in ("image_url", "input_image", "image")

    msgs = payload.get("messages")
    if isinstance(msgs, list):
        for m in msgs:
            content = m.get("content") if isinstance(m, dict) else None
            if isinstance(content, list) and any(_img(p) for p in content):
                return True
    inp = payload.get("input")
    if isinstance(inp, list):
        for item in inp:
            if _img(item):
                return True
            if isinstance(item, dict):
                c = item.get("content")
                if isinstance(c, list) and any(_img(p) for p in c):
                    return True
    for key in ("image", "images", "image_url"):
        if payload.get(key):
            return True
    return False


async def ensure(name: str, vision: bool = False) -> Backend:
    backend = BACKENDS[name]
    backend.last_used = time.monotonic()
    if backend.static or backend.online:
        return backend
    # 全局本地启动锁：所有本地档共一把。ensure 会 terminate 其它本地档，并发启动
    # 不同档会互相踩踏（A 启动→B 启动 terminate A→A 的请求打到死进程）。串行化启动，
    # 后到的请求排队等待，天然形成本地模型排队语义。
    async with _LOCAL_LAUNCH_LOCK:
        async with backend.lock:
            if backend.proc is not None and backend.proc.poll() is None:
                want_vision = bool(vision and backend.cfg.get("mmproj"))
                if want_vision and not getattr(backend, "vision", False):
                    log.info(f"[ensure] {name}: 视觉请求 → 重启并加载 mmproj")
                    backend.proc.terminate()
                    try:
                        await asyncio.to_thread(backend.proc.wait, 15)
                    except Exception:
                        backend.proc.kill()
                    backend.proc = None
                else:
                    return backend
            if not (os.path.isfile(LLAMA_BIN) and os.access(LLAMA_BIN, os.X_OK)):
                raise RuntimeError(
                    f"llama-server 不可执行：{LLAMA_BIN!r}。请在 gateway.env 设置 "
                    f"GATEWAY_LLAMA_BIN=<llama-server 绝对路径>（模型 {name} 需要本地后端）。"
                )
            backend.port = _pick_port()
            cfg = backend.cfg
            use_vision = bool(vision and cfg.get("mmproj"))
            ctx_val = (
                int(T1_STABLE.get("ctx") or 0)
                if name in T1_WEIGHTS and int(T1_STABLE.get("ctx") or 0) > 0
                else int(cfg.get("ctx", 32768))
            )
            if use_vision and name in T1_WEIGHTS:
                # 总显存需求不变：mmproj 的空间从 KV 里让出（ctx 相应缩短）
                mm = int(T1_MMPROJ_MIB.get(name, 0))
                kv = float(T1_KV_KIB.get(name, 100.0))
                ctx_val = max(8192, int((_t1_need_mib(name, ctx_val) - mm) * 1024 / kv))
                ctx_val = max(8192, (ctx_val // 1024) * 1024)
            if ctx_val <= 0:
                ctx_val = int(cfg.get("ctx", 32768))
            backend.vision = use_vision
            for other in BACKENDS.values():
                if other is backend or other.static or other.proc is None:
                    continue
                if other.proc.poll() is None:
                    other.proc.terminate()
                    try:
                        await asyncio.to_thread(other.proc.wait, 15)
                    except Exception:
                        other.proc.kill()
                    other.proc = None
            args = [
                LLAMA_BIN,
                "--model", expand(cfg["path"]),
                "--ctx-size", str(ctx_val),
                # 本地单机场景；llama 默认 4 个 slot 会按 n_slots 放大 KV/图分配
                "--parallel", str(cfg.get("parallel", 1)),
                "--flash-attn", "on",
                "--jinja",
                "--reasoning", str(cfg.get("reasoning", "off")),
                "--host", HOST,
                "--port", str(backend.port),
                "--alias", name,
                "--threads", str(cfg.get("threads", 12)),
                "--temp", str(cfg.get("temp", 0.7)),
                "--top-p", str(cfg.get("top_p", 0.80)),
                "--min-p", str(cfg.get("min_p", 0)),
                "--presence-penalty", str(cfg.get("presence_penalty", 1.0)),
                "--repeat-penalty", "1.0", "--repeat-last-n", "64",
                "--n-gpu-layers", str(cfg.get("n_gpu_layers", 0)),
                "--device", str(cfg.get("device", "none")),
            ]
            if cfg.get("extra_args"):
                args += [str(x) for x in cfg["extra_args"]]
            if cfg.get("top_k"):
                args += ["--top-k", str(cfg["top_k"])]
            if cfg.get("override"):
                # 显存放不下长上下文时，把 FFN 张量下沉到 CPU、注意力与 SSM 状态留在 GPU，
                # 这样 KV 不必每个 token 都过 PCIe（比 -nkvo 快 2~3 倍）
                ov = cfg["override"]
                args += ["-ot", ov if isinstance(ov, str) else ",".join(ov)]
            if use_vision and cfg.get("mmproj"):
                args += ["--mmproj", expand(cfg["mmproj"])]
            if cfg.get("cache_type"):
                args += ["--cache-type-k", str(cfg["cache_type"]), "--cache-type-v", str(cfg["cache_type"])]
            if cfg.get("mtp"):
                args += [
                    "--model-draft", expand(cfg["mtp"]),
                    "--spec-type", cfg.get("spec_type", "draft-mtp"),
                    "--spec-draft-n-max", str(cfg.get("spec_n_max", 4)),
                    "--spec-draft-n-min", str(cfg.get("spec_n_min", 0)),
                    "--spec-draft-p-min", str(cfg.get("spec_p_min", 0)),
                ]
            elif cfg.get("spec_type"):
                args += ["--spec-type", str(cfg["spec_type"])]
            log_path = os.path.join(tempfile.gettempdir(), f"llama-backend-{name}.log")
            backend.proc = subprocess.Popen(
                args, stdout=open(log_path, "ab"), stderr=subprocess.STDOUT,
                **_backend_spawn_kwargs())
            # 复用单个 client（审计 R4#9）：避免 360 轮轮询每轮新建 AsyncClient。
            client = httpx.AsyncClient(timeout=2.0)
            try:
                for _ in range(360):
                    await asyncio.sleep(0.5)
                    if backend.proc.poll() is not None:
                        backend.proc = None
                        raise RuntimeError(f"{name}: llama-server exited during startup")
                    try:
                        resp = await client.get(f"http://127.0.0.1:{backend.port}/health")
                        if resp.status_code == 200:
                            return backend
                    except Exception:
                        pass
            finally:
                await client.aclose()
            raise RuntimeError(f"{name}: startup timeout")


async def _reaper() -> None:
    while True:
        await asyncio.sleep(10)
        now = time.monotonic()
        # Round12 P1-1：快照迭代（循环体 await 期间 UI 热重载会改 BACKENDS → 原迭代器
        # RuntimeError 使 reaper 任务永久死亡）；每后端独立 try 兜底。
        for backend in list(BACKENDS.values()):
            try:
                if backend.static or backend.online or backend.proc is None or backend.proc.poll() is not None:
                    continue
                if backend.active == 0 and now - backend.last_used > IDLE:
                    backend.proc.terminate()
                    try:
                        # 同步 wait 会占住事件循环最多 10s（全站请求停摆）；放到线程，
                        # cancel 时也能及时退出。
                        await asyncio.wait_for(asyncio.to_thread(backend.proc.wait, 10), timeout=11)
                    except (subprocess.TimeoutExpired, asyncio.TimeoutError):
                        backend.proc.kill()
                    backend.proc = None
                    backend.port = None
            except Exception as exc:  # noqa: BLE001 - 单个后端异常不得拖死 reaper
                log.warning(f"[reaper] backend {getattr(backend, 'name', '?')} 回收失败: {exc}")
        try:
            _maybe_auto_prune(now)
        except Exception:
            pass


# 网络层编排单例（todo 8）：只 import netctl（net.* + stdlib），不反向依赖 gateway.gateway；
# NEKO_NET_DISABLED=1 时完全跳过起停。双模式兼容——包模式（uvicorn gateway.gateway:app /
# 测试）走 gateway.netctl；脚本模式（生产 `python gateway/gateway.py`，此时 sys.path[0] 为
# gateway/ 目录，gateway.py 会遮蔽 gateway 命名空间包）回落顶层 netctl。仅当缺失的是被遮蔽的
# gateway 包时才回落，netctl 自身导入错误照常抛出。
try:
    from gateway.netctl import netlayer  # noqa: E402
except ModuleNotFoundError as _netctl_mnfe:  # noqa: F821
    if _netctl_mnfe.name not in ("gateway", "gateway.netctl"):
        raise
    from netctl import netlayer  # type: ignore[no-redef]  # noqa: E402

# --------------------------------------------------------------------------- #
# 策略/限流/通知接线（todo 9）：上游错误由 PolicyEngine 裁决、本地准入由 LimitManager
# 把关、事件落 NotifyStore。429/5xx 永不原样透传：穷尽后网关自撰 503
# （neko.upstream_error，上游原文收进 detail），本地桶溢出自撰 429（neko.local_rate_limit）。
# 双模式导入仿 netctl（:622-627）：包模式（uvicorn/tests）走 gateway.*；脚本模式
# （python gateway/gateway.py，gateway.py 遮蔽 gateway 命名空间包）回落顶层模块。
# --------------------------------------------------------------------------- #
try:
    from gateway.policy import PolicyEngine as _PolicyEngine  # noqa: E402
    from gateway.policy import classify as _classify  # noqa: E402
    from gateway import policy as _policy_mod  # noqa: E402
    from gateway.limits import LimitManager as _LimitManager  # noqa: E402
    from gateway.limits import RateLimited as _RateLimited  # noqa: E402
except ModuleNotFoundError as _pol_mnfe:  # noqa: F821
    if _pol_mnfe.name not in ("gateway", "gateway.policy", "gateway.limits"):
        raise
    import limits as _limits_mod  # type: ignore[no-redef]  # noqa: E402
    import policy as _policy_mod  # type: ignore[no-redef]  # noqa: E402
    _PolicyEngine = _policy_mod.PolicyEngine  # type: ignore[no-redef]
    _classify = _policy_mod.classify  # type: ignore[no-redef]
    _LimitManager = _limits_mod.LimitManager  # type: ignore[no-redef]
    _RateLimited = _limits_mod.RateLimited  # type: ignore[no-redef]

_POLICY_SINGLETON: dict[str, Any] = _state.policy_singleton  # notify 走 NOTIFY_STORE，不另开实例


def _limits_mgr() -> Any:
    """惰性 LimitManager 单例（import 期不建任何文件/目录）。"""
    if _POLICY_SINGLETON["limits"] is None:
        _POLICY_SINGLETON["limits"] = _LimitManager()
    return _POLICY_SINGLETON["limits"]


def _notify_store() -> Any:
    """与 /api/ui/notifications（:3317 NOTIFY_STORE）共用同一实例——策略事件必须进同一收件箱。
    后段模块加载完成后全局解析，import 期零副作用。"""
    return NOTIFY_STORE


def _release_lease(bucket: Any, lease: Any, actual_tokens: int) -> None:
    """失败路径释放并发槽（record 幂等；actual 未知时用 est 占位）。成功路径回写真实 usage。"""
    if lease is None or bucket is None:
        return
    try:
        bucket.record(lease, actual_tokens)
        bucket.persist()  # 节流落盘（5s 内至多一次），避免长运行崩溃丢状态
    except Exception:
        pass


def _usage_tokens(response: Any) -> int:
    try:
        u = response.json().get("usage") or {}
        if u.get("total_tokens"):
            return int(u["total_tokens"])
        return int(u.get("prompt_tokens") or 0) + int(u.get("completion_tokens") or 0)
    except Exception:
        return 0


def _retry_after_s(headers: Any) -> float | None:
    ra = headers.get("retry-after") or headers.get("Retry-After")
    if ra:
        try:
            v = float(ra)
            if not math.isfinite(v):
                return None  # Infinity/NaN → 忽略该头，避免 int(inf*1000) OverflowError
            return max(0.0, v)
        except (ValueError, TypeError):
            return None
    return None


def _strip_retry_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """strip_and_retry：剥掉上游可能不支持的可选参数（400 一次剥离重试）。"""
    p = dict(payload)
    for k in ("tools", "tool_choice", "response_format"):
        p.pop(k, None)
    return p


_PAYLOAD_413_LEVELS = max(0, min(3, int(os.environ.get("GATEWAY_413_LEVELS", "2") or 2)))


def _shrink_payload(payload: dict[str, Any], level: int) -> dict[str, Any]:
    """413 内部压缩：降 max_tokens + 从尾部保留消息（system 恒留），逐级加码。
    level=1 保留约 60% 字符预算，level=2 约 30%，level>=3 仅留 system + 最后一条 user。"""
    p = dict(payload)
    cap = {1: 1024, 2: 512}.get(level, 256)
    for k in ("max_tokens", "max_completion_tokens", "max_output_tokens"):
        if isinstance(p.get(k), int) and p[k] > cap:
            p[k] = cap
    ratio = {1: 0.6, 2: 0.3}.get(level, 0.0)

    def _trim(msgs: list) -> list:
        if not isinstance(msgs, list) or len(msgs) <= 2:
            return msgs
        sys = [m for m in msgs if isinstance(m, dict) and m.get("role") in ("system", "developer")]
        rest = [m for m in msgs if m not in sys]
        total = sum(len(json.dumps(m, ensure_ascii=False)) for m in rest) or 1
        budget = total * ratio
        keep: list = []
        acc = 0
        for m in reversed(rest):
            sz = len(json.dumps(m, ensure_ascii=False))
            if keep and acc + sz > budget:
                break
            keep.append(m)
            acc += sz
        keep.reverse()
        # 裁剪后必须以 user 结尾（尾部 assistant 属于上一轮补全，可丢）
        while keep and isinstance(keep[-1], dict) and keep[-1].get("role") != "user":
            keep.pop()
        if not keep:
            for m in reversed(rest):
                if isinstance(m, dict) and m.get("role") == "user":
                    keep = [m]
                    break
        return sys + keep

    for key in ("messages", "contents", "input"):
        if isinstance(p.get(key), list):
            p[key] = _trim(p[key])
    return p


def _authored_local_rate_limit(name: str, wait_s: float) -> httpx.Response:
    """本地桶溢出：网关自撰 429 + Retry-After（绝不出现上游报文）。"""
    body = {
        "error": {
            "message": f"local rate limit (provider: {name})",
            "type": "neko.local_rate_limit",
            "code": 429,
            "neko": {"local_rate_limit": {"provider": name, "retry_after_s": round(max(wait_s, 0.0), 3)}},
        }
    }
    resp = httpx.Response(429, json=body, request=httpx.Request("POST", "neko-local"))
    resp.headers["Retry-After"] = str(max(1, int(wait_s + 0.999)))
    return resp


def _authored_upstream_error(
    cls: str, name: str, upstream: str | None, body_text: str, attempts: int,
    retry_after_s: float | None = None,
) -> httpx.Response:
    """上游穷尽（429/5xx/timeout）：网关自撰 503；上游原文截断收进 neko.upstream_error。"""
    body = {
        "error": {
            "message": f"upstream unavailable ({cls}) after {attempts} attempts (provider: {name})",
            "type": "neko.upstream_error",
            "code": 503,
            "neko": {
                "upstream_error": (body_text or "")[:2000],
                "class": cls,
                "attempts": attempts,
                "retry_after_s": retry_after_s,
            },
        }
    }
    resp = httpx.Response(503, json=body, request=httpx.Request("POST", "neko-upstream"))
    if retry_after_s:
        resp.headers["Retry-After"] = str(max(1, int(retry_after_s + 0.999)))
    return resp


async def _run_policy_actions(
    engine: Any,
    cls: str,
    *,
    attempt: int,
    pinned: bool,
    stripped: bool,
    payload: dict[str, Any],
    name: str,
    upstream: str,
    cfg: dict[str, Any],
    response_headers: Any,
    on_blacklist: Any = None,
) -> tuple[str, int, bool, dict[str, Any]]:
    """执行引擎对本次错误的裁决。
    返回 (decision, new_attempt, new_stripped, new_payload)；new_payload 恒为 dict
    （未剥离时=传入 payload）；
    decision: "retry"（已 sleep/剥离，调用方直接续环）/ "route"（调用方 attempted.add 再选路）
    / "terminal"（停止，调用方按 cls 决定自撰 503 或透传客户端错误）。"""
    decision = "terminal"
    new_attempt = attempt
    new_stripped = stripped
    new_payload: dict[str, Any] | None = None
    actions = engine.actions_for(
        cls,
        attempt=attempt,
        pinned=pinned,
        retry_after_s=_retry_after_s(response_headers),
        stripped=stripped,
    )
    for act in actions:
        kind = act.get("kind")
        if kind == "retry":
            wait_s = min(float(act.get("wait_ms", 0)) / 1000.0, RETRY_CAP_SECONDS)
            cap_ms = (_global_retry_cfg({}).get("backoff_cap_ms") or 0)  # 全局退避上限（hot）
            if cap_ms:
                wait_s = min(wait_s, cap_ms / 1000.0)
            if wait_s > 0:
                await asyncio.sleep(wait_s)
            new_attempt += 1
            decision = "retry"
        elif kind == "strip_and_retry" and not new_stripped:
            new_payload = _strip_retry_payload(payload)
            new_stripped = True
            decision = "retry"
        elif kind == "next_provider":
            decision = "route"
        elif kind == "blacklist_model" and on_blacklist is not None:
            try:
                on_blacklist()
            except Exception:
                pass
        elif kind == "notify":
            event = act.get("event", "upstream_error")
            gnotify = _global_notify()
            g_events = gnotify.get("events")  # 全局事件白名单（None/空 = 全放行）
            if g_events and event not in g_events:
                pass  # 全局规则排除该事件：不入收件箱也不发 webhook
            else:
                try:
                    item = _notify_store().emit(event, "warn", _notify_provider_label(name), upstream, f"{cls} terminal after {attempt} attempts")
                    hook = str(((cfg.get("notify") or {}).get("webhook") or "").strip()
                              or (gnotify.get("webhook") or "").strip())
                    if hook and _url_allowed(hook):
                        _spawn_webhook(hook, item)
                except Exception:
                    pass
        elif kind == "stop":
            decision = "terminal"
    # 未剥离时沿用传入 payload（调用方续环需要可迭代 dict，不传 None）
    return decision, new_attempt, new_stripped, (new_payload if new_payload is not None else payload)


# 订阅定时热刷（todo 12）：读 config/net.json 的 refresh.interval_s 周期热刷订阅，
# netlayer 不可用（NEKO_NET_DISABLED=1 / mihomo 未起）→ no-op；任何异常吞掉，绝不 5xx、
# 绝不影响模型转发。委托 net.subscriptions.refresh_subscriptions（同步 IO 走 to_thread，
# 刷新期间不阻塞事件循环、不打断在途请求）。history 追加到 .omo/evidence/nekorouter-merge/。
_NET_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "net.json"


def _load_net_json() -> dict[str, Any]:
    try:
        return json.loads(_NET_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 缺省/损坏配置 → 空表，刷新降级为 no-source
        return {}


async def _subscription_refresher() -> None:
    from pathlib import Path as _P

    from net import subscriptions as _subs

    net_cfg = _load_net_json()
    interval = _subs.refresh_interval_seconds(net_cfg)
    while True:
        await asyncio.sleep(interval)
        try:
            if not netlayer.available:
                continue  # 网络层降级 → 本轮 no-op
            from net import constants as _netconst
            from net import store as _store

            state_dir = _P(str(net_cfg.get("state_dir") or _netconst.STATE_DIR)).expanduser()
            run_dir = state_dir / "run"
            state = _store.load_state(run_dir / "state.json")
            handle = getattr(netlayer, "_handle", None)
            result = await _subs.refresh_subscriptions(
                net_cfg,
                state=state,
                store_config_path=state_dir / "config.yaml",
                mihomo_yaml=run_dir / "mihomo.yaml",
                history_path=_NET_CONFIG_PATH.parent.parent / ".omo/evidence/nekorouter-merge/refresh-history.jsonl",
                base_url=str(net_cfg.get("ec_url") or _netconst.EC_URL),
                secret=str(state.get("secret", "")),
                mihomo_bin=net_cfg.get("mihomo_bin"),
                process_handle=handle,
            )
            if not result.get("ok"):
                log.warning(f"[gateway] 订阅热刷未成功：{result.get('error')}")
        except Exception as _sr_exc:  # noqa: BLE001 - 热刷失败绝不拖垮网关
            log.warning(f"[gateway] 订阅热刷异常（忽略，不影响转发）：{_sr_exc}")


@asynccontextmanager
async def lifespan(_: FastAPI):
    _apply_persisted_settings()
    if _metrics_restore():
        log.info(f"[gateway] 遥测已恢复：{len(METRICS)} 条调用，{len(SESSION_SEEN)} 个会话")
    _telemetry_restore()
    try:
        _limits_mgr().load()  # 重启恢复限流状态（rpm 有效、tpm 降级、在途不恢复）
    except Exception as _lim_exc:  # noqa: BLE001
        log.warning(f"[gateway] 限流状态恢复失败（干净启动）：{_lim_exc}")
    task = asyncio.create_task(_reaper())
    refresh_task = asyncio.create_task(_subscription_refresher())
    if not netlayer.disabled:
        try:
            await netlayer.ensure_running()  # 内部已吞异常降级；此处 try/except 为双保险，勿"清理"
        except Exception as _net_exc:  # noqa: BLE001
            log.warning(f"[gateway] 网络层 ensure_running 异常（降级，不影响模型转发）：{_net_exc}")
    try:
        yield
    finally:
        _metrics_flush(force=True)
        await _metrics_flush_drain()
        try:
            _limits_mgr().close()  # 退出前强制落盘限流状态（否则 rpm/tpm 恢复永远是死功能）
        except Exception as _lim_exc:  # noqa: BLE001
            log.warning(f"[gateway] 限流状态落盘失败：{_lim_exc}")
        await _close_pool()
        # cancel 只投递：必须 await 任务真正结束，否则 "Task was destroyed but pending"，
        # 且 reaper 的 to_thread(proc.wait,10) 会再跑 10s、与 netlayer.shutdown 竞态。
        _webhooks = list(_WEBHOOK_TASKS)
        for _t in (task, refresh_task, *_webhooks):
            _t.cancel()
        await asyncio.gather(task, refresh_task, *_webhooks, return_exceptions=True)
        if not netlayer.disabled:
            try:
                await netlayer.shutdown()
            except Exception as _net_stop:  # noqa: BLE001
                log.warning(f"[gateway] 网络层 shutdown 异常：{_net_stop}")


app = FastAPI(lifespan=lifespan)
# 响应压缩：text/event-stream 由 GZipMiddleware 的 DEFAULT_EXCLUDED_CONTENT_TYPES 排除（SSE 不会被缓冲/压缩）。
app.add_middleware(GZipMiddleware, minimum_size=1024)


@app.exception_handler(json.JSONDecodeError)
async def _bad_json_handler(request: Request, exc: json.JSONDecodeError) -> JSONResponse:
    """所有 /api/ui/* 与业务端点的畸形 JSON body 统一返回结构化 400，不漏 500/traceback。"""
    is_ui = str(request.url.path).startswith("/api/ui/")
    detail = f"JSON 解析失败：{exc.msg}（第 {exc.lineno} 行第 {exc.colno} 列）"
    if is_ui:
        return JSONResponse({"ok": False, "error": detail}, status_code=400)
    return JSONResponse(
        {"error": {"message": detail, "type": "invalid_request_error"}}, status_code=400
    )


# 云元数据地址黑名单：webhook / 显式探活禁止打这些 SSRF 高危目标。
# 本地代理(127.0.0.1:7890)与用户自建内网中转不在黑名单内，合法用法不受影响。
_CLOUD_METADATA_HOSTS = frozenset({
    "169.254.169.254", "metadata.google.internal", "metadata.goog",
    "100.100.100.200", "190.0.0.1", "169.254.170.2",
})
_WEBHOOK_TASKS: set = set()


def _url_allowed(url: str) -> bool:
    """拦云元数据 SSRF 目标；其余（含本地代理/内网中转）放行。"""
    try:
        from urllib.parse import urlparse
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return bool(host) and host not in _CLOUD_METADATA_HOSTS


def _spawn_webhook(url: str, event: dict | None = None) -> None:
    """创建 webhook task 并持有引用 + done 回调清理；显式 event 避免并发取 items[-1] 吞事件。"""
    t = asyncio.create_task(_notify_store().webhook(url, event))
    _WEBHOOK_TASKS.add(t)
    t.add_done_callback(_WEBHOOK_TASKS.discard)


# /GP/ 镜像作用域（t14）：裸 ASGI 前缀改写包装层。必须在**全部 @app./mount 注册完成
# 后**才执行 `app = _gp_scope.install(app)`（模块尾，见下方 __main__ 前），否则 43 个
# 端点装饰器会打到裸 ASGI 函数上（无 .get/.post）。t14 修复：starlette
# @middleware("asgi") 按工厂 fn(app, receive, send) 调用，裸 3 参 ASGI 应用不符 →
# 全请求 TypeError missing 'send'。


def _gp_translate(model: Any, ctx_hint: int = 0) -> tuple[str | None, str | None]:
    """GP 作用域内把 canonical 解析成团队成员；非 GP 请求原样放行。
    返回 (成员名|None, 错误文案|None)。

    整体面（t15）：额外接受 ``GP/<canon>`` 透传别名——仅当该 gp 团队
    ``passthrough=True`` 时解析；未开 → 明确 404 文案，不静默放行。
    """
    if _gp_scope.is_gp():
        return _gp_scope.translate(REG, model, ctx_hint, health=TEAM_HEALTH)
    if isinstance(model, str) and model.startswith("GP/"):
        canon = model[3:].strip()
        team = _teams.get_team(REG, canon)
        if team is None or team.get("kind") != "gp":
            return None, f"GP 模型不存在: {model}"
        if not team.get("passthrough"):
            return None, f"GP 团队 {canon} 未开透传（passthrough=false）"
        return _gp_scope.translate(REG, model, ctx_hint, health=TEAM_HEALTH)
    return None, None


async def post_json(backend: Backend, path: str, payload: dict[str, Any]) -> httpx.Response:
    backend.active += 1
    backend.last_used = time.monotonic()
    try:
        url = backend.base() + path

        async def _send(client: httpx.AsyncClient) -> httpx.Response:
            return await client.post(url, json=payload)

        return await _with_proxy_fallback(backend, _send)
    finally:
        backend.active -= 1
        backend.last_used = time.monotonic()


async def post_json_root(root: str, path: str, payload: dict[str, Any]) -> httpx.Response:
    async with httpx.AsyncClient(timeout=120.0) as client:
        return await client.post(root + path, json=payload)


async def open_stream(backend: Backend, path: str, payload: dict[str, Any]):
    backend.active += 1
    backend.last_used = time.monotonic()
    url = backend.base() + path
    headers = backend.headers()

    async def _send(client: httpx.AsyncClient):
        request = client.build_request("POST", url, json=payload, headers=headers)
        response = await client.send(request, stream=True)
        return client, response

    try:
        return await _with_proxy_fallback(backend, _send, stream=True)
    except Exception:
        backend.active -= 1
        raise


def _is_rate_limit(status: int, text: str) -> bool:
    if status == 429:
        return True
    if status in (500, 503, 504):
        low = (text or "").lower()
        markers = ("rps", "rate", "throttl", "too many", "quota", "cooldown", "retry-after")
        return any(m in low for m in markers)
    return False


def _retry_delay(attempt: int) -> float:
    delay = RETRY_BASE_SECONDS * (2 ** attempt)
    return min(delay, RETRY_CAP_SECONDS)


def _cooldown_seconds(headers: dict, attempt: int) -> float:
    ra = headers.get("retry-after") or headers.get("Retry-After")
    if ra:
        try:
            return max(0.5, float(ra))
        except ValueError:
            pass
    return min(_retry_delay(attempt) * 2, 60.0)


def _rotate_on_auth_fail(backend_name: str) -> None:
    """鉴权失败（401/403）时轮转到下一个 API key（多 key 场景）。"""
    be = BACKENDS.get(backend_name)
    if be is not None and getattr(be, "rotate_key", lambda: False)():
        _bump_retry("key_rotated")
        log.warning(f"[route] {backend_name} auth fail -> rotated to API key #{be._key_idx}")


def _record_cooldown(backend: Backend, headers: dict, attempt: int) -> None:
    # 多 key：429 时先轮转到下一个 key（下个请求用新配额），再决定冷却
    if getattr(backend, "rotate_key", lambda: False)():
        _bump_retry("key_rotated")
        log.info(f"[route] {backend.name} 429 -> rotated to API key #{backend._key_idx}")
    merged = _global_retry_cfg((backend.cfg or {}).get("retry"))
    if merged.get("no_cooldown"):
        _bump_retry("cooldown_disabled")
        backend.rps_last = time.monotonic()
        if attempt == 0:  # 只记首轮，避免每波重试刷屏
            log.debug(f"[route] {backend.name} 429/RPS cooldown disabled by rule (attempt={attempt})")
        return
    cooldown = _cooldown_seconds(headers, attempt)
    # 用三级合并后的 retry（provider/model 级覆盖优先），而非只看全局层
    cap = merged.get("cooldown_cap_s")
    if cap:
        try:
            cooldown = min(cooldown, float(cap))
        except (TypeError, ValueError):
            pass
    backend.rps_cooldown_until = time.monotonic() + cooldown
    backend.rps_last = time.monotonic()
    _emit_elastic("cooldown", "warn", backend.name, None,
                  {"cooldown_s": round(cooldown, 1), "attempt": attempt})
    log.info(f"[route] {backend.name} 429/RPS cooldown {cooldown:.1f}s (attempt={attempt})")


_CFG_CACHE: dict[str, dict[str, Any]] = _state.cfg_cache


def _invalidate_cfg_cache() -> None:
    """registry 任何写盘后调用：缓存的解析结果立即失效（规则热生效的前提）。"""
    _CFG_CACHE.clear()


def _live_cfg(name: str, backend: Any = None) -> dict[str, Any]:
    """现取模型配置（provider 继承 + 子级覆盖 + 全局），带解析缓存。

    Backend.cfg 是进程启动时的快照；UI/蓝图改完 registry 后不重启也要立刻生效，
    故重试/限流分支一律走这里。resolve_model 会深拷贝整份 cfg，每请求一次在
    高频路径上是纯浪费——按模型名缓存，写盘时整体失效。

    返回值为共享只读字典：调用方不得就地修改。
    """
    cached = _CFG_CACHE.get(name)
    if cached is not None:
        return cached
    try:
        cfg = REG.resolve_model(name)
        if isinstance(cfg, dict) and cfg:
            _CFG_CACHE[name] = cfg
            return cfg
    except Exception:
        pass
    return (getattr(backend, "cfg", None) or {}) if backend is not None else {}


def _pinned_model(raw_model: str | None, name: str) -> bool:
    """该模型是否被 registry（精确键或 model_prefix）钉死在 name 上。

    钉死的模型无法 failover——换后端只会让上游对同一个模型名再 404 一次，
    形成 request -> 404 -> 换后端 -> 又回到同一后端 的死循环。
    """
    try:
        return resolve(raw_model) == name
    except Exception:
        return False


def _transport_error(name: str, backend: Any, exc: Exception) -> str:
    where = backend.proxy or "直连"
    return f"{name} 不可达（{where}）：{type(exc).__name__}: {exc}"


# 连接层瞬时失败（代理抖动/握手/拨号失败）同后端有限重试。
# 只认「请求确定未发出」的异常类型：ConnectError/ConnectTimeout/ProxyError。
# ReadTimeout 不重试（请求可能已达上游、可能已计费）。
_TRANSPORT_RETRY_MAX = 3
_TRANSPORT_RETRY_WALL_S = 20.0
_TRANSPORT_RETRY_TYPES = (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError)


def _transport_retryable(exc: Exception, n: int, wall_s: float) -> bool:
    return isinstance(exc, _TRANSPORT_RETRY_TYPES) and n <= _TRANSPORT_RETRY_MAX and wall_s < _TRANSPORT_RETRY_WALL_S


def _transport_failover(raw_model: str | None, name: str, backend: Any) -> bool:
    """网络层失败是否该换后端：仅当该模型不是被 registry 精确/前缀钉到这个后端时。"""
    return bool(backend.online and FAILOVER_ENABLED and resolve(raw_model) != name)


def _system_text(m: dict[str, Any]) -> str:
    c = m.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(
            b["text"] for b in c
            if isinstance(b, dict) and isinstance(b.get("text"), str)
        )
    return ""


def _normalize_system_first(messages: Any) -> Any:
    """llama.cpp --jinja 模板常强制 system 必须是 messages[0]（如 q08-tern）。

    opencode 续接/工具流可能把 system 放在中间或末尾，导致上游 500
    'System message must be at the beginning'。这里把所有 system 合并成一条
    提到最前（其余消息顺序不变），仅在本地后端转发前调用。
    """
    if not isinstance(messages, list) or not messages:
        return messages
    sys_msgs = [m for m in messages if isinstance(m, dict) and m.get("role") == "system"]
    if not sys_msgs:
        return messages
    merged_text = "\n\n".join(
        t for t in (_system_text(m) for m in sys_msgs) if t
    )
    rest = [m for m in messages if not (isinstance(m, dict) and m.get("role") == "system")]
    merged = dict(sys_msgs[0])
    merged["role"] = "system"
    merged["content"] = merged_text
    return [merged] + rest


def _policy_global() -> dict[str, Any]:
    """registry.policy_global（全局默认层；优先级 全局 < provider < model）。热读，改盘即生效。"""
    try:
        v = REG.get("policy_global")
    except Exception:
        return {}
    return v if isinstance(v, dict) else {}


def _global_retry_cfg(provider_retry: Any) -> dict[str, Any]:
    """全局 retry 层并入 provider retry（逐类整体替换，provider 优先；标量字段 provider 缺省回落全局）。"""
    g = _policy_global().get("retry")
    g = g if isinstance(g, dict) else {}
    p = provider_retry if isinstance(provider_retry, dict) else {}
    merged = {k: v for k, v in g.items() if k != "on"}
    merged.update({k: v for k, v in p.items() if k != "on"})
    on = {str(k): list(v) for k, v in (g.get("on") or {}).items() if isinstance(v, list)}
    on.update({str(k): list(v) for k, v in (p.get("on") or {}).items() if isinstance(v, list)})
    if on:
        merged["on"] = on
    return merged


def _global_limits() -> dict[str, Any]:
    v = _policy_global().get("limits")
    return v if isinstance(v, dict) else {}


def _global_notify() -> dict[str, Any]:
    v = _policy_global().get("notify")
    return v if isinstance(v, dict) else {}


# 规则生效层（重复规则根治）：team > provider > global > default
_RULE_FIELDS = ("retry", "limits", "notify")


def _team_rule_sources(data: dict[str, Any], team: dict[str, Any]) -> dict[str, str]:
    """团组生效层：team 自身 > 成员的提供者 > 全局 > 默认。

    成员 ref 形如 ``model:<名>`` / ``provider:<id>``；模型名反查所属 provider，
    避免把「成员走 provider 规则」误标成内置默认。
    """
    glob = _policy_global()
    team = team if isinstance(team, dict) else {}
    prov_ids: set[str] = set()
    models = data.get("models") or {}
    providers = data.get("providers") or {}
    for member in team.get("members") or []:
        ref = member.get("ref") if isinstance(member, dict) else member
        ref = str(ref or "")
        kind, _, name = ref.partition(":")
        if kind == "provider" and name in providers:
            prov_ids.add(name)
        elif name:
            for pid, prov in providers.items():
                if name in ((prov or {}).get("models") or {}):
                    prov_ids.add(pid)
                    break
            else:
                cfg = models.get(name) or {}
                pid = cfg.get("provider_id") or cfg.get("provider")
                if isinstance(pid, str) and pid in providers:
                    prov_ids.add(pid)
    out: dict[str, str] = {}
    for field in _RULE_FIELDS:
        if isinstance(team.get(field), dict) and team.get(field):
            out[field] = "team"
        elif any(
            isinstance((providers.get(pid) or {}).get(field), dict)
            and (providers.get(pid) or {}).get(field)
            for pid in prov_ids
        ):
            out[field] = "provider"
        elif isinstance(glob.get(field), dict) and glob.get(field):
            out[field] = "global"
        else:
            out[field] = "default"
    return out


def _rule_sources(provider: dict[str, Any] | None, team: dict[str, Any] | None = None) -> dict[str, str]:
    """每个规则字段当前由哪一层提供：``team`` / ``provider`` / ``global`` / ``default``。"""
    glob = _policy_global()
    prov = provider if isinstance(provider, dict) else {}
    tm = team if isinstance(team, dict) else {}
    out: dict[str, str] = {}
    for field in _RULE_FIELDS:
        if isinstance(tm.get(field), dict) and tm.get(field):
            out[field] = "team"
        elif isinstance(prov.get(field), dict) and prov.get(field):
            out[field] = "provider"
        elif isinstance(glob.get(field), dict) and glob.get(field):
            out[field] = "global"
        else:
            out[field] = "default"
    return out


_HTTP_POOL: dict[tuple[Any, ...], httpx.AsyncClient] = _state.http_pool

# 上游线路对「瞬时新建连接 burst」有硬阈值：2027-01-01 实测 token.sensenova.cn
# 25 路并发新建连接全部 ConnectTimeout(10s)、20 路以内正常；连接池原 max_connections=64
# 让并发请求一起开连被丢包挂起 → 日志刷「deepseek-flash 不可达（直连）：ConnectTimeout」。
# 收到 16（并发 >16 的时间占比 <1%）让建连在 httpx 池内排队摊平；keepalive 8 留出槽位。
# 环境变量可覆盖：NEKO_UPSTREAM_MAX_CONNECTIONS / NEKO_UPSTREAM_MAX_KEEPALIVE。
_POOL_MAX_CONNECTIONS = max(2, int(os.environ.get("NEKO_UPSTREAM_MAX_CONNECTIONS", "16") or 16))
_POOL_MAX_KEEPALIVE = max(
    1, min(_POOL_MAX_CONNECTIONS, int(os.environ.get("NEKO_UPSTREAM_MAX_KEEPALIVE", "8") or 8))
)


def _pool_client(proxy: str | None, timeout: float, *, stream: bool = False) -> httpx.AsyncClient:
    """按 (proxy, timeout, stream) 复用 AsyncClient：保留 keep-alive，省掉每次请求的
    TCP/TLS 握手与 FD 抖动。调用方**不**负责关闭（进程退出时统一关）。
    流式用独立池条目（超时带 connect=10s；response.aclose 后连接自动归还本 client）。
    F2 修正：非流式也用 httpx.Timeout(timeout, connect=10.0)——纯 float 会把 connect
    阶段也拉到 timeout（默认 1800s），on_error 直连挂起时永远等不到 ConnectTimeout，
    代理兜底实际不可达。read 超时保持原 timeout 不变。
    P1 池上限：max_connections=_POOL_MAX_CONNECTIONS（默认 16）防上游瞬时建连 burst。"""
    key = (str(proxy or ""), float(timeout), bool(stream))
    client = _HTTP_POOL.get(key)
    if client is None or client.is_closed:
        tmo: Any = httpx.Timeout(timeout, connect=10.0)
        client = httpx.AsyncClient(
            timeout=tmo,
            proxy=proxy,
            limits=httpx.Limits(
                max_connections=_POOL_MAX_CONNECTIONS,
                max_keepalive_connections=_POOL_MAX_KEEPALIVE,
                keepalive_expiry=90.0,
            ),
        )
        client._neko_pooled = True
        _HTTP_POOL[key] = client
    return client


async def _stream_client_close(client: Any) -> None:
    """流式收尾关闭 client：池化 client 不关（连接随 response.aclose 归还池），
    测试/未池化 fake client 照旧 aclose。"""
    if client is None or getattr(client, "_neko_pooled", False):
        return
    try:
        await client.aclose()
    except Exception:  # noqa: BLE001
        pass


async def _close_pool() -> None:
    for client in list(_HTTP_POOL.values()):
        try:
            await client.aclose()
        except Exception:
            pass
    _HTTP_POOL.clear()


def _global_proxy_mode() -> str:
    """settings.net_proxy_mode（mt_net 全局默认）；热读 registry，缺省 inherit。"""
    try:
        saved = REG.get("settings") if hasattr(REG, "get") else None
        raw = saved.get("net_proxy_mode", "inherit") if isinstance(saved, dict) else "inherit"
    except Exception:
        raw = "inherit"
    return str(raw).strip() if raw is not None and str(raw).strip() else "inherit"


def _proxy_plan(backend: Any) -> Any:
    """按后端 cfg.proxy_mode + 全局默认 + 旧 proxy 解析四态计划（本地后端忽略）。"""
    cfg = getattr(backend, "cfg", None)
    if not isinstance(cfg, dict):
        cfg = {}
    if not getattr(backend, "online", False):
        return _proxy_mode.ProxyPlan("inherit", None, None)
    return _proxy_mode.plan_for(cfg, _global_proxy_mode(), getattr(backend, "proxy", None), online=True)


def _client_for(backend: Any, timeout: float | None = None, *, stream: bool = False) -> httpx.AsyncClient:
    """集中入口：按 proxy_mode 首跳代理返回池化 AsyncClient。"""
    plan = _proxy_plan(backend)
    return _pool_client(plan.proxy, UPSTREAM_TIMEOUT if timeout is None else timeout, stream=stream)


async def _with_proxy_fallback(backend: Any, fn: Any, *, timeout: float | None = None,
                               stream: bool = False) -> Any:
    """按 proxy_mode 执行 ``await fn(client)``；on_error 仅连接级失败后代理重试一次。

    P2：ReadTimeout/流中断/4xx/5xx 不重试（请求可能已达上游/已计费）；
    代理重试仍失败时归因原直连错误；每次重试记入 net_bypass_retries（provider 维度）。
    """
    plan = _proxy_plan(backend)
    client = _client_for(backend, UPSTREAM_TIMEOUT if timeout is None else timeout, stream=stream)
    try:
        return await fn(client)
    except Exception as exc:
        if plan.mode != "on_error" or not plan.fallback_proxy or not _proxy_mode.is_connect_error(exc):
            raise
        _proxy_mode.note_bypass_retry(str(getattr(backend, "name", "?") or "?"))
        retry_client = _pool_client(plan.fallback_proxy, UPSTREAM_TIMEOUT if timeout is None else timeout, stream=stream)
        try:
            return await fn(retry_client)
        except Exception:
            raise exc from None


async def _upstream_post(backend: "Backend", path: str, p: dict[str, Any],
                         absolute: bool = False) -> httpx.Response:
    """单次上游 POST（测试 seam）：带 backend.headers()（API key）；传输异常原样上抛。
    absolute=True 时 path 为完整 URL（模态端点调用方已拼好 backend.base()+url）。"""
    url = path if absolute else backend.base() + path
    headers = backend.headers()

    async def _send(client: httpx.AsyncClient) -> httpx.Response:
        return await client.post(url, json=p, headers=headers)

    return await _with_proxy_fallback(backend, _send)


async def _upstream_open_stream(backend: "Backend", path: str, p: dict[str, Any]):
    """单次流式开流（测试 seam）：返回 (client, response)；异常上抛。active 由调用方管。
    流式 client 走 (proxy, 1800s, stream=True) 池复用；连接随 response.aclose 归还池。"""
    url = backend.base() + path
    headers = backend.headers()

    async def _send(client: httpx.AsyncClient):
        request = client.build_request("POST", url, json=p, headers=headers)
        response = await client.send(request, stream=True)
        return client, response

    return await _with_proxy_fallback(backend, _send, stream=True)


async def _cancel_inflight(inflight: set) -> None:
    """取消并 await 所有在途对冲任务，确保落败 attempt 的 finally 真正关闭 client。

    cancel() 只投递取消；不 await 则 CancelledError 传播/aclose 尚未完成，连接泄漏。
    """
    tasks = [t for t in inflight if not t.done()]
    for t in tasks:
        t.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    inflight.clear()


def _hedge_cfg(cfg: dict[str, Any]) -> tuple[int, float]:
    """对冲重试配置：retry.hedge={n,delay_ms}；n<2 视为关闭。返回 (n, delay 秒)。"""
    hedge = ((cfg or {}).get("retry") or {}).get("hedge") or {}
    try:
        n = int(hedge.get("n") or 0)
        delay_ms = float(hedge.get("delay_ms") or 0)
    except (TypeError, ValueError):
        return 0, 0.0
    return (n, max(delay_ms, 0.0) / 1000.0) if n >= 2 else (0, 0.0)


def _retry_budget(cfg: dict[str, Any]) -> dict[str, int]:
    """重试预算（retry.budget）：max_wall_s / max_waves / max_parallel，0 = 不限。"""
    raw = (((cfg or {}).get("retry") or {}).get("budget")) or {}

    def _num(key: str, default: int) -> int:
        try:
            v = int(raw.get(key) or 0)
        except (TypeError, ValueError):
            v = 0
        return v if v > 0 else default

    return {
        "max_wall_s": _num("max_wall_s", 0),
        "max_waves": _num("max_waves", 0),
        "max_parallel": _num("max_parallel", 3),
    }


def _recent_p50_ms(window: int = 40) -> float:
    """在线调用近 N 条的中位延迟（ms），用于自适应对冲错峰。无样本 → 0。"""
    try:
        samples = [e.get("ms") or 0 for e in list(METRICS)[-window:] if not e.get("error")]
        samples = sorted(float(x) for x in samples if x > 0)
    except Exception:
        return 0.0
    if not samples:
        return 0.0
    return samples[len(samples) // 2]


def _hedge_plan(cfg: dict[str, Any]) -> tuple[int, float, int]:
    """对冲计划：``(n, delay_s, parallel_cap)``。

    支持自适应：``hedge.adaptive`` 时按近期 p50 计算错峰（0.6×p50，夹在
    min_delay_ms..max_delay_ms），并在近期 429 计数达到 ``escalate_after`` 时升到 3 路。
    """
    hedge = ((cfg or {}).get("retry") or {}).get("hedge") or {}
    try:
        n = int(hedge.get("n") or 0)
    except (TypeError, ValueError):
        return 0, 0.0, 3
    if n < 2:
        return 0, 0.0, 3
    try:
        parallel = int(hedge.get("max_parallel") or 0) or 3
    except (TypeError, ValueError):
        parallel = 3
    parallel = max(2, min(parallel, 6))
    n = min(n, parallel)
    try:
        delay_ms = float(hedge.get("delay_ms") or 0)
    except (TypeError, ValueError):
        delay_ms = 0.0
    if hedge.get("adaptive"):
        try:
            lo = float(hedge.get("min_delay_ms") or 150)
            hi = float(hedge.get("max_delay_ms") or 1200)
        except (TypeError, ValueError):
            lo, hi = 150.0, 1200.0
        p50 = _recent_p50_ms()
        delay_ms = min(max(p50 * 0.6, lo), hi) if p50 else lo
        try:
            escalate = int(hedge.get("escalate_after") or 2)
        except (TypeError, ValueError):
            escalate = 2
        if RETRY_STATS.get("by_class", {}).get("rate_limit", 0) >= escalate:
            n = min(parallel, 3)
    return n, max(delay_ms, 0.0) / 1000.0, parallel


def _plan_retry(cfg: dict[str, Any], waves: int, t0: float, *, hedge: bool = True) -> tuple[dict, int, float, bool, int, float]:
    """统一预算 + 对冲规划（三套上游路径共用，防语义漂移）。

    返回 (budget, waves, wall_s, exhausted, hn, hdelay)；exhausted=True 时调用方
    应自撰 503，不得再打上游。hedge=False 用于图像/视频（对冲=双倍计费）。
    """
    budget = _retry_budget(cfg)
    waves += 1
    wall_s = time.monotonic() - t0
    exhausted = bool(
        (budget["max_wall_s"] and wall_s > budget["max_wall_s"])
        or (budget["max_waves"] and waves > budget["max_waves"])
    )
    if hedge:
        hn, hdelay, _cap = _hedge_plan(cfg)
    else:
        hn, hdelay = 1, 0.0
    return budget, waves, wall_s, exhausted, hn, hdelay


def _authored_budget_exhausted(
    cls: str, name: str, upstream: str | None, attempts: int, wall_s: float, max_wall_s: int, waves: int
) -> httpx.Response:
    """重试预算耗尽 → 网关自撰 503（不变量 #6：不原样透传上游错误）。"""
    body = {
        "error": {
            "type": "neko.retry_budget_exhausted",
            "neko": {
                "class": cls,
                "attempts": attempts,
                "wall_s": round(wall_s, 2),
                "max_wall_s": max_wall_s,
                "waves": waves,
                "provider": name,
                "upstream_model": upstream,
            },
            "message": (
                f"重试预算耗尽（{wall_s:.1f}s / {max_wall_s or '∞'}s，{waves} 波）；"
                "请降低并发或调高 retry.budget.max_wall_s"
            ),
        }
    }
    return httpx.Response(503, json=body, headers={"Retry-After": "2"})


async def _hedge_open_stream(
    backend: "Backend",
    path: str,
    p: dict[str, Any],
    cap: int,
    delay: float,
    *,
    max_wall_s: float = 0.0,
    max_launches: int = 0,
) -> tuple[Any, httpx.Response | None, int]:
    """持续替补池（流式）：每 ``delay`` 秒增派一路，最多 ``cap`` 路在飞。

    首个 2xx 胜出并撤销其余（含其 client）；全败返回 ``(None, None, launches)``。
    """
    cap = max(2, int(cap))
    t0 = time.monotonic()
    inflight: set[asyncio.Task] = set()
    next_at = t0
    launches = 0

    async def attempt():
        client = None
        try:
            client, response = await _upstream_open_stream(backend, path, dict(p))
            if response.status_code >= 400:
                await response.aclose()
                await _stream_client_close(client)
                return None
            return client, response
        except asyncio.CancelledError:
            # CancelledError 不是 Exception（py3.11+），落败分支必须自己关 client 再重抛，
            # 否则 cancel 传播时 _upstream_open_stream 的 except Exception 捕不到 → 连接泄漏。
            if client is not None:
                try:
                    await _stream_client_close(client)
                except Exception:  # noqa: BLE001
                    pass
            raise
        except Exception:  # noqa: BLE001
            if client is not None:
                try:
                    await _stream_client_close(client)
                except Exception:  # noqa: BLE001
                    pass
            return None

    try:
        while True:
            now = time.monotonic()
            while len(inflight) < cap:
                if max_launches and launches >= max_launches:
                    break
                if max_wall_s and now - t0 >= max_wall_s:
                    break
                if inflight and delay > 0 and now < next_at:
                    break
                inflight.add(asyncio.create_task(attempt()))
                launches += 1
                if delay > 0:
                    next_at = now + delay
                    break
                now = time.monotonic()
            if not inflight:
                break
            timeout = None
            if len(inflight) < cap and (not max_launches or launches < max_launches) and delay > 0:
                timeout = max(0.0, next_at - time.monotonic())
            if max_wall_s:
                # Round12 P2-2：墙钟上限同时约束 asyncio.wait（原实现只在 wait 返回后才检查）。
                rem = t0 + max_wall_s - time.monotonic()
                if rem <= 0:
                    break
                timeout = rem if timeout is None else min(timeout, rem)
            done, _ = await asyncio.wait(inflight, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                inflight.discard(task)
                try:
                    got = task.result()
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    continue
                if not got:
                    continue
                client, response = got
                await _cancel_inflight(inflight)
                return client, response, launches
            if max_wall_s and time.monotonic() - t0 >= max_wall_s:
                break
    finally:
        await _cancel_inflight(inflight)
    return None, None, launches


async def _hedge_post_json(
    backend: "Backend",
    path: str,
    p: dict[str, Any],
    cap: int,
    delay: float,
    *,
    max_wall_s: float = 0.0,
    max_launches: int = 0,
) -> tuple[httpx.Response | None, int]:
    """持续替补池（非流式）：每 ``delay`` 秒增派一路，最多 ``cap`` 路在飞。

    任一返回 <400 立即撤销其余；全部失败返回最后一个响应（供调用方分类）。
    返回 ``(response|None, launches)``——launches 计入重试预算的"波数"。
    """
    cap = max(2, int(cap))
    t0 = time.monotonic()
    inflight: set[asyncio.Task] = set()
    next_at = t0
    launches = 0
    last: httpx.Response | None = None

    async def attempt():
        return await _upstream_post(backend, path, dict(p))

    try:
        while True:
            now = time.monotonic()
            while len(inflight) < cap:
                if max_launches and launches >= max_launches:
                    break
                if max_wall_s and now - t0 >= max_wall_s:
                    break
                if inflight and delay > 0 and now < next_at:
                    break
                inflight.add(asyncio.create_task(attempt()))
                launches += 1
                if delay > 0:
                    next_at = now + delay
                    break
                now = time.monotonic()
            if not inflight:
                break
            timeout = None
            if len(inflight) < cap and (not max_launches or launches < max_launches) and delay > 0:
                timeout = max(0.0, next_at - time.monotonic())
            if max_wall_s:
                # Round12 P2-2：墙钟上限同时约束 asyncio.wait（原实现只在 wait 返回后才检查）。
                rem = t0 + max_wall_s - time.monotonic()
                if rem <= 0:
                    break
                timeout = rem if timeout is None else min(timeout, rem)
            done, _ = await asyncio.wait(inflight, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                inflight.discard(task)
                try:
                    resp = task.result()
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    continue
                if resp is None:
                    continue
                last = resp
                if resp.status_code < 400:
                    await _cancel_inflight(inflight)
                    return resp, launches
            if max_wall_s and time.monotonic() - t0 >= max_wall_s:
                break
    finally:
        await _cancel_inflight(inflight)
    return last, launches


def _degeneracy_cfg() -> dict:
    """隐藏内置规则：默认开启，仅 sensitivity 建议暴露给调试。"""
    cfg = dict(_degenerate.DEFAULTS)
    try:
        data = getattr(REG, "data", None) or (REG if isinstance(REG, dict) else {})
        raw = (data.get("policy_global") or {}).get("degeneracy") or {}
    except Exception:
        raw = {}
    if isinstance(raw, dict):
        if "enabled" in raw:
            cfg["enabled"] = bool(raw["enabled"])
        if "sensitivity" in raw:
            try:
                cfg["sensitivity"] = max(0.0, min(1.0, float(raw["sensitivity"])))
            except (TypeError, ValueError):
                pass
        if "max_retries" in raw:
            try:
                cfg["max_retries"] = max(0, min(2, int(raw["max_retries"])))
            except (TypeError, ValueError):
                pass
    return cfg


def _response_text(data: Any) -> str:
    """提取各方言（OpenAI/Anthropic/Gemini/Responses）的主文本。"""
    try:
        if not isinstance(data, dict):
            return ""
        ch = data.get("choices")
        if isinstance(ch, list) and ch:
            msg = ch[0].get("message") or {}
            c = msg.get("content")
            if isinstance(c, str):
                return c
            if isinstance(c, list):
                return "".join(b.get("text", "") for b in c
                               if isinstance(b, dict) and b.get("type") in (None, "text"))
            t = ch[0].get("text")
            if isinstance(t, str):
                return t
        cont = data.get("content")
        if isinstance(cont, list):
            return "".join(b.get("text", "") for b in cont
                           if isinstance(b, dict) and b.get("type") == "text")
        cands = data.get("candidates")
        if isinstance(cands, list) and cands:
            parts = ((cands[0].get("content") or {}).get("parts") or [])
            return "".join(p.get("text", "") for p in parts if isinstance(p, dict))
        if isinstance(data.get("output_text"), str):
            return data["output_text"]
        out = data.get("output")
        if isinstance(out, list):
            return "".join(part.get("text", "")
                           for item in out if isinstance(item, dict)
                           for part in (item.get("content") or []) if isinstance(part, dict))
    except Exception:
        pass
    return ""


def _set_response_text(data: Any, text: str) -> bool:
    try:
        if not isinstance(data, dict):
            return False
        ch = data.get("choices")
        if isinstance(ch, list) and ch:
            msg = ch[0].setdefault("message", {})
            if isinstance(msg.get("content"), list):
                blocks = [b for b in msg["content"]
                          if isinstance(b, dict) and b.get("type") not in (None, "text")]
                msg["content"] = ([{"type": "text", "text": text}] if text else []) + blocks
            else:
                msg["content"] = text
            return True
        if isinstance(data.get("content"), list):
            data["content"] = [{"type": "text", "text": text}] if text else []
            return True
        cands = data.get("candidates")
        if isinstance(cands, list) and cands:
            cands[0].setdefault("content", {})["parts"] = [{"text": text}] if text else []
            return True
        if "output_text" in data:
            data["output_text"] = text
            return True
        if isinstance(data.get("output"), list):
            changed = False
            for item in data["output"]:
                if isinstance(item, dict) and isinstance(item.get("content"), list):
                    item["content"] = [{"type": "output_text", "text": text}] if text else []
                    changed = True
            return changed
    except Exception:
        pass
    return False


def _mk_response(resp: Any, data: Any) -> Any:
    try:
        try:
            req = resp.request
        except Exception:
            req = None
        new = httpx.Response(status_code=getattr(resp, "status_code", 200), json=data,
                             request=req)
        meta = getattr(resp, "_neko", None)
        if isinstance(meta, dict):
            new._neko = meta
        return new
    except Exception:
        return resp


def _continuation_payload(p0: dict, cleaned: str) -> dict | None:
    if not isinstance(p0, dict):
        return None
    msgs = p0.get("messages")
    if not isinstance(msgs, list) or not msgs:
        return None
    try:
        msg = copy.deepcopy(msgs)
    except Exception:
        msg = list(msgs)
    msg = msg + [
        {"role": "assistant", "content": cleaned[-4000:]},
        {"role": "user", "content": "继续。不要重复已经写过的句子、列表或引用；直接给出新的、推进性的内容。"},
    ]
    p = dict(p0)
    p["messages"] = msg
    try:
        mt = int(p.get("max_tokens") or 0)
    except (TypeError, ValueError):
        mt = 0
    if mt <= 0 or mt > 2048:
        p["max_tokens"] = 2048
    return p


async def _maybe_continue_degenerate(resp: Any, path: str, p0: dict, sid: str | None,
                                     raw_model: str | None, ctx_hint: int, name: str,
                                     upstream: str | None, t0: float) -> Any:
    cfg = _degeneracy_cfg()
    if not cfg["enabled"]:
        return resp
    try:
        data = resp.json()
    except Exception:
        return resp
    text = _response_text(data)
    if len(text) < 200:
        return resp
    info = _degenerate.analyze(text, cfg["sensitivity"])
    if not info["degenerate"]:
        return resp
    cleaned, _ = _degenerate.clean(text, cfg["sensitivity"])
    _bump_retry("degenerate", None, 1)
    _emit_elastic("degenerate", "warn", name, upstream,
                  {"reason": info["reason"], "ratio": info["ratio"],
                   "cut": info["cut"], "removed": len(text) - len(cleaned)})
    log.warning(f"[degenerate] {name} {info['reason']} ratio={info['ratio']} removed={len(text) - len(cleaned)} -> clean+retry")
    cont = _continuation_payload(p0, cleaned) if cfg["max_retries"] > 0 and cleaned else None
    if cont is not None:
        try:
            resp2 = await _post_json_with_retry(path, cont, sid, raw_model, ctx_hint,
                                                _degeneracy_guard=False)
        except Exception:
            resp2 = None
        if resp2 is not None and resp2.status_code < 400:
            try:
                data2 = resp2.json()
                txt2 = _response_text(data2)
                if len(txt2) >= 200 and _degenerate.analyze(txt2, cfg["sensitivity"])["degenerate"]:
                    txt2, _ = _degenerate.clean(txt2, cfg["sensitivity"])
                    _bump_retry("degenerate", None, 1)
                merged = (cleaned.rstrip() + "\n\n" + txt2.lstrip()) if txt2.strip() else cleaned
                if _set_response_text(data2, merged):
                    return _mk_response(resp2, data2)
            except Exception:
                pass
    if _set_response_text(data, cleaned):
        return _mk_response(resp, data)
    return resp


def _refusal_info(response: Any) -> dict[str, Any] | None:
    """非流式响应体的拒答/内容过滤检测（读 json，失败返回 None）。"""
    try:
        data = response.json()
    except Exception:
        return None
    return _refusal.detect(data)


def _rewrite_refusal_response(response: Any) -> Any:
    """耗尽拒答重试后把 finish_reason 改写为安全终态，避免客户端判成拒答中止。"""
    try:
        data = response.json()
    except Exception:
        return response
    if _refusal.rewrite_finish(data):
        return _mk_response(response, data)
    return response


async def _refusal_retry_or_exhausted(kind: str, detail: Any, name: str, upstream: str | None,
                                      stream: bool, refusal_n: int, raw_model: str | None,
                                      backend: Any, chain: int, cfg: dict[str, Any],
                                      attempted: set[str]) -> tuple[str, int]:
    """记一次拒答事件并裁决怎么走。

    返回 ("retry", n) = 同后端再试；("failover", 0) = 换后端；("exhausted", n) = 放弃重试。
    """
    _bump_retry("refusal")
    try:
        _emit_elastic("refusal", "warn", name, upstream,
                      {"kind": kind, "detail": str(detail)[:120], "stream": stream,
                       "retry": refusal_n + 1})
    except Exception:
        pass
    log.warning(f"[refusal] {name} {upstream} kind={kind} detail={str(detail)[:120]} stream={stream} retry={refusal_n + 1}")
    if refusal_n < REFUSAL_RETRY_MAX:
        return "retry", refusal_n + 1
    try:
        pinned = (_pinned_model(raw_model, name) or (not backend.online) or (not FAILOVER_ENABLED))
    except Exception:
        pinned = True
    if not pinned and chain < int(cfg.get("max_chain", 2) or 2):
        attempted.add(name)
        return "failover", 0
    return "exhausted", refusal_n


class _StreamPeek:
    """把「已预读若干 SSE 行」的响应包成仍可 aiter_lines() 的对象。"""

    def __init__(self, response: Any, ag: Any, buffered: list[str]):
        self._response = response
        self._ag = ag
        self._buf = buffered
        self.status_code = getattr(response, "status_code", 200)
        self._neko = getattr(response, "_neko", None)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._response, name)

    async def aiter_lines(self):
        buf, self._buf = self._buf, []
        for line in buf:
            yield line
        async for line in self._ag:
            yield line

    async def aclose(self) -> None:
        try:
            await self._response.aclose()
        except Exception:
            pass


_REFUSAL_PEEK_LINES = 12
_REFUSAL_PEEK_CHARS = 64


async def _peek_stream_refusal(response: Any) -> tuple[Any, dict[str, Any] | None]:
    """预读 SSE 流头部判定是否拒答/内容过滤。返回 (wrapped_response, info|None)。

    不丢弃已读行（wrap 后原样回放）；读至判定成立，或到头部阈值（12 行 / 64 字），
    或见到正常 finish_reason / tool_calls 即止（正常流几乎零额外延迟）。
    """
    ag = response.aiter_lines().__aiter__()
    buffered: list[str] = []
    acc = ""
    info: dict[str, Any] | None = None
    lines = 0
    while lines < _REFUSAL_PEEK_LINES:
        try:
            line = await ag.__anext__()
        except StopAsyncIteration:
            break
        except Exception:
            break
        lines += 1
        buffered.append(line)
        s = line.strip()
        if not s or not s.startswith("data:"):
            continue
        payload = s[5:].strip()
        if payload == "[DONE]":
            break
        try:
            obj = json.loads(payload)
        except Exception:
            continue
        hit = _refusal.detect_chunk(obj)
        if hit is not None:
            info = hit
            break
        dt = _refusal.text_delta(obj)
        if dt:
            acc += "".join(dt.split())
            m = _refusal.refused_text(acc)
            if m:
                info = {"kind": "text", "detail": m}
                break
        try:
            chs = obj.get("choices")
            if isinstance(chs, list):
                for ch in chs:
                    if not isinstance(ch, dict):
                        continue
                    if ch.get("finish_reason") is not None:
                        lines = _REFUSAL_PEEK_LINES  # 正常结束信号 → 停止预读
                    d = ch.get("delta")
                    if isinstance(d, dict) and d.get("tool_calls"):
                        lines = _REFUSAL_PEEK_LINES
        except Exception:
            pass
        if len(acc) >= _REFUSAL_PEEK_CHARS:
            break
    return _StreamPeek(response, ag, buffered), info


async def _post_json_with_retry(
    path: str,
    payload: dict[str, Any],
    sid: str | None,
    raw_model: str | None,
    ctx_hint: int = 0,
    _degeneracy_guard: bool = True,
) -> httpx.Response:
    """非流式调用 + 策略裁决（PolicyEngine）+ 本地准入桶（LimitManager）+ 可选 failover。
    不变量 #6：429/5xx/timeout 永不原样透传——穷尽后网关自撰 503（neko.upstream_error）；
    本地桶溢出 自撰 429（neko.local_rate_limit）。400/401/403 等客户端错误保留上游原文。"""
    attempted: set[str] = set()
    attempt = 0
    chain = 0
    stripped = False
    shrink_level = 0
    p0 = dict(payload)
    t0 = time.monotonic()
    waves = 0
    transport_n = 0
    refusal_n = 0
    last_cls, last_text, last_name = "server", "", ""
    want_vision = _needs_vision(p0)
    while True:
        try:
            name, upstream, _ = await route(raw_model, ctx_hint, sid, exclude=attempted, vision=want_vision)
        except RuntimeError:
            last_name = last_name or raw_model or "?"
            return _record_call(last_name, None, _authored_upstream_error(last_cls, last_name, None, last_text, max(chain, attempt, 1)), t0, requested=raw_model)
        backend = BACKENDS[name]
        await ensure(name, vision=want_vision)
        _proxy_plan(backend)  # always 缺 proxy 等配置错误先暴露，避免被对冲/重试逻辑吞掉
        p = dict(p0)
        p["model"] = upstream
        if not backend.online:
            p["messages"] = _normalize_system_first(p.get("messages"))
        cfg = _live_cfg(name, backend)
        # 本地准入桶：rpm/tpm/并发任一非 0 才建桶；溢出 → 网关自撰 429，不打上游
        bucket = None
        lease = None
        lim = cfg.get("limits") or _global_limits()
        lim_tuple = (int(lim.get("rpm", 0) or 0), int(lim.get("tpm", 0) or 0), int(lim.get("concurrency", 0) or 0))
        if any(lim_tuple):
            bucket = _limits_mgr().bucket(backend.name, _account_label(cfg, backend), *lim_tuple)
            try:
                lease = bucket.try_acquire(ctx_hint or 0)
            except _RateLimited as rl:
                _bump_retry("local_limited")
                return _record_call(name, upstream, _authored_local_rate_limit(name, rl.wait_s), t0, requested=raw_model)
        backend.active += 1; backend.last_used = time.monotonic(); released = False
        try:
            try:
                response = await _upstream_post(backend, path, p)
            except httpx.HTTPError as exc:
                released = True; _release_lease(bucket, lease, ctx_hint or 0)
                detail = _transport_error(name, backend, exc)
                transport_n += 1
                if _transport_retryable(exc, transport_n, time.monotonic() - t0):
                    _bump_retry("transport")
                    log.info(f"[route] {detail} -> transport retry {transport_n}/{_TRANSPORT_RETRY_MAX}")
                    await asyncio.sleep(0.15 * transport_n)
                    continue
                if _transport_failover(raw_model, name, backend):
                    attempted.add(name)
                    chain += 1
                    log.info(f"[route] {detail} -> failover")
                    continue
                raise RuntimeError(detail) from exc
            finally:
                backend.active -= 1
                backend.last_used = time.monotonic()
            if response.status_code < 400:
                released = True; _release_lease(bucket, lease, _usage_tokens(response))
                _note_model_ok(raw_model or name)
                response = _record_call(name, upstream, response, t0, requested=raw_model)
                if REFUSAL_RETRY:
                    _ri = _refusal_info(response)
                    if _ri is not None:
                        _act, refusal_n = await _refusal_retry_or_exhausted(
                            _ri.get("kind"), _ri.get("detail"), name, upstream, False,
                            refusal_n, raw_model, backend, chain, cfg, attempted)
                        if _act == "retry":
                            await asyncio.sleep(0.05)
                            continue
                        if _act == "failover":
                            chain += 1
                            continue
                        return _rewrite_refusal_response(response)
                if _degeneracy_guard:
                    response = await _maybe_continue_degenerate(
                        response, path, p0, sid, raw_model, ctx_hint, name, upstream, t0)
                return response
            if response.status_code in (401, 403):
                released = True; _release_lease(bucket, lease, ctx_hint or 0)
                _rotate_on_auth_fail(name)
                try:
                    NOTIFY_STORE.emit("auth_fail", "warn", _notify_provider_label(name), upstream, f"HTTP {response.status_code}")
                except Exception:
                    pass
                return _record_call(name, upstream, response, t0, requested=raw_model)
            # 400 走策略引擎（默认 bad_request=[strip_and_retry]：剥离 tools 重试一次；
            # 本地后端 400 由下方「本地 4xx 直返」收口，不进策略）
            if not backend.online and response.status_code != 429 and response.status_code < 500:
                released = True; _release_lease(bucket, lease, ctx_hint or 0)
                return _record_call(name, upstream, response, t0, requested=raw_model)
            text = response.text
            cls = _classify(response.status_code, text, None)
            last_cls, last_text, last_name = cls, text, name
            # 400/422 安全检查未通过（如 failed_precondition_error「安全检查未通过」）：按拒答处理自动重试
            if REFUSAL_RETRY and response.status_code in (400, 422):
                _smark = _refusal.is_safety_error(text)
                if _smark is not None:
                    _act, refusal_n = await _refusal_retry_or_exhausted(
                        "http_safety", _smark, name, upstream, False,
                        refusal_n, raw_model, backend, chain, cfg, attempted)
                    if _act in ("retry", "failover"):
                        if _act == "failover":
                            chain += 1
                        released = True; _release_lease(bucket, lease, ctx_hint or 0)
                        if _act == "retry":
                            await asyncio.sleep(0.05)
                        continue
            # 413 载荷过大：立即内部压缩重试（不向下游暴露）；压缩仍失败则换后端，最后自撰 503
            if response.status_code == 413:
                released = True; _release_lease(bucket, lease, ctx_hint or 0)
                if shrink_level < _PAYLOAD_413_LEVELS:
                    shrink_level += 1
                    p0 = _shrink_payload(p0, shrink_level)
                    _bump_retry("payload_413")
                    log.info(f"[policy] {name} 413 -> 内部压缩重试 L{shrink_level}")
                    continue
                pinned413 = _pinned_model(raw_model, name) or not backend.online or not FAILOVER_ENABLED
                if not pinned413 and chain < int(cfg.get("max_chain", 2) or 2):
                    attempted.add(name)
                    chain += 1
                    log.warning(f"[policy] {name} 413 -> 压缩后仍超限，换后端")
                    continue
                _bump_retry("payload_413_exhausted")
                _emit_elastic("retry_exhausted", "warn", name, upstream,
                              {"class": "payload_too_large", "attempts": attempt + 1, "reason": "payload_413"})
                return _record_call(name, upstream,
                                    _authored_upstream_error("payload_too_large", name, upstream, text, attempt + 1, None), t0,
                                    requested=raw_model)
            if cls == "rate_limit":
                _record_cooldown(backend, dict(response.headers), attempt)
            pinned = _pinned_model(raw_model, name) or not backend.online or not FAILOVER_ENABLED
            engine = _PolicyEngine(
                {"retry": _global_retry_cfg(cfg.get("retry")), "model": upstream},
                max_chain=int(cfg.get("max_chain", 2) or 2),
            )
            decision, attempt, stripped, p0 = await _run_policy_actions(
                engine, cls,
                attempt=attempt, pinned=pinned, stripped=stripped,
                payload=p0, name=name, upstream=upstream, cfg=cfg,
                response_headers=response.headers,
                on_blacklist=lambda: record_model_404(raw_model, name),
            )
            released = True; _release_lease(bucket, lease, ctx_hint or 0)
            if decision == "route":
                if not pinned:
                    attempted.add(name)
                chain += 1
                if chain > int(cfg.get("max_chain", 2) or 2):
                    log.warning(f"[policy] {name} {cls} -> chain cap {chain}，网关自撰 503")
                    _bump_retry("exhausted", cls)
                    _note_model_fail(raw_model or name, cls)
                    _emit_elastic("retry_exhausted", "warn", name, upstream,
                                  {"class": cls, "attempts": attempt + 1, "reason": "chain_cap"})
                    return _record_call(name, upstream, _authored_upstream_error(cls, name, upstream, text, attempt + 1, _retry_after_s(response.headers)), t0, requested=raw_model)
                log.info(f"[policy] {name} {cls} -> route (chain={chain})")
                continue
# 与 chat 流式同源：预算/对冲均由 _plan_retry 统一；仅返回契约不同（此路径直接返回 Response），故不抽公共 helper。
            if decision == "retry":
                budget, waves, wall_s, exhausted, hn, hdelay = _plan_retry(cfg, waves, t0)
                if exhausted:
                    _bump_retry("budget_exhausted", cls)
                    _note_model_fail(raw_model or name, cls)
                    _emit_elastic("budget_exhausted", "error", name, upstream,
                                  {"class": cls, "attempts": attempt + 1, "waves": waves, "wall_s": round(wall_s, 1)})
                    log.warning(f"[policy] {name} {cls} -> 重试预算耗尽 {wall_s:.1f}s/{waves} 波，网关自撰 503")
                    return _record_call(
                        name, upstream,
                        _authored_budget_exhausted(cls, name, upstream, attempt + 1, wall_s, budget["max_wall_s"], waves),
                        t0, requested=raw_model,
                    )
                if hn >= 2 and backend.online:
                    # 加量提速：n 路错峰重发，首个成功即采用（失败路由 helper 关闭）
                    hres, hlaunched = await _hedge_post_json(
                        backend, path, p, hn, hdelay,
                        max_wall_s=budget["max_wall_s"], max_launches=budget["max_waves"],
                    )
                    waves += 1  # 预算按“轮”计：一轮内可并行多路替补，由 wall 与 max_parallel 限定总量
                    _bump_retry("hedge_waves", None, hlaunched)
                    if hres is not None and hres.status_code < 400:
                        _bump_retry("hedge_wins")
                        # 高频事件只进指标，不写通知 ring（否则 500 条全被它占满）
                        return _record_call(name, upstream, hres, t0, requested=raw_model)
                _bump_retry("retries", cls)
                continue
            if cls in ("rate_limit", "server", "timeout"):
                _bump_retry("exhausted", cls)
                _note_model_fail(raw_model or name, cls)
                _emit_elastic("retry_exhausted", "warn", name, upstream,
                              {"class": cls, "attempts": attempt + 1, "reason": "terminal"})
                return _record_call(name, upstream, _authored_upstream_error(cls, name, upstream, text, attempt + 1, _retry_after_s(response.headers)), t0, requested=raw_model)
            return _record_call(name, upstream, response, t0, requested=raw_model)
        finally: None if released else _release_lease(bucket, lease, ctx_hint or 0)


async def iter_openai_chunks(response: httpx.Response):
    # 每行一条完整 JSON（OpenAI/兼容上游的既定格式）；跨行 data 的换行会成为
    # JSON 内的非法裸 \\n，上游不会这样拆，故不做累积（避免无谓复杂度）。
    async for line in response.aiter_lines():
        line = line.strip()
        if not line or not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            return
        try:
            yield json.loads(payload)
        except json.JSONDecodeError:
            continue


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def data_url(media_type: str, data: str) -> str:
    return f"data:{media_type or 'image/png'};base64,{data}"


def error_payload(style: str, message: str, status: int = 400) -> dict[str, Any]:
    if style == "anthropic":
        return {"type": "error", "error": {"type": "invalid_request_error", "message": message}}
    if style == "ollama":
        return {"error": message}
    if style == "gemini":
        gstatus = {400: "INVALID_ARGUMENT", 401: "UNAUTHENTICATED", 403: "PERMISSION_DENIED",
                   404: "NOT_FOUND", 408: "DEADLINE_EXCEEDED", 429: "RESOURCE_EXHAUSTED"}.get(status)
        if gstatus is None:
            gstatus = "UNAVAILABLE" if status >= 500 else "INTERNAL"
        return {"error": {"code": status, "message": message, "status": gstatus}}
    return {"error": {"message": message, "type": "invalid_request_error", "code": status}}


def _json_error_response(raw: bytes, status: int, style: str = "openai") -> JSONResponse:
    """把上游错误体解析为 JSON；非 JSON（纯文本/HTML）时用方言形状包装，避免 JSONDecodeError 500。"""
    try:
        data = json.loads(raw or b"{}")
        if isinstance(data, dict):
            return JSONResponse(data, status_code=status)
        raise ValueError("not an object")
    except (ValueError, UnicodeDecodeError):
        return JSONResponse(error_payload(style, _upstream_error_message(raw), status), status_code=status)


def _safe_choice(result: Any) -> dict[str, Any]:
    """取响应首个 choice；上游返回空 choices/畸形体时不抛 IndexError。

    上游（尤其限流/内容过滤）偶发 200 + 空 choices，直接 ``result["choices"][0]``
    会让方言转换整条链路 500，掩盖真实原因。空时返回 {}，由调用方 .get 兜底。
    """
    try:
        choices = (result or {}).get("choices") or []
        return choices[0] if choices and isinstance(choices[0], dict) else {}
    except (AttributeError, TypeError, IndexError):
        return {}


def _upstream_error_message(raw_body: bytes | str, fallback: str = "upstream error") -> str:
    """从上游错误体提取可读 message，避免把整段 JSON 二次塞进 ``{"error": "..."}``。

    兼容 OpenAI ``{"error":{"message":...}}`` / anthropic / gemini / 纯文本。
    """
    text = raw_body.decode("utf-8", "replace") if isinstance(raw_body, bytes) else str(raw_body)
    try:
        obj = json.loads(text)
        err = obj.get("error") if isinstance(obj, dict) else None
        if isinstance(err, dict):
            return str(err.get("message") or err.get("type") or fallback)
        if isinstance(err, str):
            return err
        if isinstance(obj, dict) and obj.get("message"):
            return str(obj["message"])
    except (ValueError, AttributeError):
        pass
    return text.strip() or fallback


def model_card(name: str) -> dict[str, Any]:
    cfg = MODELS[name]
    is_online = cfg.get("backend") == "online"
    owned = "online" if is_online else "local"
    return {
        "id": name,
        "name": cfg.get("display_name") or cfg.get("name") or name,
        "object": "model",
        "created": 0,
        "owned_by": f"{GATEWAY_NAME}/{owned}" if not is_online else f"{GATEWAY_NAME}/{cfg.get('provider', owned)}",
        "context_length": cfg.get("ctx") or max(
            ((MODELS.get(t) or {}).get("ctx") or 0) for t in cfg.get("tiers", [name])
        ) or 32768,
        "capabilities": ["completion", "chat"] + (["vision"] if cfg.get("mmproj") or cfg.get("kind") == "vision" else []),
        "meta": {"parameters": cfg.get("params"), "quantization": cfg.get("quant"), "backend": cfg.get("backend"), "provider": cfg.get("provider")},
    }


@app.get("/")
async def index():
    return {
        "service": GATEWAY_NAME,
        "ui": "/ui",
        "models": list(MODELS),
        "default": REG["default"],
        "online_backends": sorted(n for n, b in BACKENDS.items() if b.online),
        "dialects": {
            "openai": ["POST /v1/chat/completions", "POST /v1/completions", "POST /v1/responses", "GET /v1/models"],
            "anthropic": ["POST /v1/messages", "POST /v1/messages/count_tokens"],
            "ollama": ["POST /api/chat", "POST /api/generate", "GET /api/tags", "POST /api/show", "GET /api/ps"],
            "gemini": ["POST /v1beta/models/{model}:generateContent", "POST /v1beta/models/{model}:streamGenerateContent", "GET /v1beta/models"],
        },
    }


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "backends": {
            name: {
                "static": backend.static,
                "running": backend.static or (backend.proc is not None and backend.proc.poll() is None),
                "port": backend.port,
                "active": backend.active,
                "idle_seconds": round(time.monotonic() - backend.last_used, 1),
            }
            for name, backend in BACKENDS.items()
        },
    }


@app.get("/v1/models")
async def openai_models(request: Request = None):
    if _gp_scope.is_gp():
        # GP 面：只列 canonical 团组卡，不含 45 个成员名
        return _etag_json(request, {"object": "list", "data": _gp_scope.model_cards(REG, MODELS)})
    # 整体面：45 成员 + passthrough=True 的 GP 透传别名（t15；默认全关 → 45 不变）
    data = [model_card(name) for name in _visible_models()]
    for name, cfg in _visible_models().items():
        for a in _alias_entries(cfg):
            card = model_card(name)
            card = dict(card, id=a["id"], name=a["name"], alias_of=name)
            data.append(card)
    data.extend(_gp_scope.passthrough_alias_cards(REG, MODELS))
    return _etag_json(request, {"object": "list", "data": data})


def _est_tokens(body: dict[str, Any]) -> int:
    """估算输入 token 数：DeepSeek 家族用官方 V4 tokenizer（可用时）；其余按字符启发式。

    计入：messages 文本块 / tool_calls（name+arguments）/ reasoning_content、
    top-level system/instructions/systemInstruction、prompt/input/contents 块、
    tools/functions JSON schema（工具定义是输入大头，漏计会低估数万 token）。
    不计入图片 data-url（图片 token 由视觉模型另计）。
    启发式：ASCII 4 字符/token；非 ASCII（CJK 等）2 字符/token（DeepSeek 实测 ~2.0-2.1）。
    """
    pieces: list[str] = []

    def add(s: Any) -> None:
        if isinstance(s, str) and s:
            pieces.append(s)

    def add_blocks(v: Any, depth: int = 0) -> None:
        if depth > 6 or v is None:
            return
        if isinstance(v, str):
            add(v)
        elif isinstance(v, list):
            for x in v:
                add_blocks(x, depth + 1)
        elif isinstance(v, dict):
            for k in ("text", "content", "input_text", "output_text", "output", "arguments"):
                vv = v.get(k)
                if isinstance(vv, (str, list, dict)):
                    add_blocks(vv, depth + 1)
            vv = v.get("parts")
            if isinstance(vv, list):
                add_blocks(vv, depth + 1)
            if "input" in v:
                vv = v["input"]
                if isinstance(vv, str):
                    add(vv)
                elif isinstance(vv, (dict, list)):
                    try:
                        add(json.dumps(vv, ensure_ascii=False, separators=(",", ":")))
                    except Exception:
                        pass

    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        add_blocks(m.get("content"))
        for tc in m.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            add(fn.get("name"))
            args = fn.get("arguments")
            if isinstance(args, str):
                add(args)
            elif args is not None:
                try:
                    add(json.dumps(args, ensure_ascii=False, separators=(",", ":")))
                except Exception:
                    pass
        add(m.get("reasoning_content"))
    for key in ("prompt", "input", "system", "instructions", "systemInstruction", "contents"):
        add_blocks(body.get(key))
    tl = body.get("tools") or body.get("functions")
    if tl:
        try:
            add(json.dumps(tl, ensure_ascii=False, separators=(",", ":")))
        except Exception:
            pass
    if not pieces:
        return 0
    text = "\n".join(pieces)
    if _token_count.is_deepseek_model(body.get("model")):
        n = _token_count.count_text(text)
        if n:
            return int(n)
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    other_n = len(text) - ascii_n
    return ascii_n // 4 + other_n // 2



@app.post("/v1/chat/completions")
async def openai_chat(request: Request):
    body = await request.json()
    _kind = _media_only_kind(body.get("model"))
    if _kind:
        return JSONResponse({"error": {"message": _media_only_message(str(body.get("model")), _kind), "type": "invalid_request_error"}}, status_code=400)
    _derr = _disabled_model_error(body.get("model"))
    if _derr:
        return JSONResponse({"error": {"message": _derr, "type": "invalid_request_error"}}, status_code=404)
    sid = request.headers.get("X-Session-ID") or body.get("session_id")
    _SESSION_SID_CTX.set(sid)
    ctx_hint = _est_tokens(body) + (body.get("max_tokens") or 0)
    member, gp_err = _gp_translate(body.get("model"), ctx_hint)
    if gp_err:
        return JSONResponse({"error": {"message": gp_err, "type": "invalid_request_error"}}, status_code=404)
    if member:
        body["model"] = member
    if body.get("stream"):
        body, injected = _with_modality_tools(body)
        ctx_hint = _est_tokens(body) + (body.get("max_tokens") or 0)
        client, response, _up = await _open_stream_with_retry("/chat/completions", body, sid, body.get("model"), ctx_hint)
        if injected and response.status_code == 400:
            # 上游不接受注入的工具：退回裸流（不重试工具循环）。
            try:
                await response.aread()
            except Exception:
                pass
            await response.aclose()
            await _stream_client_close(client)
            body = _strip_modality_tools(body)
            injected = False
            ctx_hint = _est_tokens(body) + (body.get("max_tokens") or 0)
            client, response, _up = await _open_stream_with_retry("/chat/completions", body, sid, body.get("model"), ctx_hint)
        if response.status_code >= 400:
            raw = await response.aread()
            await response.aclose()
            await _stream_client_close(client)
            return _json_error_response(raw, response.status_code, "openai")
        if injected:
            gen = _relay_sse_with_tools(
                response, client, body, sid, MODALITY_MAX_ROUNDS - 1,
                raw_model=body.get("model"), ctx_hint=ctx_hint,
            )
        else:
            gen = _relay_sse(response, client)
        return StreamingResponse(gen, media_type="text/event-stream")
    body, injected = _with_modality_tools(body)
    ctx_hint = _est_tokens(body) + (body.get("max_tokens") or 0)
    response = await _post_json_with_retry("/chat/completions", body, sid, body.get("model"), ctx_hint)
    try:
        data = response.json()
    except ValueError:
        return JSONResponse(
            {"error": {"message": "upstream returned non-JSON"}}, status_code=502
        )
    if injected and response.status_code == 400:
        payload = _strip_modality_tools(body)
        retry = await _post_json_with_retry(
            "/chat/completions", payload, sid, payload.get("model"), _est_tokens(payload)
        )
        try:
            data = retry.json()
        except ValueError:
            data = {"error": {"message": "upstream returned non-JSON"}}
        if retry.status_code < 400:
            body, injected, response = payload, False, retry
    if injected and response.status_code < 400:
        data, status = await _modality_tool_loop(body, data, sid, response.status_code)
        return JSONResponse(data, status_code=status)
    return JSONResponse(data, status_code=response.status_code)


class _StreamResult:
    """流式收尾时补记调用：只有 usage，没有可读 body。"""

    status_code = 200

    def __init__(self, usage: dict[str, Any]) -> None:
        self._usage = usage

    def json(self) -> dict[str, Any]:
        return {"usage": self._usage}


def _tap_stream(client: Any, response: Any, upstream: Any, name: str, t0: float,
                *, payload: dict | None = None, path: str = "",
                sid: str | None = None, raw_model: str | None = None,
                ctx_hint: int = 0) -> Any:
    try:
        response._neko = {"backend": name, "upstream": upstream, "t0": t0,
                          "payload": payload, "path": path, "sid": sid,
                          "raw_model": raw_model, "ctx_hint": ctx_hint}
    except Exception:
        pass
    return client, response, upstream


def _sse_delta_text(obj: Any) -> str:
    """从 OpenAI 流 chunk 提取正文增量。"""
    try:
        if not isinstance(obj, dict):
            return ""
        ch = obj.get("choices")
        if isinstance(ch, list) and ch:
            d = ch[0].get("delta") or {}
            c = d.get("content")
            if isinstance(c, str):
                return c
            if isinstance(c, list):
                return "".join(b.get("text", "") for b in c
                               if isinstance(b, dict) and b.get("type") in (None, "text"))
            t = ch[0].get("text")
            if isinstance(t, str):
                return t
    except Exception:
        pass
    return ""


async def _relay_sse(response: httpx.Response, client: httpx.AsyncClient):
    """Relay upstream SSE to the client.

    Mid-stream upstream failures emit a clean OpenAI-style error chunk plus
    [DONE] so the client sees a well-formed termination instead of a silent
    truncation. Per spec D there is no retry after the first byte is flushed;
    the pre-first-byte 429/RPS backoff lives in _open_stream_with_retry.

    Also taps the final usage chunk (OpenAI stream_options / provider default)
    so streaming calls are not invisible in the metrics ledger.

    退化生成保护（隐藏内置规则）：边转发边累积正文，检测到重复循环即停止转发，
    清理后做一次非流式接续，把续写内容以 OpenAI delta 追加，再正常收尾。
    """
    started = False
    usage: dict[str, Any] = {}
    raw_meta = getattr(response, "_neko", None)
    meta = raw_meta if isinstance(raw_meta, dict) else {}
    cfg = _degeneracy_cfg()
    parts: list[str] = []
    grown = 0
    checked = 0
    blank_chunks = 0
    hit: tuple[dict, str] | None = None
    saw_done = False
    saw_finish = False
    try:
        async for line in response.aiter_lines():
            if not line.strip():
                continue
            started = True
            delta = ""
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk == "[DONE]":
                    saw_done = True
                if chunk and chunk != "[DONE]":
                    try:
                        obj = json.loads(chunk)
                    except json.JSONDecodeError:
                        obj = None
                    if isinstance(obj, dict):
                        got = obj.get("usage")
                        if not isinstance(got, dict):
                            got = obj.get("usageMetadata")
                        if isinstance(got, dict) and got:
                            usage = got
                        chs = obj.get("choices")
                        if isinstance(chs, list) and any(
                                isinstance(c, dict) and c.get("finish_reason") for c in chs):
                            saw_finish = True
                        if _refusal.rewrite_finish(obj):
                            line = "data: " + json.dumps(obj, ensure_ascii=False)
                        delta = _sse_delta_text(obj)
            yield (line + "\n\n").encode()
            if not (cfg["enabled"] and delta):
                continue
            parts.append(delta)
            grown += len(delta)
            blank_chunks = blank_chunks + 1 if not delta.strip() else 0
            if grown - checked < 400 and blank_chunks < _DEGENERATE_BLANK_STALL:
                continue
            checked = grown
            text = "".join(parts)
            info = _degenerate.analyze(text, cfg["sensitivity"])
            if info["degenerate"]:
                hit = (info, text)
                break
        if hit is not None:
            info, text = hit
            cleaned, _ = _degenerate.clean(text, cfg["sensitivity"])
            _bump_retry("degenerate", None, 1)
            _emit_elastic("degenerate", "warn", meta.get("backend") or "?",
                          meta.get("upstream"),
                          {"reason": info["reason"], "ratio": info["ratio"],
                           "cut": info["cut"], "removed": len(text) - len(cleaned),
                           "stream": True})
            log.warning(f"[degenerate] stream {meta.get('backend')} {info['reason']} "
                  f"ratio={info['ratio']} removed={len(text) - len(cleaned)} -> cut+retry")
            extra = ""
            if cfg["max_retries"] > 0 and cleaned:
                cont = _continuation_payload(meta.get("payload") or {}, cleaned)
                if cont is not None:
                    try:
                        resp2 = await _post_json_with_retry(
                            meta.get("path") or "/chat/completions", cont,
                            meta.get("sid"), meta.get("raw_model"),
                            int(meta.get("ctx_hint") or 0), _degeneracy_guard=False)
                    except Exception:
                        resp2 = None
                    if resp2 is not None and resp2.status_code < 400:
                        try:
                            txt2 = _response_text(resp2.json())
                            if len(txt2) >= 200 and _degenerate.analyze(
                                    txt2, cfg["sensitivity"])["degenerate"]:
                                txt2, _ = _degenerate.clean(txt2, cfg["sensitivity"])
                                _bump_retry("degenerate", None, 1)
                            extra = txt2
                        except Exception:
                            extra = ""
            if extra.strip():
                ev = {"choices": [{"index": 0, "delta": {"content": "\n\n" + extra},
                                   "finish_reason": None}]}
                yield f"data: {json.dumps(ev)}\n\n".encode()
            fin = {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
            yield f"data: {json.dumps(fin)}\n\n".encode()
            yield b"data: [DONE]\n\n"
            return
        if not started:
            # 上游接受连接但零字节关闭：补发错误帧，避免客户端拿到 200 空 body 静默截断
            log.warning("[route] SSE zero-byte stream (no data lines) -> emitting error chunk")
            err = {"error": {"message": "upstream stream closed without data", "type": "upstream_error"}}
            yield f"data: {json.dumps(err)}\n\n".encode()
            yield b"data: [DONE]\n\n"
        elif not saw_done:
            if saw_finish:
                # 上游给了 finish_reason 却没发 [DONE]：按 OpenAI 流终止规范补齐
                yield b"data: [DONE]\n\n"
            else:
                # 上游干净 EOF 但既无 finish_reason 也无 [DONE]：不能静默截断，补错误帧
                log.warning("[route] SSE upstream closed prematurely (no [DONE]/finish_reason) -> emitting error chunk")
                err = {"error": {"message": "upstream stream ended without [DONE]", "type": "upstream_error"}}
                yield f"data: {json.dumps(err)}\n\n".encode()
                yield b"data: [DONE]\n\n"
    except Exception as exc:
        log.warning(f"[route] SSE upstream broken ({type(exc).__name__}: {exc}, started={started}) -> emitting error chunk")
        err = {"error": {"message": f"upstream stream interrupted: {exc}", "type": "upstream_error"}}
        yield f"data: {json.dumps(err)}\n\n".encode()
        yield b"data: [DONE]\n\n"
    finally:
        if isinstance(raw_meta, dict):
            try:
                _record_call(meta.get("backend") or "?", meta.get("upstream"),
                             _StreamResult(usage),
                             float(meta.get("t0") or time.monotonic()),
                             requested=meta.get("raw_model"))
            except Exception:
                pass
        await response.aclose()
        await _stream_client_close(client)


def _accumulate_stream_tool_call(acc: dict[int, dict[str, Any]], tc: dict[str, Any], pos: int) -> None:
    idx = tc.get("index", pos)
    try:
        idx = int(idx)
    except (TypeError, ValueError):
        idx = pos
    slot = acc.setdefault(idx, {"id": None, "type": "function", "function": {"name": "", "arguments": ""}})
    if tc.get("id"):
        slot["id"] = str(tc["id"])
    if tc.get("type"):
        slot["type"] = str(tc["type"])
    fn = tc.get("function") or {}
    if isinstance(fn, dict):
        if fn.get("name"):
            slot["function"]["name"] += str(fn["name"])
        if fn.get("arguments"):
            slot["function"]["arguments"] += str(fn["arguments"])


def _materialize_tool_calls(acc: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for idx in sorted(acc):
        slot = acc[idx]
        calls.append(
            {
                "id": slot.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                "type": slot.get("type") or "function",
                "function": {
                    "name": slot["function"]["name"],
                    "arguments": slot["function"]["arguments"],
                },
            }
        )
    return calls


async def _relay_sse_with_tools(
    response: Any,
    client: Any,
    body: dict[str, Any],
    sid: str | None,
    rounds_left: int | None = None,
    *,
    raw_model: str | None = None,
    ctx_hint: int = 0,
):
    """带模态工具的流式 SSE 转发器。

    正文/role 增量即时转发；tool_calls 增量先缓冲。若全部属于我方模态工具，
    不向客户端转发 tool_call，代执行后追加 messages 再开下一轮流。若含客户端
    工具则不接管：把缓冲的 tool_calls + finish + [DONE] 补发给客户端。
    退化保护/细节守护未搬自 _relay_sse（TODO: 如需可对齐）。
    """
    if rounds_left is None:
        rounds_left = MODALITY_MAX_ROUNDS - 1
    while True:
        started = False
        usage: dict[str, Any] = {}
        content_parts: list[str] = []
        acc: dict[int, dict[str, Any]] = {}
        finish_reason: str | None = None
        saw_done = False
        raw_meta = getattr(response, "_neko", None)
        meta = raw_meta if isinstance(raw_meta, dict) else {}
        try:
            async for line in response.aiter_lines():
                s = line.strip()
                if not s:
                    continue
                started = True
                if not s.startswith("data:"):
                    continue
                chunk = s[5:].strip()
                if not chunk or chunk == "[DONE]":
                    if chunk == "[DONE]":
                        saw_done = True
                        break
                    continue
                try:
                    obj = json.loads(chunk)
                except (TypeError, ValueError):
                    continue
                if not isinstance(obj, dict):
                    continue
                got = obj.get("usage")
                if not isinstance(got, dict):
                    got = obj.get("usageMetadata")
                if isinstance(got, dict) and got:
                    usage = got
                choices = obj.get("choices")
                ch0 = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
                delta = ch0.get("delta") if isinstance(ch0.get("delta"), dict) else {}
                d_tcs = delta.get("tool_calls")
                if isinstance(d_tcs, list):
                    for pos, tc in enumerate(d_tcs):
                        if isinstance(tc, dict):
                            _accumulate_stream_tool_call(acc, tc, pos)
                    delta = {k: v for k, v in delta.items() if k != "tool_calls"}
                fr = ch0.get("finish_reason")
                if fr:
                    finish_reason = "stop" if str(fr) in _refusal.BLOCKED_FINISH else str(fr)
                text = _sse_delta_text(obj)
                if text:
                    content_parts.append(text)
                if delta:
                    out_obj = dict(obj)
                    ch_list = list(choices) if isinstance(choices, list) else []
                    new_ch0 = dict(ch0)
                    new_ch0["delta"] = delta
                    new_ch0["finish_reason"] = None
                    ch_list[0] = new_ch0
                    out_obj["choices"] = ch_list
                    yield f"data: {json.dumps(out_obj, ensure_ascii=False)}\n\n".encode()
        except Exception as exc:  # noqa: BLE001 - 流中断按 OpenAI 错误帧干净收尾
            log.warning(f"[stream-tools] upstream broken ({type(exc).__name__}: {exc}) -> error chunk")
            err = {"error": {"message": f"upstream stream interrupted: {exc}", "type": "upstream_error"}}
            yield f"data: {json.dumps(err, ensure_ascii=False)}\n\n".encode()
            yield b"data: [DONE]\n\n"
            return
        finally:
            if isinstance(raw_meta, dict):
                try:
                    _record_call(
                        meta.get("backend") or "?",
                        meta.get("upstream"),
                        _StreamResult(usage),
                        float(meta.get("t0") or time.monotonic()),
                        requested=meta.get("raw_model"),
                    )
                except Exception:
                    pass
            try:
                await response.aclose()
            except Exception:
                pass
            await _stream_client_close(client)

        if not started:
            log.warning("[stream-tools] SSE zero-byte stream -> emitting error chunk")
            err = {"error": {"message": "upstream stream closed without data", "type": "upstream_error"}}
            yield f"data: {json.dumps(err, ensure_ascii=False)}\n\n".encode()
            yield b"data: [DONE]\n\n"
            return
        if not finish_reason and not saw_done:
            # 上游干净 EOF 既无 finish_reason 也无 [DONE]：不能伪装成正常 stop
            log.warning("[stream-tools] upstream closed prematurely (no [DONE]/finish_reason) -> error chunk")
            err = {"error": {"message": "upstream stream ended without [DONE]", "type": "upstream_error"}}
            yield f"data: {json.dumps(err, ensure_ascii=False)}\n\n".encode()
            yield b"data: [DONE]\n\n"
            return

        final_finish = finish_reason or ("stop" if not acc else "tool_calls")
        calls = _materialize_tool_calls(acc)
        if not calls:
            fin = {"choices": [{"index": 0, "delta": {}, "finish_reason": final_finish}]}
            yield f"data: {json.dumps(fin, ensure_ascii=False)}\n\n".encode()
            yield b"data: [DONE]\n\n"
            return

        ours = [c for c in calls if c["function"]["name"] in MODALITY_TOOL_NAMES]
        if not ours or len(ours) != len(calls):
            # 客户端自己的工具（或混合）：不接管，补发完整 tool_calls + finish + DONE。
            for pos, call in enumerate(calls):
                ev = {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": pos,
                                        "id": call["id"],
                                        "type": call["type"],
                                        "function": {
                                            "name": call["function"]["name"],
                                            "arguments": call["function"]["arguments"],
                                        },
                                    }
                                ]
                            },
                            "finish_reason": None,
                        }
                    ]
                }
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode()
            fin = {"choices": [{"index": 0, "delta": {}, "finish_reason": final_finish}]}
            yield f"data: {json.dumps(fin, ensure_ascii=False)}\n\n".encode()
            yield b"data: [DONE]\n\n"
            return

        if rounds_left <= 0:
            mark = {"neko": {"tool_rounds_exhausted": True},
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
            yield f"data: {json.dumps(mark, ensure_ascii=False)}\n\n".encode()
            yield b"data: [DONE]\n\n"
            return

        history = list(body.get("messages") or [])
        history.append(
            {"role": "assistant", "content": "".join(content_parts) or None, "tool_calls": calls}
        )
        for call in ours:
            fn = call["function"]
            tool_name = str(fn.get("name"))
            tok = _TOOL_CALL_SID.set(sid)
            try:
                result = await _exec_modality_tool(tool_name, _parse_tool_args(fn.get("arguments")))
            finally:
                _TOOL_CALL_SID.reset(tok)
            history.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "name": tool_name,
                    "content": json.dumps(result, ensure_ascii=False)[:8000],
                }
            )
        payload = dict(body)
        payload["messages"] = history
        payload["stream"] = True
        ctx2 = _est_tokens(payload) + (payload.get("max_tokens") or 0)
        try:
            new_client, new_resp, _up = await _open_stream_with_retry(
                "/chat/completions", payload, sid, payload.get("model"), ctx2
            )
        except Exception as exc:  # noqa: BLE001
            err = {"error": {"message": f"upstream stream reopen failed: {exc}", "type": "upstream_error"}}
            yield f"data: {json.dumps(err, ensure_ascii=False)}\n\n".encode()
            yield b"data: [DONE]\n\n"
            return
        if getattr(new_resp, "status_code", 200) >= 400:
            try:
                raw = await new_resp.aread()
            except Exception:
                raw = b""
            try:
                await new_resp.aclose()
            except Exception:
                pass
            await _stream_client_close(new_client)
            try:
                err_obj = json.loads(raw.decode("utf-8", "replace")) if raw else {}
            except Exception:
                err_obj = {}
            if not isinstance(err_obj, dict) or not err_obj.get("error"):
                err_obj = {"error": {"message": "upstream error during tool loop", "type": "upstream_error"}}
            yield f"data: {json.dumps(err_obj, ensure_ascii=False)}\n\n".encode()
            yield b"data: [DONE]\n\n"
            return
        body, client, response = payload, new_client, new_resp
        raw_model = payload.get("model")
        ctx_hint = ctx2
        rounds_left -= 1
        continue


async def _open_stream_with_retry(
    path: str,
    payload: dict[str, Any],
    sid: str | None,
    raw_model: str | None,
    ctx_hint: int = 0,
):
    """流式调用 + 策略裁决（429/RPS 退避在首字节前，流保持对客户端打开）+ 本地准入桶。
    返回 (client, response, upstream_model)；调用方在 2xx 时 relay，非 2xx 时 aread。
    不变量 #6：429/5xx/timeout 穷尽后 response 为网关自撰 503（neko.upstream_error），
    自撰路径复用已关闭的 client（aclose 幂等；调用方收尾安全）。
    """
    attempted: set[str] = set()
    attempt = 0
    chain = 0
    stripped = False
    shrink_level = 0
    p0 = dict(payload)
    t0 = time.monotonic()
    waves = 0
    transport_n = 0
    refusal_n = 0
    last_cls, last_text, last_name = "server", "", ""
    dead_client: httpx.AsyncClient | None = None  # 自撰响应路径的占位 client（route 异常时新建）
    want_vision = _needs_vision(p0)
    while True:
        try:
            name, upstream, _ = await route(raw_model, ctx_hint, sid, exclude=attempted, vision=want_vision)
        except RuntimeError:
            last_name = last_name or raw_model or "?"
            syn = _authored_upstream_error(last_cls, last_name, None, last_text, max(chain, attempt, 1))
            _record_call(last_name, None, syn, t0, requested=raw_model)
            dead_client = dead_client or httpx.AsyncClient()
            return dead_client, syn, None
        backend = BACKENDS[name]
        await ensure(name, vision=want_vision)
        _proxy_plan(backend)  # always 缺 proxy 等配置错误先暴露，避免被对冲/重试逻辑吞掉
        p = dict(p0)
        p["model"] = upstream
        if not backend.online:
            p["messages"] = _normalize_system_first(p.get("messages"))
        cfg = _live_cfg(name, backend)
        bucket = None
        lease = None
        lim = cfg.get("limits") or _global_limits()
        lim_tuple = (int(lim.get("rpm", 0) or 0), int(lim.get("tpm", 0) or 0), int(lim.get("concurrency", 0) or 0))
        if any(lim_tuple):
            bucket = _limits_mgr().bucket(backend.name, _account_label(cfg, backend), *lim_tuple)
            try:
                lease = bucket.try_acquire(ctx_hint or 0)
            except _RateLimited as rl:
                _bump_retry("local_limited")
                syn = _authored_local_rate_limit(name, rl.wait_s)
                _record_call(name, upstream, syn, t0, requested=raw_model)
                dead_client = dead_client or httpx.AsyncClient()
                return dead_client, syn, upstream
        backend.active += 1; backend.last_used = time.monotonic()
        active = 1; released = False
        try:
            try:
                client, response = await _upstream_open_stream(backend, path, p)
            except httpx.HTTPError as exc:
                released = True; _release_lease(bucket, lease, ctx_hint or 0)
                if active: active = 0; backend.active -= 1; backend.last_used = time.monotonic()
                detail = _transport_error(name, backend, exc)
                transport_n += 1
                if _transport_retryable(exc, transport_n, time.monotonic() - t0):
                    _bump_retry("transport")
                    log.info(f"[route] {detail} -> transport retry {transport_n}/{_TRANSPORT_RETRY_MAX}")
                    await asyncio.sleep(0.15 * transport_n)
                    continue
                if _transport_failover(raw_model, name, backend):
                    attempted.add(name)
                    chain += 1
                    log.info(f"[route] {detail} -> failover")
                    continue
                raise RuntimeError(detail) from exc
            if active: active = 0; backend.active -= 1; backend.last_used = time.monotonic()
            if response.status_code < 400:
                # Round12 P2-3：流式响应尚未消费，response.json() 必失败 → 原 _usage_tokens 返回 0
                # 把 lease 的 est 覆写成 0（tpm 对整条流式路径失效）。保留 est 作为 TPM 记账。
                _est = int(getattr(lease, "est_tokens", 0) or 0) or int(ctx_hint or 0)
                released = True; _release_lease(bucket, lease, _est)
                _note_model_ok(raw_model or name)
                if REFUSAL_RETRY:
                    response, _ri = await _peek_stream_refusal(response)
                    if _ri is not None:
                        _act, refusal_n = await _refusal_retry_or_exhausted(
                            _ri.get("kind"), _ri.get("detail"), name, upstream, True,
                            refusal_n, raw_model, backend, chain, cfg, attempted)
                        if _act in ("retry", "failover"):
                            try:
                                await response.aclose()
                            except Exception:
                                pass
                            await _stream_client_close(client)
                            if _act == "retry":
                                await asyncio.sleep(0.05)
                            else:
                                chain += 1
                            continue
                        # 耗尽：把已预读（含拒答）的头行照常交给 relay（finish_reason 会被改写为 stop）
                        return _tap_stream(client, response, upstream, name, t0,
                                           payload=p0, path=path, sid=sid,
                                           raw_model=raw_model, ctx_hint=ctx_hint)
                # 流式调用由 _relay_sse 在收尾时补记（带 usage）；此处不重复计数
                return _tap_stream(client, response, upstream, name, t0,
                                   payload=p0, path=path, sid=sid,
                                   raw_model=raw_model, ctx_hint=ctx_hint)
            if response.status_code in (401, 403):
                released = True; _release_lease(bucket, lease, ctx_hint or 0)
                _rotate_on_auth_fail(name)
                try:
                    NOTIFY_STORE.emit("auth_fail", "warn", _notify_provider_label(name), upstream, f"HTTP {response.status_code}")
                except Exception:
                    pass
                _record_call(name, upstream, response, t0, requested=raw_model)
                return _tap_stream(client, response, upstream, name, t0,
                                   payload=p0, path=path, sid=sid,
                                   raw_model=raw_model, ctx_hint=ctx_hint)
            # 400 走策略引擎（strip_and_retry），与同步路径一致
            if not backend.online and response.status_code != 429 and response.status_code < 500:
                released = True; _release_lease(bucket, lease, ctx_hint or 0)
                _record_call(name, upstream, response, t0, requested=raw_model)
                return _tap_stream(client, response, upstream, name, t0,
                                   payload=p0, path=path, sid=sid,
                                   raw_model=raw_model, ctx_hint=ctx_hint)
            # 非 2xx 的错误体必须带超时读：部分上游（实测 Google 503）会保持连接不关闭，
            # 裸 aread() 会一直等到客户端超时（实测挂死 60s+）。
            try:
                raw_body = await asyncio.wait_for(response.aread(), timeout=STREAM_ERROR_READ_TIMEOUT)
            except asyncio.TimeoutError:
                released = True; _release_lease(bucket, lease, ctx_hint or 0)
                await response.aclose()
                await _stream_client_close(client)
                raise RuntimeError(
                    f"{name} 返回 {response.status_code} 但错误响应体读取超时"
                    f"（{STREAM_ERROR_READ_TIMEOUT}s，上游保持连接未关闭）"
                )
            text = raw_body.decode("utf-8", "replace")
            cls = _classify(response.status_code, text, None)
            last_cls, last_text, last_name = cls, text, name
            # 413 载荷过大：立即内部压缩重试（流首字节前拦截）
            if response.status_code == 413:
                released = True; _release_lease(bucket, lease, ctx_hint or 0)
                await response.aclose()
                await _stream_client_close(client)
                if shrink_level < _PAYLOAD_413_LEVELS:
                    shrink_level += 1
                    p0 = _shrink_payload(p0, shrink_level)
                    _bump_retry("payload_413")
                    log.info(f"[policy] {name} 413 -> 内部压缩重试 L{shrink_level}（流）")
                    continue
                pinned413 = _pinned_model(raw_model, name) or not backend.online or not FAILOVER_ENABLED
                if not pinned413 and chain < int(cfg.get("max_chain", 2) or 2):
                    attempted.add(name)
                    chain += 1
                    log.warning(f"[policy] {name} 413 -> 压缩后仍超限，换后端（流）")
                    continue
                _bump_retry("payload_413_exhausted")
                _emit_elastic("retry_exhausted", "warn", name, upstream,
                              {"class": "payload_too_large", "attempts": attempt + 1, "reason": "payload_413"})
                syn = _authored_upstream_error("payload_too_large", name, upstream, text, attempt + 1, None)
                _record_call(name, upstream, syn, t0, requested=raw_model)
                return client, syn, upstream
            if cls == "rate_limit":
                _record_cooldown(backend, dict(response.headers), attempt)
            pinned = _pinned_model(raw_model, name) or not backend.online or not FAILOVER_ENABLED
            engine = _PolicyEngine(
                {"retry": _global_retry_cfg(cfg.get("retry")), "model": upstream},
                max_chain=int(cfg.get("max_chain", 2) or 2),
            )
            decision, attempt, stripped, p0 = await _run_policy_actions(
                engine, cls,
                attempt=attempt, pinned=pinned, stripped=stripped,
                payload=p0, name=name, upstream=upstream, cfg=cfg,
                response_headers=response.headers,
                on_blacklist=lambda: record_model_404(raw_model, name),
            )
            released = True; _release_lease(bucket, lease, ctx_hint or 0)
            await response.aclose()
            await _stream_client_close(client)
            if decision == "route":
                if not pinned:
                    attempted.add(name)
                chain += 1
                if chain > int(cfg.get("max_chain", 2) or 2):
                    _bump_retry("exhausted", cls)
                    _note_model_fail(raw_model or name, cls)
                    _emit_elastic("retry_exhausted", "warn", name, upstream,
                                  {"class": cls, "attempts": attempt + 1, "reason": "chain_cap"})
                    syn = _authored_upstream_error(cls, name, upstream, text, attempt + 1, _retry_after_s(response.headers))
                    _record_call(name, upstream, syn, t0, requested=raw_model)
                    log.warning(f"[policy] {name} {cls} -> chain cap {chain}，网关自撰 503（流首字节前）")
                    return client, syn, upstream
                log.info(f"[policy] {name} {cls} -> route (chain={chain}, stream held)")
                continue
# 与 chat 非流式同源：预算/对冲均由 _plan_retry 统一；仅返回契约不同（此路径返回 client/syn/upstream），故不抽公共 helper。
            if decision == "retry":
                budget, waves, wall_s, exhausted, hn, hdelay = _plan_retry(cfg, waves, t0)
                if exhausted:
                    _bump_retry("budget_exhausted", cls)
                    _note_model_fail(raw_model or name, cls)
                    _emit_elastic("budget_exhausted", "error", name, upstream,
                                  {"class": cls, "attempts": attempt + 1, "waves": waves, "wall_s": round(wall_s, 1)})
                    syn = _authored_budget_exhausted(cls, name, upstream, attempt + 1, wall_s, budget["max_wall_s"], waves)
                    _record_call(name, upstream, syn, t0, requested=raw_model)
                    log.warning(f"[policy] {name} {cls} -> 重试预算耗尽 {wall_s:.1f}s/{waves} 波（流）")
                    return client, syn, upstream
                if hn >= 2 and backend.online:
                    # 加量提速：n 路错峰重开流，首个成功流即采用，其余取消关闭
                    hcl, hresp, hlaunched = await _hedge_open_stream(
                        backend, path, p, hn, hdelay,
                        max_wall_s=budget["max_wall_s"], max_launches=budget["max_waves"],
                    )
                    waves += 1  # 预算按“轮”计：一轮内可并行多路替补，由 wall 与 max_parallel 限定总量
                    _bump_retry("hedge_waves", None, hlaunched)
                    if hcl is not None and hresp is not None:
                        _bump_retry("hedge_wins")
                        # 高频事件只进指标，不写通知 ring
                        _note_model_ok(raw_model or name)
                        _record_call(name, upstream, hresp, t0, requested=raw_model)
                        log.info(f"[policy] {name} {cls} -> hedge wave n={hn} won (stream)")
                        return hcl, hresp, upstream
                _bump_retry("retries", cls)
                continue
            if cls in ("rate_limit", "server", "timeout"):
                _bump_retry("exhausted", cls)
                _note_model_fail(raw_model or name, cls)
                _emit_elastic("retry_exhausted", "warn", name, upstream,
                              {"class": cls, "attempts": attempt + 1, "reason": "terminal"})
                syn = _authored_upstream_error(cls, name, upstream, text, attempt + 1, _retry_after_s(response.headers))
                _record_call(name, upstream, syn, t0, requested=raw_model)
                return client, syn, upstream
            _record_call(name, upstream, response, t0, requested=raw_model)
            return _tap_stream(client, response, upstream, name, t0,
                                   payload=p0, path=path, sid=sid,
                                   raw_model=raw_model, ctx_hint=ctx_hint)
        finally:
            if active:
                active = 0
                backend.active -= 1
                backend.last_used = time.monotonic()
            if not released: _release_lease(bucket, lease, ctx_hint or 0)


@app.post("/v1/completions")
async def openai_completions(request: Request):
    body = await request.json()
    _kind = _media_only_kind(body.get("model"))
    if _kind:
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": _media_only_message(str(body.get("model")), _kind)}}, status_code=400)
    _derr = _disabled_model_error(body.get("model"))
    if _derr:
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": _derr}}, status_code=404)
    sid = request.headers.get("X-Session-ID") or body.get("session_id")
    _SESSION_SID_CTX.set(sid)
    ctx_hint = _est_tokens(body) + (body.get("max_tokens") or 0)
    if body.get("stream"):
        client, response, _up = await _open_stream_with_retry("/completions", body, sid, body.get("model"), ctx_hint)
        if response.status_code >= 400:
            raw = await response.aread()
            await response.aclose()
            await _stream_client_close(client)
            return _json_error_response(raw, response.status_code, "openai")
        return StreamingResponse(_relay_sse(response, client), media_type="text/event-stream")
    response = await _post_json_with_retry("/completions", body, sid, body.get("model"), ctx_hint)
    return JSONResponse(response.json(), status_code=response.status_code)


def responses_input_to_messages(body: dict[str, Any]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    instructions = body.get("instructions")
    if isinstance(instructions, str) and instructions:
        messages.append({"role": "system", "content": instructions})
    raw = body.get("input")
    if isinstance(raw, str):
        messages.append({"role": "user", "content": raw})
        return messages
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        role = item.get("role", "user")
        content = item.get("content")
        if isinstance(content, str):
            messages.append({"role": role, "content": content})
            continue
        parts = []
        for block in content or []:
            kind = block.get("type")
            if kind in ("input_text", "text", "output_text"):
                parts.append({"type": "text", "text": block.get("text", "")})
            elif kind == "input_image":
                url = block.get("image_url")
                if isinstance(url, dict):
                    url = url.get("url")
                if url:
                    parts.append({"type": "image_url", "image_url": {"url": url}})
        if parts:
            messages.append({"role": role, "content": parts})
    return messages


@app.post("/v1/responses")
async def openai_responses(request: Request):
    body = await request.json()
    _kind = _media_only_kind(body.get("model"))
    if _kind:
        return JSONResponse({"error": {"message": _media_only_message(str(body.get("model")), _kind), "type": "invalid_request_error"}}, status_code=400)
    _derr = _disabled_model_error(body.get("model"))
    if _derr:
        return JSONResponse({"error": {"message": _derr, "type": "invalid_request_error"}}, status_code=404)
    sid = request.headers.get("X-Session-ID") or body.get("session_id")
    _SESSION_SID_CTX.set(sid)
    ctx_hint = _est_tokens(body) + (body.get("max_output_tokens") or 0)
    member, gp_err = _gp_translate(body.get("model"), ctx_hint)
    if gp_err:
        return JSONResponse({"error": {"message": gp_err, "type": "invalid_request_error"}}, status_code=404)
    if member:
        body["model"] = member
    messages = responses_input_to_messages(body)
    payload: dict[str, Any] = {"messages": messages}
    if body.get("max_output_tokens"):
        payload["max_tokens"] = body["max_output_tokens"]
    if body.get("temperature") is not None:
        payload["temperature"] = body["temperature"]
    if body.get("top_p") is not None:
        payload["top_p"] = body["top_p"]
    response = await _post_json_with_retry("/chat/completions", payload, sid, body.get("model"), ctx_hint)
    if response.status_code >= 400:
        return _json_error_response(await response.aread(), response.status_code, "responses")
    try:
        result = response.json()
    except ValueError:
        return JSONResponse({"error": {"message": "upstream returned non-JSON", "type": "upstream_error"}}, status_code=502)
    text = (_safe_choice(result).get("message") or {}).get("content") or ""
    usage = result.get("usage", {})
    return {
        "id": f"resp_{uuid.uuid4().hex[:24]}",
        "object": "response",
        "created_at": int(time.time()),
        "model": body.get("model") or "",
        "status": "completed",
        "output": [
            {
                "type": "message",
                "id": f"msg_{uuid.uuid4().hex[:24]}",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        ],
        "output_text": text,
        "usage": {
            "input_tokens": usage.get("prompt_tokens", 0),
            "output_tokens": usage.get("completion_tokens", 0),
            "total_tokens": usage.get("total_tokens", 0),
        },
    }


def _anthropic_tools_to_openai(tools: Any) -> list[dict[str, Any]]:
    """Anthropic ``tools`` → OpenAI ``tools``（仅 function 型；input_schema 原样透传）。"""
    out: list[dict[str, Any]] = []
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        name = tool.get("name")
        if not name:
            continue
        fn: dict[str, Any] = {"name": str(name)}
        if tool.get("description"):
            fn["description"] = str(tool["description"])
        schema = tool.get("input_schema")
        fn["parameters"] = schema if isinstance(schema, dict) else {"type": "object", "properties": {}}
        out.append({"type": "function", "function": fn})
    return out


def _anthropic_tool_choice(choice: Any) -> Any:
    """Anthropic ``tool_choice`` → OpenAI ``tool_choice``；未知形态返回 None（不写该键）。"""
    if not isinstance(choice, dict):
        return None
    kind = choice.get("type")
    if kind == "auto":
        return "auto"
    if kind == "any":
        return "required"
    if kind == "none":
        return "none"
    if kind == "tool" and choice.get("name"):
        return {"type": "function", "function": {"name": str(choice["name"])}}
    return None


def _tool_result_text(inner: Any) -> str:
    """tool_result 的 content 可能是 str 或 text 块数组。"""
    if isinstance(inner, str):
        return inner
    if isinstance(inner, list):
        texts = [p.get("text", "") for p in inner if isinstance(p, dict) and p.get("type") == "text"]
        if texts:
            return "".join(texts)
        return json.dumps(inner, ensure_ascii=False)
    if inner is None:
        return ""
    return str(inner)


def anthropic_to_openai(body: dict[str, Any]) -> dict[str, Any]:
    messages: list[dict[str, Any]] = []
    system = body.get("system")
    if isinstance(system, str) and system:
        messages.append({"role": "system", "content": system})
    elif isinstance(system, list):
        text = "".join(part.get("text", "") for part in system if isinstance(part, dict))
        if text:
            messages.append({"role": "system", "content": text})

    for message in body.get("messages", []):
        role = "assistant" if message.get("role") == "assistant" else "user"
        content = message.get("content")
        if isinstance(content, str):
            messages.append({"role": role, "content": content})
            continue

        if role == "assistant":
            parts: list[dict[str, Any]] = []
            tool_calls: list[dict[str, Any]] = []
            for block in content or []:
                if not isinstance(block, dict):
                    continue
                kind = block.get("type")
                if kind == "text" and block.get("text"):
                    parts.append({"type": "text", "text": block["text"]})
                elif kind == "tool_use":
                    tool_calls.append({
                        "id": block.get("id") or f"toolu_{uuid.uuid4().hex[:24]}",
                        "type": "function",
                        "function": {
                            "name": block.get("name") or "unknown",
                            "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False),
                        },
                    })
            if tool_calls:
                # OpenAI 要求 assistant 带 tool_calls；content 可空
                msg: dict[str, Any] = {"role": "assistant", "tool_calls": tool_calls}
                if parts:
                    msg["content"] = parts
                messages.append(msg)
            elif parts:
                messages.append({"role": "assistant", "content": parts})
            continue

        # user：tool_result 必须单独成 role="tool" 消息，且排在普通内容之前
        parts = []
        for block in content or []:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "tool_result":
                messages.append({
                    "role": "tool",
                    "tool_call_id": block.get("tool_use_id") or "",
                    "content": _tool_result_text(block.get("content")),
                })
            elif kind == "text":
                parts.append({"type": "text", "text": block.get("text", "")})
            elif kind == "image":
                source = block.get("source", {})
                if source.get("type") == "base64":
                    parts.append({
                        "type": "image_url",
                        "image_url": {"url": data_url(source.get("media_type"), source.get("data", ""))},
                    })
        if parts:
            messages.append({"role": "user", "content": parts})

    payload: dict[str, Any] = {"messages": messages}
    if body.get("max_tokens"):
        payload["max_tokens"] = body["max_tokens"]
    if body.get("temperature") is not None:
        payload["temperature"] = body["temperature"]
    if body.get("top_p") is not None:
        payload["top_p"] = body["top_p"]
    if body.get("stop_sequences"):
        payload["stop"] = body["stop_sequences"]
    tools = _anthropic_tools_to_openai(body.get("tools"))
    if tools:
        payload["tools"] = tools
        choice = _anthropic_tool_choice(body.get("tool_choice"))
        if choice is not None:
            payload["tool_choice"] = choice
        if body.get("tool_choice", {}).get("disable_parallel_tool_use") if isinstance(body.get("tool_choice"), dict) else False:
            payload["parallel_tool_calls"] = False
    return payload


def _openai_message_to_anthropic_blocks(message: dict[str, Any]) -> list[dict[str, Any]]:
    """OpenAI assistant message（content + tool_calls）→ Anthropic content blocks。"""
    blocks: list[dict[str, Any]] = []
    content = message.get("content")
    if isinstance(content, str):
        if content:
            blocks.append({"type": "text", "text": content})
    elif isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text" and part.get("text"):
                blocks.append({"type": "text", "text": part["text"]})
    for call in message.get("tool_calls") or []:
        if not isinstance(call, dict):
            continue
        fn = call.get("function") or {}
        raw_args = fn.get("arguments")
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) and raw_args else (raw_args or {})
        except (TypeError, ValueError):
            args = {"_raw": raw_args}
        if not isinstance(args, dict):
            args = {"value": args}
        blocks.append({
            "type": "tool_use",
            "id": call.get("id") or f"toolu_{uuid.uuid4().hex[:24]}",
            "name": fn.get("name") or "unknown",
            "input": args,
        })
    return blocks


ANTHROPIC_STOP = {"stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use", "function_call": "tool_use"}


@app.post("/v1/messages")
async def anthropic_messages(request: Request):
    body = await request.json()
    _kind = _media_only_kind(body.get("model"))
    if _kind:
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": _media_only_message(str(body.get("model")), _kind)}}, status_code=400)
    _derr = _disabled_model_error(body.get("model"))
    if _derr:
        return JSONResponse({"type": "error", "error": {"type": "not_found_error", "message": _derr}}, status_code=404)
    sid = request.headers.get("X-Session-ID") or body.get("session_id")
    _SESSION_SID_CTX.set(sid)
    ctx_hint = _est_tokens(body) + (body.get("max_tokens") or 0)
    requested_model = str(body.get("model") or "")
    member, gp_err = _gp_translate(body.get("model"), ctx_hint)
    if gp_err:
        return JSONResponse({"type": "error", "error": {"type": "not_found_error", "message": gp_err}}, status_code=404)
    if member:
        body["model"] = member
    payload = anthropic_to_openai(body)
    backend_name, upstream, _ = await route(body.get("model"), ctx_hint, sid)
    payload["model"] = upstream
    if body.get("stream"):
        payload["stream"] = True
        client, response, _up = await _open_stream_with_retry("/chat/completions", payload, sid, body.get("model"), ctx_hint)
        if response.status_code >= 400:
            raw = await response.aread()
            await response.aclose()
            await _stream_client_close(client)
            return JSONResponse(error_payload("anthropic", _upstream_error_message(raw)), status_code=response.status_code)
        return StreamingResponse(_anthropic_stream(response, client, backend_name, requested_model), media_type="text/event-stream")
    response = await _post_json_with_retry("/chat/completions", payload, sid, body.get("model"), ctx_hint)
    if response.status_code >= 400:
        return JSONResponse(error_payload("anthropic", _upstream_error_message(response.text)), status_code=response.status_code)
    result = response.json()
    choice = _safe_choice(result)
    usage = result.get("usage", {})
    blocks = _openai_message_to_anthropic_blocks(choice.get("message") or {})
    finish = choice.get("finish_reason")
    return {
        "id": f"msg_{uuid.uuid4().hex[:24]}",
        "type": "message",
        "role": "assistant",
        "model": requested_model or backend_name,
        "content": blocks or [{"type": "text", "text": ""}],
        "stop_reason": "tool_use" if any(b["type"] == "tool_use" for b in blocks) else ANTHROPIC_STOP.get(finish, "end_turn"),
        "stop_sequence": None,
        "usage": {
            "input_tokens": usage.get("prompt_tokens", 0),
            "output_tokens": usage.get("completion_tokens", 0),
        },
    }


async def _anthropic_stream(response: httpx.Response, client: httpx.AsyncClient, name: str, model_alias: str = ""):
    def event(kind: str, data: dict[str, Any]) -> bytes:
        return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()

    async def open_tool_block(slot: dict[str, Any]):
        slot["started"] = True
        yield event("content_block_start", {
            "type": "content_block_start", "index": slot["index"],
            "content_block": {"type": "tool_use", "id": slot["id"], "name": slot["name"], "input": {}},
        })

    text_index: int | None = None
    next_index = 0
    tools: dict[int, dict[str, Any]] = {}
    finish_reason: str | None = None
    output_tokens = 0
    stream_usage: dict[str, Any] = {}
    try:
        yield event("message_start", {
            "type": "message_start",
            "message": {
                "id": f"msg_{uuid.uuid4().hex[:24]}", "type": "message", "role": "assistant",
                "model": model_alias or name, "content": [], "stop_reason": None, "stop_sequence": None,
                "usage": {"input_tokens": 0, "output_tokens": 0},
            },
        })
        async for chunk in iter_openai_chunks(response):
            choice = _safe_choice(chunk)
            delta = choice.get("delta") or {}
            if choice.get("finish_reason"):
                finish_reason = choice["finish_reason"]
            if delta.get("content"):
                if text_index is None:
                    text_index = next_index
                    next_index += 1
                    yield event("content_block_start", {
                        "type": "content_block_start", "index": text_index,
                        "content_block": {"type": "text", "text": ""},
                    })
                yield event("content_block_delta", {
                    "type": "content_block_delta", "index": text_index,
                    "delta": {"type": "text_delta", "text": delta["content"]},
                })
            for call in delta.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                tidx = int(call.get("index") or 0)
                fn = call.get("function") or {}
                slot = tools.get(tidx)
                if slot is None:
                    slot = {
                        "index": next_index,
                        "id": call.get("id") or f"toolu_{uuid.uuid4().hex[:24]}",
                        "name": fn.get("name") or "unknown",
                        "started": False,
                    }
                    next_index += 1
                    tools[tidx] = slot
                elif fn.get("name") and slot["name"] == "unknown":
                    slot["name"] = fn["name"]
                if not slot["started"]:
                    async for ev in open_tool_block(slot):
                        yield ev
                fragment = fn.get("arguments")
                if fragment:
                    yield event("content_block_delta", {
                        "type": "content_block_delta", "index": slot["index"],
                        "delta": {"type": "input_json_delta", "partial_json": fragment},
                    })
            usage = chunk.get("usage") or {}
            if isinstance(usage, dict) and usage:
                stream_usage = usage
                if usage.get("completion_tokens"):
                    output_tokens = usage["completion_tokens"]

        for slot in sorted(tools.values(), key=lambda s: s["index"]):
            if slot["started"]:
                yield event("content_block_stop", {"type": "content_block_stop", "index": slot["index"]})
        if text_index is not None:
            yield event("content_block_stop", {"type": "content_block_stop", "index": text_index})
        stop_reason = "tool_use" if tools else ANTHROPIC_STOP.get(finish_reason or "", "end_turn")
        yield event("message_delta", {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": output_tokens},
        })
        yield event("message_stop", {"type": "message_stop"})
    except Exception as exc:
        log.warning(f"[route] anthropic SSE broken ({type(exc).__name__}: {exc}) -> emitting error + message_stop")
        yield event("error", {"type": "error", "error": {"type": "api_error", "message": f"upstream stream interrupted: {exc}"}})
        yield event("message_stop", {"type": "message_stop"})
    finally:
        # 流式调用同样计入指标（与 _relay_sse 一致）：读 response._neko 拿 backend/upstream/t0。
        meta = getattr(response, "_neko", None)
        if isinstance(meta, dict):
            try:
                usage = dict(stream_usage)
                if not usage.get("completion_tokens"):
                    usage["completion_tokens"] = output_tokens
                _record_call(meta.get("backend") or name, meta.get("upstream"),
                             _StreamResult(usage), float(meta.get("t0") or time.monotonic()),
                             requested=meta.get("raw_model"))
            except Exception:
                pass
        await response.aclose()
        await _stream_client_close(client)


@app.post("/v1/messages/count_tokens")
async def anthropic_count_tokens(request: Request):
    body = await request.json()
    sid = request.headers.get("X-Session-ID") or body.get("session_id")
    _SESSION_SID_CTX.set(sid)
    name, _upstream, _ = await route(body.get("model"), body.get("max_tokens") or 0, sid)
    payload = anthropic_to_openai(body)
    backend = BACKENDS[name]
    pieces: list[str] = []
    for msg in payload["messages"]:
        content = msg.get("content")
        if isinstance(content, str):
            pieces.append(content)
        elif isinstance(content, list):
            pieces.extend(p.get("text", "") for p in content if isinstance(p, dict))
        for call in msg.get("tool_calls") or []:
            fn = call.get("function") or {}
            pieces.append(f"{fn.get('name', '')} {fn.get('arguments', '')}")
    flat = "\n".join(pieces)
    if _token_count.is_deepseek_model(body.get("model")) or _token_count.is_deepseek_model(name):
        n = _token_count.count_text(flat)
        if n is not None:
            return {"input_tokens": max(1, int(n))}
    root = backend.base()[:-3] if backend.base().endswith("/v1") else backend.base()
    try:
        response = await post_json_root(root, "/tokenize", {"content": flat})
        if response.status_code == 200:
            return {"input_tokens": len(response.json().get("tokens", []))}
    except Exception:
        pass
    return {"input_tokens": max(1, len(flat) // 3)}


# 非文本模态（图像/视频）直通代理：上游这些模型不走 /chat/completions。
# 连接配置复用同 provider 的在线 chat 后端，避免在 registry 重复存 key。

def _media_only_kind(name: str | None) -> str | None:
    """图像/视频专用模型被拿来做 chat 时给出明确 400，而不是让上游报 model_missing。"""
    key = str(name or "")
    if key in _image_catalog():
        return "图像"
    if key in _video_catalog():
        return "视频"
    return None


def _media_only_message(name: str, kind: str) -> str:
    endpoint = "/v1/images/generations 或 /v1/images/edits" if kind == "图像" else "/v1/videos"
    return f"{name} 是{kind}模型，只支持 {endpoint}，不能用于 chat/completions"


IMAGE_MODELS: dict[str, dict[str, str]] = {
    "sensenova-u1.6-lite":   {"provider": "sensenova", "upstream_model": "sensenova-u1.6-lite"},
    # 旧 Model ID 兼容：平台过渡期后下线，本地直指 u1.6-lite 避免中断
    "sensenova-u1.5-lite":   {"provider": "sensenova", "upstream_model": "sensenova-u1.6-lite"},
    "sensenova-u1.5-fast":   {"provider": "sensenova", "upstream_model": "sensenova-u1.6-lite"},
    "agnes-image-2.0-flash": {"provider": "agnes", "upstream_model": "agnes-image-2.0-flash"},
    "agnes-image-2.1-flash": {"provider": "agnes", "upstream_model": "agnes-image-2.1-flash"},
    "agnes-image-2.5-flash": {"provider": "agnes", "upstream_model": "agnes-image-2.5-flash"},
}
VIDEO_MODELS: dict[str, dict[str, str]] = {
    "agnes-video-2.5":       {"provider": "agnes", "upstream_model": "agnes-video-2.5"},
    "agnes-video-2.5-flash": {"provider": "agnes", "upstream_model": "agnes-video-2.5-flash"},
}


def _provider_label_enabled(label: str, providers: dict[str, Any]) -> bool:
    """展示标签（sensenova/agnes/google-aistudio）是否仍有启用的 provider 承载。"""
    if not label:
        return False
    low = label.lower()
    matches = [p for p in providers
               if str(p).lower() == low or low in str(p).lower()]
    return not matches or any(bool((providers[p] or {}).get("enabled", True)) for p in matches)


def _media_catalog(static: dict[str, dict[str, str]], section: str) -> dict[str, dict[str, str]]:
    """静态模态目录 + registry.<section> 合并（registry 胜出）。

    registry 条目转成 {provider, upstream_model}；禁用 provider 的条目不可见，
    静态条目的展示标签没有启用 provider 承载时同样过滤。
    """
    data = getattr(REG, "data", None) or (REG if isinstance(REG, dict) else {})
    providers = data.get("providers") or {}
    catalog: dict[str, dict[str, str]] = {}
    for name, ent in static.items():
        if providers and not _provider_label_enabled(str(ent.get("provider") or ""), providers):
            continue
        catalog[name] = dict(ent)
    for name, cfg in (data.get(section) or {}).items():
        cfg = cfg or {}
        pid = str(cfg.get("provider_id") or "")
        provider = str(cfg.get("provider") or pid or "")
        if not provider:
            continue
        if pid and pid in providers:
            if not bool((providers[pid] or {}).get("enabled", True)):
                continue
        elif providers and not _provider_label_enabled(provider, providers):
            continue
        ent = {"provider": provider, "upstream_model": str(cfg.get("upstream_model") or name)}
        if pid:
            ent["provider_id"] = pid
        catalog[name] = ent
    return catalog


def _image_catalog() -> dict[str, dict[str, str]]:
    return _media_catalog(IMAGE_MODELS, "image_models")


def _video_catalog() -> dict[str, dict[str, str]]:
    return _media_catalog(VIDEO_MODELS, "video_models")


def _provider_conn(provider: str) -> Backend | None:
    for b in BACKENDS.values():
        if b.online and b.cfg.get("provider") == provider:
            return b
    return None


def _modal_target(body: dict[str, Any], catalog: dict[str, dict[str, str]]):
    model = str(body.get("model") or "")
    ent = catalog.get(model)
    if ent is None:
        return None, None, None
    backend = _provider_conn(ent["provider"])
    if backend is None:
        return None, None, None
    payload = dict(body)
    payload["model"] = ent["upstream_model"]
    return backend, payload, ent


def _modal_unknown(model: Any, catalog: dict[str, dict[str, str]]) -> JSONResponse:
    return JSONResponse(
        {"error": {"message": f"unknown model: {model}", "available": sorted(catalog)}},
        status_code=400,
    )


def _modal_no_provider(provider: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"message": f"no online backend for provider '{provider}' (missing key/base_url?)"}},
        status_code=503,
    )


def _modal_cfg(ent: dict[str, Any]) -> dict[str, Any]:
    """图像/视频条目的有效配置：provider 基座（retry / limits / account）+ 条目覆盖。

    模态端点仍保持「单 provider、不跨后端、不对冲」（对冲=双倍计费），
    但重试次数与准入桶规则和聊天端点一致——规则只在网关侧维护一份。
    """
    cfg: dict[str, Any] = dict(ent or {})
    pid = str(cfg.get("provider_id") or cfg.get("provider") or "")
    provider: dict[str, Any] = {}
    try:
        data = getattr(REG, "data", None) or REG
        providers = data.get("providers") or {}
        # IMAGE/VIDEO_MODELS 的 provider 是展示标签（"sensenova"/"agnes"），不是真 provider key。
        # 精确键未命中时按关键字匹配 provider id（含 host slug 的 id，如 token-sensenova-cn）。
        if pid and pid not in providers:
            for cand in providers:
                if pid.lower() in str(cand).lower() or str(cand).lower().startswith(pid.lower()):
                    pid = cand
                    break
        if pid:
            provider = providers.get(pid) or {}
    except Exception:
        provider = {}
    for key in ("retry", "limits", "account"):
        if cfg.get(key) is None and provider.get(key) is not None:
            cfg[key] = provider[key]
    return cfg


async def _modal_policy_call(
    backend: "Backend",
    ent: dict[str, str],
    url: str,
    payload: dict[str, Any],
    *,
    timeout: float,
    get: bool = False,
    params: dict[str, Any] | None = None,
) -> httpx.Response:
    """images/videos 统一策略路径（todo 9）：本地准入桶 → 上游 → classify 裁决 → 有限重试 → 自撰 503。
    单 provider（不跨 provider failover，等价 pinned 语义）；429/5xx 永不原样透传（不变量 #6）。"""
    cfg: dict[str, Any] = _modal_cfg(ent)
    upstream_model = str(ent.get("upstream_model") or "")
    engine = _PolicyEngine({"retry": _global_retry_cfg(cfg.get("retry")), "model": upstream_model}, max_chain=1)
    attempt = 0
    stripped = False
    p0 = dict(payload)
    bucket = None
    waves = 0
    t0 = time.monotonic()
    lim = cfg.get("limits") or {}
    lim_tuple = (int(lim.get("rpm", 0) or 0), int(lim.get("tpm", 0) or 0), int(lim.get("concurrency", 0) or 0))
    if any(lim_tuple):
        bucket = _limits_mgr().bucket(backend.name, _account_label(cfg, backend), *lim_tuple)
    while True:
        lease = None
        if bucket is not None:
            try:
                lease = bucket.try_acquire(0)
            except _RateLimited as rl:
                return _authored_local_rate_limit(backend.name, rl.wait_s)
        backend.active += 1
        backend.last_used = time.monotonic()
        try:
            if get:
                async def _send(client: httpx.AsyncClient) -> httpx.Response:
                    return await client.get(url, params=params, headers=backend.headers())

                resp = await _with_proxy_fallback(backend, _send, timeout=timeout)
            else:
                resp = await _upstream_post(backend, url, p0, absolute=True)
        except _proxy_mode.ProxyConfigError:
            _release_lease(bucket, lease, 0)
            raise
        finally:
            backend.active -= 1
            backend.last_used = time.monotonic()
        if resp.status_code < 400:
            _release_lease(bucket, lease, _usage_tokens(resp))
            return resp
        if resp.status_code in (401, 403):
            _release_lease(bucket, lease, 0)
            if getattr(backend, "rotate_key", lambda: False)():
                _bump_retry("key_rotated")
                log.warning(f"[route] {backend.name} auth fail -> rotated to API key #{backend._key_idx}")
            try:
                NOTIFY_STORE.emit("auth_fail", "warn", _notify_provider_label(backend.name), upstream_model, f"HTTP {resp.status_code}")
            except Exception:
                pass
            return resp
        # 400 走策略引擎（strip_and_retry 对图像端点同样适用）
        text = resp.text
        cls = _classify(resp.status_code, text, None)
        if cls == "rate_limit":
            _record_cooldown(backend, dict(resp.headers), attempt)
        decision, attempt, stripped, p0 = await _run_policy_actions(
            engine, cls,
            attempt=attempt, pinned=True, stripped=stripped,
            payload=p0, name=backend.name, upstream=upstream_model,
            cfg=cfg, response_headers=resp.headers,
        )
        _release_lease(bucket, lease, 0)
# 与 chat 非流式/流式同源：预算与对冲由 _plan_retry 统一；图像/视频 hedge=False（对冲=双倍计费）。
        if decision == "retry":
            budget, waves, wall_s, exhausted, _hn, _hdelay = _plan_retry(cfg, waves, t0, hedge=False)
            if exhausted:
                _bump_retry("budget_exhausted", cls)
                _emit_elastic("budget_exhausted", "error", backend.name, upstream_model,
                              {"class": cls, "attempts": attempt + 1, "waves": waves, "wall_s": round(wall_s, 1)})
                return _authored_budget_exhausted(
                    cls, backend.name, upstream_model, attempt + 1, wall_s,
                    budget["max_wall_s"], waves,
                )
            continue
        if cls in ("rate_limit", "server", "timeout"):
            return _authored_upstream_error(cls, backend.name, upstream_model, text, attempt + 1, _retry_after_s(resp.headers))
        return resp


@app.post("/v1/images/generations")
async def images_generations(request: Request):
    """文生图/图生图直通。sensenova 用 size 常量(2K/4K|WxH)；agnes 用 size 层级(1K-4K)+ratio，
    img2img 走 extra_body.image，response_format 必须在 extra_body 内。"""
    body = await request.json()
    if not isinstance(body, dict):
        return JSONResponse({"error": {"message": "请求体必须是 JSON 对象", "type": "invalid_request_error"}}, status_code=400)
    catalog = _image_catalog()
    backend, payload, ent = _modal_target(body, catalog)
    if backend is None:
        if ent is None:
            return _modal_unknown(body.get("model"), catalog)
        return _modal_no_provider(ent["provider"])
    t0 = time.monotonic()
    resp = await _modal_policy_call(
        backend, ent, backend.base() + "/images/generations", payload, timeout=360.0,
    )
    _record_call(backend.name, payload["model"], resp, t0)
    return JSONResponse(resp.json(), status_code=resp.status_code)


@app.post("/v1/images/edits")
async def images_edits(request: Request):
    """图生图直通（sensenova /v1/images/edits；至多 5 张参考图 images[{image_url}]）。"""
    body = await request.json()
    if not isinstance(body, dict):
        return JSONResponse({"error": {"message": "请求体必须是 JSON 对象", "type": "invalid_request_error"}}, status_code=400)
    catalog = _image_catalog()
    backend, payload, ent = _modal_target(body, catalog)
    if backend is None:
        if ent is None:
            return _modal_unknown(body.get("model"), catalog)
        return _modal_no_provider(ent["provider"])
    t0 = time.monotonic()
    resp = await _modal_policy_call(
        backend, ent, backend.base() + "/images/edits", payload, timeout=360.0,
    )
    _record_call(backend.name, payload["model"], resp, t0)
    return JSONResponse(resp.json(), status_code=resp.status_code)


@app.post("/v1/videos")
async def videos_create(request: Request):
    """创建视频任务（Agnes 异步）。转发上游 POST /v1/videos，返回含 video_id 的任务对象。"""
    body = await request.json()
    if not isinstance(body, dict):
        return JSONResponse({"error": {"message": "请求体必须是 JSON 对象", "type": "invalid_request_error"}}, status_code=400)
    catalog = _video_catalog()
    backend, payload, ent = _modal_target(body, catalog)
    if backend is None:
        if ent is None:
            return _modal_unknown(body.get("model"), catalog)
        return _modal_no_provider(ent["provider"])
    t0 = time.monotonic()
    resp = await _modal_policy_call(
        backend, ent, backend.base() + "/videos", payload, timeout=120.0,
    )
    _record_call(backend.name, payload["model"], resp, t0)
    return JSONResponse(resp.json(), status_code=resp.status_code)


@app.get("/v1/videos/{video_id}")
async def videos_status(video_id: str, model: str = "agnes-video-2.5"):
    """查询视频任务状态。网关代为轮询上游 GET {root}/agnesapi?video_id=..&model_name=..，
    返回原始任务对象（status=completed 时含 url）。客户端每 1-2s 调一次直到 completed/failed。"""
    catalog = _video_catalog()
    ent = catalog.get(model)
    if ent is None:
        return _modal_unknown(model, catalog)
    backend = _provider_conn(ent["provider"])
    if backend is None:
        return _modal_no_provider(ent["provider"])
    root = backend.base()[:-3] if backend.base().endswith("/v1") else backend.base()
    t0 = time.monotonic()
    resp = await _modal_policy_call(
        backend, ent, root + "/agnesapi", {},
        timeout=60.0, get=True,
        params={"video_id": video_id, "model_name": ent["upstream_model"]},
    )
    _record_call(backend.name, f"{ent['upstream_model']}:poll", resp, t0)
    return JSONResponse(resp.json(), status_code=resp.status_code)


# --------------------------------------------------------------------------- #
# 非文本模态工具（function-calling 注入）
#
# 让纯文本对话模型也能"生成图片/视频"：把图像/视频直通端点包成 OpenAI function
# 工具，在**非流式** /v1/chat/completions 请求中注入；模型返回 tool_calls 时由
# 网关执行、结果以 role=tool 回灌，最多 4 轮。
#
# 取舍：
# - 只对非流式注入。流式客户端若意外收到 tool_calls 会中断输出，而流式回灌要重开
#   上游（语义复杂且易挂），故 stream 路径保持纯透传。
# - 仅当 tool_calls **全部**属于本网关工具时才执行；混入调用方自定义工具时原样
#   返回，避免劫持客户端自己的工具链。
# - registry 顶层 tool_mode 控制：inject（默认）/ passthrough / none。
# --------------------------------------------------------------------------- #

MODALITY_MAX_ROUNDS = 4
MODALITY_TOOL_MODE_DEFAULT = "inject"
MODALITY_TOOL_MODES = ("inject", "passthrough", "none")
MODALITY_OUTPUT_DIR = Path(
    os.environ.get("GATEWAY_OUTPUT_DIR") or os.path.join(_REPO, "outputs")
)
MODALITY_TOOL_NAMES = frozenset(
    {"generate_image", "edit_image", "generate_video", "video_status"}
)


def _tool_mode() -> str:
    mode = str(REG.get("tool_mode") or MODALITY_TOOL_MODE_DEFAULT)
    return mode if mode in MODALITY_TOOL_MODES else MODALITY_TOOL_MODE_DEFAULT


def _modality_tool_specs() -> list[dict[str, Any]]:
    image_choices = sorted(_image_catalog())
    video_choices = sorted(_video_catalog())
    return [
        {
            "type": "function",
            "function": {
                "name": "generate_image",
                "description": (
                    "Generate an image from a text prompt. Returns saved local file "
                    "paths (served under /outputs) and/or upstream URLs."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string", "description": "Image description."},
                        "model": {"type": "string", "enum": image_choices},
                        "size": {"type": "string", "description": "e.g. 1024x1024 / 2K / 4K."},
                        "ratio": {"type": "string", "description": "Aspect ratio, e.g. 16:9."},
                        "n": {"type": "integer", "minimum": 1, "maximum": 4},
                    },
                    "required": ["prompt"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "edit_image",
                "description": "Edit an existing image with a text instruction (image-to-image).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string"},
                        "image_url": {
                            "type": "string",
                            "description": "Public image URL or data: URI.",
                        },
                        "model": {"type": "string", "enum": image_choices},
                    },
                    "required": ["prompt", "image_url"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "generate_video",
                "description": (
                    "Start an asynchronous video generation job. Returns video_id; "
                    "poll with video_status (wait_s)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string"},
                        "model": {"type": "string", "enum": video_choices},
                        "duration": {"type": "number", "description": "Seconds."},
                        "ratio": {"type": "string"},
                    },
                    "required": ["prompt"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "video_status",
                "description": "Poll a video job started by generate_video.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "video_id": {"type": "string"},
                        "model": {"type": "string", "enum": video_choices},
                        "wait_s": {
                            "type": "integer",
                            "minimum": 0,
                            "maximum": 600,
                            "description": "Poll until terminal or seconds elapsed (0=one shot)",
                        },
                    },
                    "required": ["video_id"],
                },
            },
        },
    ]


def _alias_entries(cfg: Any) -> list[dict[str, str]]:
    """模型 cfg 里的下游 ID 别名：[{id, name}]；兼容旧 alias(str|list[str])。"""
    if not isinstance(cfg, dict):
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    raw = cfg.get("aliases")
    items = raw if isinstance(raw, list) else []
    for it in items:
        if isinstance(it, dict):
            aid = str(it.get("id") or "").strip()
            name = str(it.get("name") or "").strip()
        else:
            aid, name = str(it or "").strip(), ""
        if aid and aid not in seen:
            seen.add(aid)
            out.append({"id": aid, "name": name or aid})
    legacy = cfg.get("alias")
    legacy = [legacy] if isinstance(legacy, str) else (legacy if isinstance(legacy, list) else [])
    for a in legacy:
        aid = str(a or "").strip()
        if aid and aid not in seen:
            seen.add(aid)
            out.append({"id": aid, "name": aid})
    return out


def _model_is_online(model: Any) -> bool:
    name = str(model or REG.get("default") or "")
    cfg = MODELS.get(name)
    if cfg is None:
        alias = ALIASES.get(name) if isinstance(ALIASES, dict) else None
        cfg = MODELS.get(str(alias)) if alias else None
    if not isinstance(cfg, dict):
        return False
    return str(cfg.get("backend") or "").lower() == "online"


def _strip_modality_tools(payload: dict[str, Any]) -> dict[str, Any]:
    tools = payload.get("tools")
    if not isinstance(tools, list):
        return payload
    kept = [
        t
        for t in tools
        if ((t or {}).get("function") or {}).get("name") not in MODALITY_TOOL_NAMES
    ]
    out = dict(payload)
    if kept:
        out["tools"] = kept
    else:
        out.pop("tools", None)
    return out


def _with_modality_tools(body: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """返回 (payload, injected)；不改动入参。流式同样注入（由带工具转发器代执行）。"""
    if _tool_mode() != "inject":
        return body, False
    if not _image_catalog() and not _video_catalog():
        return body, False
    if not _model_is_online(body.get("model")):
        return body, False
    specs = _modality_tool_specs()
    existing = body.get("tools")
    payload = dict(body)
    if isinstance(existing, list) and existing:
        have: set[str] = set()
        for tool in existing:
            fn = (tool or {}).get("function") or {}
            if fn.get("name"):
                have.add(str(fn["name"]))
        added = [s for s in specs if s["function"]["name"] not in have]
        if added:
            payload["tools"] = list(existing) + added
        return payload, True
    payload["tools"] = specs
    return payload, True


def _parse_tool_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        val = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return val if isinstance(val, dict) else {}


def _save_output(data: bytes, ext: str) -> str:
    MODALITY_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}{ext}"
    (MODALITY_OUTPUT_DIR / name).write_bytes(data)
    return f"/outputs/{name}"


def _sniff_image_ext(data: bytes) -> str | None:
    if not data:
        return None
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


async def _fetch_output_url(backend: Any, url: str, timeout: float = 30.0) -> tuple[bytes, str] | None:
    """下载生成结果 URL -> (bytes, ext)；仅接受图片魔数。失败返回 None（静默保留 url）。"""
    try:
        async def _send(client: Any) -> Any:
            return await client.get(url)

        resp = await _with_proxy_fallback(backend, _send, timeout=timeout)
        if not (200 <= int(getattr(resp, "status_code", 0) or 0) < 300):
            return None
        data = getattr(resp, "content", b"") or b""
        ext = _sniff_image_ext(data)
        if ext is None:
            return None
        return data, ext
    except Exception:
        return None


def _video_status_terminal(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    status = str(data.get("status") or "").strip().lower()
    if any(m in status for m in ("success", "complete", "done", "fail", "error", "cancel")):
        return True
    if data.get("url") and status not in (
        "running", "queued", "pending", "processing", "submitted", "in_progress",
    ):
        return True
    return False


def _exec_error(message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": message, **extra}


_TOOL_CALL_SID: contextvars.ContextVar[str | None] = contextvars.ContextVar("neko_tool_sid", default=None)


async def _exec_modality_tool(name: str, args: dict[str, Any], sid: str | None = None) -> dict[str, Any]:
    """永不抛出；失败也返回结构化 {ok: false, error}。工具驱动的模型调用按 catalog 模型键记账并入会话。"""
    if sid is None:
        sid = _TOOL_CALL_SID.get()
    try:
        if name in ("generate_image", "edit_image"):
            catalog = _image_catalog()
            model = str(args.get("model") or next(iter(catalog), ""))
            ent = catalog.get(model)
            if ent is None:
                return _exec_error(f"unknown model {model!r}", available=sorted(catalog))
            backend = _provider_conn(ent["provider"])
            if backend is None:
                return _exec_error(f"no online backend for provider {ent['provider']!r}")
            payload: dict[str, Any] = {
                "model": ent["upstream_model"],
                "prompt": str(args.get("prompt") or ""),
            }
            if args.get("size"):
                payload["size"] = args["size"]
            if args.get("ratio"):
                payload["ratio"] = args["ratio"]
            if args.get("n"):
                try:
                    payload["n"] = max(1, min(4, int(args["n"])))
                except (TypeError, ValueError):
                    pass
            if name == "edit_image":
                payload["extra_body"] = {"image": args.get("image_url")}
            path = "/images/edits" if name == "edit_image" else "/images/generations"
            t0 = time.monotonic()
            # 与直通端点同策略链（限流准入/令牌返还/有限重试/429 自撰 503），不裸连。
            resp = await _modal_policy_call(backend, ent, backend.base() + path, payload, timeout=360.0)
            _record_call(backend.name, payload["model"], resp, t0, requested=model, tool=name)
            _note_session(sid, 0)
            try:
                data = resp.json()
            except ValueError:
                return _exec_error(
                    f"upstream {resp.status_code} non-JSON", status=resp.status_code
                )
            if resp.status_code >= 400:
                return {"ok": False, "status": resp.status_code, "error": data}
            files: list[str] = []
            urls: list[str] = []
            for item in data.get("data") or []:
                if not isinstance(item, dict):
                    continue
                b64 = item.get("b64_json")
                if b64:
                    try:
                        import base64

                        files.append(_save_output(base64.b64decode(b64), ".png"))
                    except Exception:
                        pass
                if item.get("url"):
                    url = str(item["url"])
                    urls.append(url)
                    got = await _fetch_output_url(backend, url)
                    if got is not None:
                        data_bytes, ext = got
                        try:
                            files.append(_save_output(data_bytes, ext))
                        except Exception:
                            pass
            out: dict[str, Any] = {"ok": True, "model": model, "files": files, "urls": urls}
            if data.get("usage"):
                out["usage"] = data["usage"]
            return out

        if name == "generate_video":
            catalog = _video_catalog()
            model = str(args.get("model") or next(iter(catalog), ""))
            ent = catalog.get(model)
            if ent is None:
                return _exec_error(f"unknown model {model!r}", available=sorted(catalog))
            backend = _provider_conn(ent["provider"])
            if backend is None:
                return _exec_error(f"no online backend for provider {ent['provider']!r}")
            payload = {"model": ent["upstream_model"], "prompt": str(args.get("prompt") or "")}
            if args.get("duration"):
                payload["duration"] = args["duration"]
            if args.get("ratio"):
                payload["ratio"] = args["ratio"]
            t0 = time.monotonic()
            resp = await _modal_policy_call(backend, ent, backend.base() + "/videos", payload, timeout=120.0)
            _record_call(backend.name, payload["model"], resp, t0, requested=model, tool=name)
            _note_session(sid, 0)
            try:
                data = resp.json()
            except ValueError:
                return _exec_error(
                    f"upstream {resp.status_code} non-JSON", status=resp.status_code
                )
            if resp.status_code >= 400:
                return {"ok": False, "status": resp.status_code, "error": data}
            keep = ("id", "video_id", "status", "created_at", "progress", "url")
            return {"ok": True, "model": model, **{k: data[k] for k in keep if k in data}}

        if name == "video_status":
            catalog = _video_catalog()
            model = str(args.get("model") or next(iter(catalog), ""))
            ent = catalog.get(model)
            if ent is None:
                return _exec_error(f"unknown model {model!r}", available=sorted(catalog))
            backend = _provider_conn(ent["provider"])
            if backend is None:
                return _exec_error(f"no online backend for provider {ent['provider']!r}")
            video_id = str(args.get("video_id") or "")
            if not video_id:
                return _exec_error("video_id 必填")
            root = backend.base()[:-3] if backend.base().endswith("/v1") else backend.base()
            try:
                wait_s = int(args.get("wait_s") or 0)
            except (TypeError, ValueError):
                wait_s = 0
            wait_s = max(0, min(600, wait_s))
            started_at = time.monotonic()
            deadline = started_at + wait_s
            polls = 0
            data: dict[str, Any] = {}
            while True:
                polls += 1
                t0 = time.monotonic()
                resp = await _modal_policy_call(
                    backend, ent, root + "/agnesapi", {},
                    timeout=60.0, get=True,
                    params={"video_id": video_id, "model_name": ent["upstream_model"]},
                )
                _record_call(backend.name, f"{ent['upstream_model']}:poll", resp, t0, requested=model, tool=name)
                _note_session(sid, 0)
                try:
                    data = resp.json()
                except ValueError:
                    return _exec_error(
                        f"upstream {resp.status_code} non-JSON", status=resp.status_code
                    )
                if resp.status_code >= 400:
                    return {"ok": False, "status": resp.status_code, "error": data}
                if _video_status_terminal(data):
                    break
                remain = deadline - time.monotonic()
                if remain <= 0:
                    break
                await asyncio.sleep(min(2.0, remain))
            keep = ("id", "video_id", "status", "progress", "url", "error")
            out = {"ok": True, "model": model, **{k: data[k] for k in keep if k in data}}
            out["polls"] = polls
            out["waited_s"] = round(time.monotonic() - started_at, 2)
            return out

        return _exec_error(f"unknown modality tool {name!r}")
    except Exception as exc:  # noqa: BLE001 - 工具层绝不让网关 500
        return _exec_error(f"{type(exc).__name__}: {exc}")


async def _modality_tool_loop(
    body: dict[str, Any], data: dict[str, Any], sid: str | None, status: int
) -> tuple[dict[str, Any], int]:
    rounds = 0
    while rounds < MODALITY_MAX_ROUNDS and status < 400:
        choices = data.get("choices") or []
        message = (choices[0].get("message") if choices else None) or {}
        calls = message.get("tool_calls") or []
        if not calls:
            return data, status
        ours = [c for c in calls if ((c.get("function") or {}).get("name") in MODALITY_TOOL_NAMES)]
        if not ours or len(ours) != len(calls):
            # 混合了调用方自己的工具：原样返回，不代执行。
            return data, status
        history = list(body.get("messages") or [])
        history.append(
            {"role": "assistant", "content": message.get("content"), "tool_calls": calls}
        )
        for call in ours:
            fn = call.get("function") or {}
            tool_name = str(fn.get("name"))
            tok = _TOOL_CALL_SID.set(sid)
            try:
                result = await _exec_modality_tool(tool_name, _parse_tool_args(fn.get("arguments")))
            finally:
                _TOOL_CALL_SID.reset(tok)
            history.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                    "name": tool_name,
                    "content": json.dumps(result, ensure_ascii=False)[:8000],
                }
            )
        payload = dict(body)
        payload["messages"] = history
        ctx = _est_tokens(payload) + (payload.get("max_tokens") or 0)
        response = await _post_json_with_retry(
            "/chat/completions", payload, sid, payload.get("model"), ctx
        )
        status = response.status_code
        try:
            data = response.json()
        except ValueError:
            return {"error": {"message": "upstream returned non-JSON during tool loop"}}, 502
        body = payload
        rounds += 1
    if rounds >= MODALITY_MAX_ROUNDS:
        data.setdefault("neko", {})["tool_rounds_exhausted"] = True
    return data, status


@app.get("/api/tags")
async def ollama_tags():
    cards = []
    for name, cfg in MODELS.items():
        cards.append({
            "name": name,
            "model": name,
            "modified_at": iso_now(),
            "size": 0,
            "digest": "",
            "details": {
                "parent_model": "",
                "format": "gguf",
                "family": "qwen35",
                "families": ["qwen35"],
                "parameter_size": cfg.get("params", ""),
                "quantization_level": cfg.get("quant", ""),
            },
        })
    return {"models": cards}


@app.get("/api/ps")
async def ollama_ps():
    running = []
    for name, backend in BACKENDS.items():
        live = backend.static or (backend.proc is not None and backend.proc.poll() is None)
        if live:
            running.append({
                "name": name, "model": name, "size": 0,
                "digest": "", "details": {"parameter_size": MODELS[name].get("params", "")},
            })
    return {"models": running}


@app.post("/api/show")
async def ollama_show(request: Request):
    body = await request.json()
    sid = request.headers.get("X-Session-ID") or body.get("session_id")
    _SESSION_SID_CTX.set(sid)
    name, _upstream, _ = await route(body.get("name") or body.get("model"), 0, sid)
    cfg = MODELS[name]
    return {
        "license": "",
        "modelfile": f"FROM {cfg.get('path', name)}",
        "parameters": f"num_ctx {cfg.get('ctx', 32768)}",
        "template": "{{ .Prompt }}",
        "details": {
            "parent_model": "", "format": "gguf", "family": "qwen35", "families": ["qwen35"],
            "parameter_size": cfg.get("params", ""), "quantization_level": cfg.get("quant", ""),
        },
        "model_info": {"general.architecture": "qwen35", "general.parameter_count": cfg.get("params", "")},
        "capabilities": ["completion", "vision"] if cfg.get("mmproj") or cfg.get("kind") == "vision" else ["completion"],
    }


def ollama_messages(body: dict[str, Any]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    if body.get("system"):
        messages.append({"role": "system", "content": body["system"]})
    for message in body.get("messages", []):
        parts: list[dict[str, Any]] = []
        content = message.get("content", "")
        if content:
            parts.append({"type": "text", "text": content})
        for image in message.get("images") or []:
            if isinstance(image, str):
                media = "image/png"
                if "." in image[:8]:
                    media = image.split(";")[0].split(":")[1] if image.startswith("data:") else media
                parts.append({"type": "image_url", "image_url": {"url": data_url(media, image)}})
        if len(parts) == 1 and parts[0]["type"] == "text":
            messages.append({"role": message.get("role", "user"), "content": parts[0]["text"]})
        elif parts:
            messages.append({"role": message.get("role", "user"), "content": parts})
    return messages


def ollama_options(body: dict[str, Any]) -> dict[str, Any]:
    options = body.get("options") or {}
    payload: dict[str, Any] = {}
    if options.get("num_predict"):
        payload["max_tokens"] = options["num_predict"]
    if options.get("temperature") is not None:
        payload["temperature"] = options["temperature"]
    if options.get("top_p") is not None:
        payload["top_p"] = options["top_p"]
    if options.get("stop"):
        payload["stop"] = options["stop"]
    if body.get("keep_alive") is None:
        payload.setdefault("max_tokens", 2048)
    return payload


@app.post("/api/chat")
async def ollama_chat(request: Request):
    body = await request.json()
    sid = request.headers.get("X-Session-ID") or body.get("session_id")
    _SESSION_SID_CTX.set(sid)
    _kind = _media_only_kind(body.get("model"))
    if _kind:
        return JSONResponse(error_payload("anthropic", _media_only_message(str(body.get("model")), _kind)), status_code=400)
    _derr = _disabled_model_error(body.get("model"))
    if _derr:
        return JSONResponse({"error": _derr}, status_code=404)
    ctx_hint = _est_tokens(body) + ((body.get("options") or {}).get("num_predict") or 0)
    name, upstream, _ = await route(body.get("model"), ctx_hint, sid)
    payload: dict[str, Any] = {"model": upstream, "messages": ollama_messages(body)}
    payload.update(ollama_options(body))
    want_stream = body.get("stream", True)
    if want_stream:
        return StreamingResponse(
            _ollama_chat_stream_with_retry(payload, sid, body.get("model"), ctx_hint, name),
            media_type="application/x-ndjson",
        )
    response = await _post_json_with_retry("/chat/completions", payload, sid, body.get("model"), ctx_hint)
    if response.status_code >= 400:
        return JSONResponse(error_payload("ollama", _upstream_error_message(response.text)), status_code=response.status_code)
    result = response.json()
    choice = _safe_choice(result)
    usage = result.get("usage", {})
    return {
        "model": name, "created_at": iso_now(), "done": True, "done_reason": "stop",
        "message": {"role": "assistant", "content": (choice.get("message") or {}).get("content") or ""},
        "prompt_eval_count": usage.get("prompt_tokens", 0),
        "eval_count": usage.get("completion_tokens", 0),
    }


async def _ollama_chat_stream_with_retry(payload: dict[str, Any], sid: str | None, raw_model: str | None, ctx_hint: int, name: str):
    upstream = dict(payload)
    upstream["stream"] = True
    client, response, _up = await _open_stream_with_retry("/chat/completions", upstream, sid, raw_model, ctx_hint)
    try:
        if response.status_code >= 400:
            raw = await response.aread()
            msg = _upstream_error_message(raw)
            yield (json.dumps(error_payload("ollama", msg, response.status_code), ensure_ascii=False) + "\n").encode()
            return
        async for chunk in iter_openai_chunks(response):
            delta = _safe_choice(chunk).get("delta", {})
            if delta.get("content"):
                yield (json.dumps({
                    "model": name, "created_at": iso_now(), "done": False,
                    "message": {"role": "assistant", "content": delta["content"]},
                }, ensure_ascii=False) + "\n").encode()
        yield (json.dumps({
            "model": name, "created_at": iso_now(), "done": True, "done_reason": "stop",
            "message": {"role": "assistant", "content": ""},
        }, ensure_ascii=False) + "\n").encode()
    finally:
        await response.aclose()
        await _stream_client_close(client)


@app.post("/api/generate")
async def ollama_generate(request: Request):
    body = await request.json()
    sid = request.headers.get("X-Session-ID") or body.get("session_id")
    _SESSION_SID_CTX.set(sid)
    _kind = _media_only_kind(body.get("model"))
    if _kind:
        return JSONResponse(error_payload("ollama", _media_only_message(str(body.get("model")), _kind)), status_code=400)
    _derr = _disabled_model_error(body.get("model"))
    if _derr:
        return JSONResponse({"error": _derr}, status_code=404)
    ctx_hint = _est_tokens(body) + ((body.get("options") or {}).get("num_predict") or 0)
    name, upstream, _ = await route(body.get("model"), ctx_hint, sid)
    payload: dict[str, Any] = {
        "model": upstream,
        "messages": [{"role": "user", "content": body.get("prompt", "")}],
    }
    if body.get("system"):
        payload["messages"].insert(0, {"role": "system", "content": body["system"]})
    payload.update(ollama_options(body))
    if body.get("stream", True):
        async def stream():
            up = dict(payload)
            up["stream"] = True
            client, response, _u = await _open_stream_with_retry("/chat/completions", up, sid, body.get("model"), ctx_hint)
            try:
                async for chunk in iter_openai_chunks(response):
                    delta = _safe_choice(chunk).get("delta", {})
                    if delta.get("content"):
                        yield (json.dumps({
                            "model": name, "created_at": iso_now(), "done": False,
                            "response": delta["content"],
                        }, ensure_ascii=False) + "\n").encode()
                yield (json.dumps({
                    "model": name, "created_at": iso_now(), "done": True,
                    "done_reason": "stop", "response": "",
                }, ensure_ascii=False) + "\n").encode()
            finally:
                await response.aclose()
                await _stream_client_close(client)
        return StreamingResponse(stream(), media_type="application/x-ndjson")
    response = await _post_json_with_retry("/chat/completions", payload, sid, body.get("model"), ctx_hint)
    if response.status_code >= 400:
        return JSONResponse(error_payload("ollama", _upstream_error_message(response.text)), status_code=response.status_code)
    try:
        result = response.json()
    except ValueError:
        return JSONResponse(error_payload("ollama", "upstream returned non-JSON"), status_code=502)
    choice = _safe_choice(result)
    usage = result.get("usage", {})
    return {
        "model": name, "created_at": iso_now(), "done": True, "done_reason": "stop",
        "response": (choice.get("message") or {}).get("content") or "",
        "prompt_eval_count": usage.get("prompt_tokens", 0),
        "eval_count": usage.get("completion_tokens", 0),
    }


GEMINI_FINISH = {"stop": "STOP", "length": "MAX_TOKENS", "tool_calls": "STOP"}


def gemini_to_openai(body: dict[str, Any]) -> dict[str, Any]:
    messages: list[dict[str, Any]] = []
    system = body.get("systemInstruction") or body.get("system_instruction")
    if isinstance(system, dict):
        text = "".join(p.get("text", "") for p in system.get("parts", []) if isinstance(p, dict))
        if text:
            messages.append({"role": "system", "content": text})
    for entry in body.get("contents", []):
        role = "assistant" if entry.get("role") == "model" else "user"
        parts: list[dict[str, Any]] = []
        tool_calls: list[dict[str, Any]] = []
        for part in entry.get("parts", []):
            if "text" in part:
                parts.append({"type": "text", "text": part["text"]})
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict):
                parts.append({
                    "type": "image_url",
                    "image_url": {"url": data_url(inline.get("mimeType") or inline.get("mime_type"), inline.get("data", ""))},
                })
            # functionCall（模型发起）→ OpenAI tool_calls
            fc = part.get("functionCall") or part.get("function_call")
            if isinstance(fc, dict) and fc.get("name"):
                tool_calls.append({
                    "id": fc.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                    "type": "function",
                    "function": {"name": fc["name"], "arguments": json.dumps(fc.get("args") or {})},
                })
            # functionResponse（工具结果）→ OpenAI tool role 消息
            fr = part.get("functionResponse") or part.get("function_response")
            if isinstance(fr, dict):
                messages.append({
                    "role": "tool",
                    "tool_call_id": fr.get("id") or fr.get("name") or "",
                    "content": json.dumps(fr.get("response") or {}, ensure_ascii=False),
                })
        if tool_calls:
            msg: dict[str, Any] = {"role": "assistant", "content": "".join(
                p.get("text", "") for p in parts if p.get("type") == "text") or None, "tool_calls": tool_calls}
            messages.append(msg)
        elif len(parts) == 1 and parts[0]["type"] == "text":
            messages.append({"role": role, "content": parts[0]["text"]})
        elif parts:
            messages.append({"role": role, "content": parts})
    payload: dict[str, Any] = {"messages": messages}
    # tools.functionDeclarations → OpenAI tools
    decls = (body.get("tools") or [])
    fn_decls: list[dict[str, Any]] = []
    for tool in decls:
        if not isinstance(tool, dict):
            continue
        fn_decls.extend(tool.get("functionDeclarations") or [])
    if fn_decls:
        payload["tools"] = [{
            "type": "function",
            "function": {
                "name": d.get("name"),
                "description": d.get("description") or "",
                "parameters": d.get("parameters") or {"type": "object", "properties": {}},
            },
        } for d in fn_decls if isinstance(d, dict) and d.get("name")]
    config = body.get("generationConfig") or body.get("generation_config") or {}
    if config.get("maxOutputTokens"):
        payload["max_tokens"] = config["maxOutputTokens"]
    if config.get("temperature") is not None:
        payload["temperature"] = config["temperature"]
    if config.get("topP") is not None:
        payload["top_p"] = config["topP"]
    if config.get("stopSequences"):
        payload["stop"] = config["stopSequences"]
    return payload


def openai_to_gemini(result: dict[str, Any], name: str) -> dict[str, Any]:
    choice = _safe_choice(result)
    usage = result.get("usage", {})
    msg = choice.get("message") or {}
    parts: list[dict[str, Any]] = []
    if msg.get("content"):
        parts.append({"text": msg["content"]})
    for tc in msg.get("tool_calls") or []:
        if not isinstance(tc, dict) or tc.get("type") != "function":
            continue
        fn = tc.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except (ValueError, TypeError):
            args = {}
        parts.append({"functionCall": {"name": fn.get("name") or "unknown", "args": args, "id": tc.get("id") or ""}})
    if not parts:
        parts.append({"text": ""})
    finish = "tool_calls" if msg.get("tool_calls") else choice.get("finish_reason")
    return {
        "candidates": [{
            "content": {"parts": parts, "role": "model"},
            "finishReason": GEMINI_FINISH.get(finish, "STOP"),
            "index": 0,
        }],
        "usageMetadata": {
            "promptTokenCount": usage.get("prompt_tokens", 0),
            "candidatesTokenCount": usage.get("completion_tokens", 0),
            "totalTokenCount": usage.get("total_tokens", 0),
        },
        "modelVersion": name,
    }


@app.get("/v1beta/models")
async def gemini_models():
    if _gp_scope.is_gp():
        # GP 面：canonical 团队卡（ctx 取成员最大），不含成员名
        return {"models": [{
            "name": f"models/GP/{card['id'][3:]}",
            "displayName": card["id"][3:],
            "description": "GP grouped model",
            "inputTokenLimit": card["context_length"],
            "outputTokenLimit": 8192,
            "supportedGenerationMethods": ["generateContent", "streamGenerateContent"],
        } for card in _gp_scope.model_cards(REG, MODELS)]}
    return {"models": [{
        "name": f"models/{name}",
        "displayName": name,
        "description": f"local {MODELS[name].get('params', '')} {MODELS[name].get('quant', '')}".strip(),
        "inputTokenLimit": MODELS[name].get("ctx", 32768),
        "outputTokenLimit": 8192,
        "supportedGenerationMethods": ["generateContent", "streamGenerateContent"],
    } for name in MODELS]}


@app.post("/v1beta/models/{model_path:path}")
async def gemini_generate(model_path: str, request: Request):
    streaming = model_path.endswith(":streamGenerateContent")
    raw_name = model_path.rsplit(":", 1)[0].removeprefix("models/")
    body = await request.json()
    _kind = _media_only_kind(raw_name)
    if _kind:
        return JSONResponse({"error": {"code": 400, "message": _media_only_message(raw_name, _kind), "status": "INVALID_ARGUMENT"}}, status_code=400)
    _derr = _disabled_model_error(raw_name)
    if _derr:
        return JSONResponse({"error": {"code": 404, "message": _derr, "status": "NOT_FOUND"}}, status_code=404)
    sid = request.headers.get("X-Session-ID") or body.get("session_id")
    _SESSION_SID_CTX.set(sid)
    ctx_hint = _est_tokens(body) + ((body.get("generationConfig") or body.get("generation_config") or {}).get("maxOutputTokens") or 0)
    member, gp_err = _gp_translate(raw_name, ctx_hint)
    if gp_err:
        return JSONResponse({"error": {"code": 404, "message": gp_err, "status": "NOT_FOUND"}}, status_code=404)
    if member:
        raw_name = member
    name, upstream, _ = await route(raw_name, ctx_hint, sid)
    payload = gemini_to_openai(body)
    payload["model"] = upstream
    if streaming:
        async def stream():
            up = dict(payload)
            up["stream"] = True
            client, response, _u = await _open_stream_with_retry("/chat/completions", up, sid, raw_name, ctx_hint)
            usage_meta: dict[str, Any] = {}
            try:
                if response.status_code >= 400:
                    yield f"data: {json.dumps(error_payload('gemini', _upstream_error_message(response.text)))}\n\n".encode()
                    return
                async for chunk in iter_openai_chunks(response):
                    got = chunk.get("usage") if isinstance(chunk, dict) else None
                    if isinstance(got, dict) and got:
                        usage_meta = got
                    delta = _safe_choice(chunk).get("delta", {})
                    parts: list[dict[str, Any]] = []
                    if delta.get("content"):
                        parts.append({"text": delta["content"]})
                    for tc in delta.get("tool_calls") or []:
                        if not isinstance(tc, dict):
                            continue
                        fn = tc.get("function") or {}
                        args_frag = fn.get("arguments")
                        if args_frag:
                            parts.append({"functionCall": {
                                "name": fn.get("name") or "unknown", "args": args_frag, "id": tc.get("id") or "",
                            }})
                    if not parts:
                        continue
                    payload_chunk = {
                        "candidates": [{"content": {"parts": parts, "role": "model"}, "index": 0}]
                    }
                    yield f"data: {json.dumps(payload_chunk, ensure_ascii=False)}\n\n".encode()
                final_cand = {'content': {'parts': [{'text': ''}], 'role': 'model'}, 'finishReason': 'STOP', 'index': 0}
                final_obj: dict[str, Any] = {'candidates': [final_cand]}
                if usage_meta:
                    pt = int(usage_meta.get("prompt_tokens") or 0)
                    ct = int(usage_meta.get("completion_tokens") or 0)
                    final_obj["usageMetadata"] = {"promptTokenCount": pt, "candidatesTokenCount": ct, "totalTokenCount": pt + ct}
                yield f"data: {json.dumps(final_obj, ensure_ascii=False)}\n\n".encode()
            finally:
                meta = getattr(response, "_neko", None)
                if isinstance(meta, dict):
                    try:
                        _record_call(meta.get("backend") or name, meta.get("upstream"), _StreamResult(usage_meta or {}), float(meta.get("t0") or time.monotonic()), requested=meta.get("raw_model"))
                    except Exception:
                        pass
                await response.aclose()
                await _stream_client_close(client)
        return StreamingResponse(stream(), media_type="text/event-stream")
    response = await _post_json_with_retry("/chat/completions", payload, sid, raw_name, ctx_hint)
    if response.status_code >= 400:
        return JSONResponse(error_payload("gemini", _upstream_error_message(response.text), response.status_code), status_code=response.status_code)
    return openai_to_gemini(response.json(), name)


@app.exception_handler(RuntimeError)
async def runtime_error_handler(request: Request, exc: RuntimeError):
    return JSONResponse(
        {"error": {"message": str(exc), "type": "backend_unavailable", "code": 503}},
        status_code=503,
    )


@app.exception_handler(_proxy_mode.ProxyConfigError)
async def proxy_config_error_handler(request: Request, exc: _proxy_mode.ProxyConfigError):
    return JSONResponse(
        {"error": {"message": str(exc), "type": "proxy_config_error", "code": 400}},
        status_code=400,
    )


WEBUI_DIR = os.path.join(_REPO, "webui")
GPU_CACHE: dict[str, Any] = _state.gpu_cache
T1_LADDER = ["bonsai-27b-long", "bonsai-27b", "bonsai-9b", "bonsai-4b", "bonsai-2b"]


def _gpu_snapshot() -> dict[str, Any]:
    now = time.monotonic()
    cached = GPU_CACHE.get("value")
    if cached is not None and now - float(GPU_CACHE["ts"]) < 2.0:
        return cached
    snap: dict[str, Any] = {"available": False}
    try:
        raw = _capabilities.run_cmd(
            "gpu", [_capabilities._BINARIES["gpu"],
                    "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu",
                    "--format=csv,noheader,nounits"], timeout=1.5,
        )
        name, total, used, free, util = [p.strip() for p in raw.stdout.strip().splitlines()[0].split(",")]
        snap = {
            "available": True, "error": None, "name": name, "total_mib": int(total),
            "used_mib": int(used), "free_mib": int(free), "util_pct": int(util),
        }
    except Exception as exc:
        snap["error"] = type(exc).__name__
    GPU_CACHE["ts"] = now
    GPU_CACHE["value"] = snap
    return snap


def _probe_targets() -> dict[str, str]:
    targets: dict[str, str] = {}
    oxr = MODELS.get("oxr") or {}
    if oxr.get("url"):
        targets["oxr-vlm"] = str(oxr["url"]).rstrip("/") + "/models"
    if oxr.get("docparse_url"):
        root = str(oxr["docparse_url"]).rstrip("/")
        if root.endswith("/v1"):
            root = root[: -len("/v1")]
        targets["oxr-docparse"] = root + "/docs"
    targets["pvl"] = os.environ.get("NEKO_PVL_HEALTH", "http://127.0.0.1:8094/health")
    return targets


async def _probe_all() -> dict[str, Any]:
    async def one(url: str) -> dict[str, Any]:
        t0 = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(1.2, connect=0.6)) as client:
                resp = await client.get(url)
            return {"ok": resp.status_code < 500, "status": resp.status_code,
                    "ms": round((time.monotonic() - t0) * 1000.0, 1)}
        except Exception as exc:
            return {"ok": False, "status": None, "ms": round((time.monotonic() - t0) * 1000.0, 1),
                    "error": type(exc).__name__}

    targets = _probe_targets()
    results = await asyncio.gather(*(one(url) for url in targets.values()))
    return {name: result for name, result in zip(targets, results)}


ONLINE_PROBE: dict[str, dict[str, Any]] = _state.online_probe
ONLINE_PROBE_TIMEOUT = 6.0
STREAM_ERROR_READ_TIMEOUT = 12.0


def _online_host(cfg: dict[str, Any]) -> str:
    url = str(cfg.get("base_url") or cfg.get("url") or "")
    try:
        from urllib.parse import urlsplit

        return urlsplit(url).netloc or url
    except Exception:
        return url


def _online_rollup(window: int = 3600) -> dict[str, dict[str, Any]]:
    cutoff = time.time() - window
    acc: dict[str, dict[str, Any]] = {}
    for m in METRICS:
        if m["ts"] < cutoff or not m.get("online"):
            continue
        s = acc.setdefault(
            m["backend"],
            {"calls": 0, "errors": 0, "rate_limits": 0, "ms": [], "last_ts": 0.0, "last_status": 0},
        )
        s["calls"] += 1
        if m["status"] >= 400:
            s["errors"] += 1
        if m["status"] == 429:
            s["rate_limits"] += 1
        s["ms"].append(m["ms"])
        s["last_ts"] = m["ts"]
        s["last_status"] = m["status"]
    return acc


def _provider_label(host: str | None) -> str | None:
    """按 base_url 主机名 → 注册表提供者的显示名；找不到返回 None。"""
    host = (host or "").strip().lower()
    if not host:
        return None
    try:
        for cfg in ((REG.data.get("providers") or {}).values()):
            if not isinstance(cfg, dict):
                continue
            base = str(cfg.get("base_url") or "")
            ph = base.split("//")[-1].split("/")[0].strip().lower()
            if ph and ph == host:
                return cfg.get("provider_display_name") or cfg.get("display_name")
    except Exception:
        return None
    return None


def _online_snapshot() -> list[dict[str, Any]]:
    """在线后端的熔断/健康快照。只用真实流量与显式探活的结果，绝不主动打上游。"""
    acc = _online_rollup()
    now = time.monotonic()
    out: list[dict[str, Any]] = []
    for name, backend in BACKENDS.items():
        if not backend.online:
            continue
        cfg = MODELS.get(name) or {}
        s = acc.get(name) or {}
        ms = sorted(s.get("ms") or [])
        calls = int(s.get("calls") or 0)
        errors = int(s.get("errors") or 0)
        cooldown = max(0.0, float(backend.rps_cooldown_until) - now)
        if cooldown > 0:
            state = "cooling"
        elif errors and errors * 2 >= max(1, calls):
            state = "degraded"
        elif calls:
            state = "ok"
        else:
            state = "idle"
        out.append(
            {
                "name": name,
                "display_name": cfg.get("display_name") or name,
                "provider": cfg.get("provider"),
                "provider_label": _provider_label(_online_host(cfg)),
                "host": _online_host(cfg),
                "has_key": (bool(backend.api_key()) if cfg.get("key_path") else None),
                "cooldown_seconds": round(cooldown, 1),
                "state": state,
                "calls": calls,
                "errors": errors,
                "rate_limits": int(s.get("rate_limits") or 0),
                "p50_ms": ms[len(ms) // 2] if ms else 0.0,
                "p95_ms": ms[min(len(ms) - 1, int(round((len(ms) - 1) * 0.95)))] if ms else 0.0,
                "last_status": s.get("last_status") or None,
                "last_call_age": (round(time.time() - s["last_ts"], 1) if s.get("last_ts") else None),
                "probe": ONLINE_PROBE.get(name),
            }
        )
    return out


async def _probe_online(name: str) -> dict[str, Any]:
    """显式探活：GET {base_url}/models（不消耗 token）。结果缓存供 overview 复用。"""
    backend = BACKENDS.get(name)
    if backend is None or not backend.online:
        return {"ok": False, "error": "not an online backend"}
    url = str(backend.cfg.get("base_url") or backend.cfg.get("url") or "").rstrip("/")
    if not _url_allowed(url):
        result = {"ok": False, "status": 0, "ms": 0.0, "ts": round(time.time(), 1),
                  "error": "base_url 命中云元数据地址黑名单（SSRF 防护）"}
        ONLINE_PROBE[name] = result
        return result
    headers: dict[str, str] = {}
    key = backend.api_key() if backend.cfg.get("key_path") else None
    if key:
        headers["Authorization"] = f"Bearer {key}"
    t0 = time.monotonic()
    try:
        async def _send(client: httpx.AsyncClient) -> httpx.Response:
            return await client.get(url + "/models", headers=headers)

        resp = await _with_proxy_fallback(backend, _send, timeout=ONLINE_PROBE_TIMEOUT)
        result: dict[str, Any] = {
            "ok": resp.status_code < 400,
            "status": resp.status_code,
            "ms": round((time.monotonic() - t0) * 1000, 1),
            "ts": round(time.time(), 1),
        }
    except Exception as exc:
        result = {
            "ok": False,
            "status": 0,
            "ms": round((time.monotonic() - t0) * 1000, 1),
            "ts": round(time.time(), 1),
            "error": f"{type(exc).__name__}: {exc}"[:200],
        }
    ONLINE_PROBE[name] = result
    return result


def _backend_runtime(name: str) -> dict[str, Any]:
    backend = BACKENDS.get(name)
    if backend is None:
        # MODELS 有而 BACKENDS 无（测试注入 / 热加模型未重启）→ 不崩整页
        return {
            "static": False, "online": False, "running": False, "port": None,
            "active": False, "idle_seconds": None, "cooldown_seconds": 0.0, "pid": None,
        }
    now = time.monotonic()
    return {
        "static": backend.static,
        "online": backend.online,
        "running": backend.static or (backend.proc is not None and backend.proc.poll() is None),
        "port": backend.port,
        "active": backend.active,
        "idle_seconds": round(now - backend.last_used, 1),
        "cooldown_seconds": max(0.0, round(backend.rps_cooldown_until - now, 1)),
        "pid": backend.proc.pid if backend.proc is not None and backend.proc.poll() is None else None,
    }


def _ui_entry_html() -> str | None:
    entry = os.path.join(WEBUI_DIR, "index.html")
    if not os.path.isfile(entry):
        return None
    with open(entry, encoding="utf-8") as fh:
        html = fh.read()

    def _stamp(match: "re.Match[str]") -> str:
        asset = match.group(1)
        try:
            stamp = int(os.path.getmtime(os.path.join(WEBUI_DIR, asset)))
        except OSError:
            return match.group(0)
        return f"/ui/assets/{asset}?v={stamp}"

    return re.sub(r"/ui/assets/([A-Za-z0-9_./-]+)", _stamp, html)


# 请求体上限（审计 R4#8）：content-length 超限直接 413，默认 32 MiB，可用环境变量覆盖。
_MAX_BODY_BYTES = int(os.environ.get("NEKO_MAX_BODY_BYTES", str(32 * 1024 * 1024)))


@app.middleware("http")
async def _ui_no_cache(request: Request, call_next):
    """本地 WebUI 模块图较深（bind→core→pages/*），逐个加版本戳不现实：
    统一 no-cache + ETag 协商，避免升级后浏览器仍跑旧 ES 模块。"""
    response = await call_next(request)
    if request.url.path == "/ui" or request.url.path.startswith("/ui/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


# Host 白名单默认值；testserver 仅在 pytest 测试运行时临时放行（生产 uvicorn 不带）。
# NEKO_ALLOWED_HOSTS 逗号分隔可追加额外主机名（不含端口）。
_DEFAULT_ALLOWED_HOSTS = ("127.0.0.1", "localhost", "[::1]", "::1")


def _allowed_hosts() -> set[str]:
    hosts = {h.strip().lower() for h in _DEFAULT_ALLOWED_HOSTS if h.strip()}
    if "PYTEST_CURRENT_TEST" in os.environ or "pytest" in sys.modules:
        hosts.add("testserver")
    extra = os.environ.get("NEKO_ALLOWED_HOSTS", "")
    for h in extra.split(","):
        h = h.strip().lower()
        if not h:
            continue
        bare = h.strip("[]")
        hosts.update({h, bare, f"[{bare}]"})
    return hosts


def _host_header_name(host_header: str) -> str:
    """从 Host 头取主机名（去端口；IPv6 保留方括号形式）。"""
    h = host_header.strip().lower()
    if h.startswith("["):
        end = h.find("]")
        if end != -1:
            return h[: end + 1]
        return h
    if h.count(":") == 1:
        return h.rsplit(":", 1)[0]
    return h


def _is_loopback_addr(host: str | None) -> bool:
    """来源是否本机回环（测试 client、localhost、127.x、::1）。"""
    h = (host or "").strip().lower()
    if h in ("", "testclient", "localhost"):
        return True
    try:
        return ipaddress.ip_address(h.strip("[]")).is_loopback
    except ValueError:
        return False


def _is_lan_addr(host: str | None) -> bool:
    """来源是否局域网/私网/链路本地（开启 lan_access 后放行）。"""
    h = (host or "").strip().lower()
    if not h:
        return False
    try:
        ip = ipaddress.ip_address(h.strip("[]"))
    except ValueError:
        return False
    return bool(ip.is_loopback or ip.is_private or ip.is_link_local)


def _host_name_allowed(name: str) -> bool:
    """Host 名是否允许：白名单；lan_access 开启时再放行 IP 字面量与 .local/.lan 主机名。"""
    if name in _allowed_hosts():
        return True
    if not LAN_ACCESS:
        return False
    bare = name.strip("[]")
    try:
        ipaddress.ip_address(bare)
        return True
    except ValueError:
        pass
    return name.endswith(".local") or name.endswith(".lan") or name.endswith(".home.arpa")


@app.middleware("http")
async def _host_check(request: Request, call_next):
    """Host 白名单 + 来源校验：拒绝伪造 Host（DNS rebinding）与未开启局域网的远程来源。"""
    host_header = request.headers.get("host")
    if not host_header:
        return JSONResponse({"error": "缺少 Host 头"}, status_code=403)
    name = _host_header_name(host_header)
    client_host = getattr(request.client, "host", None)
    if not _is_loopback_addr(client_host):
        if not LAN_ACCESS:
            return JSONResponse(
                {"error": "局域网访问未开启（设置 → 系统 → 开放到局域网）"}, status_code=403)
        if not _is_lan_addr(client_host):
            return JSONResponse({"error": f"来源地址不允许：{client_host}"}, status_code=403)
    if not _host_name_allowed(name):
        return JSONResponse({"error": f"Host 不允许：{host_header}"}, status_code=403)
    return await call_next(request)


# 写端点 CSRF 防护：浏览器跨源 simple POST 无法不经 preflight 设置 application/json。
_CSRF_JSON_PREFIXES = ("/api/ui/", "/api/plugins/", "/api/net/")


@app.middleware("http")
async def _csrf_json_write(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith(_CSRF_JSON_PREFIXES):
        ctype = request.headers.get("content-type", "")
        media = ctype.split(";", 1)[0].strip().lower()
        if media != "application/json":
            return JSONResponse({"error": "写端点要求 Content-Type: application/json"}, status_code=415)
    return await call_next(request)


@app.middleware("http")
async def _body_size_cap(request: Request, call_next):
    """请求体上限（审计 R4#8）：超限直接 413，避免 /v1 端点把超大 body 读进内存。"""
    cl = request.headers.get("content-length")
    if cl:
        try:
            if int(cl) > _MAX_BODY_BYTES:
                return JSONResponse({"error": f"请求体超过上限 {_MAX_BODY_BYTES} 字节"}, status_code=413)
        except ValueError:
            pass
    return await call_next(request)


@app.get("/ui")
async def ui_index():
    html = _ui_entry_html()
    if html is None:
        return JSONResponse(
            {"error": "webui not built", "expected": os.path.join(WEBUI_DIR, "index.html")},
            status_code=503,
        )
    return HTMLResponse(html)


# 显式 /ui/ 路由：FastAPI 默认对尾斜杠做 307（丢 query string，?theme= 失效），
# 显式注册同 handler 保住 query。
if os.path.isdir(WEBUI_DIR):
    app.add_api_route("/ui/", ui_index, methods=["GET"])


if os.path.isdir(WEBUI_DIR):
    _WEBUI_ROOT = os.path.realpath(WEBUI_DIR)
    _JS_IMPORT_RE = re.compile(
        r'(?P<pre>\bfrom\s*["\']|import\(\s*["\'])(?P<rel>(?:\.\.?/)[^"\']+?\.js)(?P<post>["\'])'
    )

    def _versioned_js(path: str) -> str:
        """把相对 import 改写为带目标文件 mtime 的版本，确保整张模块图不会新旧混用。"""
        with open(path, encoding="utf-8") as fh:
            src = fh.read()

        def _stamp(m: "re.Match[str]") -> str:
            rel = m.group("rel")
            target = os.path.realpath(os.path.join(os.path.dirname(path), rel))
            try:
                stamp = int(os.path.getmtime(target))
            except OSError:
                return m.group(0)
            return f"{m.group('pre')}{rel}?v={stamp}{m.group('post')}"

        return _JS_IMPORT_RE.sub(_stamp, src)

    @app.get("/ui/assets/{asset:path}")
    async def ui_asset(asset: str):
        full = os.path.realpath(os.path.join(_WEBUI_ROOT, asset))
        if not (full == _WEBUI_ROOT or full.startswith(_WEBUI_ROOT + os.sep)) or not os.path.isfile(full):
            return JSONResponse({"error": "not found"}, status_code=404)
        headers = {"Cache-Control": "no-cache, must-revalidate"}
        if full.endswith(".js"):
            return Response(_versioned_js(full), media_type="application/javascript", headers=headers)
        ext = os.path.splitext(full)[1].lower()
        media = {".css": "text/css", ".html": "text/html"}.get(ext, "application/octet-stream")
        return FileResponse(full, media_type=media, headers=headers)

    app.mount(
        "/outputs",
        StaticFiles(directory=str(MODALITY_OUTPUT_DIR), check_dir=False, follow_symlink=False),
        name="outputs",
    )

    @app.get("/ui/{frag:path}")
    async def ui_deeplink(frag: str):
        """深链 /ui/apis → /ui#apis（前端 hash 路由；必须在 /ui/assets 之后注册）。"""
        return RedirectResponse(url=f"/ui#{frag}", status_code=307)


def _plugin_model_entries() -> list[dict[str, Any]]:
    """插件反代模型侧载：插件启用且有模型缓存时，把上游模型并入 WebUI 模型视图。

    不写入 REG/MODELS（不可编辑、不参与本地路由决策），仅在快照层附加；
    网关前端按 models[].plugin 标记展示来源。
    """
    try:
        if not _plugins.is_enabled(_reg_data(), "nekorouter"):
            return []
        cfg = _nr.cfg_of(_reg_data())
        rows = list(getattr(_nr, "_STATS", {}).get("models_cache") or [])
        if not rows:
            # 缓存为空（例如网关重启后）：后台补拉一次，本次先返回空，下一轮轮询即侧载
            try:
                asyncio.create_task(_nr.fetch_models(cfg))
            except Exception:  # noqa: BLE001
                pass
            return []
        base = str(cfg.get("upstream_base") or "")
    except Exception:  # noqa: BLE001
        return []
    host = base.split("://", 1)[-1].split("/", 1)[0] if base else ""
    out: list[dict[str, Any]] = []
    free_only = bool(cfg.get("free_only", True))
    for m in rows:
        mid = str(m.get("id") or "").strip()
        if not mid or mid in MODELS:
            continue
        if free_only and not (m.get("free") or _nr.is_free_model(mid)):
            continue
        ctx = int(m.get("ctx") or 0)
        src_label = "OpenCode Free" if free_only else "OpenCode Zen"
        out.append(
            {
                "id": mid,
                "object": "model",
                "created": 0,
                "provider_label": f"NekoRouter · {src_label}",
                "plugin_name": "NekoRouter",
                "owned_by": f"{GATEWAY_NAME}/nekorouter",
                "context_length": ctx or 131072,
                "capabilities": ["completion", "chat"],
                "meta": {"backend": "online", "provider": "nekorouter", "plugin": "nekorouter", "free": bool(m.get("free"))},
                "cfg": {
                    "backend": "online", "provider": "nekorouter", "ctx": ctx or None,
                    "quant": None, "params": None, "kind": "online", "estimate": None,
                    "host": host or None, "file": None, "vision": False,
                },
                "runtime": {"online": True, "available": True, "plugin": "nekorouter"},
                "plugin": "nekorouter",
                "free": bool(m.get("free")),
            }
        )
    return out


_OVERVIEW_TTL_S = 1.5
_OVERVIEW_CACHE: dict[str, Any] = {"ts": -1e9, "key": None, "value": None}


def _etag_json(request: Request | None, data: Any) -> Any:
    """JSON 响应 + 弱 ETag（sha1，W/"..."）；If-None-Match 命中 → 304 空体。

    序列化口径与 Starlette JSONResponse 一致（jsonable_encoder + 紧凑分隔符），
    保证 ETag 覆盖的字节就是客户端收到的字节；gzip 后字节不同故用弱校验。
    request 为 None（单元测试直接调 handler）时原样返回 data，保持 dict 语义。
    """
    if request is None:
        return data
    body = json.dumps(
        jsonable_encoder(data), ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":")
    ).encode("utf-8")
    etag = f'W/"{hashlib.sha1(body).hexdigest()}"'
    headers = {"ETag": etag}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type="application/json", headers=headers)


@app.get("/api/ui/overview")
async def ui_overview(request: Request = None):
    # 短 TTL 缓存：4s 前端轮询下最坏陈旧 1.5s；键持有被调函数对象引用，monkeypatch 即失效。
    cache_key = (
        _probe_all, _gpu_snapshot, _metrics_agg, _running_local_count,
        _tier_plan, _tier_ladder, _online_snapshot, _plugin_model_entries,
        model_card, _backend_runtime, _online_host,
    )
    now_mono = time.monotonic()
    if (
        _OVERVIEW_CACHE["key"] == cache_key
        and now_mono - float(_OVERVIEW_CACHE["ts"]) < _OVERVIEW_TTL_S
        and _OVERVIEW_CACHE["value"] is not None
    ):
        return _etag_json(request, _OVERVIEW_CACHE["value"])
    probes, _gpu = await asyncio.gather(_probe_all(), asyncio.to_thread(_gpu_snapshot))
    _free = int((_gpu or {}).get("free_mib") or 0)
    _run = _running_local_count()
    decision = _tier_plan(_free, 0, _run, False)
    decision["reserve_mib"] = T1_RESERVE_MIB
    now = time.monotonic()
    out = {
        "service": GATEWAY_NAME,
        "uptime_seconds": round(time.time() - STARTED_AT, 1),
        "default": REG["default"],
        "gpu": _gpu,
        "t1": {
            "decision": decision,
            "ladder": [
                {**row, "active": row["name"] == decision["tier"]}
                for row in _tier_ladder(_free, _run, False)
            ],
            "history": list(T1_HISTORY)[-20:],
        },
        "models": [
            {
                **model_card(name),
                "cfg": {
                    "backend": cfg.get("backend"), "provider": cfg.get("provider"),
                    "ctx": cfg.get("ctx"), "quant": cfg.get("quant"), "params": cfg.get("params"),
                    "kind": cfg.get("kind"), "estimate": cfg.get("estimate"),
                    "host": _online_host(cfg) if cfg.get("backend") == "online" else None,
                    "file": os.path.basename(str(cfg.get("path", ""))) or None,
                    "vision": bool(cfg.get("mmproj") or cfg.get("kind") == "vision"),
                },
                "runtime": _backend_runtime(name),
            }
            for name, cfg in MODELS.items()
        ]
        + _plugin_model_entries(),
        "sessions": [
            {"sid": sid, "backend": val[0], "age_seconds": round(now - val[1], 1),
             "model": (val[2] if len(val) > 2 else None)}
            for sid, val in sorted(SESSION_AFFINITY.items(), key=lambda kv: -kv[1][1])[:50]
        ],
        "blacklist": [
            {"model": model, "backend": backend, "age_seconds": round(now - ts, 1)}
            for (model, backend), ts in sorted(MODEL_BACKEND_404.items(), key=lambda kv: -kv[1])[:50]
        ],
        "probes": probes,
        "online": _online_snapshot(),
        "metrics": {"entries": len(METRICS), "max": METRICS_MAX},
        "metrics24h": _metrics_agg(86400),
    }
    # 只在完整构建成功后写缓存：任何一步抛错都不会留下半成品。
    _OVERVIEW_CACHE.update(ts=time.monotonic(), key=cache_key, value=out)
    return _etag_json(request, out)


def _usage_rollup(rows: list[dict[str, Any]],
                  roll_rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """按 {backend, model} 汇总 token 用量视图（复用 METRICS 环形缓冲，非第二个缓冲区）。

    ``roll_rows`` 为 rollup 桶展开的伪行（``_rollup_model_rows``）；并入后
    ``Σusage.calls`` 与 ``summary.total`` 同源（Round6 P1-3）。
    """
    acc: dict[tuple[str, Any], dict[str, Any]] = {}
    for m in rows:
        key = (m.get("backend"), m.get("model"))
        s = acc.setdefault(
            key,
            {"backend": key[0], "model": key[1], "calls": 0, "tokens_in": 0, "tokens_out": 0,
             "errors": 0, "ms": [], "last_ts": 0.0},
        )
        s["calls"] += 1
        s["tokens_in"] += int(m.get("tokens_in") or 0)
        s["tokens_out"] += int(m.get("tokens_out") or 0)
        if m.get("status", 0) >= 400:
            s["errors"] += 1
        s["ms"].append(m.get("ms", 0.0))
        s["last_ts"] = max(s["last_ts"], m.get("ts", 0.0))
    for m in roll_rows or ():
        key = (m.get("backend"), m.get("model"))
        s = acc.setdefault(
            key,
            {"backend": key[0], "model": key[1], "calls": 0, "tokens_in": 0, "tokens_out": 0,
             "errors": 0, "ms": [], "last_ts": 0.0},
        )
        s["calls"] += int(m.get("_weight") or 1)
        s["tokens_in"] += int(m.get("tokens_in") or 0)
        s["tokens_out"] += int(m.get("tokens_out") or 0)
        s["errors"] += int(m.get("_errors") or 0)
        s["ms"].append(float(m.get("ms") or 0.0))
        s["last_ts"] = max(s["last_ts"], float(m.get("ts") or 0.0))
    out: list[dict[str, Any]] = []
    for s in acc.values():
        ms = sorted(s["ms"])
        out.append({
            "backend": s["backend"],
            "model": s["model"],
            "calls": s["calls"],
            "tokens_in": s["tokens_in"],
            "tokens_out": s["tokens_out"],
            "errors": s["errors"],
            "p50_ms": ms[len(ms) // 2] if ms else 0.0,
            "p95_ms": ms[min(len(ms) - 1, int(round((len(ms) - 1) * 0.95)))] if ms else 0.0,
            "last_ts": s["last_ts"],
        })
    return out


# --------------------------------------------------------------------------- #
# 日志与存储：查看 / 手动清理 / 自动清理（notifications、metrics、outputs、registry 备份）
# --------------------------------------------------------------------------- #
# Round4 P1-4：缺省自动清理（保守安全）。原缺省 {"auto": False, "keep_days": 7} 导致
# 未配置 log_policy 时 /outputs、metrics、notifications 永不清理（磁盘单调增长）。
# 未配置时 auto=True，但保留期取宽松的 30 天（不误删近期输出）；显式配置 auto=false 仍尊重。
LOG_POLICY_DEFAULT = {"auto": True, "keep_days": 30}
_LOG_PRUNE_INTERVAL_S = 3600.0
_LOG_PRUNE_LAST = 0.0


def _log_policy() -> dict[str, Any]:
    raw = REG.get("log_policy") if hasattr(REG, "get") else None
    if not isinstance(raw, dict):
        raw = {}
    try:
        days = int(raw.get("keep_days"))
    except (TypeError, ValueError):
        days = LOG_POLICY_DEFAULT["keep_days"]
    return {
        "auto": bool(raw.get("auto", LOG_POLICY_DEFAULT["auto"])),
        "keep_days": max(1, min(3650, days)),
    }


def _file_stats(path: str) -> dict[str, Any]:
    try:
        st = os.stat(path)
    except OSError:
        return {"exists": False, "bytes": 0, "mtime": 0.0, "path": path}
    return {"exists": True, "bytes": st.st_size, "mtime": st.st_mtime, "path": path}


def _notify_stats(path: str) -> dict[str, Any]:
    stats = _file_stats(path)
    lines = 0
    oldest: str | None = None
    latest: str | None = None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                lines += 1
                try:
                    ts = json.loads(line).get("ts")
                except json.JSONDecodeError:
                    continue
                if isinstance(ts, str) and ts:
                    oldest = oldest or ts
                    latest = ts
    except OSError:
        pass
    stats.update({"lines": lines, "oldest": oldest, "latest": latest})
    return stats


def _dir_stats(path: str) -> dict[str, Any]:
    files = 0
    total = 0
    oldest = 0.0
    try:
        for name in os.listdir(path):
            full = os.path.join(path, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            if not os.path.isfile(full):
                continue
            files += 1
            total += st.st_size
            oldest = min(oldest, st.st_mtime) if oldest else st.st_mtime
    except OSError:
        return {"exists": False, "files": 0, "bytes": 0, "oldest": None, "path": path}
    return {"exists": True, "files": files, "bytes": total, "oldest": oldest or None, "path": path}


def _backup_stats() -> dict[str, Any]:
    folder = os.path.dirname(REG_PATH) or "."
    files = 0
    total = 0
    oldest = 0.0
    try:
        for name in os.listdir(folder):
            if not name.startswith("registry.json.bak-"):
                continue
            full = os.path.join(folder, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            files += 1
            total += st.st_size
            oldest = min(oldest, st.st_mtime) if oldest else st.st_mtime
    except OSError:
        pass
    return {"exists": files > 0, "files": files, "bytes": total, "oldest": oldest or None, "path": folder}


def _iso_epoch(value: str) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


def _prune_logs(target: str, keep_days: int) -> dict[str, Any]:
    """按保留天数清理。target ∈ notifications / metrics / outputs / backups / all。"""
    cutoff = time.time() - max(1, int(keep_days)) * 86400
    removed: dict[str, Any] = {}

    if target in ("all", "notifications"):
        path = str(getattr(_notify_store(), "path", "") or "")
        kept = 0
        dropped = 0
        if path and os.path.exists(path):
            rows: list[str] = []
            with open(path, "r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ts = json.loads(line).get("ts")
                    except json.JSONDecodeError:
                        ts = None
                    if ts is None or _iso_epoch(ts) >= cutoff:
                        rows.append(line)
                        kept += 1
                    else:
                        dropped += 1
            if dropped:
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.write("\n".join(rows) + ("\n" if rows else ""))
                os.replace(tmp, path)
                try:
                    store = _notify_store()
                    store._items = None  # 下次读取重新加载
                except Exception:
                    pass
        removed["notifications"] = {"kept": kept, "dropped": dropped}

    if target in ("all", "metrics"):
        dropped = 0
        kept = 0
        try:
            with open(METRICS_STATE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            rows = [r for r in (data.get("metrics") or []) if isinstance(r, dict)]
            fresh = [r for r in rows if float(r.get("ts") or 0) >= cutoff]
            dropped = len(rows) - len(fresh)
            kept = len(fresh)
            if dropped:
                data["metrics"] = fresh
                tmp = METRICS_STATE + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, ensure_ascii=False)
                os.replace(tmp, METRICS_STATE)
                # 同步清内存：否则 30s 后 _metrics_flush 用旧 METRICS 整包写回，剪枝"复活"
                METRICS[:] = [r for r in METRICS if float(r.get("ts") or 0) >= cutoff]
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
        removed["metrics"] = {"kept": kept, "dropped": dropped}

    for label, folder in (("outputs", str(MODALITY_OUTPUT_DIR)),):
        if target in ("all", label):
            dropped = 0
            try:
                for name in os.listdir(folder):
                    full = os.path.join(folder, name)
                    try:
                        if os.path.isfile(full) and os.stat(full).st_mtime < cutoff:
                            os.unlink(full)
                            dropped += 1
                    except OSError:
                        continue
            except OSError:
                pass
            removed[label] = {"dropped": dropped}

    if target in ("all", "backups"):
        dropped = 0
        folder = os.path.dirname(REG_PATH) or "."
        try:
            for name in os.listdir(folder):
                if not name.startswith("registry.json.bak-"):
                    continue
                full = os.path.join(folder, name)
                try:
                    if os.stat(full).st_mtime < cutoff:
                        os.unlink(full)
                        dropped += 1
                except OSError:
                    continue
        except OSError:
            pass
        removed["backups"] = {"dropped": dropped}

    return removed


def _maybe_auto_prune(now: float) -> None:
    global _LOG_PRUNE_LAST
    if now - _LOG_PRUNE_LAST < _LOG_PRUNE_INTERVAL_S:
        return
    _LOG_PRUNE_LAST = now
    policy = _log_policy()
    if policy["auto"]:
        _prune_logs("all", policy["keep_days"])


def _metrics_file_summary(path: str) -> tuple[int, float]:
    """返回 (条目数, 最旧时间戳)。"""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        rows = data.get("metrics") if isinstance(data, dict) else None
        if not isinstance(rows, list) or not rows:
            return 0, 0.0
        stamps = [float(r.get("ts") or 0) for r in rows if isinstance(r, dict)]
        stamps = [ts for ts in stamps if ts > 0]
        return len(rows), (min(stamps) if stamps else 0.0)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return 0, 0.0


# --------------------------------------------------------------------------- #
# 存储概览 / 透明压缩探测 / 版本信息（/api/ui/storage、/api/ui/about）
# --------------------------------------------------------------------------- #
def _fs_info(path: str) -> dict[str, Any]:
    """数据根所在文件系统容量与挂载点（best-effort，永不抛）。"""
    try:
        usage = shutil.disk_usage(path)
        total, free, used = usage.total, usage.free, usage.used
    except OSError:
        total = free = used = 0
    fstype, mount = "unknown", path
    try:
        info = _capabilities.probe("fs_mounts")
        if info.get("available"):
            detail = info.get("detail") or {}
            fstype = str(detail.get("fstype") or "unknown")
            mount = str(detail.get("mount") or path)
        else:
            fstype, mount = "unknown", path
    except Exception:
        pass
    return {"path": path, "fstype": fstype, "mount": mount,
            "total_bytes": total, "free_bytes": free, "used_bytes": used}


def _compression_probe(fstype: str) -> dict[str, Any]:
    """透明压缩探测：按文件系统判断并采集可计量数据（best-effort，永不抛）。"""
    supported = ["btrfs", "zfs", "ntfs", "ntfs3"]
    out: dict[str, Any] = {
        "fstype": fstype, "transparent_compression": "unknown", "tool": None,
        "available": False, "note": "", "detail": {}, "supported_fstypes": supported,
    }
    fs = str(fstype or "").lower()
    try:
        if fs == "btrfs":
            out["tool"] = "compsize"
            compsize_bin = _capabilities._which(_capabilities._BINARIES["compsize"])
            out["available"] = compsize_bin is not None
            out["transparent_compression"] = "available" if out["available"] else "unsupported"
            out["note"] = ("btrfs 透明压缩需 compsize 统计；当前环境已安装 compsize。"
                           if out["available"] else
                           "btrfs 透明压缩需 compsize 统计；当前未安装 compsize。")
            if out["available"]:
                try:
                    proc = _capabilities.run_cmd(
                        "compsize", [compsize_bin, "-b", _REPO],
                        timeout=5)
                    if proc is not None:
                        out["detail"] = {"stdout": (proc.stdout or "")[-4000:],
                                         "returncode": proc.returncode}
                except Exception:
                    out["detail"] = {}
        elif fs == "zfs":
            out["tool"] = "zfs"
            zfs_bin = _capabilities._which(_capabilities._BINARIES["zfs"])
            out["available"] = zfs_bin is not None
            out["transparent_compression"] = "available" if out["available"] else "unsupported"
            out["note"] = ("zfs 透明压缩用 zfs get compressratio/used/logicalused 统计。"
                           if out["available"] else
                           "zfs 透明压缩需 zfs 工具；当前未安装 zfs。")
            if out["available"]:
                try:
                    proc = _capabilities.run_cmd(
                        "zfs",
                        [zfs_bin, "get", "-H", "-p", "-o", "value,property",
                         "compressratio,used,logicalused", _REPO],
                        timeout=5)
                    if proc is not None:
                        out["detail"] = {"stdout": (proc.stdout or "")[-4000:],
                                         "returncode": proc.returncode}
                except Exception:
                    out["detail"] = {}
        elif fs in ("ntfs", "ntfs3"):
            out["transparent_compression"] = "unsupported"
            out["note"] = "NTFS 在 Linux 下无透明压缩；Windows 的 Compact(WOF) 不适用于 Linux。"
        elif fs in ("ext4", "xfs", "tmpfs", "overlay"):
            out["transparent_compression"] = "unsupported"
            out["note"] = f"{fs} 不支持透明压缩。"
        else:
            out["note"] = f"未知文件系统 {fs or '?'}，无法判断透明压缩支持情况。"
    except Exception:
        pass
    return out


def _storage_snapshot() -> dict[str, Any]:
    """存储总览：文件系统容量 + 各可清理目标占用 + 透明压缩探测（永不抛）。"""
    root = _REPO
    try:
        fs = _fs_info(root)
    except Exception:
        fs = {"path": root, "fstype": "unknown", "mount": root,
              "total_bytes": 0, "free_bytes": 0, "used_bytes": 0}
    targets: list[dict[str, Any]] = []
    try:
        o = _dir_stats(str(MODALITY_OUTPUT_DIR))
        targets.append({"id": "outputs", "label": "生成产物", "path": o.get("path"),
                        "kind": "files", "files": int(o.get("files") or 0),
                        "bytes": int(o.get("bytes") or 0), "oldest": o.get("oldest"),
                        "clearable": True})
    except Exception:
        targets.append({"id": "outputs", "label": "生成产物",
                        "path": str(MODALITY_OUTPUT_DIR), "kind": "files",
                        "files": 0, "bytes": 0, "oldest": None, "clearable": True})
    try:
        b = _backup_stats()
        targets.append({"id": "backups", "label": "配置备份", "path": b.get("path"),
                        "kind": "files", "files": int(b.get("files") or 0),
                        "bytes": int(b.get("bytes") or 0), "oldest": b.get("oldest"),
                        "clearable": True})
    except Exception:
        targets.append({"id": "backups", "label": "配置备份", "path": "",
                        "kind": "files", "files": 0, "bytes": 0, "oldest": None,
                        "clearable": True})
    try:
        notify_path = str(getattr(_notify_store(), "path", "") or "")
        n = _notify_stats(notify_path)
        targets.append({"id": "notifications", "label": "通知流", "path": n.get("path"),
                        "kind": "lines", "bytes": int(n.get("bytes") or 0),
                        "lines": int(n.get("lines") or 0),
                        "oldest": (_iso_epoch(n["oldest"]) if n.get("oldest") else None),
                        "clearable": True})
    except Exception:
        targets.append({"id": "notifications", "label": "通知流", "path": "",
                        "kind": "lines", "bytes": 0, "lines": 0, "oldest": None,
                        "clearable": True})
    try:
        entries, oldest = _metrics_file_summary(METRICS_STATE)
        f = _file_stats(METRICS_STATE)
        targets.append({"id": "metrics_snapshot", "label": "遥测快照",
                        "path": f.get("path"), "kind": "entries",
                        "bytes": int(f.get("bytes") or 0), "entries": int(entries),
                        "oldest": (oldest or None), "clearable": True})
    except Exception:
        targets.append({"id": "metrics_snapshot", "label": "遥测快照",
                        "path": METRICS_STATE, "kind": "entries", "bytes": 0,
                        "entries": 0, "oldest": None, "clearable": True})
    for tid, label, store in (("telemetry_raw", "遥测原始块", TELEM_RAW),
                              ("telemetry_rollup", "遥测指标块", TELEM_ROLL)):
        try:
            st = store.stats()
        except Exception:
            st = {}
        targets.append({"id": tid, "label": label,
                        "path": str(getattr(store, "root", "") or ""), "kind": "files",
                        "files": int(st.get("blocks") or 0),
                        "bytes": int(st.get("bytes") or 0),
                        "oldest": st.get("oldest"), "clearable": True})
    try:
        experimental = _compression_probe(fs.get("fstype", "unknown"))
    except Exception:
        experimental = {"fstype": fs.get("fstype", "unknown"),
                        "transparent_compression": "unknown", "tool": None,
                        "available": False, "note": "探测失败", "detail": {},
                        "supported_fstypes": ["btrfs", "zfs", "ntfs", "ntfs3"]}
    return {"fs": fs, "targets": targets, "experimental": experimental}


@app.get("/api/ui/storage")
async def ui_storage():
    try:
        return _storage_snapshot()
    except Exception:
        return {"fs": {"path": _REPO, "fstype": "unknown", "mount": _REPO,
                       "total_bytes": 0, "free_bytes": 0, "used_bytes": 0},
                "targets": [],
                "experimental": {"fstype": "unknown", "transparent_compression": "unknown",
                                 "tool": None, "available": False, "note": "探测失败",
                                 "detail": {}, "supported_fstypes": ["btrfs", "zfs", "ntfs", "ntfs3"]}}


_STORAGE_TARGETS = ("all", "outputs", "backups", "notifications",
                    "metrics_snapshot", "telemetry_raw", "telemetry_rollup")


def _prune_telemetry_store(store: Any) -> dict[str, Any]:
    """按保留策略剪枝遥测块存储，返回释放的 bytes/files。"""
    try:
        before = store.stats()
        res = store.prune(time.time())
        after = store.stats()
        return {
            "removed_blocks": int(res.get("removed") or 0),
            "files": max(0, int(before.get("blocks") or 0) - int(after.get("blocks") or 0)),
            "bytes": max(0, int(before.get("bytes") or 0) - int(after.get("bytes") or 0)),
        }
    except Exception:
        return {"removed_blocks": 0, "files": 0, "bytes": 0}


@app.post("/api/ui/storage")
async def ui_storage_op(request: Request):
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="body 必须是 JSON 对象")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="body 必须是 JSON 对象")
    op = str(payload.get("op") or "")
    if op != "prune":
        raise HTTPException(status_code=400, detail="未知操作")
    target = str(payload.get("target") or "all")
    if target not in _STORAGE_TARGETS:
        raise HTTPException(status_code=400, detail="未知目标")
    try:
        days = int(payload.get("keep_days") or _log_policy()["keep_days"])
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="keep_days 必须是整数")
    before = _storage_snapshot()
    removed: dict[str, Any] = {}
    try:
        if target == "all":
            removed.update(_prune_logs("all", days))
        elif target == "metrics_snapshot":
            removed.update(_prune_logs("metrics", days))
        elif target in ("outputs", "backups", "notifications"):
            removed.update(_prune_logs(target, days))
    except Exception:
        pass
    if "metrics" in removed:
        removed["metrics_snapshot"] = removed.pop("metrics")
    if target in ("all", "telemetry_raw"):
        removed["telemetry_raw"] = _prune_telemetry_store(TELEM_RAW)
    if target in ("all", "telemetry_rollup"):
        removed["telemetry_rollup"] = _prune_telemetry_store(TELEM_ROLL)
    after = _storage_snapshot()
    try:
        before_bytes = sum(int(t.get("bytes") or 0) for t in before.get("targets", []))
        after_bytes = sum(int(t.get("bytes") or 0) for t in after.get("targets", []))
        freed = max(0, before_bytes - after_bytes)
    except Exception:
        freed = 0
    return {"removed": removed, "freed_bytes": freed, "storage": after}


_ABOUT_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}


def _git_run(args: list[str]) -> subprocess.CompletedProcess | None:
    try:
        return _capabilities.run_cmd(
            "git", [_capabilities._BINARIES["git"], "-C", _REPO, *args], timeout=3)
    except Exception:
        return None


def _git_info() -> dict[str, Any]:
    info: dict[str, Any] = {"commit": "unknown", "short": "unknown", "branch": "",
                            "describe": "", "date": "", "subject": "", "dirty": False,
                            "remote": ""}
    p = _git_run(["rev-parse", "HEAD"])
    if p is not None and p.returncode == 0:
        info["commit"] = p.stdout.strip() or "unknown"
        info["short"] = info["commit"][:7]
    p = _git_run(["rev-parse", "--abbrev-ref", "HEAD"])
    if p is not None and p.returncode == 0:
        info["branch"] = p.stdout.strip()
    p = _git_run(["describe", "--tags", "--always", "--dirty"])
    if p is not None and p.returncode == 0:
        info["describe"] = p.stdout.strip()
    p = _git_run(["log", "-1", "--format=%cI|%s"])
    if p is not None and p.returncode == 0 and "|" in p.stdout:
        date, subject = p.stdout.strip().split("|", 1)
        info["date"] = date
        info["subject"] = subject
    p = _git_run(["status", "--porcelain"])
    if p is not None and p.returncode == 0:
        info["dirty"] = bool(p.stdout.strip())
    p = _git_run(["remote", "get-url", "origin"])
    if p is not None and p.returncode == 0:
        info["remote"] = p.stdout.strip()
    return info


def _about_info() -> dict[str, Any]:
    now = time.time()
    cached = _ABOUT_CACHE.get("data")
    if cached and now - float(_ABOUT_CACHE.get("ts") or 0) < 30:
        return cached
    git = _git_info()
    recent: list[dict[str, Any]] = []
    p = _git_run(["log", "-10", "--format=%h|%cs|%s"])
    if p is not None and p.returncode == 0:
        for line in p.stdout.splitlines():
            parts = line.split("|", 2)
            if len(parts) == 3:
                recent.append({"hash": parts[0], "date": parts[1], "subject": parts[2]})
    uncommitted: list[str] = []
    p = _git_run(["status", "--porcelain"])
    if p is not None and p.returncode == 0:
        for line in p.stdout.splitlines():
            f = line[3:].strip()
            if f:
                uncommitted.append(f)
    try:
        py = sys.version.split()[0]
    except Exception:
        py = "unknown"
    data = {
        "name": "NekoOLMR",
        "version": git.get("describe") or git.get("short") or "unknown",
        "git": git,
        # patches.count = 最近提交数（与 recent 列表同口径，上限 10）
        "patches": {"count": len(recent), "recent": recent},
        "uncommitted": {"count": len(uncommitted), "files": uncommitted[:20]},
        "runtime": {
            "python": py,
            "started_at": STARTED_AT if STARTED_AT else None,
            "uptime_s": int(now - STARTED_AT) if STARTED_AT else 0,
        },
    }
    _ABOUT_CACHE["ts"] = now
    _ABOUT_CACHE["data"] = data
    return data


@app.get("/api/ui/about")
async def ui_about():
    try:
        return _about_info()
    except Exception:
        return {"name": "NekoOLMR", "version": "unknown",
                "git": {"commit": "unknown", "short": "unknown", "branch": "",
                        "describe": "", "date": "", "subject": "", "dirty": False,
                        "remote": ""},
                "patches": {"count": 0, "recent": []},
                "uncommitted": {"count": 0, "files": []},
                "runtime": {"python": "unknown", "started_at": None, "uptime_s": 0}}


@app.get("/api/ui/logs")
async def ui_logs():
    notify_path = str(getattr(_notify_store(), "path", "") or "")
    return {
        "policy": _log_policy(),
        "targets": {
            "notifications": _notify_stats(notify_path),
            "metrics": {
                **_file_stats(METRICS_STATE),
                "entries": _metrics_file_summary(METRICS_STATE)[0],
                "oldest": _metrics_file_summary(METRICS_STATE)[1] or None,
                "memory_entries": len(METRICS),
            },
            "outputs": _dir_stats(str(MODALITY_OUTPUT_DIR)),
            "backups": _backup_stats(),
        },
    }


@app.post("/api/ui/logs")
async def ui_logs_op(request: Request):
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="body 必须是 JSON 对象")
    op = str(payload.get("op") or "")
    if op == "policy":
        auto = bool(payload.get("auto"))
        try:
            days = int(payload.get("keep_days"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="keep_days 必须是整数")
        if days < 1 or days > 3650:
            raise HTTPException(status_code=400, detail="keep_days 范围 1-3650")
        if not isinstance(REG, dict) and not hasattr(REG, "setdefault"):
            raise HTTPException(status_code=500, detail="registry 不可写")
        REG["log_policy"] = {"auto": auto, "keep_days": days}
        _registry_save()
        return {"policy": _log_policy()}
    if op == "prune":
        target = str(payload.get("target") or "all")
        if target not in ("all", "notifications", "metrics", "outputs", "backups"):
            raise HTTPException(status_code=400, detail="未知目标")
        try:
            days = int(payload.get("keep_days") or _log_policy()["keep_days"])
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="keep_days 必须是整数")
        return {"removed": _prune_logs(target, days), "keep_days": days}
    raise HTTPException(status_code=400, detail="未知操作")


# 总览/指标载荷瘦身：calls 只回传前端实际消费的字段 + 最近 N 条原始行。
# 前端消费点（webui/ui/pages/overview.js sparkBuckets/updateTileEl/renderRecent、
# metrics.js bucketize/renderRecent）：ts/status/ms/model/backend；其余聚合值由
# rollup / summary / cost / usage 提供（服务端在截断前对所有 rows 聚合）。
_CALLS_FIELDS = ("ts", "status", "ms", "model", "backend")
_CALLS_LIMIT = 100


def _rollup_model_rows(rolls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把 rollup 分钟桶的 by_model 展开为伪行（费用/analysis/usage 共用口径）。

    每条伪行带 ``_weight``（原始调用数）、``_errors``（仅单模型桶可归属）、
    ``_ms_sum``（按调用数分摊的耗时和）；token 字段与原始行同名，旧桶缺
    ``cw``/``rs`` 按 0，缺 ``by_model`` 时退化为桶级一行（model="?"）保证总数守恒。
    """
    out: list[dict[str, Any]] = []
    for r in rolls:
        try:
            n_bucket = int(r.get("n") or 0)
            if n_bucket <= 0:
                continue
            ts = float(r.get("ts") or 0)
            by_model = r.get("by_model")
            if not isinstance(by_model, dict) or not by_model:
                by_model = {
                    "?": {
                        "n": n_bucket, "in": int(r.get("tokens_in") or 0),
                        "out": int(r.get("tokens_out") or 0),
                        "cached": int(r.get("tokens_cached") or 0),
                        "prompt": int(r.get("tokens_prompt") or 0),
                        "cw": 0, "rs": 0,
                    }
                }
            bes = r.get("by_backend") if isinstance(r.get("by_backend"), dict) else {}
            single_be = next(iter(bes)) if len(bes) == 1 else "rollup"
            ms_sum = float(r.get("ms_sum") or 0.0)
            ms_avg = ms_sum / n_bucket
            # 桶级费用快照（记录时 USD）按调用数分摊给各模型伪行，总和守恒，避免重复计。
            # 仅当桶内有带快照的调用（cost_n>0）才注入 cost_*；否则（旧桶/全无快照）
            # 不注入，aggregate 回退 estimate 现算。
            has_cost = int(r.get("cost_n") or 0) > 0
            try:
                bucket_usd = float(r.get("cost_usd_sum") or 0.0)
                bucket_theo = float(r.get("cost_theo_usd_sum") or 0.0)
            except (TypeError, ValueError):
                bucket_usd = bucket_theo = 0.0
            priced_n = int(r.get("priced_n") or 0)
            cost_by_tier = r.get("cost_by_tier") if isinstance(r.get("cost_by_tier"), dict) else {}
            cost_by_cur = r.get("cost_by_cur") if isinstance(r.get("cost_by_cur"), dict) else {}
            # 原生币种归属：单一币种按原币种桶分摊；多币种桶取美元额最大的主币种近似
            # （旧桶无 cost_by_cur → 不注入，回退 USD 默认值，aggregate 用 usd 现场估算）。
            dom_cur, dom_cb = "", {}
            if cost_by_cur:
                try:
                    dom_cur, dom_cb = max(
                        cost_by_cur.items(),
                        key=lambda kv: float((kv[1] or {}).get("usd") or 0.0),
                    )
                except (TypeError, ValueError):
                    dom_cur, dom_cb = next(iter(cost_by_cur.items()))
                if not isinstance(dom_cb, dict):
                    dom_cb = {}
            for model, bm in by_model.items():
                if not isinstance(bm, dict):
                    continue
                w = int(bm.get("n") or 0)
                if w <= 0:
                    continue
                prow = {
                    "ts": ts,
                    "backend": single_be,
                    "model": model,
                    "status": 200,
                    "_weight": w,
                    "_errors": int(r.get("errors") or 0) if len(by_model) == 1 else 0,
                    "_ms_sum": ms_sum * (w / n_bucket),
                    "ms": ms_avg,
                    "tokens_in": int(bm.get("in") or 0),
                    "tokens_out": int(bm.get("out") or 0),
                    "tokens_cached": int(bm.get("cached") or 0),
                    "tokens_prompt": int(bm.get("prompt") or bm.get("in") or 0),
                    "tokens_cache_write": int(bm.get("cw") or 0),
                    "tokens_reasoning": int(bm.get("rs") or 0),
                }
                if has_cost:
                    share = w / n_bucket
                    prow["cost_usd"] = bucket_usd * share
                    prow["cost_theo_usd"] = bucket_theo * share
                    # 单模型桶 priced 可归属；多模型桶按比例近似
                    if len(by_model) == 1:
                        prow["cost_priced"] = 1 if priced_n > 0 else 0
                    else:
                        prow["cost_priced"] = 1 if priced_n >= w else 0
                    # 时段名：单桶单模型单时段时可归属；否则标「标准」（时段聚合降级）
                    tier_keys = list(cost_by_tier.keys())
                    if len(tier_keys) == 1 and len(by_model) == 1:
                        prow["cost_time_tier"] = tier_keys[0]
                    if dom_cur:
                        try:
                            _nat = float(dom_cb.get("native") or 0.0) * share
                            _nat_t = float(dom_cb.get("theo_native") or 0.0) * share
                        except (TypeError, ValueError):
                            _nat = _nat_t = 0.0
                        _rate = (float(dom_cb.get("native") or 0.0) / bucket_usd) if bucket_usd > 0 else 1.0
                        if not (_rate > 0):
                            _rate = 1.0
                        prow["cost_currency"] = dom_cur
                        prow["cost_rate"] = round(_rate, 6)
                        prow["cost_native"] = round(_nat, 6)
                        prow["cost_theo_native"] = round(_nat_t, 6)
                out.append(prow)
        except Exception:
            continue
    return out


_SERIES_STEPS = (1, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 21600, 43200, 86400)
_SERIES_MAX_POINTS = 96


def _series_bucket(eff_window: int, max_points: int = _SERIES_MAX_POINTS) -> int:
    """窗口序列桶宽：选使点数 ≤ max_points 的最小档。"""
    for b in _SERIES_STEPS:
        if eff_window / b <= max_points:
            return b
    return _SERIES_STEPS[-1]


def _clamp_bucket(bucket: int | None, eff_window: int) -> int:
    """序列桶宽：显式 bucket 优先，否则按窗口自动选档；夹到 [1s, 86400s]。"""
    try:
        b = int(bucket) if bucket else _series_bucket(eff_window)
    except (TypeError, ValueError):
        b = _series_bucket(eff_window)
    return max(1, min(b, 86400))


def _series_points(rows: list[dict], rolls: list[dict], eff_window: int,
                   start: float | None = None, end: float | None = None,
                   bucket: int | None = None) -> list[dict]:
    """整窗时间桶序列（≤96 点）：图表直接用；支持自定义区间 start/end 与桶宽。"""
    bucket = _clamp_bucket(bucket, eff_window)
    now = end or time.time()
    start_ts = int((start if start is not None else now - eff_window) // bucket * bucket)
    count = max(1, int(math.ceil((now - start_ts) / bucket)) + 1)
    start = start_ts  # 下方桶索引以 start_ts 为原点
    def _blank() -> dict:
        return {"ts": 0, "n": 0, "errors": 0, "ms_sum": 0.0, "ms": [],
                "tokens_in": 0, "tokens_out": 0, "tokens_cached": 0,
                "tokens_cache_write": 0, "tokens_reasoning": 0}

    buckets = []
    for i in range(count):
        b = _blank()
        b["ts"] = start + i * bucket
        buckets.append(b)
    for m in rows:
        try:
            ts = float(m.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        idx = int((ts - start) // bucket)
        if idx < 0 or idx >= count:
            continue
        b = buckets[idx]
        b["n"] += 1
        if int(m.get("status") or 0) >= 400:
            b["errors"] += 1
        try:
            b["tokens_in"] += int(m.get("tokens_in") or 0)
            b["tokens_out"] += int(m.get("tokens_out") or 0)
            b["tokens_cached"] += int(m.get("tokens_cached") or 0)
            b["tokens_cache_write"] += int(m.get("tokens_cache_write") or 0)
            b["tokens_reasoning"] += int(m.get("tokens_reasoning") or 0)
        except (TypeError, ValueError):
            pass
        ms_v = float(m.get("ms") or 0)
        b["ms_sum"] += ms_v
        if len(b["ms"]) < 64:
            b["ms"].append(round(ms_v, 1))
    for r in rolls:
        try:
            ts = float(r.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        idx = int((ts - start) // bucket)
        if idx < 0 or idx >= count:
            continue
        b = buckets[idx]
        b["n"] += int(r.get("n") or 0)
        b["errors"] += int(r.get("errors") or 0)
        b["ms_sum"] += float(r.get("ms_sum") or 0)
        b["tokens_in"] += int(r.get("tokens_in") or 0)
        b["tokens_out"] += int(r.get("tokens_out") or 0)
        b["tokens_cached"] += int(r.get("tokens_cached") or 0)
        b["tokens_cache_write"] += int(r.get("tokens_cache_write") or 0)
        b["tokens_reasoning"] += int(r.get("tokens_reasoning") or 0)
        for x in (r.get("ms") or [])[:64]:
            if len(b["ms"]) < 64:
                try:
                    b["ms"].append(round(float(x), 1))
                except (TypeError, ValueError):
                    pass
    out = []
    for b in buckets:
        ms = sorted(b["ms"])
        p95 = ms[min(len(ms) - 1, int(len(ms) * 0.95))] if ms else 0.0
        out.append({"ts": b["ts"], "n": b["n"], "errors": b["errors"],
                    "avg_ms": round(b["ms_sum"] / b["n"], 1) if b["n"] else 0.0,
                    "p95_ms": p95,
                    "tokens_in": b["tokens_in"], "tokens_out": b["tokens_out"],
                    "tokens_total": b["tokens_in"] + b["tokens_out"],
                    "tokens_cached": b["tokens_cached"],
                    "tokens_cache_write": b["tokens_cache_write"],
                    "tokens_reasoning": b["tokens_reasoning"]})
    return out


def _metrics_agg(eff_window: int, since: float | None = None, until: float | None = None,
                 bucket: int | None = None) -> dict[str, Any]:
    """指标聚合（原始行 + 分钟 rollup），总览与指标页共用。

    calls 为裁剪后的最近 _CALLS_LIMIT 条白名单字段行；聚合字段（summary/cost/
    cache/usage/rollup）仍按窗口内全部原始行 + rollup 计算，不因裁剪失真。
    自定义区间：since/until 给定时按 [since, until] 过滤；否则沿用 eff_window。
    """
    end = until if until is not None else time.time()
    cutoff = since if since is not None else end - eff_window
    # 行 ts 按毫秒 round（可向上取整最多 0.5ms），加 1ms 容差避免「刚记的行落在窗口外」。
    end_hi = end + 0.001
    rows = [m for m in METRICS if cutoff <= float(m.get("ts") or 0) <= end_hi]
    rolls = [r for r in METRICS_ROLLUP.values() if cutoff <= float(r.get("ts") or 0) <= end_hi]
    latencies = sorted(m["ms"] for m in rows)
    for r in rolls:
        latencies.extend(float(x) for x in (r.get("ms") or []))
    latencies.sort()

    def pct(p: float) -> float:
        if not latencies:
            return 0.0
        idx = min(len(latencies) - 1, int(round((len(latencies) - 1) * p)))
        return latencies[idx]

    by_backend: dict[str, int] = {}
    for m in rows:
        by_backend[m["backend"]] = by_backend.get(m["backend"], 0) + 1
    for r in rolls:
        for be, n in (r.get("by_backend") or {}).items():
            by_backend[be] = by_backend.get(be, 0) + int(n or 0)
    # 缓存命中：cached / prompt（上游 prompt caching 真值，三方言归一）
    prompt_tokens = sum(int(m.get("tokens_prompt") or 0) for m in rows)
    cached_tokens = sum(int(m.get("tokens_cached") or 0) for m in rows)
    out_tokens = sum(int(m.get("tokens_out") or 0) for m in rows)
    in_tokens = sum(int(m.get("tokens_in") or 0) for m in rows)
    cw_tokens = sum(int(m.get("tokens_cache_write") or 0) for m in rows)
    rs_tokens = sum(int(m.get("tokens_reasoning") or 0) for m in rows)
    total_ms = sum(float(m.get("ms") or 0) for m in rows)
    for r in rolls:
        prompt_tokens += int(r.get("tokens_prompt") or 0)
        cached_tokens += int(r.get("tokens_cached") or 0)
        out_tokens += int(r.get("tokens_out") or 0)
        in_tokens += int(r.get("tokens_in") or 0)
        cw_tokens += int(r.get("tokens_cache_write") or 0)   # 旧桶缺 → 0
        rs_tokens += int(r.get("tokens_reasoning") or 0)     # 旧桶缺 → 0
        total_ms += float(r.get("ms_sum") or 0)

    # 缓存经济学（Task 7）：按每个调用行的上游模型查 registry cost.cache_read（per 1M token）
    # 加权估算「缓存省下的钱」。cost 单位统一按 per-1M（registry 现状）；缺失/非数不记且不崩。
    def _cache_rate(model: str | None) -> float:
        if not model:
            return 0.0
        cfg = MODELS.get(model) or {}
        cost = cfg.get("cost") if isinstance(cfg, dict) else None
        if not isinstance(cost, dict):
            return 0.0
        try:
            rate = cost.get("cache_read")
            return float(rate) if rate is not None else 0.0
        except (TypeError, ValueError):
            return 0.0

    priced_tokens = 0
    for m in rows:
        c = int(m.get("tokens_cached") or 0)
        if c > 0 and _cache_rate(m.get("model")) > 0:
            priced_tokens += c
    for r in rolls:
        for model, c in (r.get("cache_by_model") or {}).items():
            if int(c or 0) > 0 and _cache_rate(model) > 0:
                priced_tokens += int(c)
    # 估值器：原始行 + rollup 的 by_model 展开成伪行统一聚合（长窗口同样可估）。
    # Round6 P1-1：伪行回填 rollup 桶的真 cw/rs，compact 前后估值口径一致。
    roll_model_rows = _rollup_model_rows(rolls)
    _cost_rows = list(rows) + roll_model_rows
    try:
        cost = _costing.aggregate(MODELS, _cost_rows, rates=_billing_cfg().get("rates"))
    except Exception:
        cost = {"theoretical_usd": 0.0, "actual_usd": 0.0, "saved_usd": 0.0,
                "priced": False, "priced_calls": 0, "by_model": {}}
    saved_usd_est = round(float(cost.get("saved_usd") or 0.0), 6)

    now = time.time()
    active_sessions = sum(1 for v in SESSION_SEEN.values() if now - float(v.get("last", 0)) <= SESSION_SEEN_TTL)
    status_buckets = {"ok": 0, "rate_limited": 0, "client_error": 0, "server_error": 0}
    for m in rows:
        st = int(m.get("status") or 0)
        if st < 400:
            status_buckets["ok"] += 1
        elif st == 429:
            status_buckets["rate_limited"] += 1
        elif st < 500:
            status_buckets["client_error"] += 1
        else:
            status_buckets["server_error"] += 1
    for r in rolls:
        for k, n in (r.get("status") or {}).items():
            if k in status_buckets:
                status_buckets[k] += int(n or 0)
    calls_out = [
        {k: m.get(k) for k in _CALLS_FIELDS}
        for m in rows[-_CALLS_LIMIT:]
    ]
    eff_bucket = _clamp_bucket(bucket, eff_window)
    series_out = _series_points(rows, rolls, eff_window, start=since, end=until, bucket=eff_bucket)
    return {
        "window_seconds": eff_window,
        "range": {"since": since, "until": until},
        "calls": calls_out,
        "series": series_out,
        "series_meta": {"bucket": eff_bucket, "points": len(series_out)},
        "calls_meta": {
            "schema": "trimmed-v1",
            "fields": list(_CALLS_FIELDS),
            "limit": _CALLS_LIMIT,
            "returned": len(calls_out),
            "truncated": len(rows) > _CALLS_LIMIT,
        },
        "rollup": [
            {
                "ts": int(r.get("ts") or 0),
                "n": int(r.get("n") or 0),
                "errors": int(r.get("errors") or 0),
                "avg_ms": round(float(r.get("ms_sum") or 0) / max(1, int(r.get("n") or 1)), 1),
                "p95_ms": (
                    sorted(float(x) for x in (r.get("ms") or []))[min(len(r.get("ms") or []) - 1, int((len(r.get("ms") or []) - 1) * 0.95))]
                    if r.get("ms") else None
                ),
            }
            for r in sorted(rolls, key=lambda x: float(x.get("ts") or 0))
        ],
        "summary": {
            "total": len(rows) + sum(int(r.get("n") or 0) for r in rolls),
            "errors": sum(1 for m in rows if m["status"] >= 400) + sum(int(r.get("errors") or 0) for r in rolls),
            "avg_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
            "p50_ms": pct(0.50), "p95_ms": pct(0.95), "max_ms": latencies[-1] if latencies else 0.0,
            "by_backend": by_backend,
            "status_buckets": status_buckets,
            "tokens_per_sec": round(out_tokens / (total_ms / 1000.0), 1) if total_ms > 0 else 0.0,
            "tokens_in": in_tokens,
            "tokens_out": out_tokens,
            "tokens_total": in_tokens + out_tokens,
            "tokens_prompt": prompt_tokens,
            "tokens_cached": cached_tokens,
            "tokens_cache_write": cw_tokens,
            "tokens_reasoning": rs_tokens,
        },
        "cache": {
            "cached_tokens": cached_tokens,
            "prompt_tokens": prompt_tokens,
            "hit_ratio": round(cached_tokens / prompt_tokens, 4) if prompt_tokens else 0.0,
            "saved_tokens": priced_tokens,
            "saved_usd_est": saved_usd_est,
            "priced_models": len({m.get("model") for m in rows if m.get("tokens_cached") and _cache_rate(m.get("model")) > 0}),
        },
        "cost": cost,
        "sessions": {
            "tracked": len(SESSION_SEEN),
            "active": active_sessions,
            "ttl_seconds": SESSION_SEEN_TTL,
            "max_ctx": max((int(v.get("max_ctx") or 0) for v in SESSION_SEEN.values()), default=0),
            "top": sorted(
                ({"sid": k, "calls": int(v.get("calls", 0)), "max_ctx": int(v.get("max_ctx", 0)),
                  "last": v.get("last")} for k, v in SESSION_SEEN.items()),
                key=lambda x: -x["calls"],
            )[:5],
        },
        "retry": {
            **{k: v for k, v in RETRY_STATS.items() if k != "by_class"},
            "by_class": dict(RETRY_STATS.get("by_class") or {}),
            "net_bypass_retries": _proxy_mode.bypass_retries(),
        },
        "usage": _usage_rollup(rows, roll_model_rows),
        "billing": _billing_cfg(),
    }


def _parse_ts_arg(v: Any) -> float | None:
    """解析秒级时间戳或 ISO8601；空值 → None；非法 → HTTPException(400)。"""
    if v in (None, ""):
        return None
    raw = str(v).strip()
    try:
        return float(raw)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        raise HTTPException(status_code=400, detail="时间参数需为秒级时间戳或 ISO8601")


@app.get("/api/ui/metrics")
async def ui_metrics(window: int = 900, since: str | None = None,
                     until: str | None = None, bucket: int | None = None):
    since_ts = _parse_ts_arg(since)
    until_ts = _parse_ts_arg(until)
    if since_ts is not None and until_ts is not None:
        if since_ts > until_ts:
            since_ts, until_ts = until_ts, since_ts
        eff = max(30, min(int(until_ts - since_ts), 30 * 86400))
        return _metrics_agg(eff, since=since_ts, until=until_ts, bucket=bucket)
    return _metrics_agg(max(30, min(window, 30 * 86400)), bucket=bucket)


@app.get("/api/ui/metrics/history")
async def ui_metrics_history(since: str | None = None, until: str | None = None,
                             kind: str = "rollup", bucket: int = 60):
    """按时间范围查询历史遥测（读磁盘块，支持日历/时钟回看；since/until 接受秒级时间戳或 ISO8601）。"""
    now = time.time()
    until = _parse_ts_arg(until) or now
    since = _parse_ts_arg(since) or until - 86400
    if since > until:
        since, until = until, since
    bucket = max(60, min(int(bucket or 60), 86400))
    kind = "raw" if str(kind).lower() == "raw" else "rollup"
    series: list[dict[str, Any]] = []
    if kind == "raw":
        agg: dict[int, dict[str, Any]] = {}
        for row in TELEM_RAW.iter_rows(since, until):
            try:
                ts = float(row.get("ts") or 0)
            except Exception:
                continue
            key = int(ts // bucket * bucket)
            e = agg.get(key)
            if e is None:
                e = {"ts": key, "n": 0, "errors": 0, "ms_sum": 0.0, "ms": [],
                     "tokens_in": 0, "tokens_out": 0, "tokens_cached": 0, "tokens_prompt": 0}
                agg[key] = e
            e["n"] += 1
            st = int(row.get("status") or 0)
            if st >= 400:
                e["errors"] += 1
            ms = float(row.get("ms") or 0)
            e["ms_sum"] += ms
            if len(e["ms"]) < 64:
                e["ms"].append(round(ms, 1))
            for k in ("tokens_in", "tokens_out", "tokens_cached", "tokens_prompt"):
                e[k] += int(row.get(k) or 0)
        for e in agg.values():
            e["avg_ms"] = round(e["ms_sum"] / e["n"], 1) if e["n"] else 0.0
            ms = sorted(e.pop("ms"))
            e["p95_ms"] = (ms[min(len(ms) - 1, int(len(ms) * 0.95))] if ms else 0.0)
        series = [agg[k] for k in sorted(agg)]
    else:
        seen: dict[int, dict[str, Any]] = {}
        for row in TELEM_ROLL.iter_rows(since, until):
            try:
                ts = int(float(row.get("ts") or 0))
            except Exception:
                continue
            if ts < since or ts > until:
                continue
            prev = seen.get(ts)
            if prev is None or int(row.get("n") or 0) >= int(prev.get("n") or 0):
                seen[ts] = row
        series = [seen[k] for k in sorted(seen)]
    return {
        "since": since, "until": until, "kind": kind, "bucket": bucket,
        "n": len(series), "series": series,
        "stats": {"raw": TELEM_RAW.stats(), "rollup": TELEM_ROLL.stats(),
                  "cfg": _telemetry_cfg()},
    }


@app.get("/api/ui/analysis")
async def ui_analysis(dim: str = "model", window: int = 3600,
                      since: str | None = None, until: str | None = None):
    """按维度展开真实调用记账（模型/来源/后端/账号/状态/时间）。只读、best-effort。

    自定义区间：since/until 同时给定 → 按闭区间 [since, until] 过滤（跨度上限 30 天，同
    /api/ui/metrics）；否则沿用 window（上限 7 天）。时间维补空桶覆盖整个查询区间。
    """
    since_ts = _parse_ts_arg(since)
    until_ts = _parse_ts_arg(until)
    now = time.time()
    custom = since_ts is not None and until_ts is not None
    if custom:
        if since_ts > until_ts:
            since_ts, until_ts = until_ts, since_ts
        win = int(until_ts - since_ts)
        if win < 60:
            win = 60
        if win > 30 * 86400:
            win = 30 * 86400
        cut = since_ts
        if until_ts - cut > win:
            cut = until_ts - win  # 超长区间保留尾部，与 /api/ui/metrics 的 30 天上限一致
        end_ts = until_ts
    else:
        try:
            win = int(window)
        except (TypeError, ValueError):
            win = 3600
        win = max(60, min(win, 30 * 86400))
        cut = now - win
        end_ts = now
    # 分桶随跨度放大，避免长区间时间维行数溢出（配合 rows[:200] 的截断）。
    time_step = 900 if win <= 4 * 3600 else 3600 if win <= 7 * 86400 else 21600
    end_hi = end_ts + 0.001
    try:
        raw_entries = [e for e in METRICS if cut <= float(e.get("ts") or 0) <= end_hi]
    except Exception:
        raw_entries = []
    try:
        rolls = [r for r in METRICS_ROLLUP.values() if cut <= float(r.get("ts") or 0) <= end_hi]
    except Exception:
        rolls = []
    # Round6 P1-4：与 _metrics_agg 同源（raw 行 + rollup 伪行），窗口覆盖
    # compact 区时 analysis.total/cost 不再小于 metrics 同窗口 summary。
    entries = list(raw_entries) + _rollup_model_rows(rolls)

    def _provider_of(backend_name: str) -> str:
        b = BACKENDS.get(backend_name)
        cfg = (getattr(b, "cfg", None) or MODELS.get(backend_name)
               or _image_catalog().get(backend_name) or {})
        return str(cfg.get("provider") or cfg.get("source") or backend_name or "?")

    def _account_of(backend_name: str) -> str:
        b = BACKENDS.get(backend_name)
        try:
            return b.account_name() if b is not None else ""
        except Exception:
            return ""

    def _key_of(e: dict[str, Any]) -> Any:
        backend = str(e.get("backend") or "")
        if dim == "source":
            return _provider_of(backend)
        if dim == "backend":
            return backend or "?"
        if dim == "account":
            return _account_of(backend) or "—"
        if dim == "tool":
            return str(e.get("tool") or "—")
        if dim == "status":
            try:
                st = int(e.get("status") or 0)
            except (TypeError, ValueError):
                st = 0
            if 200 <= st < 300:
                return "2xx"
            if 400 <= st < 500:
                return "4xx"
            if st >= 500:
                return "5xx"
            return "其他"
        if dim == "time":
            try:
                return int(float(e.get("ts") or 0) // time_step) * time_step
            except (TypeError, ValueError):
                return 0
        return str(e.get("model") or backend or "?")

    def _num(v: Any) -> float:
        try:
            return float(v or 0)
        except (TypeError, ValueError):
            return 0.0

    agg: dict[Any, dict[str, Any]] = {}
    for e in entries:
        w = int(e.get("_weight") or 1)
        k = _key_of(e)
        a = agg.setdefault(k, {"key": k, "n": 0, "errors": 0, "ms": [], "ms_sum": 0.0,
                               "ms_cnt": 0, "tin": 0, "tout": 0,
                               "tcached": 0, "tprompt": 0, "tcw": 0, "trs": 0,
                               "theo": 0.0, "act": 0.0, "sav": 0.0, "priced": 0,
                               "curs": {}})
        a["n"] += w
        if "_weight" in e:
            a["errors"] += int(e.get("_errors") or 0)
            a["ms"].append(_num(e.get("ms")))
            a["ms_sum"] += _num(e.get("_ms_sum"))
            a["ms_cnt"] += w
        else:
            if _num(e.get("status")) == 0 or _num(e.get("status")) >= 400:
                a["errors"] += 1
            a["ms"].append(_num(e.get("ms")))
            a["ms_sum"] += _num(e.get("ms"))
            a["ms_cnt"] += 1
        a["tin"] += int(_num(e.get("tokens_in")))
        a["tout"] += int(_num(e.get("tokens_out")))
        a["tcached"] += int(_num(e.get("tokens_cached")))
        a["tprompt"] += int(_num(e.get("tokens_prompt")))
        a["tcw"] += int(_num(e.get("tokens_cache_write")))
        a["trs"] += int(_num(e.get("tokens_reasoning")))
        # 费用：优先用记录时快照（t980 新增 cost_usd/cost_theo_usd/cost_priced），
        # rollup 伪行仅当桶内有快照才注入这些字段；缺失则回退现算 estimate。
        if "cost_usd" in e or "cost_theo_usd" in e:
            _cu = _num(e.get("cost_usd"))
            _ct = _num(e.get("cost_theo_usd"))
            a["act"] += _cu
            a["theo"] += _ct
            a["sav"] += _ct - _cu
            if int(_num(e.get("cost_priced"))):
                a["priced"] += w
            # 原生币种归集（费用快照路径）：单价币种/汇率/原币种金额。
            _cur = str(e.get("cost_currency") or "USD").upper() or "USD"
            _rate = _num(e.get("cost_rate")) or 1.0
            if not (_rate > 0):
                _rate = 1.0
            _nat = e.get("cost_native")
            _nat = _num(_nat) if _nat is not None else _cu * _rate
            _nat_t = e.get("cost_theo_native")
            _nat_t = _num(_nat_t) if _nat_t is not None else _ct * _rate
            _cb = a["curs"].setdefault(_cur, [0.0, 0.0, 0.0, 0])
            _cb[0] += _nat
            _cb[1] += _nat_t
            _cb[2] += _cu
            _cb[3] += w
        else:
            try:
                _ce = _costing.estimate(
                    MODELS, e.get("model"),
                    prompt_tokens=int(_num(e.get("tokens_prompt") or e.get("tokens_in"))),
                    output_tokens=int(_num(e.get("tokens_out"))),
                    cached_tokens=int(_num(e.get("tokens_cached"))),
                    cache_write_tokens=int(_num(e.get("tokens_cache_write"))),
                    reasoning_tokens=int(_num(e.get("tokens_reasoning"))),
                    rates=_billing_cfg().get("rates"),
                )
            except Exception:
                _ce = {}
            if _ce:
                a["theo"] += float(_ce.get("theoretical_usd") or 0.0)
                a["act"] += float(_ce.get("actual_usd") or 0.0)
                a["sav"] += float(_ce.get("saved_usd") or 0.0)
                if _ce.get("priced"):
                    a["priced"] += w
                _cur = str(_ce.get("currency") or "USD").upper() or "USD"
                _cb = a["curs"].setdefault(_cur, [0.0, 0.0, 0.0, 0])
                _cb[0] += float(_ce.get("actual_native") or 0.0)
                _cb[1] += float(_ce.get("theoretical_native") or 0.0)
                _cb[2] += float(_ce.get("actual_usd") or 0.0)
                _cb[3] += w

    if dim == "time":
        # 时间维：整段查询区间补空桶 + 按时间升序（自定义区间补到 until，不延伸到 now）
        cur = int(cut // time_step * time_step)
        fill_end = end_ts if custom else time.time() + time_step
        while cur <= fill_end:
            agg.setdefault(cur, {"key": cur, "n": 0, "errors": 0, "ms": [], "ms_sum": 0.0,
                                 "ms_cnt": 0, "tin": 0, "tout": 0,
                                 "tcached": 0, "tprompt": 0, "tcw": 0, "trs": 0,
                                 "theo": 0.0, "act": 0.0, "sav": 0.0, "priced": 0})
            cur += time_step
        ordered = [agg[k] for k in sorted(agg)]
    else:
        ordered = list(agg.values())
    rows = []
    for a in ordered:
        ms = sorted(a["ms"])
        n = len(ms)
        p95 = ms[min(n - 1, int(n * 0.95))] if n else 0.0
        label = a["key"]
        if dim == "time" and isinstance(label, (int, float)):
            label = time.strftime("%m-%d %H:%M", time.localtime(int(label)))
        _curs = a.get("curs") or {}
        if len(_curs) == 1:
            _cname, _cvals = next(iter(_curs.items()))
            _cur_field = _cname
            _nat_act = round(float(_cvals[0]), 6)
            _nat_theo = round(float(_cvals[1]), 6)
        else:
            # 0 个币种（未定价/无成本）或混合币种 → 不归属单一原生币种
            _cur_field, _nat_act, _nat_theo = "", None, None
        rows.append(
            {
                "key": str(label),
                "n": a["n"],
                "errors": a["errors"],
                "avg_ms": round(a["ms_sum"] / a["ms_cnt"], 1) if a["ms_cnt"] else 0.0,
                "p95_ms": round(p95, 1),
                "tokens_in": a["tin"],
                "tokens_out": a["tout"],
                "tokens_total": a["tin"] + a["tout"],
                "tokens_cached": a["tcached"],
                "tokens_cache_write": a["tcw"],
                "tokens_reasoning": a["trs"],
                "cost_theoretical": round(a["theo"], 6),
                "cost_actual": round(a["act"], 6),
                "cost_saved": round(a["sav"], 6),
                "priced_calls": a["priced"],
                "cost_currency": _cur_field,
                "cost_actual_native": _nat_act,
                "cost_theoretical_native": _nat_theo,
            }
        )
    if dim != "time":
        rows.sort(key=lambda r: (-r["n"], r["key"]))
    settle_by_cur: dict[str, dict[str, Any]] = {}
    for a in agg.values():
        for _cname, _v in (a.get("curs") or {}).items():
            _s = settle_by_cur.setdefault(_cname, {"calls": 0, "actual_native": 0.0,
                                                  "theoretical_native": 0.0, "actual_usd": 0.0})
            _s["calls"] += int(_v[3] if len(_v) > 3 else 0)
            _s["actual_native"] += float(_v[0])
            _s["theoretical_native"] += float(_v[1])
            _s["actual_usd"] += float(_v[2])
    for _s in settle_by_cur.values():
        _s["actual_native"] = round(_s["actual_native"], 6)
        _s["theoretical_native"] = round(_s["theoretical_native"], 6)
        _s["actual_usd"] = round(_s["actual_usd"], 6)
    allms = sorted(_num(e.get("ms")) for e in entries)
    total = sum(a["n"] for a in agg.values())
    total_ms = sum(a["ms_sum"] for a in agg.values())
    return {
        "dim": dim,
        "window": win,
        "since": int(cut),
        "until": int(end_ts),
        "bucket": time_step,
        "total": total,
        "errors": sum(r["errors"] for r in rows),
        "avg_ms": round(total_ms / total, 1) if total else 0.0,
        "p95_ms": round(allms[min(len(allms) - 1, int(len(allms) * 0.95))], 1) if allms else 0.0,
        "tokens_total": sum(r["tokens_total"] for r in rows),
        "tokens_cached": sum(r["tokens_cached"] for r in rows),
        "tokens_prompt": sum(a["tprompt"] for a in agg.values()),
        "tokens_cache_write": sum(r["tokens_cache_write"] for r in rows),
        "tokens_reasoning": sum(r["tokens_reasoning"] for r in rows),
        "cost": {
            "theoretical_usd": round(sum(r["cost_theoretical"] for r in rows), 6),
            "actual_usd": round(sum(r["cost_actual"] for r in rows), 6),
            "saved_usd": round(sum(r["cost_saved"] for r in rows), 6),
            "priced_calls": sum(r["priced_calls"] for r in rows),
            "by_currency": settle_by_cur,
        },
        "settlement": {"by_currency": settle_by_cur},
        "billing": _billing_cfg(),
        "rows": rows[:200],
    }


@app.post("/api/ui/action")
async def ui_action(request: Request):
    body = await request.json()
    action = str(body.get("action", "")).strip()
    name = str(body.get("name", "")).strip()
    if action == "start":
        if name not in BACKENDS:
            return JSONResponse({"error": f"unknown backend {name}"}, status_code=404)
        await ensure(name)
        return {"ok": True, "action": action, "name": name, "runtime": _backend_runtime(name)}
    if action == "stop":
        backend = BACKENDS.get(name)
        if backend is None:
            return JSONResponse({"error": f"unknown backend {name}"}, status_code=404)
        async with backend.lock:
            proc = backend.proc
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    # 同步 wait 会占住事件循环最多 10s（停后端时全站卡死）；放到线程。
                    await asyncio.wait_for(asyncio.to_thread(proc.wait, 10), timeout=11)
                except Exception:
                    proc.kill()
            backend.proc = None
        return {"ok": True, "action": action, "name": name, "runtime": _backend_runtime(name)}
    if action == "pin-default":
        if name not in MODELS:
            return JSONResponse({"error": f"unknown model {name}"}, status_code=404)
        REG["default"] = name
        try:
            backup = _registry_save()
        except Exception as exc:  # 保留原语义：写盘失败只在内存生效
            return {"ok": False, "action": action, "warning": f"in-memory only: {type(exc).__name__}"}
        return {"ok": True, "action": action, "default": REG["default"], "backup": backup}
    if action == "clear-sessions":
        count = len(SESSION_AFFINITY)
        SESSION_AFFINITY.clear()
        return {"ok": True, "action": action, "cleared": count}
    if action == "clear-blacklist":
        count = len(MODEL_BACKEND_404)
        MODEL_BACKEND_404.clear()
        return {"ok": True, "action": action, "cleared": count}
    if action == "clear-metrics":
        count = len(METRICS)
        METRICS.clear()
        return {"ok": True, "action": action, "cleared": count}
    if action == "probe-online":
        target = name or "sensenova-flash"
        result = await _probe_online(target)
        payload = {"ok": bool(result.get("ok")), "action": action, "name": target, "probe": result}
        if target in BACKENDS:
            runtime = _backend_runtime(target)
            payload["online"] = next((o for o in _online_snapshot() if o["name"] == target), None)
            payload["runtime"] = runtime
        return payload
    return JSONResponse({"error": f"unknown action {action}"}, status_code=400)


@app.get("/api/ui/registry")
async def ui_registry(request: Request = None) -> Any:
    """WebUI「APIs」页数据源：整份 registry + 各后端运行时状态 + 在线后端最近一次探活结果。"""
    runtime: dict[str, Any] = {}
    for n in BACKENDS:
        rt = _backend_runtime(n)
        p = ONLINE_PROBE.get(n)
        if p:
            rt["probe"] = p
        runtime[n] = rt
    data = REG.data
    teams = data.get("teams") if isinstance(data.get("teams"), dict) else {}
    tags = sorted(k for k, v in teams.items() if isinstance(v, dict) and v.get("kind") == "tag")
    if tags or "online_groups" in data:
        data = dict(data)
        data["online_groups"] = tags
    return _etag_json(request, {"registry": data, "runtime": runtime})


def _registry_save() -> str:
    """统一写盘入口：Registry.save()（自动备份 + v2 re-split + 原子写）。

    返回本次生成的备份文件路径（首次写/文件不存在时为空串）。
    """
    # 两套测试 seam 都保住：
    #  - REG_PATH 被显式改过（monkeypatch）→ 以它为准（历史 seam）；
    #  - REG_PATH 未动 → 用 Registry 自身 path（tmp registry 只写 tmp）。
    target = str(REG_PATH) if str(REG_PATH) != str(_ORIG_REG_PATH) else str(getattr(REG, "path", None) or REG_PATH)
    # 临界区：path 改写 + save 必须作为一个整体串行化，否则并发 UI 写会交叉改 REG.path。
    with _REGISTRY_WRITE_LOCK:
        if str(getattr(REG, "path", "")) != target:
            REG.path = Path(target)
        REG.save()
        backup = str(REG.last_backup) if REG.last_backup else ""
    _invalidate_cfg_cache()
    # base_url/key_path/proxy 可能被改 → 旧探活结论失效，清缓存让下次重探
    ONLINE_PROBE.clear()
    # 主显示名/配置变化 → 总览短 TTL 缓存立即失效（否则保存后 1.5s 内仍返回旧名）
    _OVERVIEW_CACHE["ts"] = -1e9
    _OVERVIEW_CACHE["key"] = None
    _OVERVIEW_CACHE["value"] = None
    return backup


def _registry_backup() -> str:
    """兼容旧调用/测试 seam：只复制当前 registry 文件，不重写文档。

    内部所有写操作已统一走 ``_registry_save()``（Registry.save 自带备份），
    本函数不再被 gateway 调用。
    """
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = f"{REG_PATH}.bak-{stamp}"
    try:
        with open(REG_PATH, "rb") as src, open(target, "wb") as dst:
            dst.write(src.read())
        return target
    except OSError:
        return ""


def _stop_backend_process(old: "Backend") -> None:
    if old.online or old.static:
        return
    proc = old.proc
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()
    old.proc = None


async def _registry_meta_op(op: str, name: str, body: dict) -> Any:
    if not name:
        return JSONResponse({"error": "name 必填"}, status_code=400)
    if op == "add-online-group":
        # 在线组 = 标签团组（kind=tag）：只做模型归类词表，不参与路由
        teams = REG.setdefault("teams", {})
        if isinstance(teams.get(name), dict) and teams[name].get("kind") == "tag":
            return JSONResponse({"error": f"在线组 {name} 已存在"}, status_code=409)
        teams[name] = {"kind": "tag", "name": name, "passthrough": True, "members": []}
    elif op == "remove-online-group":
        teams = REG.get("teams", {})
        entry = teams.get(name) if isinstance(teams, dict) else None
        if not (isinstance(entry, dict) and entry.get("kind") == "tag"):
            return JSONResponse({"error": f"在线组 {name} 不存在"}, status_code=404)
        del teams[name]
        # 组删了，引用它的在线模型清掉 group 字段
        for c in REG.get("models", {}).values():
            if c.get("group") == name:
                c.pop("group", None)
    elif op == "rename-group":
        # 在线组改名：更新 team key + 组内模型的 group 引用
        teams = REG.get("teams", {})
        entry = teams.get(name) if isinstance(teams, dict) else None
        if not (isinstance(entry, dict) and entry.get("kind") == "tag"):
            return JSONResponse({"error": f"在线组 {name} 不存在"}, status_code=404)
        to = str(body.get("to") or "").strip()
        if not to or to == name:
            return JSONResponse({"error": "新组名须非空且不同于原名"}, status_code=400)
        if not re.fullmatch(r"[\w\u4e00-\u9fa5-]{1,40}", to):
            return JSONResponse({"error": "组名只允许 字/数/下划线/连字符（1-40）"}, status_code=400)
        if isinstance(teams.get(to), dict):
            return JSONResponse({"error": f"组 {to} 已存在"}, status_code=409)
        new_entry = dict(entry)
        new_entry["name"] = to
        del teams[name]
        teams[to] = new_entry
        for c in REG.get("models", {}).values():
            if c.get("group") == name:
                c["group"] = to
    elif op == "clone-group":
        # 克隆在线组：复制 team（新 key）+ 复制组内模型的 group 归属到新组
        teams = REG.get("teams", {})
        entry = teams.get(name) if isinstance(teams, dict) else None
        if not (isinstance(entry, dict) and entry.get("kind") == "tag"):
            return JSONResponse({"error": f"在线组 {name} 不存在"}, status_code=404)
        to = str(body.get("to") or "").strip()
        if not to or to == name:
            return JSONResponse({"error": "新组名须非空且不同于原名"}, status_code=400)
        if not re.fullmatch(r"[\w\u4e00-\u9fa5-]{1,40}", to):
            return JSONResponse({"error": "组名只允许 字/数/下划线/连字符（1-40）"}, status_code=400)
        if isinstance(teams.get(to), dict):
            return JSONResponse({"error": f"组 {to} 已存在"}, status_code=409)
        new_entry = json.loads(json.dumps(entry))
        new_entry["name"] = to
        teams[to] = new_entry
        # 克隆默认不复制模型归属（只克隆组定义/配置），如需复制加 copy_members=true
        if bool(body.get("copy_members")):
            for c in REG.get("models", {}).values():
                if c.get("group") == name:
                    c["group"] = to
    elif op == "save-template":
        fields = body.get("fields") or body.get("cfg") or {}
        if not isinstance(fields, dict) or not fields:
            return JSONResponse({"error": "fields 须为非空对象"}, status_code=400)
        t = REG.setdefault("templates", {})
        t[name] = {"type": str(body.get("type") or "online"), "fields": fields, "note": str(body.get("note") or "")}
    elif op == "remove-template":
        t = REG.get("templates", {})
        if name not in t:
            return JSONResponse({"error": f"模板 {name} 不存在"}, status_code=404)
        del t[name]
    else:
        return JSONResponse({"error": f"unknown meta op {op!r}"}, status_code=400)
    try:
        backup = _registry_save()
    except OSError as exc:
        return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
    return {"ok": True, "op": op, "name": name, "backup": backup}


_CATALOG = {"mtime": -1.0, "data": None}


def _load_opencode_catalog() -> dict:
    p = os.path.expanduser("~/.cache/opencode/models.json")
    try:
        mtime = os.path.getmtime(p)
    except OSError:
        return {}
    if _CATALOG["data"] is not None and _CATALOG["mtime"] == mtime:
        return _CATALOG["data"]
    try:
        with open(p, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {}
    _CATALOG["mtime"] = mtime
    _CATALOG["data"] = data
    return data


# provider -> 本机 ~/.secrets/ 下已知 key 文件（目录检索命中时直接回填 key_path）
_KEY_FILE_HINTS: dict = {
    "google": "~/.secrets/gemini-api-key",
    "sensenova": "~/.secrets/sensenova-api-key",
    "agnes": "~/.secrets/agnes-api-key",
}


# 聚合/中转站：同名模型常与原生 provider 重复，检索排序时降权（仍保留，可展开看到）
_AGGREGATOR_PROVIDERS = {
    "crossmodel", "merge-gateway", "openrouter", "standardcompute", "auriko",
    "tokenrouter", "opencode-go", "nano-gpt", "synthetic",
}

# 目录检索相关性排序：精确 provider/model 命中 > 原生 provider > 聚合站 > 其余；同档内 ctx 降序
def _catalog_rank(pid: str, mid: str, mv: dict, qn: str) -> tuple:
    model_l = mid.lower()
    name_l = str(mv.get("name", "")).lower()
    if qn and (pid == qn or model_l == qn):
        tier = 0
    elif qn and (model_l.startswith(qn) or name_l.startswith(qn)):
        tier = 1
    elif qn and qn in model_l:
        tier = 2
    else:
        tier = 3
    prov_tier = 0 if pid not in _AGGREGATOR_PROVIDERS else 1
    ctx = (mv.get("limit") or {}).get("context") or 0
    return (tier, prov_tier, -int(ctx), pid, model_l)


@app.get("/api/ui/check-key")
async def ui_check_key(path: str = "") -> dict:
    """校验 key 文件是否存在（防静默鉴权失败）。~ 可用；不返回 key 内容。

    安全：仅允许 ~/.secrets/ 目录内的路径（resolve 后校验，防 ../ 穿越），
    避免此未鉴权端点成为任意本地文件的存在性/大小/权限探针。
    """
    p = str(path or "").strip()
    if not p:
        return {"ok": False, "exists": False, "error": "path 为空"}
    fp = os.path.expanduser(p)
    try:
        secrets_root = Path(os.path.expanduser("~/.secrets")).resolve()
        resolved = Path(fp).resolve()
        allowed = secrets_root == resolved or secrets_root in resolved.parents
    except (OSError, ValueError):
        allowed = False
    if not allowed:
        return {"ok": False, "exists": False, "path": p, "error": "仅允许 ~/.secrets/ 内的密钥文件"}
    exists = os.path.isfile(fp)
    out = {"ok": True, "path": p, "exists": exists}
    if exists:
        try:
            out["bytes"] = os.path.getsize(fp)
            out["mode"] = oct(os.stat(fp).st_mode & 0o777)
        except OSError:
            pass
    return out


@app.get("/api/ui/opencode-catalog")
async def ui_opencode_catalog(q: str = "", limit: int = 60, dedupe: bool = True) -> dict:
    """检索 opencode 模型目录：任意 provider/model 的真实 ctx/output/说明。

    q 匹配 provider id/name 与 model id/name/description；结果按相关性排序
    （精确 provider/model 命中 > 原生 provider > 聚合站 > 其余，同档 ctx 降序），
    并按 model 去重（保留排位最高的 provider）；dedupe=false 关闭去重。limit 截断（≤200）。
    """
    data = _load_opencode_catalog()
    limit = max(1, min(limit, 200))
    qn = q.strip().lower()
    hits: list[dict] = []
    if isinstance(data, dict):
        for pid, prov in data.items():
            prov = prov or {}
            for mid, mv in (prov.get("models") or {}).items():
                if qn:
                    hay = f"{pid} {prov.get('name','')} {mid} {mv.get('name','')} {mv.get('description','')}".lower()
                    if qn not in hay:
                        continue
                lim = mv.get("limit") or {}
                hits.append({
                    "provider": pid,
                    "provider_name": prov.get("name", pid),
                    "model": mid,
                    "model_name": mv.get("name", mid),
                    "ctx": lim.get("context"),
                    "output": lim.get("output"),
                    "key_env": (prov.get("env") or [])[:2],
                    "key_hint": _KEY_FILE_HINTS.get(pid, ""),
                    "note": str(mv.get("description") or "")[:160],
                    "_rank": _catalog_rank(pid, mid, mv, qn),
                })
    hits.sort(key=lambda h: h["_rank"])
    out: list[dict] = []
    seen_models: set[str] = set()
    truncated = False
    for h in hits:
        if dedupe:
            if h["model"] in seen_models:
                continue
            seen_models.add(h["model"])
        if len(out) >= limit:
            truncated = True
            break
        out.append({k: v for k, v in h.items() if k != "_rank"})
    return {"q": q, "count": len(out), "items": out, "source": "~/.cache/opencode/models.json",
            "deduped": dedupe, "total_matches": len(hits), "truncated": truncated}


def _validate_online_cfg(cfg: dict, is_image: bool):
    """在线后端字段校验：base_url/proxy 须为合法 http(s) URL，ctx 须为正整数。

    is_image 时 base_url/proxy 可留空（留空=借 provider）。返回 JSONResponse 或 None(通过)。
    返回注解刻意不写 JSONResponse|None —— FastAPI 会把它当响应模型构建导致启动崩。
    """
    base = str(cfg.get("base_url") or "").strip()
    if not is_image or base:
        if not base:
            return JSONResponse({"error": "base_url 必填（如 https://host/v1）"}, status_code=400)
        if not base.startswith(("http://", "https://")):
            return JSONResponse({"error": "base_url 须以 http:// 或 https:// 开头"}, status_code=400)
    proxy = str(cfg.get("proxy") or "").strip()
    perr = _proxy_mode.validate_proxy_url(proxy)
    if perr:
        return JSONResponse({"error": perr}, status_code=400)
    merr = _proxy_mode.validate_mode(cfg.get("proxy_mode"))
    if merr:
        return JSONResponse({"error": merr}, status_code=400)
    if str(cfg.get("proxy_mode") or "").strip() == "always" and not proxy:
        return JSONResponse({"error": "proxy_mode=always 但未配置 proxy"}, status_code=400)
    ctx = cfg.get("ctx")
    if ctx not in (None, ""):
        try:
            if int(ctx) <= 0:
                return JSONResponse({"error": "ctx 须为正整数"}, status_code=400)
        except (ValueError, TypeError):
            return JSONResponse({"error": "ctx 须为整数"}, status_code=400)
    return None


def _validate_router_cfg(cfg: dict):
    """Router 校验：tiers 非空且每一档都指向已注册模型；prefer（如有）同理。

    避免保存一个引用了不存在模型的规则，导致请求时才静默降级/报错。
    """
    tiers = cfg.get("tiers")
    if not isinstance(tiers, list) or not [t for t in tiers if str(t).strip()]:
        return JSONResponse({"error": "router tiers 须为非空列表（低→高，每项为已注册模型名）"}, status_code=400)
    registered = set(MODELS.keys()) | set(REG.get("models", {}).keys())
    bad = [str(t).strip() for t in tiers if str(t).strip() and str(t).strip() not in registered]
    if bad:
        return JSONResponse({"error": f"tiers 引用了未注册模型：{', '.join(bad)}"}, status_code=400)
    prefer = cfg.get("prefer")
    if isinstance(prefer, list):
        badp = [str(t).strip() for t in prefer if str(t).strip() and str(t).strip() not in registered]
        if badp:
            return JSONResponse({"error": f"prefer 引用了未注册模型：{', '.join(badp)}"}, status_code=400)
    return None


_COST_NUM_KEYS = ("input", "output", "cache_read", "cache_write", "reasoning", "input_audio")
_COST_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _cost_num_ok(v: Any) -> bool:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return False
    return math.isfinite(f) and f >= 0


def _validate_cost_cfg(cost: Any):
    """cost 字段校验：数值非负有限；time_tiers / holidays / time_tz 结构合法。

    返回中文错误消息或 None（通过）。
    """
    if cost is None:
        return None
    if not isinstance(cost, dict):
        return "cost 须为对象"
    for k in _COST_NUM_KEYS:
        if k in cost and cost[k] not in (None, ""):
            if not _cost_num_ok(cost[k]):
                return f"cost.{k} 须为非负有限数"
    cur = cost.get("currency")
    if cur not in (None, ""):
        if not isinstance(cur, str) or not re.fullmatch(r"[A-Za-z]{3}", cur.strip()):
            return "cost.currency 须为 3 位币种代码（如 CNY/USD）"
    tz = cost.get("time_tz")
    if tz not in (None, ""):
        if not isinstance(tz, str):
            return "cost.time_tz 须为时区名（如 Asia/Shanghai）"
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo(tz)
        except Exception:  # noqa: BLE001
            return f"cost.time_tz 无效：{tz!r}"
    holidays = cost.get("holidays")
    if holidays is not None:
        if not isinstance(holidays, list):
            return "cost.holidays 须为 YYYY-MM-DD 日期数组"
        for d in holidays:
            if not isinstance(d, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
                return f"cost.holidays 含无效日期：{d!r}（须 YYYY-MM-DD）"
    tiers = cost.get("time_tiers")
    if tiers is not None:
        if not isinstance(tiers, list):
            return "cost.time_tiers 须为数组"
        if len(tiers) > 32:
            return "cost.time_tiers 最多 32 条"
        defaults = 0
        for i, t in enumerate(tiers):
            if not isinstance(t, dict):
                return f"cost.time_tiers[{i}] 须为对象"
            isdef = bool(t.get("default"))
            if isdef:
                defaults += 1
                if t.get("start") or t.get("end"):
                    return f"cost.time_tiers[{i}] 兜底时段（default:true）不得同时设 start/end"
            else:
                st, en = t.get("start"), t.get("end")
                if not (isinstance(st, str) and _COST_HHMM_RE.match(st)
                        and isinstance(en, str) and _COST_HHMM_RE.match(en)):
                    return f"cost.time_tiers[{i}] 须有 start/end（HH:MM）或标记 default:true"
                if st == en:
                    return f"cost.time_tiers[{i}] start 与 end 不得相同"
            days = t.get("days")
            if days is not None:
                if (not isinstance(days, list)
                        or any(not isinstance(d, int) or isinstance(d, bool) or d < 0 or d > 6 for d in days)):
                    return f"cost.time_tiers[{i}].days 须为 0-6 数组（0=周一）"
            if "multiplier" in t:
                if not _cost_num_ok(t["multiplier"]) or float(t["multiplier"]) <= 0:
                    return f"cost.time_tiers[{i}].multiplier 须为正数"
            prices = t.get("prices")
            if prices is not None:
                if not isinstance(prices, dict):
                    return f"cost.time_tiers[{i}].prices 须为对象"
                for pk, pv in prices.items():
                    if not _cost_num_ok(pv):
                        return f"cost.time_tiers[{i}].prices.{pk} 须为非负有限数"
        if defaults > 1:
            return "cost.time_tiers 最多一个 default:true 兜底时段"
    return None


def _validate_model_op(core: str, name: str, cfg: dict, *, is_image: bool):
    """add/update/remove × model/image-model 的公共入参校验（两端点共用）。"""
    if "/" in name or not name:
        return JSONResponse({"error": "name 必填且不可含 /"}, status_code=400)
    if core in ("add", "update") and (not isinstance(cfg, dict) or not cfg):
        return JSONResponse({"error": "cfg 须为非空对象"}, status_code=400)
    if core in ("add", "update"):
        kp_err = _cfg_key_path_error(cfg)
        if kp_err is not None:
            return JSONResponse({"error": kp_err}, status_code=400)
        cerr = _validate_cost_cfg(cfg.get("cost"))
        if cerr is not None:
            return JSONResponse({"error": cerr}, status_code=400)
        dn = cfg.get("display_name")
        if dn is not None and (not isinstance(dn, str) or len(dn) > 200):
            return JSONResponse({"error": "display_name 须为字符串（≤200 字符）"}, status_code=400)
    backend_kind = str(cfg.get("backend") or "").strip().lower()
    if core in ("add", "update") and backend_kind in ("online", "auto") and not is_image:
        err = _validate_online_cfg(cfg, is_image=False)
        if err is not None:
            return err
    if core in ("add", "update") and is_image and str(cfg.get("base_url") or "").strip():
        err = _validate_online_cfg(cfg, is_image=True)
        if err is not None:
            return err
    if core in ("add", "update") and backend_kind in ("router", "auto") and not is_image:
        err = _validate_router_cfg(cfg)
        if err is not None:
            return err
    if core in ("add", "update"):
        err = _validate_reserved_fields(cfg, name)
        if err is not None:
            return JSONResponse({"error": err}, status_code=400)
        # 数字字段范围：负数/NaN/Inf 不得入 registry（前端 min 可绕过，后端必须兜底）
        import math as _math
        for key in ("ctx", "max_output", "rpm", "tpm", "concurrency"):
            if key in cfg and cfg[key] not in (None, ""):
                try:
                    val = float(cfg[key])
                except (TypeError, ValueError):
                    return JSONResponse({"error": f"{key} 须为数字"}, status_code=400)
                if not _math.isfinite(val) or val < 0:
                    return JSONResponse({"error": f"{key} 须为非负有限数"}, status_code=400)
    return None


async def _registry_model_write(core: str, name: str, cfg: dict, *, is_image: bool) -> Any:
    """模型写操作唯一实现：旧 /api/ui/registry 与 /api/ui/providers 共用（t5）。

    非 image 模型在 v2 下走 Registry.add_model/update_model/remove_model
    （归入/离开 provider），v1 下等价于直接改活 models dict；image_models 恒走顶层
    （保留 t3 语义，不进 providers）。写盘统一 Registry.save()（自动备份）。
    """
    if is_image:
        table = REG.setdefault("image_models", {})
        if core == "add" and name in table:
            return JSONResponse({"error": f"{name} 已存在于 image_models"}, status_code=409)
        if core in ("update", "remove") and name not in table:
            return JSONResponse({"error": f"{name} 不在 image_models"}, status_code=404)
        if core == "remove":
            del table[name]
        else:
            table[name] = cfg
        try:
            backup = _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
        return {"ok": True, "op": f"{core}-image-model", "name": name,
                "section": "image_models", "backup": backup}
    if core == "remove" and name == REG.get("default"):
        return JSONResponse({"error": "不能删除默认模型（先 pin-default 换一个）"}, status_code=409)
    if core == "update" and REG.has_providers:
        # FROZEN 字段（连接目标/代理/方言）不可经模型级覆盖改写——否则一个模型
        # 就能改写整组 provider 的连接语义；父级 provider update（op=update）是唯一合法路径。
        exists = True
        try:
            old_cfg = REG.resolve_model(name)
        except (KeyError, _RegistryMissing):
            old_cfg, exists = {}, False
        if exists:
            frozen_changes = sorted(k for k in _FROZEN_FIELDS
                                    if k in cfg and cfg.get(k) is not None
                                    and cfg.get(k) != old_cfg.get(k))
            if frozen_changes:
                return JSONResponse({
                    "error": (f"FROZEN 字段 {frozen_changes} 不可经模型级覆盖修改"
                              f"（须走父级 provider update：op=update，name=provider id）"),
                }, status_code=400)
    try:
        if core == "add":
            REG.add_model(name, cfg)
        elif core == "update":
            REG.update_model(name, cfg)
        else:
            REG.remove_model(name)
    except _RegistryConflict as exc:
        return JSONResponse({"error": f"{exc} 已存在"}, status_code=409)
    except _RegistryMissing as exc:
        return JSONResponse({"error": f"{exc} 不在 models"}, status_code=404)
    try:
        backup = _registry_save()
    except OSError as exc:
        return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
    old = BACKENDS.get(name)
    if core == "remove":
        MODELS.pop(name, None)
        BACKENDS.pop(name, None)
        if old is not None:
            await asyncio.to_thread(_stop_backend_process, old)
    else:
        resolved = REG.resolve_model(name)
        MODELS[name] = resolved
        BACKENDS[name] = Backend(name, resolved)
        if old is not None:
            await asyncio.to_thread(_stop_backend_process, old)
    return {"ok": True, "op": f"{core}-model", "name": name,
            "section": "models", "backup": backup}


@app.post("/api/ui/registry")
async def ui_registry_edit(request: Request):
    """registry 热编辑：add/update/remove × (model|image-model)，写盘(带备份)并热应用到 MODELS/BACKENDS。

    在线后端无进程，直接换 Backend 对象；本地后端改动时先 terminate 旧进程（惰性重启）。
    """
    body = await request.json()
    op = str(body.get("op", "")).strip()
    name = str(body.get("name", "")).strip()
    cfg = body.get("cfg") or {}
    if op == "set-tool-mode":
        mode = str(body.get("mode") or "").strip()
        if mode not in MODALITY_TOOL_MODES:
            return JSONResponse(
                {"error": "mode 须为 inject|passthrough|none"}, status_code=400
            )
        REG["tool_mode"] = mode
        try:
            backup = _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
        return {"ok": True, "op": op, "tool_mode": mode, "backup": backup}
    if op in ("add-online-group", "remove-online-group", "rename-group", "clone-group", "save-template", "remove-template"):
        return await _registry_meta_op(op, name, body)
    is_image = op.endswith("-image-model")
    core = op[: -len("-image-model")] if is_image else (op[: -len("-model")] if op.endswith("-model") else op)
    if core not in ("add", "update", "remove"):
        return JSONResponse({"error": f"unknown op {op!r}"}, status_code=400)
    err = _validate_model_op(core, name, cfg, is_image=is_image)
    if err is not None:
        return err
    return await _registry_model_write(core, name, cfg, is_image=is_image)


def _provider_health(children: list[str]) -> dict[str, Any] | None:
    """provider 健康聚合：只取已在线探测/流量缓冲（METRICS），无数据 → None。"""
    roll = _online_rollup()
    rows = [roll[n] for n in children if n in roll]
    if not rows:
        return None
    calls = sum(int(r["calls"]) for r in rows)
    errors = sum(int(r["errors"]) for r in rows)
    return {
        "calls": calls,
        "errors": errors,
        "rate_limits": sum(int(r["rate_limits"]) for r in rows),
        "last_ts": max(float(r["last_ts"]) for r in rows),
        "last_status": max(rows, key=lambda r: r["last_ts"])["last_status"],
        "ok": errors == 0,
    }


#: 内置提供者（不落盘：恒为 builtin=True，不可删除，可禁用）。
_BUILTIN_PROVIDERS = {
    "token-sensenova-cn",
    "apihub-agnes-ai-com",
    "generativelanguage-googleapis-com",
    "api-agnes-ai-cn",
}


def _provider_groups() -> list[dict[str, str]]:
    """provider_groups 规范化视图（缺省/非法 → []）。"""
    raw = REG.data.get("provider_groups") if isinstance(getattr(REG, "data", None), dict) else None
    if not isinstance(raw, list):
        return []
    out: list[dict[str, str]] = []
    for g in raw:
        if isinstance(g, dict) and g.get("id"):
            out.append({"id": str(g.get("id")), "name": str(g.get("name") or g.get("id"))})
    return out


def _disabled_model_error(name: Any) -> str | None:
    """模型是否属于被禁用的 provider（用户可见的明确 404 文案；不是 500）。"""
    mid = str(name or "").strip()
    if not mid:
        return None
    data = getattr(REG, "data", None)
    if not isinstance(data, dict):
        return None
    provs = data.get("providers")
    if not isinstance(provs, dict):
        return None
    for pid, pv in provs.items():
        if not isinstance(pv, dict) or bool(pv.get("enabled", True)):
            continue
        children = pv.get("models") or {}
        if mid in children or any(str(k).lower() == mid.lower() for k in children):
            return f"模型 {mid} 所属提供者 {pid} 已禁用（请先在提供者设置中启用）"
    return None


def _keys_provider_label(pid: str, pv: dict[str, Any]) -> str:
    return str(pv.get("provider_display_name") or pv.get("display_name") or pid)


def _keys_view() -> dict:
    """API 钥匙清单：provider × 帐号 × 钥匙文件（只显示路径与存在性，绝不回显 key）。"""
    providers_raw = (REG.data.get("providers") or {}) if isinstance(getattr(REG, "data", None), dict) else {}
    keys = []
    providers = []
    for pid, pv in sorted(providers_raw.items()):
        label = _keys_provider_label(pid, pv)
        grp = str(pv.get("provider_group") or "")
        enabled = bool(pv.get("enabled", True))
        builtin = pid in _BUILTIN_PROVIDERS
        providers.append({
            "id": pid, "label": label, "group": grp,
            "enabled": enabled, "builtin": builtin,
        })
        accounts = pv.get("accounts") or (
            [{"name": "主", "key_path": pv.get("key_path")}] if pv.get("key_path") else []
        )
        for acc in accounts:
            kp = (acc or {}).get("key_path") or pv.get("key_path")
            keys.append({
                "provider": pid,
                "account": (acc or {}).get("name") or "主",
                "key_path": kp or "",
                "exists": bool(kp and os.path.exists(os.path.expanduser(kp))),
                "models": len(pv.get("models") or {}),
                "provider_label": label,
                "provider_group": grp,
                "provider_enabled": enabled,
                "provider_builtin": builtin,
            })
    return {"keys": keys, "providers": providers, "groups": _provider_groups()}


@app.get("/api/ui/keys")
async def ui_keys():
    return _keys_view()


_UPSTREAM_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}$")


def _merge_upstream_models(pid: str, items: list[dict[str, Any]]) -> list[str]:
    """把上游 /models 里尚未注册的文本模型并入该 provider（幂等，不覆盖已有）。

    模板取自该 provider 下已注册的第一个模型（继承连接/重试/蓝图语义），
    只保留通用字段；context_length 以���游为准。返回新增的模型 id 列表。
    """
    pv = (REG.data.get("providers") or {}).get(pid) or {}
    children = pv.get("models") or {}
    template = next(iter(children.values()), None)
    added: list[str] = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        mid = str(it.get("id") or "").strip()
        if not mid or mid in REG.models() or ".." in mid or not _UPSTREAM_MODEL_ID_RE.fullmatch(mid):
            continue
        outs = [str(x) for x in (it.get("output_modalities") or ["text"])]
        if "text" not in outs:
            continue
        cfg = deepcopy(template) if isinstance(template, dict) else {
            "backend": "online",
            "provider": pv.get("provider") or pid,
            "kind": "text",
        }
        ctx = it.get("context_length") or cfg.get("ctx") or 131072
        cfg.update({"upstream_model": mid, "ctx": int(ctx), "kind": "text"})
        for stale in (
            "canonical_model_id", "note", "ctx_source", "cost", "max_output",
            "reasoning", "tool_call", "attachment", "modalities", "upstream_model",
        ):
            cfg.pop(stale, None)
        cfg["upstream_model"] = mid
        try:
            REG.add_model(mid, cfg)
        except Exception:  # noqa: BLE001 - 冲突/临时错误不应中断整批
            continue
        added.append(mid)
    return added


async def _sync_provider_models(pid: str) -> dict[str, Any]:
    """账号入池后自动同步：拉上游 /models 并补注册缺失的文本模型。失败静默。"""
    try:
        pv = (REG.data.get("providers") or {}).get(pid) or {}
        base = str(pv.get("base_url") or "").rstrip("/")
        if base and not _public_url_allowed(base):
            return {"ok": False, "added": [], "error": "base_url 不允许（私网/回环/元数据地址）"}
        keys: list[str] = []
        for acc in pv.get("accounts") or []:
            if isinstance(acc, dict):
                keys.extend(_load_api_keys(acc.get("key_path")))
        if not keys:
            keys = _load_api_keys(pv.get("key_path"))
        if not base or not keys:
            return {"ok": False, "added": []}
        resp = None
        for key in keys[:3]:
            async with httpx.AsyncClient(proxy=pv.get("proxy"), timeout=20) as c:
                r = await c.get(base + "/models", headers={"Authorization": f"Bearer {key}"})
            resp = r
            if r.status_code < 400:
                break
        if resp is None or resp.status_code >= 400:
            return {"ok": False, "added": []}
        items = (resp.json() or {}).get("data") or []
        added = _merge_upstream_models(pid, items)
        if added:
            _registry_save()
        return {"ok": True, "added": added}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "added": [], "error": str(exc)[:120]}


@app.post("/api/ui/keys")
async def ui_keys_op(request: Request):
    body = await request.json()
    op = body.get("op")
    body_base = str(body.get("base_url") or "").strip() if op in ("test", "sync-models") else ""
    if body_base and not _public_url_allowed(body_base):
        return JSONResponse({"error": "base_url 不允许（私网/回环/元数据地址）"}, status_code=400)
    if op == "test":
        pid = str(body.get("provider") or "")
        pv = REG.data.get("providers", {}).get(pid)
        if pv is None:
            return JSONResponse({"error": "provider 不存在"}, status_code=404)
        kp = str(body.get("key_path") or "")
        if not kp:
            for acc in pv.get("accounts") or []:
                if (acc or {}).get("name") == body.get("account"):
                    kp = acc.get("key_path") or ""
                    break
        kp = kp or pv.get("key_path") or ""
        kp_err = _key_path_error(kp)
        if kp_err is not None:
            return JSONResponse({"error": kp_err}, status_code=400)
        keys = _load_api_keys(kp) if kp else []
        if not keys:
            return JSONResponse({"error": "key 文件不存在或为空"}, status_code=400)
        base = (body_base or str(pv.get("base_url") or "")).rstrip("/")
        if not base or not _public_url_allowed(base):
            return JSONResponse({"error": "base_url 不允许（私网/回环/元数据地址）"}, status_code=400)
        try:
            async with httpx.AsyncClient(proxy=pv.get("proxy"), timeout=20) as c:
                r = await c.get(base + "/models", headers={"Authorization": f"Bearer {keys[0]}"})
            ok = r.status_code < 400
            n = 0
            if ok:
                try:
                    n = len((r.json().get("data") or []))
                except Exception:
                    n = 0
            return {"ok": ok, "status": r.status_code, "count": n}
        except Exception as e:
            return {"ok": False, "error": str(e)[:120]}
    pid = str(body.get("provider") or "")
    pv = REG.data.get("providers", {}).get(pid)
    if pv is None:
        return JSONResponse({"error": "provider 不存在"}, status_code=404)
    if op == "add-account":
        name = str(body.get("name") or "").strip()
        kp = str(body.get("key_path") or "").strip()
        if not name or not kp:
            return JSONResponse({"error": "name 与 key_path 必填"}, status_code=400)
        kp_err = _key_path_error(kp)
        if kp_err is not None:
            return JSONResponse({"error": kp_err}, status_code=400)
        accs = pv.setdefault("accounts", [])
        if any(a.get("name") == name for a in accs):
            return JSONResponse({"error": "帐号名重复"}, status_code=409)
        accs.append({"name": name, "key_path": kp})
    elif op == "sync-models":
        base = (body_base or str(pv.get("base_url") or "")).rstrip("/")
        if not base or not _public_url_allowed(base):
            return JSONResponse({"error": "base_url 不允许（私网/回环/元数据地址）"}, status_code=400)
        res = await _sync_provider_models(pid)
        return {"ok": True, "sync": res, "keys": _keys_view()["keys"]}
    elif op == "update-account":
        name = str(body.get("name") or "").strip()
        if not name:
            return JSONResponse({"error": "name 必填"}, status_code=400)
        accs = pv.get("accounts")
        if not accs and pv.get("key_path"):
            accs = [{"name": "主", "key_path": pv.get("key_path")}]
            pv["accounts"] = accs
        accs = pv.get("accounts") or []
        acc = next((a for a in accs if isinstance(a, dict) and a.get("name") == name), None)
        if acc is None:
            return JSONResponse({"error": f"帐号 {name} 不存在"}, status_code=404)
        new_name = str(body.get("new_name") or "").strip()
        kp = str(body.get("key_path") or "").strip()
        # 先校验再改内存，避免 400/409 后留下半更新状态
        if new_name and new_name != name:
            if any(isinstance(a, dict) and a.get("name") == new_name for a in accs):
                return JSONResponse({"error": "帐号名重复"}, status_code=409)
        if kp:
            kp_err = _key_path_error(kp)
            if kp_err is not None:
                return JSONResponse({"error": kp_err}, status_code=400)
        if new_name and new_name != name:
            acc["name"] = new_name
        if kp:
            acc["key_path"] = kp
        try:
            _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
        view = _keys_view()
        return {"ok": True, "keys": view["keys"], "providers": view["providers"]}
    elif op == "remove-account":
        name = str(body.get("name") or "").strip()
        accs = pv.get("accounts") or []
        if len(accs) <= 1:
            return JSONResponse({"error": "至少保留一个帐号"}, status_code=409)
        pv["accounts"] = [a for a in accs if a.get("name") != name]
    else:
        return JSONResponse({"error": "未知 op"}, status_code=400)
    _registry_save()
    sync = await _sync_provider_models(pid) if op == "add-account" else {"ok": False, "added": []}
    return {"ok": True, "sync": sync, "keys": _keys_view()["keys"]}


@app.get("/api/ui/providers")
async def ui_providers() -> dict[str, Any]:
    """providers 视图（t5）：每 provider 带解析后的子模型 + 覆盖字段名 + 健康聚合。"""
    view = REG.providers_view()
    for pid, provider in view.items():
        children = provider.get("models") or {}
        enriched: dict[str, Any] = {}
        for child in children:
            try:
                resolved = REG.resolve_model(child)
            except KeyError:
                resolved = dict(children[child] or {})
            resolved["overrides"] = sorted(REG.overrides(child))
            enriched[child] = resolved
        provider["models"] = enriched
        provider["health"] = _provider_health(list(enriched))
        provider["builtin"] = pid in _BUILTIN_PROVIDERS
        provider["enabled"] = bool(provider.get("enabled", True))
        provider["provider_group"] = str(provider.get("provider_group") or "")
    return {"providers": view, "count": len(view), "groups": _provider_groups()}


@app.get("/api/ui/gp/propose")
async def ui_gp_propose() -> dict[str, Any]:
    """GP 提议（t13）：按 canonical 聚合在线模型，纯读不写盘。"""
    groups = _gp.propose(REG)
    return {
        "groups": groups,
        "count": len(groups),
        "registry": "v2" if REG.has_providers else "v1",
    }


@app.post("/api/ui/gp/apply")
async def ui_gp_apply():
    """把当前提议落成 ``teams.<canonical>``（kind=gp/passthrough=false）。

    幂等：已一致的非 manual gp 组不写、不返回，故第二次 apply 的 applied 为空。
    skipped = 因 manual:true 或同 id 非 gp 组（用户自有）而未写的 canonical。
    """
    groups = _gp.propose(REG)
    skipped = sorted(c for c in groups if _gp.is_protected(REG, c))
    applied = _gp.apply_teams(REG, groups)
    if applied:
        try:
            _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
    return {"applied": applied, "skipped": skipped, "count": len(groups)}


@app.post("/api/ui/gp/refresh")
async def ui_gp_refresh():
    """重新提议：manual/非 gp 同 id 组跳过（只报不覆盖），其余新增或更新 members。"""
    result = _gp.refresh(REG)
    if result["added"] or result["updated"]:
        try:
            _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
    return result


# 团队编辑字段白名单（t15）：只改这些键；kind/members 结构由 gp 提议与
# 既有 op 管理，避免误改选择器分派依据。
_TEAM_EDIT_FIELDS = {
    "ctx_min": int, "ctx_pref": int, "ctx_range": list, "passthrough": bool,
    "retry": dict, "limits": dict, "weight": (int, float), "notes": str,
}


def _validate_team_cfg(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("cfg 须为对象")
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if key not in _TEAM_EDIT_FIELDS:
            raise ValueError(f"字段 {key} 不可编辑（白名单：{', '.join(sorted(_TEAM_EDIT_FIELDS))}）")
        expected = _TEAM_EDIT_FIELDS[key]
        if key in ("ctx_min", "ctx_pref"):
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f"{key} 须为有限数值")
            n = int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
            if n is None or n < 0:
                raise ValueError(f"{key} 须为非负整数")
            out[key] = n
        elif key == "ctx_range":
            if not isinstance(value, (list, tuple)) or len(value) != 2:
                raise ValueError("ctx_range 须为 [lo, hi] 两元素数组（hi=0 表示无上界）")
            pair = []
            for v in value:
                if isinstance(v, float) and not math.isfinite(v):
                    raise ValueError("ctx_range 元素须为有限数值")
                n = int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
                if n is None or n < 0:
                    raise ValueError("ctx_range 元素须为非负整数")
                pair.append(n)
            lo, hi = pair
            if hi and hi < lo:
                raise ValueError("ctx_range 上界须不小于下界（或为 0 表示无上界）")
            out[key] = [lo, hi]
        elif key == "passthrough":
            if not isinstance(value, bool):
                raise ValueError("passthrough 须为布尔")
            out[key] = value
        elif key == "weight":
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError("weight 须为有限数值")
            f = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
            if f is None or not math.isfinite(f) or f <= 0:
                raise ValueError("weight 须为正数")
            out[key] = f
        elif key in ("retry", "limits"):
            if not isinstance(value, dict):
                raise ValueError(f"{key} 须为对象")
            out[key] = dict(value)
        else:  # notes
            out[key] = str(value)
    if not out:
        raise ValueError("cfg 无可写字段")
    return out


@app.get("/api/ui/teams")
async def ui_teams_view() -> dict[str, Any]:
    """团组视图（t15）：全部团队 + 探活冷却（TEAM_HEALTH 未完成项）。"""
    now = time.monotonic()
    cooling = {m: round(d - now, 1) for m, d in TEAM_HEALTH.items() if d > now}
    data = getattr(REG, "data", None) or (REG if isinstance(REG, dict) else {})
    raw_teams = data.get("teams") or {}
    teams = _teams.list_teams(REG)
    # 标签团组（kind=tag）只是模型归类词表，不在团组页渲染
    if isinstance(teams, dict):
        teams = {k: v for k, v in teams.items() if not (isinstance(v, dict) and v.get("kind") == "tag")}
    else:
        teams = [t for t in teams if not (isinstance(t, dict) and t.get("kind") == "tag")]
    if isinstance(teams, dict):
        for tid, team in teams.items():
            if isinstance(team, dict):
                ent = raw_teams.get(tid) or {}
                team["blueprint"] = ent.get("blueprint") or "" if isinstance(ent, dict) else ""
                team["rule_sources"] = _team_rule_sources(data, ent if isinstance(ent, dict) else {})
    else:
        for team in teams:
            if isinstance(team, dict):
                ent = raw_teams.get(team.get("id") or "") or {}
                team["blueprint"] = ent.get("blueprint") or "" if isinstance(ent, dict) else ""
                team["rule_sources"] = _team_rule_sources(data, ent if isinstance(ent, dict) else {})
    return {
        "teams": teams,
        "cooling": cooling,
        "probe_cache": {k: v for k, v in ONLINE_PROBE.items()},
    }


RULE_PRESETS: dict[str, dict[str, Any]] = {
    "instant": {
        "label": "无限立即重试（0ms）",
        "hint": "429 / 5xx / timeout 由网关立刻重发，不限次数，忽略上游 Retry-After",
        "retry": {
            "max": -1,
            "ignore_retry_after": True,
            "no_cooldown": True,
            "on": {c: [{"kind": "retry", "wait_ms": 0}] for c in ("rate_limit", "server", "timeout")},
        },
    },
    "hedged": {
        "label": "对冲重试（并行 2 路 · 错峰 300ms）",
        "hint": "立即重试之上再加一层：每次重发并行两路，先成功者胜，其余取消",
        "retry": {
            "max": -1,
            "ignore_retry_after": True,
            "no_cooldown": True,
            "on": {c: [{"kind": "retry", "wait_ms": 0}] for c in ("rate_limit", "server", "timeout")},
            "hedge": {"n": 2, "delay_ms": 300},
        },
    },
    "accelerate": {
        "label": "加量提速（替补池：每 320ms 增派 · 最多 4 路）",
        "hint": "每 320ms 增派一个替补，最多 4 路并行；任一成功立即撤销其余；预算 120s / 120 波",
        "retry": {
            "max": -1,
            "ignore_retry_after": True,
            "no_cooldown": True,
            "on": {c: [{"kind": "retry", "wait_ms": 0}] for c in ("rate_limit", "server", "timeout")},
            "hedge": {
                "n": 4,
                "delay_ms": 320,
                "adaptive": False,
                "max_parallel": 4,
            },
            "budget": {"max_wall_s": 120, "max_waves": 120, "max_parallel": 4},
        },
    },
    "backoff": {
        "label": "指数退避（默认）",
        "hint": "1s → 2s → 4s，最多 3 次；采信上游 Retry-After",
        "retry": {"max": 3},
    },
    "off": {
        "label": "不重试（上游错误直接透传）",
        "hint": "禁用该提供者的网关侧重试",
        "retry": {"max": 0},
    },
}


def _preset_of(retry: Any) -> str:
    """识别 retry 配置最接近的预设名（无 hedge=instant，有 hedge=hedged）。"""
    if not isinstance(retry, dict) or not retry:
        return ""
    hedge = retry.get("hedge") or {}
    if isinstance(hedge, dict) and hedge.get("adaptive"):
        return "accelerate"
    if retry.get("hedge"):
        return "hedged"
    if int(retry.get("max", 0) or 0) < 0:
        return "instant"
    if int(retry.get("max", 0) or 0) == 0:
        return "off"
    return "backoff"


def _validate_retry_payload(retry: Any) -> tuple[dict[str, Any] | None, str]:
    """校验 retry 结构；返回 (规范化值, 错误)。"""
    if retry is None:
        return {}, ""
    if not isinstance(retry, dict):
        return None, "retry 必须是对象"
    out: dict[str, Any] = {}
    if "max" in retry:
        try:
            out["max"] = int(retry["max"])
        except (TypeError, ValueError):
            return None, "retry.max 必须是整数"
        if out["max"] < -1:
            return None, "retry.max 必须 >= -1（-1 表示不限）"
    for k in ("backoff_cap_ms", "cooldown_cap_s"):
        if k in retry:
            try:
                out[k] = int(retry[k])
            except (TypeError, ValueError):
                return None, f"retry.{k} 必须是整数"
            if out[k] < 0:
                return None, f"retry.{k} 必须 >= 0"
    if "ignore_retry_after" in retry:
        out["ignore_retry_after"] = bool(retry["ignore_retry_after"])
    if "no_cooldown" in retry:
        out["no_cooldown"] = bool(retry["no_cooldown"])
    hedge = retry.get("hedge")
    if hedge is not None:
        if not isinstance(hedge, dict):
            return None, "retry.hedge 必须是对象"
        try:
            n = int(hedge.get("n", 0) or 0)
            d = int(hedge.get("delay_ms", 0) or 0)
        except (TypeError, ValueError):
            return None, "retry.hedge.n / delay_ms 必须是整数"
        if n < 2 or n > 4:
            return None, "retry.hedge.n 必须在 2..4"
        if d < 0:
            return None, "retry.hedge.delay_ms 必须 >= 0"
        clean_hedge: dict[str, Any] = {"n": n, "delay_ms": d}
        for key in ("min_delay_ms", "max_delay_ms", "max_parallel", "escalate_after"):
            if key in hedge:
                try:
                    clean_hedge[key] = int(hedge[key])
                except (TypeError, ValueError):
                    return None, f"retry.hedge.{key} 必须是整数"
                if clean_hedge[key] < 0:
                    return None, f"retry.hedge.{key} 必须 >= 0"
        if "adaptive" in hedge:
            clean_hedge["adaptive"] = bool(hedge["adaptive"])
        out["hedge"] = clean_hedge
    budget = retry.get("budget")
    if budget is not None:
        if not isinstance(budget, dict):
            return None, "retry.budget 必须是对象"
        clean_budget: dict[str, int] = {}
        for key in ("max_wall_s", "max_waves", "max_parallel"):
            if key in budget:
                try:
                    clean_budget[key] = int(budget[key])
                except (TypeError, ValueError):
                    return None, f"retry.budget.{key} 必须是整数"
                if clean_budget[key] < 0:
                    return None, f"retry.budget.{key} 必须 >= 0"
        out["budget"] = clean_budget
    on = retry.get("on")
    if on is not None:
        if not isinstance(on, dict):
            return None, "retry.on 必须是对象"
        clean: dict[str, Any] = {}
        for cls, acts in on.items():
            if cls not in _policy_mod.DEFAULT_POLICY:
                return None, f"未知错误类: {cls}"
            if not isinstance(acts, list) or not all(isinstance(a, dict) for a in acts):
                return None, f"retry.on.{cls} 必须是动作数组"
            for act in acts:
                kind = act.get("kind")
                if kind not in ("retry", "next_provider", "stop", "strip_and_retry", "blacklist_model", "notify"):
                    return None, f"retry.on.{cls} 含未知动作: {kind}"
                if kind == "retry" and act.get("wait_ms") is not None:
                    try:
                        act["wait_ms"] = int(act["wait_ms"])
                    except (TypeError, ValueError):
                        return None, "wait_ms 必须是整数"
            clean[cls] = acts
        out["on"] = clean
    return out, ""


def _validate_limits_payload(limits: Any) -> tuple[dict[str, Any] | None, str]:
    if limits is None:
        return {}, ""
    if not isinstance(limits, dict):
        return None, "limits 必须是对象"
    out: dict[str, Any] = {}
    for k in ("rpm", "tpm", "concurrency"):
        if k in limits:
            try:
                out[k] = int(limits[k])
            except (TypeError, ValueError):
                return None, f"limits.{k} 必须是整数"
            if out[k] < 0:
                return None, f"limits.{k} 必须 >= 0"
    return out, ""


# ---------------------------------------------------------------- 蓝图（blueprints）

BUILTIN_BLUEPRINTS: dict[str, dict[str, Any]] = {
    "instant": {
        "label": "立即重试",
        "hint": "429/5xx/timeout 立即重发，不限次数",
        "retry": RULE_PRESETS["instant"]["retry"],
    },
    "accelerate": {
        "label": "加量提速",
        "hint": "每 320ms 增派替补，最多 4 路 · 预算 120s",
        "retry": RULE_PRESETS["accelerate"]["retry"],
    },
    "hedged": {
        "label": "固定对冲",
        "hint": "并行 2 路错峰 300ms，先成功者胜",
        "retry": RULE_PRESETS["hedged"]["retry"],
    },
    "backoff": {
        "label": "指数退避",
        "hint": "1s→2s→4s，最多 3 次，采信 Retry-After",
        "retry": RULE_PRESETS["backoff"]["retry"],
    },
    "cost-saver": {
        "label": "省额度",
        "hint": "不重试；rpm 60 / 并发 2",
        "retry": {"max": 0},
        "limits": {"rpm": 60, "concurrency": 2},
    },
    "strict": {
        "label": "严格串行",
        "hint": "不重试不并发，错误原样返回",
        "retry": {"max": 0},
        "limits": {"concurrency": 1},
    },
}


def _blueprint_store() -> dict[str, Any]:
    """registry.blueprints（用户自定义）；容器缺失时就地补一个空 dict（不落盘）。"""
    data = getattr(REG, "data", None)
    if not isinstance(data, dict):
        return {}
    bp = data.get("blueprints")
    if not isinstance(bp, dict):
        bp = {}
        data["blueprints"] = bp
    return bp


def _blueprint_view(bid: str, spec: dict[str, Any], builtin: bool) -> dict[str, Any]:
    rng = spec.get("ctx_range")
    return {
        "id": bid,
        "label": spec.get("label") or bid,
        "hint": spec.get("hint") or "",
        "builtin": builtin,
        "retry": spec.get("retry") or {},
        "limits": spec.get("limits") or {},
        "notify": spec.get("notify") or {},
        "ctx_range": rng if isinstance(rng, list) and len(rng) == 2 else [0, 0],
        "preset": _preset_of(spec.get("retry") or {}),
        "graph": spec.get("graph") or None,
    }


def _validate_blueprint_spec(raw: Any) -> tuple[dict[str, Any] | None, str]:
    if not isinstance(raw, dict):
        return None, "spec 必须是对象"
    out: dict[str, Any] = {}
    graph_raw = raw.get("graph")
    if graph_raw is not None:
        clean_graph, gerr = _bluegraph.validate_graph(graph_raw)
        if gerr or clean_graph is None:
            return None, f"graph: {gerr or '结构非法'}"
        compiled, cerr = _bluegraph.compile_graph(clean_graph)
        if cerr or compiled is None:
            return None, f"graph: {cerr or '编译失败'}"
        out["graph"] = clean_graph
        out["retry"] = compiled["retry"]
        # 文本模式可显式给出 limits/notify（手改生效）；缺省时才用 graph 编译产物。
        # 蓝图/积木模式不传这两项 → 仍以 graph 编译为单一真源。
        if "limits" in raw and isinstance(raw["limits"], dict):
            lim, lerr = _validate_limits_payload(raw["limits"])
            if lerr:
                return None, f"limits: {lerr}"
            out["limits"] = lim or {}
        else:
            out["limits"] = compiled["limits"]
        if "notify" in raw and isinstance(raw["notify"], dict):
            out["notify"] = raw["notify"]
        elif compiled.get("notify"):
            out["notify"] = compiled["notify"]
        rng = raw.get("ctx_range")
        if rng is not None:
            if not isinstance(rng, (list, tuple)) or len(rng) != 2:
                return None, "ctx_range 须为 [lo, hi]"
            try:
                lo, hi = int(rng[0]), int(rng[1])
            except (TypeError, ValueError):
                return None, "ctx_range 元素必须是整数"
            if lo < 0 or hi < 0 or (hi and hi < lo):
                return None, "ctx_range 须非负且 hi >= lo（或 hi=0）"
            out["ctx_range"] = [lo, hi]
        return out, ""
    retry, err = _validate_retry_payload(raw.get("retry"))
    if err:
        return None, f"retry: {err}"
    out["retry"] = retry or {}
    limits, err = _validate_limits_payload(raw.get("limits"))
    if err:
        return None, f"limits: {err}"
    out["limits"] = limits or {}
    notify = raw.get("notify")
    if notify is not None:
        if not isinstance(notify, dict):
            return None, "notify 必须是对象"
        clean_notify: dict[str, Any] = {}
        events = notify.get("events")
        if events is not None:
            if not isinstance(events, list) or not all(isinstance(e, str) for e in events):
                return None, "notify.events 必须是字符串数组"
            clean_notify["events"] = [str(e) for e in events]
        hook = notify.get("webhook")
        if hook is not None:
            if not isinstance(hook, str):
                return None, "notify.webhook 必须是字符串"
            clean_notify["webhook"] = hook.strip()
        out["notify"] = clean_notify
    rng = raw.get("ctx_range")
    if rng is not None:
        if not isinstance(rng, (list, tuple)) or len(rng) != 2:
            return None, "ctx_range 须为 [lo, hi]"
        try:
            lo, hi = int(rng[0]), int(rng[1])
        except (TypeError, ValueError):
            return None, "ctx_range 元素必须是整数"
        if lo < 0 or hi < 0 or (hi and hi < lo):
            return None, "ctx_range 须非负且 hi >= lo（或 hi=0）"
        out["ctx_range"] = [lo, hi]
    return out, ""


def _slug(text: str) -> str:
    keep = [c.lower() if c.isalnum() else "-" for c in str(text or "")]
    slug = "".join(keep).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug[:48] or "blueprint"


def _blueprint_bindings(data: dict[str, Any]) -> dict[str, list[dict[str, str]]]:
    """蓝图 -> 应用目标（显式标记优先：provider.blueprint / team.blueprint）。

    只用显式标记，避免把「形状恰好相同」的提供者误报成用过该蓝图。
    """
    # 形状推断：preset 唯一映射到某个内置蓝图时也算绑定（off 同时对应 cost-saver / strict，歧义不推）
    preset_owner: dict[str, str] = {}
    dup: set[str] = set()
    for bid, spec in BUILTIN_BLUEPRINTS.items():
        preset = _preset_of(spec.get("retry") or {})
        if not preset:
            continue
        if preset in preset_owner:
            dup.add(preset)
        preset_owner[preset] = bid
    for preset in dup:
        preset_owner.pop(preset, None)

    out: dict[str, list[dict[str, str]]] = {}
    for kind, bucket in (("provider", data.get("providers") or {}), ("team", data.get("teams") or {})):
        for tid, ent in (bucket or {}).items():
            if not isinstance(ent, dict):
                continue
            bid = ent.get("blueprint")
            if not (isinstance(bid, str) and bid):
                if not isinstance(ent.get("retry"), dict) or not ent.get("retry"):
                    continue
                bid = preset_owner.get(_preset_of(ent.get("retry"))) or ""
            if bid:
                out.setdefault(bid, []).append({"kind": kind, "id": tid})
    return out


@app.get("/api/ui/blueprints")
async def ui_blueprints_view() -> dict[str, Any]:
    """蓝图视图：内置 + 用户自定义（用户可用同名 id 覆盖内置的展示，但不可删除内置）。"""
    user = _blueprint_store()
    items: list[dict[str, Any]] = []
    for bid, spec in BUILTIN_BLUEPRINTS.items():
        items.append(_blueprint_view(bid, spec, True))
    for bid, spec in user.items():
        if bid in BUILTIN_BLUEPRINTS or not isinstance(spec, dict):
            continue
        items.append(_blueprint_view(bid, spec, False))
    data = getattr(REG, "data", None) or (REG if isinstance(REG, dict) else {})
    bindings = _blueprint_bindings(data)
    for item in items:
        item["applied_to"] = bindings.get(item["id"], [])
    return {
        "blueprints": items,
        "presets": {k: {"label": v["label"], "hint": v["hint"]} for k, v in RULE_PRESETS.items()},
        "preset_graphs": {k: _bluegraph.preset_graph(k) for k in RULE_PRESETS},
    }


# ---------------------------------------------------------------- 配置编辑器辅助（三模式共享契约）
@app.get("/api/ui/config/schema")
async def ui_config_schema() -> dict[str, Any]:
    """编辑器 schema：字段元数据 + 错误类/动作/节点枚举 + 预设名。"""
    return _config_api.schema_view()


@app.get("/api/ui/config/handbook")
async def ui_config_handbook(key: str = "") -> dict[str, Any]:
    """字段手册（hover 提示）：点分路径如 retry.hedge.n。"""
    return _config_api.handbook(key)


@app.post("/api/ui/config/complete")
async def ui_config_complete(request: Request) -> dict[str, Any]:
    """LSP 式补全：body {text, pos} → {items:[{label,kind,insert,doc}], prefix}。"""
    body = await request.json()
    text = str(body.get("text") or "")
    try:
        pos = int(body.get("pos") or 0)
    except (TypeError, ValueError):
        pos = 0
    return _config_api.complete(text, pos)


@app.post("/api/ui/config/lint")
async def ui_config_lint(request: Request) -> dict[str, Any]:
    """文本校验：body {text} → {ok, diagnostics:[{line,col,severity,message}]}。"""
    body = await request.json()
    try:
        return _config_api.lint(str(body.get("text") or ""))
    except RecursionError:
        # 深层嵌套图触发 bluegraph 递归 DFS；不应被全局 handler 误判为 503 backend_unavailable
        return JSONResponse(
            {"ok": False, "diagnostics": [{"line": 1, "col": 1, "severity": "error",
                                            "message": "配置嵌套过深（超过递归上限），请减少图的层级或节点数"}]},
            status_code=400,
        )


@app.post("/api/ui/blueprints")
async def ui_blueprints_edit(request: Request) -> Any:
    """蓝图写入：save / delete / apply-provider / apply-team / validate。"""
    body = await request.json()
    op = str(body.get("op") or "")
    store = _blueprint_store()

    if op == "validate":
        spec, err = _validate_blueprint_spec(body.get("spec"))
        if err:
            return JSONResponse({"ok": False, "error": err}, status_code=400)
        return {"ok": True, "spec": spec}

    if op == "save":
        name = str(body.get("name") or "").strip()
        bid = _slug(body.get("id") or name)
        if not name:
            return JSONResponse({"ok": False, "error": "蓝图需要名称"}, status_code=400)
        if bid in BUILTIN_BLUEPRINTS:
            return JSONResponse(
                {"ok": False, "error": f"{bid} 是内置蓝图；请用新 id 另存（例如 {bid}-copy）"},
                status_code=400,
            )
        spec, err = _validate_blueprint_spec(body.get("spec"))
        if err:
            return JSONResponse({"ok": False, "error": err}, status_code=400)
        record = {
            "label": name,
            "hint": str(body.get("hint") or "").strip(),
            "retry": spec["retry"],
            "limits": spec["limits"],
            "notify": spec.get("notify") or {},
            "ctx_range": spec.get("ctx_range") or [0, 0],
            "graph": spec.get("graph") or None,
            "updated_at": iso_now(),
        }
        store[bid] = record
        backup = _registry_save()
        return {"ok": True, "op": op, "id": bid, "backup": backup, "blueprint": _blueprint_view(bid, record, False)}

    if op == "delete":
        bid = str(body.get("id") or "")
        if bid in BUILTIN_BLUEPRINTS:
            return JSONResponse({"ok": False, "error": "内置蓝图不可删除"}, status_code=400)
        if bid not in store:
            return JSONResponse({"ok": False, "error": f"蓝图 {bid} 不存在"}, status_code=404)
        del store[bid]
        backup = _registry_save()
        return {"ok": True, "op": op, "id": bid, "backup": backup}

    if op in ("apply-provider", "apply-team"):
        bp_id = str(body.get("blueprint") or "")
        spec = store.get(bp_id) or BUILTIN_BLUEPRINTS.get(bp_id)
        if not isinstance(spec, dict):
            return JSONResponse({"ok": False, "error": f"蓝图 {bp_id} 不存在"}, status_code=404)
        target = str(body.get("name") or "")
        data = REG.data if isinstance(getattr(REG, "data", None), dict) else {}
        if op == "apply-provider":
            providers = data.get("providers") or {}
            provider = providers.get(target)
            if not isinstance(provider, dict):
                return JSONResponse({"ok": False, "error": f"提供者 {target} 不存在"}, status_code=404)
            for key in ("retry", "limits", "notify"):
                if spec.get(key):
                    provider[key] = json.loads(json.dumps(spec[key]))
                else:
                    provider.pop(key, None)
            # 子级同名覆盖会压过提供者层：连镜像一起清掉（save 的 re-split 会从镜像重建覆盖）
            mirror = (REG.data.get("models") if isinstance(getattr(REG, "data", None), dict) else None) or {}
            for child_name, child in (provider.get("models") or {}).items():
                if isinstance(child, dict):
                    for key in ("retry", "limits", "notify"):
                        if key in spec:
                            child.pop(key, None)
                    m_child = mirror.get(child_name)
                    if isinstance(m_child, dict):
                        for key in ("retry", "limits", "notify"):
                            if key in spec:
                                m_child.pop(key, None)
            provider["blueprint"] = bp_id
            applied_to = f"provider:{target}"
        else:
            teams = data.get("teams") or {}
            team = teams.get(target)
            if not isinstance(team, dict):
                return JSONResponse({"ok": False, "error": f"团组 {target} 不存在"}, status_code=404)
            for key in ("retry", "limits"):
                if spec.get(key):
                    team[key] = json.loads(json.dumps(spec[key]))
                else:
                    team.pop(key, None)
            if spec.get("ctx_range") and any(spec["ctx_range"]):
                team["ctx_range"] = list(spec["ctx_range"])
            team["blueprint"] = bp_id
            applied_to = f"team:{target}"
        backup = _registry_save()
        return {"ok": True, "op": op, "blueprint": bp_id, "applied_to": applied_to, "backup": backup}

    return JSONResponse({"ok": False, "error": f"未知 op: {op}"}, status_code=400)


@app.get("/api/ui/model-health")
async def ui_model_health():
    """死模型健康：连续失败 N 次（TTL 内）的模型会从 /v1/models 隐去。"""
    hidden = [n for n in MODELS if _model_hidden(n)]
    return {
        "ok": True,
        "hide_after": MODEL_HIDE_AFTER,
        "ttl_seconds": MODEL_HIDE_TTL_S,
        "classes": sorted(MODEL_HIDE_CLASSES),
        "hidden": hidden,
        "stats": {k: dict(v) for k, v in MODEL_HEALTH.items()},
        "total": len(MODELS),
        "visible": len(MODELS) - len(hidden),
    }


@app.post("/api/ui/model-health")
async def ui_model_health_edit(request: Request):
    """op=reset（model 省略则全清）。"""
    body = await request.json()
    op = str(body.get("op", "")).strip()
    if op != "reset":
        return JSONResponse({"error": "未知 op（只支持 reset）"}, status_code=400)
    model = body.get("model")
    if model:
        MODEL_HEALTH.pop(str(model), None)
    else:
        MODEL_HEALTH.clear()
    return {"ok": True, "op": op, "hidden": [n for n in MODELS if _model_hidden(n)]}


@app.get("/api/ui/rules")
async def ui_rules_view():
    """规则管理器总览：全局策略 + 每个提供者的 retry/limits/notify + 预设与识别结果。"""
    data = getattr(REG, "data", None) or (REG if isinstance(REG, dict) else {})
    providers = []
    for pid, prov in (data.get("providers") or {}).items():
        prov = prov or {}
        retry = prov.get("retry")
        providers.append(
            {
                "id": pid,
                "label": prov.get("label") or pid,
                "models_count": len(prov.get("models") or {}),
                "retry": retry if isinstance(retry, dict) else {},
                "limits": prov.get("limits") if isinstance(prov.get("limits"), dict) else {},
                "notify": prov.get("notify") if isinstance(prov.get("notify"), dict) else {},
                "preset": _preset_of(retry),
                "blueprint": prov.get("blueprint") or "",
                "sources": _rule_sources(prov),
                "child_overrides": {
                    f: sum(
                        1
                        for child in (prov.get("models") or {}).values()
                        if isinstance(child, dict) and isinstance(child.get(f), dict) and child.get(f)
                    )
                    for f in ("retry", "limits")
                },
            }
        )
    providers.sort(key=lambda x: x["id"])
    return {
        "ok": True,
        "global": data.get("policy_global") if isinstance(data.get("policy_global"), dict) else {},
        "defaults": {k: v for k, v in _policy_mod.DEFAULT_POLICY.items()},
        "providers": providers,
        "presets": {k: {"label": v["label"], "hint": v["hint"]} for k, v in RULE_PRESETS.items()},
        "client_note": (
            "规则只应在网关侧维护：opencode 的 sensenova provider 已指向本网关、"
            "agnes 仅保留直连图像/视频，聊天模型统一经 neko-olmr；"
            "客户端自带重试仅作最后兜底（改完 opencode.json 需重启 opencode 生效）。"
        ),
    }


@app.post("/api/ui/rules")
async def ui_rules_edit(request: Request):
    """规则管理器写入口：op=apply(预设) / set-provider(手工) / clear-provider。"""
    body = await request.json()
    op = str(body.get("op", "")).strip()
    pid = str(body.get("provider", "")).strip()
    data = getattr(REG, "data", None) or (REG if isinstance(REG, dict) else {})
    prov = (data.get("providers") or {}).get(pid)
    if not isinstance(prov, dict):
        return JSONResponse({"error": f"未知提供者: {pid or '(空)'}"}, status_code=404)
    if op == "apply":
        preset = str(body.get("preset", "")).strip()
        if preset not in RULE_PRESETS:
            return JSONResponse({"error": f"未知预设: {preset or '(空)'}"}, status_code=400)
        prov["retry"] = json.loads(json.dumps(RULE_PRESETS[preset]["retry"]))
    elif op == "set-provider":
        retry, err = _validate_retry_payload(body.get("retry"))
        if err:
            return JSONResponse({"error": err}, status_code=400)
        limits, lerr = _validate_limits_payload(body.get("limits"))
        if lerr:
            return JSONResponse({"error": lerr}, status_code=400)
        if body.get("retry") is None and body.get("limits") is None:
            return JSONResponse({"error": "retry 与 limits 至少给一项"}, status_code=400)
        if retry:
            prov["retry"] = retry
        elif "retry" in body and body.get("retry") is not None:
            prov["retry"] = {}
        if limits:
            prov["limits"] = limits
        elif "limits" in body and body.get("limits") is not None:
            prov["limits"] = {}
        prov.pop("blueprint", None)  # 手动改规则即脱离蓝图绑定
    elif op == "clear-provider":
        prov.pop("retry", None)
        prov.pop("limits", None)
        prov.pop("blueprint", None)
    else:
        return JSONResponse({"error": f"未知 op: {op or '(空)'}"}, status_code=400)
    # 清掉子级里残留的同名字段覆盖：否则 _resplit_v2 会把旧镜像值当成显式覆盖，
    # 由子级覆盖反向压过刚写的提供者默认值（规则改了不生效的根因）。
    for key in ("retry", "limits"):
        for child in (prov.get("models") or {}):
            ov = prov["models"].get(child)
            if isinstance(ov, dict):
                ov.pop(key, None)
        for _name, _cfg in (data.get("models") or {}).items():
            if isinstance(_cfg, dict) and key in _cfg:
                _cfg.pop(key, None)
    try:
        backup = _registry_save()
    except OSError as exc:
        return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
    # 运行中的 Backend 需要同步新规则（热生效，不必重启）
    try:
        resolved = REG.resolve_model(next(iter(prov.get("models") or {}), "")) if hasattr(REG, "resolve_model") else None
        for name in list(prov.get("models") or {}):
            ent = BACKENDS.get(name)
            if ent is not None and hasattr(REG, "resolve_model"):
                ent.cfg = REG.resolve_model(name)
    except Exception:
        pass
    return {"ok": True, "op": op, "provider": pid, "preset": _preset_of(prov.get("retry")), "backup": backup}


# ---------------------------------------------------------------------------
# 系统设置（WebUI「设置 → 系统与存储」热改；持久化到 registry.settings）
# ---------------------------------------------------------------------------
_SETTINGS_SPEC: list[dict[str, Any]] = [
    {"key": "metrics_max", "label": "指标原始行上限", "group": "system", "type": "int", "min": 200, "max": 50000, "step": 100, "unit": "条", "default": 4000, "desc": "超出后最旧批次压入分钟聚合，趋势不丢"},
    {"key": "metrics_flush_s", "label": "遥测落盘间隔", "group": "system", "type": "float", "min": 5, "max": 600, "step": 5, "unit": "秒", "default": 30},
    {"key": "session_ttl_s", "label": "会话活跃窗口", "group": "system", "type": "float", "min": 60, "max": 86400, "step": 60, "unit": "秒", "default": 1800},
    {"key": "team_probe_cooldown_s", "label": "探活失败冷却", "group": "system", "type": "float", "min": 30, "max": 3600, "step": 30, "unit": "秒", "default": 300},
    {"key": "model_hide_after", "label": "死模型隐藏阈值", "group": "system", "type": "int", "min": 0, "max": 50, "step": 1, "unit": "次失败", "default": 3},
    {"key": "model_hide_ttl_s", "label": "死模型隐藏时长", "group": "system", "type": "float", "min": 60, "max": 86400, "step": 60, "unit": "秒", "default": 600},
    {"key": "lan_access", "label": "开放到局域网", "group": "system", "type": "bool", "default": False, "desc": "开启后允许局域网设备访问本网关（需绑定 0.0.0.0，由 GATEWAY_BIND_HOST 控制）；关闭时仅本机回环可访问"},
    {"key": "idle_seconds", "label": "本地模型空闲卸载", "group": "local", "type": "float", "min": 30, "max": 7200, "step": 30, "unit": "秒", "default": 300},
    {"key": "t1_reserve_mib", "label": "T1 显存安全余量", "group": "local", "type": "int", "min": 128, "max": 2048, "step": 64, "unit": "MiB", "default": 384},
    {"key": "raw_keep_s", "label": "原始调用保留时长", "group": "telemetry", "type": "float", "min": 3600, "max": 7776000, "step": 3600, "unit": "秒", "default": 604800, "desc": "超时或超容时按整块删除"},
    {"key": "raw_max_mib", "label": "原始调用容量上限", "group": "telemetry", "type": "int", "min": 8, "max": 4096, "step": 8, "unit": "MiB", "default": 256},
    {"key": "rollup_keep_s", "label": "分钟聚合保留时长", "group": "telemetry", "type": "float", "min": 0, "max": 31536000, "step": 86400, "unit": "秒", "default": 2592000, "desc": "保留多久；0 = 永久保存（不自动删除，含容量上限不生效）"},
    {"key": "rollup_max_mib", "label": "分钟聚合容量上限", "group": "telemetry", "type": "int", "min": 8, "max": 2048, "step": 8, "unit": "MiB", "default": 64, "desc": "超容时按块整体删除；保留时长=0（永久）时忽略"},
    {"key": "rollup_split_s", "label": "聚合文件分割周期", "group": "telemetry", "type": "float", "min": 0, "max": 604800, "step": 3600, "unit": "秒", "default": 86400, "desc": "聚合历史按此时长切分文件（默认 86400=按天）；0 = 仅按块容量分块"},
    {"key": "rollup_xz_after_s", "label": "聚合文件压制期", "group": "telemetry", "type": "float", "min": 0, "max": 2592000, "step": 60, "unit": "秒", "default": 3600, "desc": "封存文件超过此时长后逐个用 xz -9 压制（.jsonl.xz，仍可查询）；0 = 关闭压制"},
    {"key": "telemetry_block_mib", "label": "遥测块大小", "group": "telemetry", "type": "int", "min": 1, "max": 64, "step": 1, "unit": "MiB", "default": 1, "desc": "每块写满即滚动新块"},
    # --- 计费与结算汇率（billing：只持久化，由 _billing_cfg 读取）---
    {"key": "billing_currency", "label": "结算货币", "group": "billing", "type": "select", "options": ["USD", "CNY", "EUR", "JPY", "HKD", "GBP"], "default": "USD"},
    {"key": "fx_source", "label": "汇率来源", "group": "billing", "type": "select", "options": ["custom", "upstream"], "default": "custom", "desc": "custom=自定义绑定（下方 fx_usd_* 手动汇率）；upstream=真实外部上游（open.er-api.com 实时，懒刷新；过期会后台刷新，取不到时回落自定义值）"},
    {"key": "billing_budget_monthly", "label": "月度预算（结算货币）", "group": "billing", "type": "float", "min": 0, "max": 1000000, "step": 1, "default": 0, "desc": "0=不限；按当前结算货币计，本月消费超过 80% 提示、超过 100% 标超支"},
    {"key": "fx_usd_cny", "label": "USD→CNY 汇率", "group": "billing", "type": "float", "min": 0.0001, "max": 100, "step": 0.0001, "default": 7.2, "desc": "1 USD 折合 X"},
    {"key": "fx_usd_eur", "label": "USD→EUR 汇率", "group": "billing", "type": "float", "min": 0.0001, "max": 100, "step": 0.0001, "default": 0.92, "desc": "1 USD 折合 X"},
    {"key": "fx_usd_jpy", "label": "USD→JPY 汇率", "group": "billing", "type": "float", "min": 0.0001, "max": 100, "step": 0.0001, "default": 150, "desc": "1 USD 折合 X"},
    {"key": "fx_usd_hkd", "label": "USD→HKD 汇率", "group": "billing", "type": "float", "min": 0.0001, "max": 100, "step": 0.0001, "default": 7.8, "desc": "1 USD 折合 X"},
    {"key": "fx_usd_gbp", "label": "USD→GBP 汇率", "group": "billing", "type": "float", "min": 0.0001, "max": 100, "step": 0.0001, "default": 0.79, "desc": "1 USD 折合 X"},
    # --- multi-tool 六模态（plan: multi-tools-settings-and-proxy-bypass D1/D2/P1）---
    # 枚举一律白名单（P1）；数值一律 min/max 夹紧；mt_* 键只持久化，由网关/MCP 读取。
    {"key": "img_mode", "label": "图像模式", "group": "mt_img", "type": "select", "options": ["compressed", "original"], "default": "compressed", "desc": "original=原图直传，受 img_original_max_mib 上限保护（P3）"},
    {"key": "img_format", "label": "图像格式", "group": "mt_img", "type": "select", "options": ["JPEG", "PNG", "WEBP"], "default": "WEBP"},
    {"key": "img_container", "label": "图像容器", "group": "mt_img", "type": "select", "options": ["auto", "jpeg", "png", "webp"], "default": "auto", "desc": "auto=跟随格式"},
    {"key": "img_encoder", "label": "图像编码器", "group": "mt_img", "type": "select", "options": ["auto", "ffmpeg", "pil"], "default": "auto"},
    {"key": "img_size_mode", "label": "体积控制方式", "group": "mt_img", "type": "select", "options": ["bitrate", "ratio"], "default": "ratio", "desc": "bitrate=目标码率；ratio=压制比（D2 二选一）"},
    {"key": "img_bitrate_kbps", "label": "图像目标码率", "group": "mt_img", "type": "int", "min": 16, "max": 8192, "step": 16, "unit": "kbps", "default": 512},
    {"key": "img_ratio_pct", "label": "图像压制比", "group": "mt_img", "type": "int", "min": 10, "max": 100, "step": 5, "unit": "%", "default": 70},
    {"key": "img_original_max_mib", "label": "原图体积上限", "group": "mt_img", "type": "int", "min": 4, "max": 64, "step": 1, "unit": "MiB", "default": 20, "desc": "超过即明确报错，不静默降级（P3）"},
    {"key": "img_max_side", "label": "图像最长边", "group": "mt_img", "type": "int", "min": 256, "max": 4096, "step": 64, "unit": "px", "default": 1568},
    {"key": "vid_frame_mode", "label": "视频抽帧方式", "group": "mt_video", "type": "select", "options": ["fps", "frames"], "default": "fps"},
    {"key": "vid_fps", "label": "抽帧帧率", "group": "mt_video", "type": "int", "min": 1, "max": 60, "step": 1, "unit": "fps", "default": 4},
    {"key": "vid_frames", "label": "抽帧总帧数", "group": "mt_video", "type": "int", "min": 1, "max": 256, "step": 8, "unit": "帧", "default": 24},
    {"key": "vid_container", "label": "视频容器", "group": "mt_video", "type": "select", "options": ["mp4", "webm", "mkv"], "default": "mp4"},
    {"key": "vid_encoder", "label": "视频编码器", "group": "mt_video", "type": "select", "options": ["h264", "h265", "vp9", "av1"], "default": "h264"},
    {"key": "vid_size_mode", "label": "体积控制方式", "group": "mt_video", "type": "select", "options": ["bitrate", "ratio"], "default": "ratio"},
    {"key": "vid_bitrate_kbps", "label": "视频目标码率", "group": "mt_video", "type": "int", "min": 128, "max": 20000, "step": 128, "unit": "kbps", "default": 2048},
    {"key": "vid_ratio_pct", "label": "视频压制比", "group": "mt_video", "type": "int", "min": 10, "max": 100, "step": 5, "unit": "%", "default": 70},
    {"key": "vid_source_max_mib", "label": "视频源体积上限", "group": "mt_video", "type": "int", "min": 16, "max": 4096, "step": 16, "unit": "MiB", "default": 256, "desc": "超限直接拒绝并提示（P7）"},
    {"key": "vid_process_timeout_s", "label": "视频处理超时", "group": "mt_video", "type": "int", "min": 10, "max": 3600, "step": 10, "unit": "秒", "default": 300, "desc": "防 MCP 卡死（P7）"},
    {"key": "gen_img_size", "label": "文生图尺寸", "group": "mt_gen", "type": "select", "options": ["512x512", "768x768", "1024x1024", "1024x1536", "1536x1024", "2048x2048"], "default": "1024x1024"},
    {"key": "gen_img_n", "label": "文生图数量", "group": "mt_gen", "type": "int", "min": 1, "max": 4, "step": 1, "unit": "张", "default": 1},
    {"key": "gen_img_model", "label": "文生图模型", "group": "mt_gen", "type": "model", "default": "inherit", "desc": "inherit=沿用 registry image_models 默认"},
    {"key": "gen_edit_model", "label": "图生图模型", "group": "mt_gen", "type": "model", "default": "inherit", "desc": "inherit=沿用 registry image_models 默认"},
    {"key": "gen_vid_duration", "label": "文生视频时长", "group": "mt_gen", "type": "int", "min": 1, "max": 30, "step": 1, "unit": "秒", "default": 4},
    {"key": "gen_vid_fps", "label": "文生视频帧率", "group": "mt_gen", "type": "int", "min": 8, "max": 60, "step": 1, "unit": "fps", "default": 24},
    {"key": "gen_vid_resolution", "label": "文生视频清晰度", "group": "mt_gen", "type": "select", "options": ["480p", "720p", "1080p"], "default": "720p"},
    {"key": "net_proxy_mode", "label": "提供者绕行全局默认", "group": "mt_net", "type": "select", "options": ["inherit", "direct", "always", "on_error"], "default": "inherit", "desc": "D3 四态；逐提供者覆盖见 provider cfg.proxy_mode"},
]
_SETTINGS_GROUP_LABELS: list[tuple[str, str]] = [
    ("system", "遥测与存储"),
    ("telemetry", "遥测历史块（保留/分割/压制）"),
    ("billing", "计费与汇率"),
    ("local", "本地模型"),
    ("mt_img", "图像理解（multi-tool）"),
    ("mt_video", "视频理解（multi-tool）"),
    ("mt_gen", "生成类（multi-tool）"),
    ("mt_net", "网络绕行（multi-tool）"),
]
_SETTING_TARGETS: dict[str, tuple[str, Any]] = {
    "metrics_max": ("METRICS_MAX", int),
    "metrics_flush_s": ("METRICS_FLUSH_MIN_S", float),
    "session_ttl_s": ("SESSION_SEEN_TTL", float),
    "team_probe_cooldown_s": ("TEAM_PROBE_COOLDOWN", float),
    "model_hide_after": ("MODEL_HIDE_AFTER", int),
    "model_hide_ttl_s": ("MODEL_HIDE_TTL_S", float),
    "t1_reserve_mib": ("T1_RESERVE_MIB", int),
    "lan_access": ("LAN_ACCESS", bool),
}


def _settings_values() -> dict[str, Any]:
    values: dict[str, Any] = {}
    for key, (name, typ) in _SETTING_TARGETS.items():
        raw = globals().get(name)
        try:
            values[key] = typ(raw) if raw is not None else None
        except (TypeError, ValueError):
            values[key] = None
    try:
        values["idle_seconds"] = float(REG.get("idle_seconds", IDLE))
    except Exception:
        values["idle_seconds"] = float(IDLE)
    values.update(_telemetry_cfg())
    saved = REG.get("settings") if hasattr(REG, "get") else None
    if not isinstance(saved, dict):
        saved = {}
    for item in _SETTINGS_SPEC:
        if item["group"].startswith("mt_") or item["group"] == "billing":
            values[item["key"]] = saved.get(item["key"], item.get("default"))
    return values


def _mt_image_model_ids() -> list[str]:
    """registry 中可作为 multi-tool 生成模型的图像模型 id（P1 枚举白名单）。"""
    ids: list[str] = []
    getter = getattr(REG, "get", None)
    if not callable(getter):
        return ids
    try:
        imgs = getter("image_models") or {}
        if isinstance(imgs, dict):
            ids.extend(str(k) for k in imgs)
        models = getter("models") or {}
        if isinstance(models, dict):
            ids.extend(
                str(k) for k, cfg in models.items()
                if isinstance(cfg, dict) and str(cfg.get("kind", "")).lower() == "image"
            )
    except Exception:  # noqa: BLE001
        pass
    return ids


def _coerce_setting(item: dict[str, Any], raw: Any) -> float | int | str | bool:
    if item["type"] == "bool":
        if isinstance(raw, bool):
            return raw
        text = str(raw).strip().lower()
        if text in ("1", "true", "on", "yes"):
            return True
        if text in ("0", "false", "off", "no", ""):
            return False
        raise ValueError(f"{item['label']} 需要布尔值")
    if item["type"] == "select":
        value = str(raw)
        options = item.get("options") or []
        if value not in options:
            raise ValueError(f"{item['label']} 取值需为 {' / '.join(options)}")
        return value
    if item["type"] == "model":
        value = str(raw)
        if value == "inherit" or value in _mt_image_model_ids():
            return value
        raise ValueError(f"{item['label']} 需为 inherit 或 registry 中的图像模型")
    try:
        value = float(raw) if item["type"] == "float" else int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{item['label']} 需要数字")
    if value < item["min"] or value > item["max"]:
        raise ValueError(f"{item['label']} 需在 {item['min']}..{item['max']} 之间")
    return value


def _apply_settings(changes: dict[str, Any], *, persist: bool = True) -> dict[str, Any]:
    if not isinstance(changes, dict) or not changes:
        raise ValueError("changes 不能为空")
    spec = {item["key"]: item for item in _SETTINGS_SPEC}
    unknown = [k for k in changes if k not in spec]
    if unknown:
        raise ValueError(f"未知设置项: {', '.join(unknown)}")
    applied: dict[str, Any] = {}
    for key, raw in changes.items():
        applied[key] = _coerce_setting(spec[key], raw)
    data = getattr(REG, "data", None) or (REG if isinstance(REG, dict) else None)
    for key, value in applied.items():
        if key == "idle_seconds":
            if isinstance(data, dict):
                data["idle_seconds"] = value
            globals()["IDLE"] = float(value)
            continue
        if key in _telemetry.DEFAULTS:
            continue  # 遥测存储参数在下方统一下发到 BlockStore
        if spec[key]["group"].startswith("mt_") or spec[key]["group"] == "billing":
            continue  # multi-tool / billing 键只落 registry.settings，由网关/MCP 运行时读取
        name, typ = _SETTING_TARGETS[key]
        globals()[name] = typ(value)
    if "metrics_max" in applied and len(METRICS) > METRICS_MAX:
        _compact_metrics(len(METRICS) - METRICS_MAX)
    if persist:
        if isinstance(data, dict):
            # idle_seconds 真源是顶层 registry.idle_seconds（含 GATEWAY_IDLE env），
            # settings 里不再留影子副本。
            patch = {k: v for k, v in applied.items() if k != "idle_seconds"}
            if patch:
                data.setdefault("settings", {}).update(patch)
        _registry_save()
    if any(key in _telemetry.DEFAULTS for key in applied):
        # 遥测参数在持久化之后下发：_telemetry_cfg 从 registry.settings 读，顺序反了会取到旧值
        _telemetry_apply_cfg()
        _telemetry_flush(force=True)
    return applied


def _apply_persisted_settings() -> None:
    try:
        saved = REG.get("settings") if hasattr(REG, "get") else None
        # idle_seconds 不参与：真源是顶层 registry.idle_seconds（settings 里的
        # 旧副本会被忽略，避免双源互相覆盖）。
        keys = {item["key"] for item in _SETTINGS_SPEC} - {"idle_seconds"}
        if isinstance(saved, dict) and saved:
            _apply_settings({k: v for k, v in saved.items() if k in keys}, persist=False)
    except Exception as exc:  # noqa: BLE001
        log.warning(f"[settings] 忽略无效持久设置: {exc}")


_BILLING_SYMBOLS: dict[str, str] = {
    "USD": "US$", "CNY": "¥", "EUR": "€", "JPY": "JP¥", "HKD": "HK$", "GBP": "£",
}
_BILLING_BASE = "USD"
_BILLING_DEFAULTS: dict[str, float] = {
    "CNY": 7.2, "EUR": 0.92, "JPY": 150.0, "HKD": 7.8, "GBP": 0.79,
}

#: 汇率绑定：custom=自定义绑定（fx_usd_* 手动汇率）；upstream=真实外部上游（open.er-api.com）。
_FX_DEFAULT_SOURCE = "custom"
_FX_UPSTREAM_URL = (os.environ.get("NEKO_FX_UPSTREAM_URL")
                    or "https://open.er-api.com/v6/latest/USD")
_FX_PROXY_FALLBACK = os.environ.get("NEKO_FX_PROXY") or "http://127.0.0.1:7890"
try:
    _FX_TTL_S = float(os.environ.get("NEKO_FX_TTL_S", "21600") or 21600)
except (TypeError, ValueError):
    _FX_TTL_S = 21600.0
_FX_CACHE: dict[str, Any] = {"data": None, "loaded": False, "error": None, "auto_at": 0.0}


def _fx_state_path() -> str:
    """汇率快照落盘路径（默认与 metrics.json 同目录的 fx.json）。"""
    env = os.environ.get("NEKO_FX_STATE")
    if env:
        return env
    return os.path.join(os.path.dirname(METRICS_STATE), "fx.json")


def _fx_snapshot(force: bool = False) -> dict[str, Any] | None:
    if _FX_CACHE["loaded"] and not force:
        return _FX_CACHE["data"]
    _FX_CACHE["loaded"] = True
    try:
        with open(_fx_state_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        _FX_CACHE["data"] = data if isinstance(data, dict) else None
    except Exception:
        _FX_CACHE["data"] = None
    return _FX_CACHE["data"]


def _fx_save_snapshot(data: dict[str, Any]) -> None:
    _FX_CACHE["data"] = data
    _FX_CACHE["loaded"] = True
    path = _fx_state_path()
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as exc:  # noqa: BLE001
        log.warning(f"[fx] 快照写入失败: {exc}")


async def _fx_fetch_upstream() -> dict[str, Any]:
    """从外部上游拉 USD 基准汇率（直连优先，失败尝试本地代理）。"""
    last_err: Any = None
    attempts: list[Any] = [None]
    if _FX_PROXY_FALLBACK:
        attempts.append(_FX_PROXY_FALLBACK)
    for proxy in attempts:
        try:
            async with httpx.AsyncClient(
                proxy=proxy, timeout=httpx.Timeout(12.0, connect=6.0)
            ) as client:
                resp = await client.get(_FX_UPSTREAM_URL)
            if resp.status_code >= 400:
                last_err = RuntimeError(f"upstream HTTP {resp.status_code}")
                continue
            data = resp.json() or {}
            raw_rates = data.get("rates") if isinstance(data.get("rates"), dict) else {}
            rates: dict[str, float] = {}
            for cur in _BILLING_DEFAULTS:
                val = raw_rates.get(cur)
                try:
                    num = float(val)
                except (TypeError, ValueError):
                    continue
                if num > 0:
                    rates[cur] = num
            if not rates:
                last_err = RuntimeError("upstream 响应缺少可用汇率")
                continue
            ts = data.get("time_last_update_unix")
            ok_time = isinstance(ts, (int, float)) and not isinstance(ts, bool) and ts > 0
            return {"ok": True, "fetched_at": time.time(),
                    "upstream_updated_at": float(ts) if ok_time else None,
                    "provider": str(data.get("provider") or ""),
                    "source_url": _FX_UPSTREAM_URL, "rates": rates}
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    return {"ok": False, "error": str(last_err)[:200]}


async def _fx_refresh() -> dict[str, Any]:
    """强制刷新汇率快照并落盘；失败记录最近错误。"""
    res = await _fx_fetch_upstream()
    if res.get("ok"):
        snap = dict(res)
        snap.pop("ok", None)
        _fx_save_snapshot(snap)
        _FX_CACHE["error"] = None
        return {"ok": True, **snap}
    _FX_CACHE["error"] = str(res.get("error") or "刷新失败")
    return {"ok": False, "error": _FX_CACHE["error"]}


def _fx_fresh(snap: dict[str, Any] | None) -> tuple[bool, float | None]:
    """返回 (是否新鲜, 抓取时间戳)。无快照视为不新鲜。"""
    if not isinstance(snap, dict):
        return False, None
    try:
        fetched = float(snap.get("fetched_at") or 0.0)
    except (TypeError, ValueError):
        fetched = 0.0
    if fetched <= 0:
        return False, None
    return (time.time() - fetched) <= _FX_TTL_S, fetched


def _billing_cfg() -> dict[str, Any]:
    """结算货币配置：读 registry.settings（缺省 USD；汇率按 fx_source 绑定）。

    ``fx_source == "upstream"`` 时使用外部上游快照（fx.json）中的汇率覆盖各币种，
    快照缺失/过期时回落 ``fx_usd_*`` 自定义值（自定义绑定始终作为兜底）。
    返回 currency/rate/rates/symbol/base/defaults/fx_source/fx。
    """
    values = _settings_values()
    currency = str(values.get("billing_currency") or "USD").upper()
    if currency not in _BILLING_SYMBOLS:
        currency = "USD"
    rates: dict[str, float] = {"USD": 1.0}
    for cur, fallback in _BILLING_DEFAULTS.items():
        key = f"fx_usd_{cur.lower()}"
        try:
            rates[cur] = float(values.get(key))
        except (TypeError, ValueError):
            rates[cur] = fallback
    fx_source = str(values.get("fx_source") or _FX_DEFAULT_SOURCE).strip().lower()
    if fx_source not in ("custom", "upstream"):
        fx_source = _FX_DEFAULT_SOURCE
    sources: dict[str, str] = {cur: "custom" for cur in _BILLING_DEFAULTS}
    snap = _fx_snapshot()
    fresh, fetched = _fx_fresh(snap)
    if fx_source == "upstream" and isinstance(snap, dict):
        up_rates = snap.get("rates") if isinstance(snap.get("rates"), dict) else {}
        for cur in _BILLING_DEFAULTS:
            try:
                num = float(up_rates.get(cur))
            except (TypeError, ValueError):
                continue
            if num > 0:
                rates[cur] = num
                sources[cur] = "upstream"
    try:
        rate = float(rates.get(currency, 1.0))
    except (TypeError, ValueError):
        rate = 1.0
    if not (rate > 0):
        rate = 1.0
    fx_info = {
        "source": fx_source,
        "source_url": _FX_UPSTREAM_URL,
        "fetched_at": fetched,
        "upstream_updated_at": (snap or {}).get("upstream_updated_at") if isinstance(snap, dict) else None,
        "provider": (snap or {}).get("provider") if isinstance(snap, dict) else None,
        "stale": bool(fx_source == "upstream" and not fresh),
        "error": _FX_CACHE.get("error"),
        "sources": sources,
        "ttl_s": _FX_TTL_S,
    }
    return {"currency": currency, "rate": rate, "rates": rates,
            "symbol": _BILLING_SYMBOLS.get(currency, "$"),
            "base": _BILLING_BASE, "defaults": dict(_BILLING_DEFAULTS),
            "fx_source": fx_source, "fx": fx_info}


@app.get("/api/ui/billing")
async def ui_billing() -> dict[str, Any]:
    """当前结算货币与汇率（供前端金额换算）；upstream 模式下过期会触发后台刷新。"""
    cfg = _billing_cfg()
    fx = cfg.get("fx") or {}
    if fx.get("source") == "upstream" and fx.get("stale"):
        now = time.time()
        if now - float(_FX_CACHE.get("auto_at") or 0.0) >= 300.0:
            _FX_CACHE["auto_at"] = now
            try:
                asyncio.create_task(_fx_refresh())
            except Exception:  # noqa: BLE001
                pass
    return cfg


@app.post("/api/ui/billing/fx/refresh")
async def ui_billing_fx_refresh() -> dict[str, Any]:
    """从外部上游刷新汇率快照（真实上游，open.er-api.com）。"""
    res = await _fx_refresh()
    if not res.get("ok"):
        raise HTTPException(status_code=502, detail={"error": res.get("error") or "汇率刷新失败"})
    return res


# ---- 模型成本参考数据库（多币种；名称匹配/相近名可参考）----

_COST_DB_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "model_costs.json")
_COST_DB_CACHE: dict[str, Any] = {"path": None, "data": None}


def _model_cost_db() -> dict[str, Any]:
    path = os.environ.get("NEKO_MODEL_COSTS_PATH") or _COST_DB_FILE
    if _COST_DB_CACHE["path"] == path and _COST_DB_CACHE["data"] is not None:
        return _COST_DB_CACHE["data"]
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
            data = {"entries": {}}
    except Exception:
        data = {"entries": {}}
    _COST_DB_CACHE["path"] = path
    _COST_DB_CACHE["data"] = data
    return data


def _norm_model_key(value: Any) -> str:
    text = str(value or "").strip().lower()
    if "/" in text:
        text = text.split("/")[-1]
    text = text.lstrip("~")
    return re.sub(r"[^a-z0-9]+", "", text)


def _model_cost_match(query: str, limit: int = 10, cny_rate: float | None = None) -> list[dict[str, Any]]:
    """按名称匹配模型成本库：exact/prefix/contains/相似度（difflib），多币种条目全返回。

    ``cny_rate``（1 USD → CNY）> 0 时，对缺少原生 CNY 条目的模型追加一条 derived
    人民币条目（按汇率从首条 USD 参考价换算），供前端「CNY 原生表单」预填/回退。
    """
    import difflib

    q = _norm_model_key(query)
    if not q:
        return []
    try:
        n_limit = max(1, min(int(limit or 10), 50))
    except (TypeError, ValueError):
        n_limit = 10
    try:
        rate = float(cny_rate) if cny_rate is not None else 0.0
    except (TypeError, ValueError):
        rate = 0.0
    if rate <= 0:
        rate = 0.0
    db = _model_cost_db()
    q_lit = str(query or "").strip().lower()
    if "/" in q_lit:
        q_lit = q_lit.split("/")[-1]
    q_lit = q_lit.lstrip("~")
    scored: list[tuple[float, float, str, str]] = []
    for mid in db.get("entries", {}):
        key = _norm_model_key(mid)
        if not key:
            continue
        if key == q:
            score, kind = 1.0, "exact"
        elif key.startswith(q) or q.startswith(key):
            score, kind = 0.94, "prefix"
        elif q in key or key in q:
            score, kind = 0.86, "contains"
        else:
            score, kind = difflib.SequenceMatcher(None, q, key).ratio(), "similar"
        if score < 0.55:
            continue
        # 同分时：字面（含标点）更接近查询的 id 排前（例如 gemini-3.5-flash 优先于 gemini-3-5-flash）
        lit = difflib.SequenceMatcher(None, q_lit, str(mid).lower()).ratio()
        if str(mid).lower() == q_lit:
            lit = 1.0
        scored.append((float(score), float(lit), str(mid), kind))
    scored.sort(key=lambda row: (-row[0], -row[1], row[2]))
    out: list[dict[str, Any]] = []
    for score, _lit, mid, kind in scored[:n_limit]:
        entries = db.get("entries", {}).get(mid) or []
        has_cny = any(
            isinstance(e, dict) and str(e.get("currency") or "").upper() == "CNY"
            for e in entries
        )
        for ent in entries[:3]:
            if not isinstance(ent, dict):
                continue
            row = dict(ent)
            row.update({"id": mid, "score": round(score, 3), "match": kind})
            out.append(row)
        # 无原生 CNY 条目时：按当前汇率从首条 USD 参考价换算一条 derived CNY（标注「换算」）
        if rate > 0 and not has_cny:
            usd_ent = next(
                (e for e in entries
                 if isinstance(e, dict) and str(e.get("currency") or "USD").upper() == "USD"),
                None,
            )
            if usd_ent:
                row = {
                    "currency": "CNY",
                    "derived": True,
                    "source": "换算",
                    "rate": round(rate, 6),
                }
                for k in ("input", "output", "cache_read", "cache_write"):
                    try:
                        row[k] = round(float(usd_ent[k]) * rate, 4)
                    except (KeyError, TypeError, ValueError):
                        continue
                row.update({"id": mid, "score": round(score, 3), "match": kind})
                out.append(row)
    return out[: max(n_limit * 4, n_limit)]


@app.get("/api/ui/model-cost-db")
async def ui_model_cost_db(q: str = "", limit: int = 10) -> dict[str, Any]:
    """模型成本参考库模糊查询：输入模型名/ID（可带 vendor 前缀）→ 匹配条目（多币种 + CNY 换算）。"""
    limit_n = max(1, min(int(limit or 10), 50))
    try:
        cfg = _billing_cfg()
    except Exception:
        cfg = {}
    cny_rate = None
    try:
        cny_rate = float((cfg.get("rates") or {}).get("CNY") or 0) or None
    except (TypeError, ValueError):
        cny_rate = None
    matches = _model_cost_match(q, limit_n, cny_rate=cny_rate)
    billing = {
        "currency": cfg.get("currency") or "USD",
        "symbol": cfg.get("symbol") or "$",
        "rate": cfg.get("rate") or 1.0,
        "usd_to_cny": cny_rate,
    }
    return {"query": q, "count": len(matches), "matches": matches,
            "entries": len(_model_cost_db().get("entries", {})), "billing": billing}


def _month_period() -> tuple[str, float, float]:
    """本地时区「本月」区间：[(当月 1 日 00:00), (下月 1 日 00:00))。"""
    now = time.localtime()
    start = time.mktime((now.tm_year, now.tm_mon, 1, 0, 0, 0, 0, 0, -1))
    if now.tm_mon == 12:
        ny, nm = now.tm_year + 1, 1
    else:
        ny, nm = now.tm_year, now.tm_mon + 1
    end = time.mktime((ny, nm, 1, 0, 0, 0, 0, 0, -1))
    return time.strftime("%Y-%m", now), float(start), float(end)


@app.get("/api/ui/settlement")
async def ui_settlement() -> dict[str, Any]:
    """费用币种结算聚合 + 月度预算进度（仅本项目自有记账）。

    spend.display 按 billing.currency 换算；cost.by_currency 给各定价币种的原币种
    实际/理论金额（不因展示换算丢失原生精度）；budget.limit 为当前结算货币口径。
    """
    label, start, end = _month_period()
    bills = _billing_cfg()
    cur = bills["currency"]
    try:
        rate = float(bills.get("rate") or 1.0)
    except (TypeError, ValueError):
        rate = 1.0
    if not (rate > 0):
        rate = 1.0
    try:
        raw_rows = [
            e for e in METRICS
            if start <= float(e.get("ts") or 0) < end
        ]
    except Exception:
        raw_rows = []
    try:
        rolls = [
            r for r in METRICS_ROLLUP.values()
            if start <= float(r.get("ts") or 0) < end
        ]
    except Exception:
        rolls = []
    rows = raw_rows + _rollup_model_rows(rolls)
    try:
        agg = _costing.aggregate(MODELS, rows, rates=bills.get("rates"))
    except Exception:
        agg = {"theoretical_usd": 0.0, "actual_usd": 0.0, "saved_usd": 0.0,
               "priced_calls": 0, "by_currency": {}}
    actual_usd = float(agg.get("actual_usd") or 0.0)
    display = actual_usd * rate
    limit = 0.0
    try:
        limit = max(0.0, float(_settings_values().get("billing_budget_monthly") or 0.0))
    except (TypeError, ValueError):
        limit = 0.0
    enabled = limit > 0
    pct = round(display / limit * 100.0, 2) if enabled else None
    # 浮点容差：¥5 经 5/7.2*7.2 会得 4.9999968，不设容差会把「恰好 100%」误判为未超支。
    _eps = 1e-4
    budget = {
        "enabled": enabled,
        "limit": round(limit, 6),
        "used_display": round(display, 6),
        "pct": pct,
        "over": bool(enabled and display >= limit - _eps),
        "warn": bool(enabled and display >= limit * 0.8 - _eps),
    }
    return {
        "period": {"label": label, "start": start, "end": end},
        "billing": bills,
        "spend": {
            "usd": round(actual_usd, 6),
            "display": round(display, 6),
            "currency": cur,
            "symbol": bills.get("symbol", "$"),
        },
        "cost": {
            "theoretical_usd": round(float(agg.get("theoretical_usd") or 0.0), 6),
            "actual_usd": round(actual_usd, 6),
            "saved_usd": round(float(agg.get("saved_usd") or 0.0), 6),
            "priced_calls": int(agg.get("priced_calls") or 0),
            "by_currency": agg.get("by_currency") or {},
        },
        "budget": budget,
    }


@app.get("/api/ui/settings")
async def ui_settings_view() -> dict[str, Any]:
    values = _settings_values()
    model_ids = _mt_image_model_ids()
    groups = []
    for gid, label in _SETTINGS_GROUP_LABELS:
        items = []
        for item in _SETTINGS_SPEC:
            if item["group"] != gid:
                continue
            entry = {**item, "value": values.get(item["key"]), "default": item.get("default")}
            if item["type"] == "model":
                entry["options"] = ["inherit", *model_ids]
            items.append(entry)
        if items:
            groups.append({"id": gid, "label": label, "items": items})
    return {"groups": groups, "values": values, "hot": True}


@app.post("/api/ui/settings")
async def ui_settings_edit(request: Request) -> Any:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "无效 JSON"}, status_code=400)
    try:
        applied = _apply_settings(body.get("changes") if isinstance(body, dict) else None)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except OSError as exc:
        return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
    return {"ok": True, "applied": applied, "values": _settings_values()}


@app.post("/api/ui/policy")
async def ui_policy_edit(request: Request):
    """全局规则（t18）：set-global 写 registry.policy_global（热应用，优先级 全局<provider<model）；
    reset-global 清除；get-global 读现状。写前自动备份（_registry_save）。"""
    body = await request.json()
    op = str(body.get("op", "")).strip()
    _data = getattr(REG, "data", None) or (REG if isinstance(REG, dict) else {})
    if op == "get-global":
        cur = _data.get("policy_global")
        return {"ok": True, "policy_global": cur if isinstance(cur, dict) else {},
                "defaults": {k: v for k, v in _policy_mod.DEFAULT_POLICY.items()},
                "degeneracy_defaults": dict(_degenerate.DEFAULTS)}
    if op == "reset-global":
        if "policy_global" in _data:
            del _data["policy_global"]
        try:
            backup = _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
        return {"ok": True, "op": "reset-global", "backup": backup}
    if op != "set-global":
        return JSONResponse({"error": f"未知 op: {op or '(空)'}"}, status_code=400)
    g = body.get("global")
    if not isinstance(g, dict):
        return JSONResponse({"error": "global 必须是对象"}, status_code=400)
    out: dict[str, Any] = {}
    retry = g.get("retry")
    if isinstance(retry, dict) and any(retry):
        r: dict[str, Any] = {}
        for k in ("max", "backoff_cap_ms", "cooldown_cap_s"):
            if k in retry:
                v = retry[k]
                if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                    return JSONResponse({"error": f"retry.{k} 须为非负整数"}, status_code=400)
                r[k] = v
        on = retry.get("on")
        if on is not None:
            if not isinstance(on, dict):
                return JSONResponse({"error": "retry.on 须为对象 {错误类: [动作…]}"}, status_code=400)
            valid_classes = set(_policy_mod.DEFAULT_POLICY)
            valid_kinds = {"retry", "next_provider", "stop", "strip_and_retry", "blacklist_model", "notify"}
            on_out: dict[str, Any] = {}
            for cls_name, seq in on.items():
                if str(cls_name) not in valid_classes:
                    return JSONResponse({"error": f"未知错误类: {cls_name}（可用 {sorted(valid_classes)}）"}, status_code=400)
                if not isinstance(seq, list):
                    return JSONResponse({"error": f"retry.on.{cls_name} 须为动作数组"}, status_code=400)
                clean_seq: list[dict[str, Any]] = []
                for act in seq:
                    if not isinstance(act, dict):
                        return JSONResponse({"error": f"retry.on.{cls_name} 含非对象动作"}, status_code=400)
                    kind = act.get("kind")
                    if kind not in valid_kinds:
                        return JSONResponse({"error": f"未知动作 kind: {kind}（可用 {sorted(valid_kinds)}）"}, status_code=400)
                    clean = {"kind": kind}
                    if kind == "retry":
                        for bk in ("wait_ms", "backoff_ms"):
                            if bk in act:
                                vv = act[bk]
                                if bk == "backoff_ms":
                                    # 标准退避阶梯是 list[int]（policy.DEFAULT_POLICY）；单 int 也接受，归一为单元素。
                                    if isinstance(vv, (int, float)) and not isinstance(vv, bool) and 0 <= vv <= 600000:
                                        clean[bk] = [int(vv)]
                                    elif isinstance(vv, (list, tuple)) and 1 <= len(vv) <= 32 and all(
                                        isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 600000 for x in vv
                                    ):
                                        clean[bk] = list(vv)
                                elif isinstance(vv, int) and not isinstance(vv, bool) and 0 <= vv <= 600000:
                                    clean[bk] = vv
                        # 全局层「等待毫秒」单值 → 退避阶梯单元素（不覆盖显式 backoff_ms）
                        if "wait_ms" in clean:
                            single = clean.pop("wait_ms")
                            if "backoff_ms" not in clean:
                                clean["backoff_ms"] = [single]
                    elif kind == "notify" and isinstance(act.get("event"), str):
                        clean["event"] = act["event"]
                    clean_seq.append(clean)
                on_out[str(cls_name)] = clean_seq
            if on_out:
                r["on"] = on_out
        if r:
            out["retry"] = r
    limits = g.get("limits")
    if isinstance(limits, dict) and any(limits):
        lout = {}
        for k in ("rpm", "tpm", "concurrency"):
            if k in limits:
                v = limits[k]
                if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                    return JSONResponse({"error": f"limits.{k} 须为非负整数（0=不限）"}, status_code=400)
                lout[k] = v
        if lout:
            out["limits"] = lout
    notify = g.get("notify")
    if isinstance(notify, dict) and any(notify):
        nout = {}
        if "events" in notify:
            ev = notify["events"]
            if not isinstance(ev, list) or not all(isinstance(x, str) for x in ev):
                return JSONResponse({"error": "notify.events 须为字符串数组"}, status_code=400)
            nout["events"] = list(ev)
        if "webhook" in notify:
            wh = notify["webhook"]
            if not isinstance(wh, str):
                return JSONResponse({"error": "notify.webhook 须为字符串 URL"}, status_code=400)
            nout["webhook"] = wh.strip()
        if nout:
            out["notify"] = nout
    deg = g.get("degeneracy")
    if isinstance(deg, dict) and any(k in deg for k in ("enabled", "sensitivity", "max_retries")):
        dout: dict[str, Any] = {}
        if "enabled" in deg:
            if not isinstance(deg["enabled"], bool):
                return JSONResponse({"error": "degeneracy.enabled 须为布尔"}, status_code=400)
            dout["enabled"] = deg["enabled"]
        if "sensitivity" in deg:
            v = deg["sensitivity"]
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not (0.0 <= float(v) <= 1.0):
                return JSONResponse({"error": "degeneracy.sensitivity 须在 0..1"}, status_code=400)
            dout["sensitivity"] = round(float(v), 2)
        if "max_retries" in deg:
            v = deg["max_retries"]
            if not isinstance(v, int) or isinstance(v, bool) or not (0 <= v <= 2):
                return JSONResponse({"error": "degeneracy.max_retries 须为 0..2 整数"}, status_code=400)
            dout["max_retries"] = v
        if dout:
            out["degeneracy"] = dout
    if not out:
        return JSONResponse({"error": "global 无有效字段（全空视为非法）"}, status_code=400)
    _data["policy_global"] = out
    try:
        backup = _registry_save()
    except OSError as exc:
        return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
    return {"ok": True, "op": "set-global", "policy_global": out, "backup": backup}


@app.post("/api/ui/teams")
async def ui_teams_edit(request: Request):
    """团组组级编辑（t15）：update（白名单字段）/ probe（立即重试探活回写健康）/ manual。"""
    body = await request.json()
    op = str(body.get("op", "")).strip()
    name = str(body.get("name", "")).strip()
    team = _teams.get_team(REG, name)
    if team is None:
        return JSONResponse({"error": f"团组不存在: {name}"}, status_code=404)
    if op == "update":
        try:
            fields = _validate_team_cfg(body.get("cfg"))
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        # 双形态取写容器（Registry→.data；测试注入的 plain dict→自身）
        _data = getattr(REG, "data", None) or (REG if isinstance(REG, dict) else {})
        raw_team = (_data.get("teams") or {}).get(name)
        if not isinstance(raw_team, dict):
            return JSONResponse({"error": f"团组不存在: {name}"}, status_code=404)
        raw_team.update(fields)
        try:
            backup = _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
        return {"ok": True, "op": "update", "team": name, "fields": sorted(fields), "backup": backup}
    if op == "probe":
        results: list[dict[str, Any]] = []
        for raw in team.get("members") or []:
            ref = raw.get("ref") if isinstance(raw, dict) else raw
            model = str(ref or "").split(":", 1)[-1]
            if not model:
                continue
            backend = BACKENDS.get(model)
            if backend is None:
                results.append({"model": model, "ok": False, "error": "unknown model"})
                TEAM_HEALTH[model] = time.monotonic() + TEAM_PROBE_COOLDOWN
                continue
            if backend.online:
                probe = await _probe_online(model)
                entry: dict[str, Any] = {"model": model, **probe}
                if probe.get("ok"):
                    TEAM_HEALTH.pop(model, None)
                else:
                    TEAM_HEALTH[model] = time.monotonic() + TEAM_PROBE_COOLDOWN
                results.append(entry)
            else:
                alive = backend.alive()
                results.append({"model": model, "ok": bool(alive), "state": "local"})
                if not alive:
                    TEAM_HEALTH[model] = time.monotonic() + TEAM_PROBE_COOLDOWN
                else:
                    TEAM_HEALTH.pop(model, None)
        now = time.monotonic()
        return {
            "ok": True, "op": "probe", "team": name,
            "results": results,
            "cooling": {m: round(d - now, 1) for m, d in TEAM_HEALTH.items() if d > now},
        }
    if op == "manual":
        _data = getattr(REG, "data", None) or (REG if isinstance(REG, dict) else {})
        team2 = (_data.get("teams") or {}).get(name)
        if not isinstance(team2, dict):
            return JSONResponse({"error": f"团组不存在: {name}"}, status_code=404)
        team2["manual"] = True
        try:
            backup = _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
        return {"ok": True, "op": "manual", "team": name, "backup": backup}
    return JSONResponse({"error": f"未知 op: {op}"}, status_code=400)


@app.post("/api/ui/providers")
async def ui_providers_edit(request: Request):
    """providers CRUD（t5）+ 旧模型 op 兼容入口。

    op=add|update|remove（provider，name=provider id，cfg=基座字段，remove 有子模型
    非 cascade → 409）| add-model|update-model|remove-model（name/model=模型名，
    cfg=完整模型 cfg，与旧 /api/ui/registry 同一实现）| restore-inherit（model + fields）。
    """
    body = await request.json()
    op = str(body.get("op", "")).strip()
    if op == "add-group":
        gname = str(body.get("name") or "").strip()
        if not gname:
            return JSONResponse({"error": "name 必填"}, status_code=400)
        try:
            grp = REG.add_provider_group(gname)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        try:
            backup = _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
        return {"ok": True, "group": grp, "backup": backup}
    if op == "rename-group":
        gid = str(body.get("id") or "").strip()
        gname = str(body.get("name") or "").strip()
        if not gid or not gname:
            return JSONResponse({"error": "id 与 name 必填"}, status_code=400)
        try:
            grp = REG.rename_provider_group(gid, gname)
        except _RegistryMissing as exc:
            return JSONResponse({"error": f"{exc}"}, status_code=404)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        try:
            backup = _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
        return {"ok": True, "group": grp, "backup": backup}
    if op == "remove-group":
        gid = str(body.get("id") or "").strip()
        if not gid:
            return JSONResponse({"error": "id 必填"}, status_code=400)
        try:
            REG.remove_provider_group(gid)
        except _RegistryMissing as exc:
            return JSONResponse({"error": f"{exc}"}, status_code=404)
        try:
            backup = _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
        return {"ok": True, "id": gid, "backup": backup}
    if op == "set-group":
        pid = str(body.get("name") or body.get("id") or "").strip()
        if not pid:
            return JSONResponse({"error": "provider name 必填"}, status_code=400)
        group = str(body.get("group") or "").strip()
        try:
            REG.set_provider_group(pid, group)
        except _RegistryMissing as exc:
            return JSONResponse({"error": f"{exc}"}, status_code=404)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        try:
            backup = _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
        return {"ok": True, "op": op, "name": pid, "group": group, "backup": backup}
    if op == "set-enabled":
        pid = str(body.get("name") or body.get("id") or "").strip()
        if not pid:
            return JSONResponse({"error": "provider name 必填"}, status_code=400)
        enabled = body.get("enabled")
        if not isinstance(enabled, bool):
            return JSONResponse({"error": "enabled 须为布尔值"}, status_code=400)
        before_view = REG.providers_view().get(pid)
        if before_view is None:
            return JSONResponse({"error": f"provider {pid} 不存在"}, status_code=404)
        children = list((before_view.get("models") or {}).keys())
        try:
            REG.set_provider_enabled(pid, enabled)
        except _RegistryMissing as exc:
            return JSONResponse({"error": f"{exc}"}, status_code=404)
        try:
            backup = _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
        if enabled:
            for child in children:
                try:
                    resolved = REG.resolve_model(child)
                except KeyError:
                    continue
                old_be = BACKENDS.get(child)
                MODELS[child] = resolved
                BACKENDS[child] = Backend(child, resolved)
                if old_be is not None:
                    await asyncio.to_thread(_stop_backend_process, old_be)
        else:
            for child in children:
                MODELS.pop(child, None)
                old_be = BACKENDS.pop(child, None)
                if old_be is not None:
                    await asyncio.to_thread(_stop_backend_process, old_be)
        return {"ok": True, "op": op, "name": pid, "enabled": enabled, "backup": backup}
    raw_cfg = body.get("cfg")
    if not isinstance(raw_cfg, dict):
        raw_cfg = body.get("provider") if isinstance(body.get("provider"), dict) else {}
    cfg: dict[str, Any] = raw_cfg
    if op in ("add-model", "update-model", "remove-model"):
        model = str(body.get("model") or body.get("name") or "").strip()
        core = op[: -len("-model")]
        err = _validate_model_op(core, model, cfg, is_image=False)
        if err is not None:
            return err
        return await _registry_model_write(core, model, cfg, is_image=False)
    if op == "restore-inherit":
        model = str(body.get("model") or body.get("name") or "").strip()
        if not model:
            return JSONResponse({"error": "model 必填"}, status_code=400)
        fields = body.get("fields")
        if fields is not None and (not isinstance(fields, list)
                                   or not all(isinstance(f, str) for f in fields)):
            return JSONResponse({"error": "fields 须为字符串数组（省略=全部）"}, status_code=400)
        try:
            removed = REG.restore_inherit(model, fields)
        except KeyError:
            return JSONResponse({"error": f"{model} 不存在或无 provider 子条目"}, status_code=404)
        try:
            backup = _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
        if model in REG.models():
            resolved = REG.resolve_model(model)
            MODELS[model] = resolved
            old = BACKENDS.get(model)
            BACKENDS[model] = Backend(model, resolved)
            if old is not None:
                await asyncio.to_thread(_stop_backend_process, old)
        return {"ok": True, "op": op, "model": model,
                "removed": sorted(removed), "backup": backup}
    if op == "set-provider-display":
        pid = str(body.get("name") or body.get("id") or "").strip()
        if not pid:
            return JSONResponse({"error": "provider name 必填"}, status_code=400)
        try:
            REG.set_provider_display_name(pid, str(body.get("display_name") or ""))
        except _RegistryMissing as exc:
            return JSONResponse({"error": f"{exc}"}, status_code=404)
        try:
            backup = _registry_save()
        except OSError as exc:
            return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
        # 模型卡片上的 provider 展示名随之更新
        for mid, cfg in list(MODELS.items()):
            if str(cfg.get("provider") or "") == pid:
                if isinstance(MODELS.get(mid), dict):
                    MODELS[mid]["provider_display"] = (REG.providers_view().get(pid) or {}).get("provider_display_name") or pid
        return {"ok": True, "op": op, "name": pid, "backup": backup}
    if op not in ("add", "update", "remove"):
        return JSONResponse({"error": f"unknown op {op!r}"}, status_code=400)
    pid = str(body.get("name") or body.get("id") or "").strip()
    if not pid or "/" in pid:
        return JSONResponse({"error": "provider name 必填且不可含 /"}, status_code=400)
    if op == "remove" and pid in _BUILTIN_PROVIDERS:
        return JSONResponse({"error": "内置提供者不可删除（可禁用）"}, status_code=409)
    # 注意：update 是整对象替换（cfg 未携带的 provider 字段如 enabled/provider_group 会被清回缺省）
    if op in ("add", "update"):
        kp_err = _cfg_key_path_error(cfg)
        if kp_err is not None:
            return JSONResponse({"error": kp_err}, status_code=400)
        _merr = _proxy_mode.validate_mode(cfg.get("proxy_mode"))
        if _merr:
            return JSONResponse({"error": _merr}, status_code=400)
        _perr = _proxy_mode.validate_proxy_url(cfg.get("proxy"))
        if _perr:
            return JSONResponse({"error": _perr}, status_code=400)
        if str(cfg.get("proxy_mode") or "").strip() == "always":
            _old_proxy = (REG.providers_view().get(pid) or {}).get("proxy") if op == "update" else None
            if not str(cfg.get("proxy") or _old_proxy or "").strip():
                return JSONResponse({"error": "proxy_mode=always 但未配置 proxy"}, status_code=400)
    view_before = REG.providers_view()
    before = set((view_before.get(pid) or {}).get("models") or {})
    try:
        if op == "add":
            REG.add_provider(pid, cfg)
        elif op == "update":
            REG.update_provider(pid, cfg)
        else:
            REG.remove_provider(pid, bool(body.get("cascade")))
    except _RegistryConflict as exc:
        return JSONResponse({"error": f"{exc}"}, status_code=409)
    except _RegistryMissing as exc:
        return JSONResponse({"error": f"{exc}"}, status_code=404)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    try:
        backup = _registry_save()
    except OSError as exc:
        return JSONResponse({"error": f"写盘失败: {exc}"}, status_code=500)
    view_after = REG.providers_view()
    after_pv = view_after.get(pid) or {}
    after = set(after_pv.get("models") or {})
    enabled_after = bool(after_pv.get("enabled", True))
    live_after = after if enabled_after else set()
    for child in before - live_after:
        MODELS.pop(child, None)
        old = BACKENDS.pop(child, None)
        if old is not None:
            await asyncio.to_thread(_stop_backend_process, old)
    for child in live_after:
        resolved = REG.resolve_model(child)
        MODELS[child] = resolved
        old = BACKENDS.get(child)
        BACKENDS[child] = Backend(child, resolved)
        if old is not None:
            await asyncio.to_thread(_stop_backend_process, old)
    return {"ok": True, "op": op, "name": pid, "models": sorted(after),
            "removed": sorted(before - after), "backup": backup}


# --------------------------------------------------------------------------- #
# 站内通知 /api/ui/notifications（todo 8）：委托 gateway.notify 的模块级单例
# NOTIFY_STORE（ring 500 + jsonl 持久化；构造器零 I/O，import 期安全）。
# 双模式导入仿 netctl（:622-627）：包模式走 gateway.notify；脚本模式（gateway.py
# 遮蔽命名空间包）回落顶层 notify；仅当缺失的是被遮蔽的 gateway 包时才回落。
try:
    from gateway.notify import NotifyStore, make_store, parse_iso_utc  # noqa: E402
except ModuleNotFoundError as _notify_mnfe:  # noqa: F821
    if _notify_mnfe.name not in ("gateway", "gateway.notify"):
        raise
    from notify import NotifyStore, make_store, parse_iso_utc  # type: ignore[no-redef]  # noqa: E402

NOTIFY_STORE: NotifyStore = make_store()


@app.get("/api/ui/notifications")
async def ui_notifications(since: str | None = None, limit: int = 50, unread: bool = False) -> dict:
    """站内通知列表（最新在前）：since=ISO ts（排他），limit 钳制 1..200，unread=true 仅未读。"""
    limit = max(1, min(limit, 200))
    if since:
        try: parse_iso_utc(since)
        except ValueError: raise HTTPException(status_code=400, detail="since 需为合法 ISO8601 时间")
    return {"items": NOTIFY_STORE.list(since=since, limit=limit, unread_only=unread), "unread": NOTIFY_STORE.unread_count()}


@app.post("/api/ui/notifications/{ntf_id}/read")
async def ui_notification_read(ntf_id: str) -> dict:
    """标记单条已读；未知 id → 200 {"ok": false}（绝不 404）。"""
    return {"ok": NOTIFY_STORE.mark_read(ntf_id)}


@app.post("/api/ui/notifications/read-all")
async def ui_notifications_read_all() -> dict:
    """全部标记已读；read = 本次新标记条数。"""
    return {"ok": True, "read": NOTIFY_STORE.read_all()}


# --------------------------------------------------------------------------- #
# 网络运维端点 /api/net/*（todo 9）：全部委托 gateway.netctl 的模块级单例 netlayer，
# 不写 registry、不复用 /api/ui/action。available=false 分治（R1 裁决固化）：
#   GET（status/nodes）→ 200 + body 含 available:false（状态可观测）；
#   POST（switch/refresh/ip）→ 503 + 可操作中文提示（说明网络层不可用 + 恢复方法）。
# netctl 内部已吞异常，但为双保险：任何 netctl 异常不得让端点 5xx 崩——
# GET 转 available:false 降级形态，POST 转 503 提示。只 import net.constants（stdlib+常量）。
# --------------------------------------------------------------------------- #

from net.constants import EC_URL as _NET_EC_URL, MIXED_PORT as _NET_MIXED_PORT  # noqa: E402


def _net_down_hint() -> str:
    return (
        "网络层不可用：无法完成该操作。请确认 mihomo 正在运行（systemctl --user status "
        "nekorouter-mihomo），或检查 ~/.local/share/neko-olmr/net 下配置/订阅；若为临时禁用，"
        "请移除 NEKO_NET_DISABLED=1 后重启网关恢复网络层。"
    )


def _net_unavailable_error(exc: Exception) -> str:
    return f"网络层调用异常：{type(exc).__name__}: {exc}；请检查 mihomo/EC(127.0.0.1:9090) 状态后重试。"


def _node_delay(p: dict[str, Any]) -> int:
    """取节点延迟 ms：优先 group(extra.<g>.history) 末条 delay，否则节点 history 末条；无则 0。"""

    def _last_delay(hist: Any) -> int | None:
        if isinstance(hist, list) and hist and isinstance(hist[-1], dict):
            try:
                return int(hist[-1].get("delay", 0) or 0)
            except (TypeError, ValueError):
                return None
        return None

    extra = p.get("extra") if isinstance(p.get("extra"), dict) else {}
    for gi in extra.values():
        if isinstance(gi, dict):
            d = _last_delay(gi.get("history"))
            if d is not None:
                return d
    d = _last_delay(p.get("history"))
    return d if d is not None else 0


@app.get("/api/net/groups")
async def net_groups() -> dict[str, Any]:
    """代理组（Selector/URLTest/...）与当前选中项。"""
    try:
        return await asyncio.to_thread(netlayer.groups)
    except Exception as exc:  # noqa: BLE001
        return {"groups": [], "error": _net_unavailable_error(exc)}


@app.post("/api/net/probe")
async def net_probe(body: dict[str, Any] | None = None) -> dict[str, Any]:
    """并发探测节点延迟；body={"nodes":[...], "timeout_ms":1600}。"""
    data = body or {}
    try:
        names = data.get("nodes")
        if names is not None and not isinstance(names, list):
            return {"ok": False, "error": "nodes 必须是数组"}
        return await netlayer.probe(names, timeout_ms=int(data.get("timeout_ms") or 1600))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": _net_unavailable_error(exc), "results": {}}


@app.get("/api/net/subscriptions")
async def net_subscriptions() -> dict[str, Any]:
    """订阅源 + 最近刷新历史。"""
    try:
        return await asyncio.to_thread(netlayer.subscriptions_view)
    except Exception as exc:  # noqa: BLE001
        return {"sources": [], "history": [], "error": _net_unavailable_error(exc)}


@app.post("/api/net/subscriptions/refresh")
async def net_refresh_subscriptions(body: dict[str, Any] | None = None) -> dict[str, Any]:
    """按订阅源热刷节点并热载（body.source 可选，指定则只刷该源）。"""
    source = (body or {}).get("source")
    if source is not None and not isinstance(source, str):
        return {"ok": False, "error": "source 必须是字符串"}
    try:
        return await netlayer.refresh_subscriptions_now(source or None)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": _net_unavailable_error(exc)}


@app.get("/api/net/bindings")
async def net_bindings() -> dict[str, Any]:
    """binding 列表（名称/出口节点/监听端口）。"""
    try:
        return await asyncio.to_thread(netlayer.bindings)
    except Exception as exc:  # noqa: BLE001
        return {"bindings": [], "error": _net_unavailable_error(exc)}


@app.post("/api/net/bindings")
async def net_set_binding(body: dict[str, Any] | None = None) -> dict[str, Any]:
    """设置 binding 出口节点（node 空串=DIRECT）。"""
    data = body or {}
    name = data.get("name")
    node = data.get("node")
    if not isinstance(name, str) or not name:
        return {"ok": False, "error": "name 必填"}
    if node is not None and not isinstance(node, str):
        return {"ok": False, "error": "node 必须是字符串"}
    try:
        return await asyncio.to_thread(netlayer.set_binding, name, node or "")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": _net_unavailable_error(exc)}


@app.get("/api/net/logs")
async def net_logs(tail: int = 200) -> dict[str, Any]:
    """mihomo 日志尾部。"""
    try:
        return await asyncio.to_thread(netlayer.logs, tail=max(1, min(int(tail), 2000)))
    except Exception as exc:  # noqa: BLE001
        return {"lines": [], "error": _net_unavailable_error(exc)}


@app.post("/api/net/action")
async def net_action(body: dict[str, Any] | None = None) -> dict[str, Any]:
    """start / stop / restart 网络层。"""
    op = (body or {}).get("op")
    try:
        return await netlayer.action(str(op or ""))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": _net_unavailable_error(exc)}


@app.get("/api/net/status")
async def net_status() -> dict[str, Any]:
    """网络层总览：可用性/进程/端口/EC/节点计数/出口，available=false 时仍 200（可观测）。"""
    try:
        st = await asyncio.to_thread(netlayer.status)
        avail = bool(netlayer.available)
        pid = st.get("pid")
        nodes_info: dict[str, Any] = {"total": 0, "alive": 0, "selected": ""}
        if avail:
            nd = await asyncio.to_thread(netlayer.nodes)
            if not nd.get("error"):
                proxies = nd.get("proxies", {}) or {}
                nodes_info["total"] = len(proxies)
                nodes_info["alive"] = sum(1 for p in proxies.values() if p.get("alive"))
                sel = ""
                try:
                    gs = (await asyncio.to_thread(netlayer.groups)).get("groups") or []
                    binds = set((await asyncio.to_thread(store.load_config, netlayer._config_path)).get("bindings") or {}) if hasattr(netlayer, "_config_path") else set()
                    pref = [g for g in gs if g.get("name") in binds] or gs
                    if pref:
                        sel = str(pref[0].get("now") or "")
                except Exception:  # noqa: BLE001
                    sel = next((n for n, p in proxies.items() if p.get("selected")), "")
                nodes_info["selected"] = sel
            _cached = getattr(netlayer, "egress_cached", None)
            eg = (_cached() if callable(_cached) else netlayer.egress_ip()) or {}
            if not eg or eg.get("error"):
                egress: dict[str, Any] = {"ip": "", "country": "", "ms": 0}
            else:
                egress = {
                    "ip": str(eg.get("ip", "")),
                    "country": str(eg.get("country", "")),
                    "ms": int(eg.get("latency_ms", 0) or 0),
                }
        else:
            egress = {"ip": "", "country": "", "ms": 0}
        return {
            "available": avail,
            "running": bool(avail and pid),
            "pid": pid,
            "mixed_port": _NET_MIXED_PORT,
            "ec_url": _NET_EC_URL,
            "nodes": nodes_info,
            "egress": egress,
            "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
    except Exception as exc:  # noqa: BLE001 - netctl 异常降级，不 5xx 崩
        return {
            "available": False,
            "running": False,
            "pid": None,
            "mixed_port": _NET_MIXED_PORT,
            "ec_url": _NET_EC_URL,
            "nodes": {"total": 0, "alive": 0, "selected": ""},
            "egress": {"ip": "", "country": "", "ms": 0},
            "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "error": _net_unavailable_error(exc),
        }


@app.get("/api/net/nodes")
async def net_nodes():
    """节点列表（happy 返回裸 list，匹配计划 schema）；available=false 时 200 + {available:false,...}
    （bare list 无处放标志位，故降级形态用对象承载 available:false，状态可观测）。"""
    try:
        if not netlayer.available:
            return {"available": False, "nodes": []}
        nd = await asyncio.to_thread(netlayer.nodes)
        if nd.get("error"):
            return {"available": False, "nodes": [], "error": str(nd["error"])}
        rows: list[dict[str, Any]] = []
        for name, p in (nd.get("proxies", {}) or {}).items():
            if not isinstance(p, dict):
                continue
            extra = p.get("extra") if isinstance(p.get("extra"), dict) else {}
            group = next((g for g, gi in extra.items() if isinstance(gi, dict) and gi.get("selected")), "")
            selected = bool(p.get("selected") or group)
            delay = _node_delay(p)
            rows.append({
                "name": name,
                "type": str(p.get("type", "")),
                "alive": bool(p.get("alive")),
                "delay_ms": delay,
                "selected": selected,
                "group": group,
                "budget_until": p.get("budget_until"),
            })
        return rows
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "nodes": [], "error": _net_unavailable_error(exc)}


@app.post("/api/net/switch")
async def net_switch(request: Request):
    """切换节点（可指定 group）。available=false → 503 + 中文提示。"""
    if not netlayer.available:
        return JSONResponse({"ok": False, "error": _net_down_hint()}, status_code=503)
    body = await request.json()
    node = str(body.get("node", "")).strip()
    group = str(body.get("group", "")).strip() or None
    if not node:
        return JSONResponse({"ok": False, "error": "node 必填"}, status_code=400)
    try:
        result = netlayer.switch(group, node)
        if inspect.isawaitable(result):
            result = await result
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": _net_unavailable_error(exc)}, status_code=503)
    if not result.get("ok"):
        return JSONResponse({"ok": False, "error": f"切换失败：{result.get('error', '未知错误')}"}, status_code=502)
    return {"ok": True, "group": group, "node": node}


@app.post("/api/net/refresh")
async def net_refresh(request: Request):
    """刷新订阅并重载。available=false → 503 + 中文提示。"""
    if not netlayer.available:
        return JSONResponse({"ok": False, "error": _net_down_hint()}, status_code=503)
    body = await request.json()
    source = str(body.get("source", "")).strip() or None
    try:
        result = netlayer.refresh(source)
        if inspect.isawaitable(result):
            result = await result
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": _net_unavailable_error(exc)}, status_code=503)
    if not result.get("ok"):
        return JSONResponse({"ok": False, "error": f"刷新失败：{result.get('error', '未知错误')}"}, status_code=502)
    return {
        "ok": True,
        "total": int(result.get("nodes", 0) or 0),
        "alive": int(result.get("nodes", 0) or 0),
        "config_path": str(result.get("path", "")),
        "reload": "proxy",
    }


@app.post("/api/net/ip")
async def net_ip():
    """出口 IP 检测。available=false → 503 + 中文提示。"""
    if not netlayer.available:
        return JSONResponse({"ok": False, "error": _net_down_hint()}, status_code=503)
    try:
        eg = await asyncio.to_thread(netlayer.egress_ip) or {}
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": _net_unavailable_error(exc)}, status_code=503)
    if eg.get("error"):
        return JSONResponse({"ok": False, "error": f"出口检测失败：{eg['error']}"}, status_code=503)
    return {
        "ip": str(eg.get("ip", "")),
        "country": str(eg.get("country", "")),
        "ms": int(eg.get("latency_ms", 0) or 0),
    }


def _declared_upstream_models(backend_name: str) -> list[str]:
    """该在线后端按 registry 声明应承载的上游模型名集合。

    归属规则（对齐选路语义）：
      1. 后端自身的 upstream_model（无则用自身键名）；
      2. 显式 backend==backend_name 的模型 → 其 upstream_model（无则键名）；
      3. 命中该后端 model_prefix 的在线模型 → 其 upstream_model（无则键名）。
    prefix 归属采用「首个匹配的在线后端」——与 _resolve_model_name 的顺序扫描一致，
    避免更特异后端（如 gemini-2.5-flash）被 catch-all（google-aistudio）重复认领。
    纯读 registry，绝不写回。
    """
    declared: set[str] = set()
    bcfg = MODELS.get(backend_name) or {}
    declared.add(str(bcfg.get("upstream_model") or backend_name))
    prefixes = [str(p).lower() for p in (bcfg.get("model_prefix") or [])]
    for name, m in MODELS.items():
        if name == backend_name:
            continue
        up = str(m.get("upstream_model") or name)
        if m.get("backend") == backend_name:
            declared.add(up)
        elif prefixes and m.get("backend") == "online":
            low = name.lower()
            if any(low.startswith(pfx) for pfx in prefixes):
                declared.add(up)
    return sorted(declared)


async def _fetch_upstream_models(backend: "Backend") -> list[str]:
    """GET {base_url}/models，返回上游实际承载的模型 id 列表（OpenAI 兼容形态）。"""
    base = backend.base()
    if not base:
        raise ValueError("base_url 为空")
    headers = backend.headers()

    async def _send(client: httpx.AsyncClient) -> httpx.Response:
        return await client.get(base + "/models", headers=headers)

    resp = await _with_proxy_fallback(backend, _send, timeout=ONLINE_PROBE_TIMEOUT)
    if resp.status_code >= 400:
        raise ValueError(f"上游 /models 返回 {resp.status_code}")
    data = resp.json()
    items = data.get("data") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("上游 /models 响应缺少 data 列表")
    return sorted(
        str(it["id"]).removeprefix("models/")
        for it in items
        if isinstance(it, dict) and it.get("id") is not None
    )


@app.get("/api/net/contract-drift")
async def net_contract_drift():
    """只读：逐个在线后端比对 registry 声明模型 vs 上游 /models 实际列表。

    declared = registry 归属该后端的上游模型；missing = 声明但上游没有；
    extra = 上游有但未声明。失败后端记 error 不抛，整体恒 200。
    绝不自动改 registry / 禁用模型——纯报告。
    """
    targets = [(name, b) for name, b in BACKENDS.items() if b.online]
    declared_map = {name: _declared_upstream_models(name) for name, _ in targets}
    actual_map = await asyncio.gather(
        *(_fetch_upstream_models(b) for _, b in targets), return_exceptions=True
    )
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    out: list[dict[str, Any]] = []
    for (name, _b), res in zip(targets, actual_map):
        entry: dict[str, Any] = {
            "backend": name,
            "declared": declared_map[name],
            "checked_at": now,
        }
        if isinstance(res, BaseException):
            entry["error"] = f"{type(res).__name__}: {res}"[:200]
        else:
            actual_set = set(res)
            declared_set = set(declared_map[name])
            entry["actual"] = res
            entry["missing"] = sorted(declared_set - actual_set)
            entry["extra"] = sorted(actual_set - declared_set)
        out.append(entry)
    return out



# ---------------------------------------------------------------------------
# 可选插件：框架端点 + NekoRouter 插件（Zen 反代 /zen/*）
# ---------------------------------------------------------------------------
_DEGENERATE_BLANK_STALL = 24  # 连续空白 delta 达到即强制分析（停滞/空白洪流加速）
_HOP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade", "content-length",
    "content-encoding", "host",
}


def _reg_data() -> dict[str, Any]:
    """registry 数据面（Registry 或测试用 plain dict）。"""
    return getattr(REG, "data", REG)


def _plugin_on(pid: str) -> bool:
    try:
        return _plugins.is_enabled(_reg_data(), pid)
    except Exception:  # noqa: BLE001
        return False


def _plugin_denied(pid: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"type": "neko.plugin_disabled", "message": f"插件未启用：{pid}"}},
        status_code=503,
    )


@app.get("/api/ui/plugins")
async def ui_plugins_list() -> dict[str, Any]:
    """插件列表（含启用状态）；供设置页与导航联动。"""
    return {"plugins": _plugins.view(_reg_data())}


@app.post("/api/ui/plugins")
async def ui_plugins_edit(request: Request) -> Any:
    """启用/停用插件：写 registry.plugins.<id>.enabled，运行时即时生效（无需重启）。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse({"error": "invalid json"}, status_code=400)
    pid = str(body.get("id") or "").strip()
    if pid not in _plugins.PLUGIN_IDS:
        return JSONResponse({"error": f"未知插件：{pid}"}, status_code=404)
    data = _reg_data()
    plugins = data.setdefault("plugins", {})
    if not isinstance(plugins, dict):
        return JSONResponse({"error": "plugins 配置损坏"}, status_code=500)
    entry = plugins.setdefault(pid, {})
    if not isinstance(entry, dict):
        return JSONResponse({"error": "plugins 配置损坏"}, status_code=500)
    entry["enabled"] = bool(body.get("enabled"))
    try:
        _registry_save()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": f"持久化失败：{exc}"[:300]}, status_code=500)
    return {"ok": True, "plugins": _plugins.view(data)}


@app.get("/api/plugins/nekorouter/status")
async def nr_status() -> Any:
    if not _plugin_on("nekorouter"):
        return _plugin_denied("nekorouter")
    cfg = _nr.cfg_of(_reg_data())
    view = _nr.stats_view(cfg)
    if not view.get("models"):
        await _nr.fetch_models(cfg)
        view = _nr.stats_view(cfg)
    return {"ok": True, "enabled": True, "config": view}


@app.get("/api/plugins/nekorouter/config")
async def nr_config_get() -> Any:
    if not _plugin_on("nekorouter"):
        return _plugin_denied("nekorouter")
    cfg = _nr.cfg_of(_reg_data())
    return {
        "config": {
            "upstream_base": cfg["upstream_base"],
            "proxy": cfg["proxy"],
            "api_key": "public" if cfg["api_key"] == "public" else "set",
            "opencode_version": cfg["opencode_version"],
            "timeout_s": cfg["timeout_s"],
        }
    }


@app.post("/api/plugins/nekorouter/config")
async def nr_config_set(request: Request) -> Any:
    if not _plugin_on("nekorouter"):
        return _plugin_denied("nekorouter")
    try:
        body = await request.json()
        patch = _nr.sanitize_config(body if isinstance(body, dict) else {})
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception:  # noqa: BLE001
        return JSONResponse({"error": "invalid json"}, status_code=400)
    if not patch:
        return JSONResponse({"error": "没有可更新的字段"}, status_code=400)
    data = _reg_data()
    plugins = data.setdefault("plugins", {})
    entry = plugins.setdefault("nekorouter", {})
    conf = entry.setdefault("config", {})
    conf.update(patch)
    try:
        _registry_save()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": f"持久化失败：{exc}"[:300]}, status_code=500)
    return {"ok": True, "config": _nr.cfg_of(data) | {"api_key": "set" if _nr.cfg_of(data)["api_key"] != "public" else "public"}}


@app.post("/api/plugins/nekorouter/test")
async def nr_test() -> Any:
    """连通性测试：拉上游 /models（canonical 两头），返回延迟与模型数。"""
    if not _plugin_on("nekorouter"):
        return _plugin_denied("nekorouter")
    cfg = _nr.cfg_of(_reg_data())
    result = await _nr.fetch_models(cfg)
    _nr.note_result(int(result.get("status") or 0), int(result.get("ms") or 0), str(result.get("error") or ""))
    return result


@app.api_route("/zen/{tail:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
async def zen_proxy(request: Request, tail: str) -> Any:
    """OpenCode(Zen) 反代：canonical 头 + 免费模型 Bearer public + SSE 透传。"""
    if not _plugin_on("nekorouter"):
        return _plugin_denied("nekorouter")
    body = await request.body()
    cfg = _nr.cfg_of(_reg_data())
    model = _nr.model_from_body(body) if request.method in ("POST", "PUT", "PATCH") else None
    # 默认只提供免费档位：付费模型直接拒绝（可在插件配置 free_only=false 解除）
    if cfg.get("free_only", True) and model and not _nr.is_free_model(model):
        _nr.note_result(403, 0, "paid_model_denied")
        return JSONResponse(
            {
                "error": {
                    "type": "neko.paid_model_denied",
                    "message": "NekoRouter 插件默认仅提供免费档位（*-free / big-pickle）；已拒绝付费模型。如确需付费模型，请把插件配置 free_only 设为 false。",
                }
            },
            status_code=403,
        )
    t0 = time.monotonic()
    try:
        client, resp = await _nr.open_upstream(
            cfg,
            method=request.method,
            tail=tail,
            body=body,
            content_type=request.headers.get("content-type", ""),
            query=request.url.query,
            model=model,
            inbound_auth=None,
        )
    except Exception as exc:  # noqa: BLE001
        ms = int((time.monotonic() - t0) * 1000)
        _nr.note_result(0, ms, f"{type(exc).__name__}: {exc}")
        return JSONResponse(
            {"error": {"type": "neko.upstream_error", "message": f"上游不可达：{exc}"[:300]}},
            status_code=502,
        )
    ms = int((time.monotonic() - t0) * 1000)
    ctype = resp.headers.get("content-type", "")
    headers = {k: v for k, v in resp.headers.items() if k.lower() not in _HOP_HEADERS}
    if "text/event-stream" in ctype.lower():
        async def _gen():
            try:
                async for chunk in resp.aiter_raw():
                    yield chunk
            finally:
                await resp.aclose()
                await client.aclose()
        _nr.note_result(resp.status_code, ms)
        return StreamingResponse(_gen(), status_code=resp.status_code, headers=headers)
    try:
        data = await resp.aread()
    finally:
        await resp.aclose()
        await client.aclose()
    # 免费档位模式下，模型列表也只透出免费模型，避免客户端选到付费档
    if cfg.get("free_only", True) and request.method == "GET" and tail.rstrip("/").endswith("models"):
        try:
            obj = json.loads(data)
            items = obj.get("data") if isinstance(obj, dict) else None
            if isinstance(items, list):
                obj["data"] = [
                    it for it in items
                    if isinstance(it, dict) and _nr.is_free_model(str(it.get("id") or ""))
                ]
                data = json.dumps(obj, ensure_ascii=False).encode()
                headers.pop("content-length", None)
        except (ValueError, TypeError):
            pass
    _nr.note_result(resp.status_code, ms)
    return Response(content=data, status_code=resp.status_code, headers=headers)


# /GP/ 镜像作用域（t14）：全部 @app./mount 注册完成后才包裸 ASGI 前缀改写层
app = _gp_scope.install(app)


def _backend_spawn_kwargs() -> dict[str, Any]:
    """后端 spawn 平台分支：POSIX 独立会话 + PDEATHSIG；Windows 新进程组（父死子不随退）。"""
    if sys.platform.startswith("win"):
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True, "preexec_fn": _die_with_parent}


if __name__ == "__main__":
    if os.environ.get("LISTEN_FDS"):
        uvicorn.run(app, fd=3, log_level="warning")
    else:
        _bind_host = os.environ.get("GATEWAY_BIND_HOST") or HOST
        uvicorn.run(app, host=_bind_host, port=PORT, log_level="warning")
