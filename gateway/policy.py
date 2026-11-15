"""gateway.policy — 错误分类器 + 重试动作矩阵（todo 6，429 裁决核心）。

纯 stdlib 模块：不 import fastapi/httpx/uvicorn/aiohttp，不 import 任何
gateway.* 模块，无 I/O。上游 429 绝不原样透传：`classify()` 只产出策略输入
（error_class），`PolicyEngine.actions_for()` 裁决当下该做什么；调用方收到
`stop` 后必须返回网关自撰 503（Retry-After + neko.upstream_error，上游原文
置于 detail）——接线在 todo 9，本模块不触碰 gateway/gateway.py。

语义约定
--------
- 动作 dict 形态：`{"kind":"retry","wait_ms":int}` / `{"kind":"next_provider"}` /
  `{"kind":"strip_and_retry"}` / `{"kind":"stop"}` / `{"kind":"blacklist_model"}` /
  `{"kind":"notify","event":str}`。
- 重试计数 cap：默认 `max_chain=2`（attempt 0/1 可重试，attempt==cap 即穷尽）；
  provider_cfg["retry"]["max"] 存在时覆盖 cap；**`max: -1` = 不限次数**（配合
  `wait_ms: 0` + `ignore_retry_after: true` 即「无限立即重试」，网关内吸收 429）。
- `retry["ignore_retry_after"]=true`：rate_limit 不采信上游 Retry-After，按 wait_ms
  执行（否则 wait_ms = int(retry_after_s*1000)，下限 100）。
- provider 覆盖：`provider_cfg["retry"]["on"][<error_class>]` 是完整动作序列，
  整体替换该类默认序列；含 retry 的序列在穷尽后若无后续动作，补
  next_provider/stop 保证终止（客户端永不卡死）。
- pinned=True：`next_provider` 一律降级为 `stop`（rate_limit/server 穷尽即 stop）。
- retry_after_s：仅 rate_limit，wait_ms = int(retry_after_s*1000)，下限 100。
- strip_and_retry：每请求最多一次（调用方用 stripped 标记跟踪）。
- blacklist_model：engine 以 on_blacklist(model, provider) 触发一次（幂等）；
  model/provider 取自 provider_cfg 的 "model" 与 "id"（或 "provider"）键。
- 确定性：同输入同输出；notifications 元素固定为 {"event","error_class","ts":0}。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

ERROR_CLASSES = (
    "rate_limit",
    "server",
    "auth",
    "model_missing",
    "bad_request",
    "timeout",
    "moderation",
    "other",
)

MODERATION_MARKERS = (
    "content policy",
    "content_filter",
    "safety",
    "moderation",
    "inappropriate",
)

RATE_LIMIT_MARKERS = (
    "rps",
    "rate",
    "throttl",
    "too many",
    "quota",
    "cooldown",
    "retry-after",
    "tpm",
)

# 各重试类统一退避阶梯（rate_limit 规格给定；server/timeout 沿用同阶梯）
_DEFAULT_BACKOFF_MS = (1000, 2000, 4000)
_RETRY_AFTER_MIN_WAIT_MS = 100

# 默认错误矩阵：每类一个有序动作序列。含 retry 的类，retry 仅在 attempt<cap 时
# 产出；穷尽后按序执行其余（then）动作。序列均以 stop / next_provider /
# strip_and_retry 终止。
DEFAULT_POLICY: dict[str, list[dict[str, Any]]] = {
    "rate_limit": [
        {"kind": "retry", "backoff_ms": list(_DEFAULT_BACKOFF_MS)},
        {"kind": "next_provider"},
        {"kind": "notify", "event": "rate_exhausted"},
    ],
    "server": [
        {"kind": "retry", "backoff_ms": list(_DEFAULT_BACKOFF_MS)},
        {"kind": "next_provider"},
    ],
    "auth": [
        {"kind": "stop"},
        {"kind": "notify", "event": "auth_fail"},
    ],
    "model_missing": [
        {"kind": "blacklist_model"},
        {"kind": "next_provider"},
    ],
    "bad_request": [
        {"kind": "strip_and_retry"},
    ],
    "timeout": [
        {"kind": "retry", "backoff_ms": list(_DEFAULT_BACKOFF_MS)},
        {"kind": "next_provider"},
    ],
    "moderation": [
        {"kind": "stop"},
        {"kind": "notify", "event": "moderation"},
    ],
    "other": [
        {"kind": "stop"},
        {"kind": "notify", "event": "upstream_error"},
    ],
}


def _looks_like_http_status(status: Any) -> bool:
    return isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599


def classify(status: int, body: str = "", exc: Exception | None = None) -> str:
    """把上游失败裁决为 8 类 error_class 之一。

    - exc 非 None 且 status 不是合法 HTTP 状态码（连接层：0/None）→ "timeout"
    - 429 → "rate_limit"
    - 401/403 → "auth"（永不重试）
    - 404 → "model_missing"
    - 500-599 → body 含限流标记则 "rate_limit"，否则 "server"
    - 400/422 → body 含审核标记则 "moderation"，否则 "bad_request"
    - 其余 → "other"
    """
    if exc is not None and not _looks_like_http_status(status):
        return "timeout"
    low = (body or "").lower()
    if status == 429:
        return "rate_limit"
    if status in (401, 403):
        return "auth"
    if status == 404:
        return "model_missing"
    if 500 <= status <= 599:
        if any(m in low for m in RATE_LIMIT_MARKERS):
            return "rate_limit"
        return "server"
    if status in (400, 422):
        if any(m in low for m in MODERATION_MARKERS):
            return "moderation"
        return "bad_request"
    return "other"


class PolicyEngine:
    """per-provider 策略引擎：给定 error_class 与请求上下文，裁决当下动作。

    provider_cfg 可携带：
      {"id": <provider>, "model": <model>,
       "retry": {"max": int, "on": {<error_class>: [action dict, ...]}}}
    解析出的策略 = DEFAULT_POLICY，按类被 retry.on 覆盖，重试次数由 max 封顶
    （缺省 max_chain=2）。
    """

    def __init__(
        self,
        provider_cfg: dict | None = None,
        *,
        max_chain: int = 2,
        on_blacklist: Callable | None = None,
    ) -> None:
        cfg = provider_cfg or {}
        retry_cfg = cfg.get("retry") or {}
        self._cap = int(retry_cfg.get("max", max_chain))
        self._overrides: dict[str, list[dict[str, Any]]] = {
            str(k): list(v) for k, v in (retry_cfg.get("on") or {}).items()
        }
        self.model: Any = cfg.get("model")
        self.provider: Any = cfg.get("id") if cfg.get("id") is not None else cfg.get("provider")
        self._backoff_cap_ms = int(retry_cfg.get("backoff_cap_ms") or 0)
        # 「立即重试」：不采信上游 Retry-After（配合 wait_ms=0 + max=-1 为无限立即重试）
        self._ignore_retry_after = retry_cfg.get("ignore_retry_after") is True
        self._on_blacklist = on_blacklist
        self._blacklisted: set[tuple[Any, Any]] = set()
        # 确定性记录：同输入同输出；ts 恒 0（调用方接线后替换为真实时间戳）
        self.notifications: list[dict[str, Any]] = []

    # -- 内部 ----------------------------------------------------------------

    def _wait_ms(
        self,
        spec: dict[str, Any],
        error_class: str,
        attempt: int,
        retry_after_s: float | None,
    ) -> int:
        # ignore_retry_after=True 时不采信上游 Retry-After（用于「立即重试」策略）
        if (
            retry_after_s is not None
            and error_class == "rate_limit"
            and not self._ignore_retry_after
        ):
            wait = max(int(retry_after_s * 1000), _RETRY_AFTER_MIN_WAIT_MS)
        elif spec.get("wait_ms") is not None:
            wait = int(spec["wait_ms"])
        else:
            ladder = spec.get("backoff_ms") or list(_DEFAULT_BACKOFF_MS)
            wait = int(ladder[attempt] if attempt < len(ladder) else ladder[-1])
        if self._backoff_cap_ms:
            wait = min(wait, self._backoff_cap_ms)
        return wait

    def _blacklist_once(self) -> None:
        if self._on_blacklist is None:
            return
        key = (self.model, self.provider)
        if key in self._blacklisted:
            return
        self._blacklisted.add(key)
        self._on_blacklist(self.model, self.provider)

    def _sequence_for(self, error_class: str) -> list[dict[str, Any]]:
        if error_class in self._overrides:
            return self._overrides[error_class]
        seq = DEFAULT_POLICY.get(error_class)
        if seq is None:
            seq = DEFAULT_POLICY["other"]
        return seq

    # -- 对外 ----------------------------------------------------------------

    def actions_for(
        self,
        error_class: str,
        *,
        attempt: int = 0,
        pinned: bool = False,
        retry_after_s: float | None = None,
        stripped: bool = False,
    ) -> list[dict[str, Any]]:
        """返回当下该执行的动作列表（同一输入恒同一输出）。

        retry 类：attempt < cap → 仅 [retry(wait_ms)]；穷尽 → then 动作。
        终止类：按序产出；pinned 时 next_provider 降级 stop；
        收到 stop 的调用方必须返回网关自撰 503，绝不透传上游 429。
        """
        out: list[dict[str, Any]] = []
        for spec in self._sequence_for(error_class):
            kind = spec.get("kind")
            if kind == "retry":
                if self._cap < 0 or attempt < self._cap:  # max=-1 → 不限次数
                    out.append(
                        {
                            "kind": "retry",
                            "wait_ms": self._wait_ms(spec, error_class, attempt, retry_after_s),
                        }
                    )
                    return out
                continue  # 已穷尽：跳过 retry 槽位，执行 then 动作
            if kind == "next_provider":
                out.append({"kind": "stop" if pinned else "next_provider"})
            elif kind == "stop":
                out.append({"kind": "stop"})
            elif kind == "strip_and_retry":
                out.append({"kind": "strip_and_retry"} if not stripped else {"kind": "stop"})
            elif kind == "blacklist_model":
                self._blacklist_once()
                out.append({"kind": "blacklist_model"})
            elif kind == "notify":
                event = spec.get("event", "upstream_error")
                self.notifications.append({"event": event, "error_class": error_class, "ts": 0})
                out.append({"kind": "notify", "event": event})
            else:
                out.append(dict(spec))
        if not out:  # 纯 retry 覆盖序列穷尽后仍需终止
            out.append({"kind": "stop" if pinned else "next_provider"})
        return out
