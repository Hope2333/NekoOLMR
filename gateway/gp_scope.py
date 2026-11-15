"""gateway.gp_scope — /GP/ 镜像 API 作用域（t14）。

把「编组提供者的 API」与「整体 API」在 URL 上分开：

    http://127.0.0.1:8100/v1/...   → 整体面（全部 45 成员名 + 本地 + 团组 + 注入工具）
    http://127.0.0.1:8100/GP/v1/... → GP 专属面（只暴露编组后的 canonical 模型）

实现方式（低风险）：**ASGI 前缀改写 + contextvar**，不复制路由。
- 请求路径 ``/GP/<rest>`` 被改写为 ``/<rest>`` 并置 ``GP_SCOPE=True``；
  处理器只在少数「作用域感知点」读这个 contextvar：
  ① ``/v1/models`` 列表（GP 面只列 canonical）；
  ② 各入口的模型解析（canonical ↔ 团队成员）；
  ③ 错误文案（GP 模型不存在）。
- 路由表本身零改动 → 18 个 /api/net、/api/ui 契约不受影响。
- 裸 ``/GP`` → 307 重定向到 ``/GP/v1/models``。

纯逻辑模块：不 import fastapi/httpx/gateway.gateway。中间件是裸 ASGI 函数
（不依赖 starlette API），``install(app)`` 仅调用 ``app.middleware("asgi")``。
"""
from __future__ import annotations

from contextvars import ContextVar
from typing import Any

# 双模式导入（对齐 gateway.py：生产脚本模式 `gateway` 包半初始化会炸，需顶层回落）：
# 测试（包模式）走 `from gateway import teams`；生产（脚本模式，CWD=gateway 目录）走 `import teams`。
try:
    from gateway import teams as _teams  # noqa: E402
except ImportError:
    import teams as _teams  # type: ignore[no-redef]  # noqa: E402

#: 当前请求是否处于 /GP/ 作用域（由 ASGI 中间件置位）。
GP_SCOPE: ContextVar[bool] = ContextVar("neko_gp_scope", default=False)


def is_gp() -> bool:
    """当前请求是否 /GP/ 作用域。"""
    return GP_SCOPE.get()


# ---- canonical ↔ 成员 解析 --------------------------------------------------


def _canon_of(model: Any) -> tuple[str, bool]:
    """模型名 → (canonical, 是否带 GP/ 前缀)。裸名与 GP/前缀都归一到团队 id。"""
    m = str(model or "").strip()
    if m.startswith("GP/"):
        return m[3:].strip(), True
    return m, False


def translate(registry: Any, model: Any, ctx_hint: int = 0,
              health: dict[str, float] | None = None) -> tuple[str | None, str | None]:
    """GP 作用域内把模型名解析成团队成员。

    返回 ``(成员模型名, 错误文案)``；两者至多一个非 None。

    - ``GP/<canon>``：canon 非 gp 团队 → 错误「GP 模型不存在」；
      是 gp 团队但无可用成员 → 错误；否则返回选中成员。
    - 裸名命中某个 gp 团队 id → 选成员；否则 **(None, None)** 放行
      （交给整体 resolve，保持非 GP 行为零影响）。
    - model 为 None → (None, None)（走默认模型）。
    - ``health``：探活冷却（模型名 → 冷却结束 monotonic），传给成员选择做冷却过滤。
    """
    if model is None:
        return None, None
    canon, prefixed = _canon_of(model)
    if not canon:
        return (None, f"GP 模型不存在: {model}") if prefixed else (None, None)
    team = _teams.get_team(registry, canon)
    if team is None or team.get("kind") != "gp":
        if prefixed:
            return None, f"GP 模型不存在: GP/{canon}"
        return None, None  # 裸名非 gp 团队 → 放行整体解析
    member, reason = _teams.select_member(team, registry, ctx_hint=ctx_hint, health=health)
    if member is None:
        return None, f"GP 模型 {canon} 无可用成员（{reason}）"
    return str(member["model"]), None


# ---- /v1/models 的 GP 视图 --------------------------------------------------


def canonical_names(registry: Any) -> list[str]:
    """全部 kind=gp 团队的 canonical 名（升序）。"""
    return sorted(tid for tid, t in _teams.list_teams(registry).items() if t.get("kind") == "gp")


def _member_names(team: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for raw in team.get("members") or []:
        ref = raw.get("ref") if isinstance(raw, dict) else raw
        if not isinstance(ref, str) or not ref:
            continue
        name = ref.split(":", 1)[-1]
        if name and name not in out:
            out.append(name)
    return out


def model_cards(registry: Any, models: dict[str, Any], owned_by: str = "neko-olmr/gp") -> list[dict[str, Any]]:
    """GP 面的模型列表：每个 kind=gp 的团队一张卡，id = ``GP/<canonical>``。

    不含任何成员名（GP 作用域隔离）；ctx 取成员中最大 ctx；
    有成员带 mmproj/vision 能力则标注 vision。
    """
    cards: list[dict[str, Any]] = []
    for canon, team in sorted(_teams.list_teams(registry).items()):
        if team.get("kind") != "gp":
            continue
        cards.append(_card_for(registry, models, canon, team, owned_by))
    return cards


def _card_for(registry: Any, models: dict[str, Any], canon: str, team: dict[str, Any],
              owned_by: str) -> dict[str, Any]:
    names = _member_names(team)
    ctxs = [int((models.get(n) or {}).get("ctx") or 0) for n in names]
    ctx = max([c for c in ctxs if c > 0], default=0)
    vision = any(
        (models.get(n) or {}).get("mmproj") or (models.get(n) or {}).get("kind") == "vision"
        for n in names
    )
    return {
        "id": f"GP/{canon}",
        "object": "model",
        "created": 0,
        "owned_by": owned_by,
        "context_length": ctx or 32768,
        "capabilities": ["completion", "chat"] + (["vision"] if vision else []),
        "meta": {"kind": "gp", "members": len(names)},
    }


def passthrough_teams(registry: Any) -> list[tuple[str, dict[str, Any]]]:
    """kind=gp 且 passthrough=True 的团队（升序）——整体面透传名单。"""
    out: list[tuple[str, dict[str, Any]]] = []
    for tid, team in sorted(_teams.list_teams(registry).items()):
        if team.get("kind") == "gp" and team.get("passthrough"):
            out.append((tid, team))
    return out


def passthrough_alias_cards(registry: Any, models: dict[str, Any],
                            owned_by: str = "neko-olmr/gp") -> list[dict[str, Any]]:
    """整体面 /v1/models 的透传卡：仅 passthrough=True 的 gp 团队。

    默认全 False → 返回空列表（整体面 45 不变，零回归锚点）。
    """
    return [_card_for(registry, models, canon, team, owned_by)
            for canon, team in passthrough_teams(registry)]


# ---- ASGI 前缀改写中间件 ----------------------------------------------------

#: /GP 前缀长度（"/GP"）。
_GP_PREFIX = "/GP"


def install(app: Any) -> Any:
    """把 app 包上 /GP 前缀改写层，返回包装后的 ASGI 应用。

    调用方必须重新绑定：``app = gp_scope.install(app)``。
    纯裸 ASGI（不依赖 starlette/middleware 注册机制）；幂等——已包过则原样返回。
    """
    if getattr(app, "_gp_scope_installed", False):
        return app

    inner = app

    async def gp_mw(scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await inner(scope, receive, send)
            return
        path = scope.get("path") or ""
        if path == _GP_PREFIX:
            await send({
                "type": "http.response.start",
                "status": 307,
                "headers": [(b"location", b"/GP/v1/models"), (b"content-length", b"0")],
            })
            await send({"type": "http.response.body", "body": b""})
            return
        if not path.startswith(_GP_PREFIX + "/"):
            await inner(scope, receive, send)
            return
        token = GP_SCOPE.set(True)
        scope["path"] = path[len(_GP_PREFIX):]  # "/GP/v1/x" -> "/v1/x"
        try:
            await inner(scope, receive, send)
        finally:
            GP_SCOPE.reset(token)

    gp_mw._gp_scope_installed = True
    return gp_mw
