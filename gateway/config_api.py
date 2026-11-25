"""配置编辑器的纯逻辑层：schema / handbook / completion / lint。

设计意图：三模式（蓝图/积木/文本）共享同一份 spec，后端只提供"编辑辅助能力"，
不持有状态、不 import gateway（避免双模式导入循环）。gateway.py 用薄端点包装本模块。

文本模式的用户数据就是一个 JSON 对象：
    {
      "label": "...", "hint": "...", "ctx_range": [0, 0],
      "retry": {...}, "limits": {...}, "notify": {...},
      "graph": {"nodes": [...], "edges": [...]}
    }
"""
from __future__ import annotations

import json
import re
from typing import Any

# ---------------------------------------------------------------- schema（供编辑器补全/校验/handbook）

ERROR_CLASSES = (
    "rate_limit", "server", "auth", "model_missing",
    "bad_request", "timeout", "moderation", "other",
)
ACTION_KINDS = (
    "retry", "next_provider", "stop",
    "strip_and_retry", "blacklist_model", "notify",
)
NODE_TYPES = ("trigger", "condition", "action", "hedge", "budget", "limits")

# 字段元数据：type / default / enum / doc（handbook 正文）
FIELDS: dict[str, dict[str, Any]] = {
    "label": {"type": "string", "doc": "配置显示名称，例如「夜间加速」。"},
    "hint": {"type": "string", "doc": "一句话说明这套规则解决什么问题，仅作展示。"},
    "ctx_range": {
        "type": "[int, int]", "default": [0, 0],
        "doc": "上下文窗口区间 [下界, 上界]。下界为硬门槛（低于则不选该成员），上界为软偏好；[0,0] 表示不限。",
    },
    "retry": {
        "type": "object", "doc": "重试策略对象。max=-1 表示无限；on 为「错误类 → 动作链」映射。",
        "children": {
            "max": {"type": "int", "default": -1, "doc": "最大重试次数。-1=无限，0=不重试。"},
            "backoff_cap_ms": {"type": "int", "doc": "退避上限（毫秒），限制单步等待。"},
            "cooldown_cap_s": {"type": "int", "doc": "冷却上限（秒）。"},
            "ignore_retry_after": {"type": "bool", "doc": "忽略上游 Retry-After 头。"},
            "no_cooldown": {"type": "bool", "doc": "禁用冷却：429/5xx 后立即重试，不标记后端冷却。"},
            "hedge": {
                "type": "object", "doc": "对冲（并行替补）配置。首个成功即撤销其余在飞请求。",
                "children": {
                    "n": {"type": "int", "default": 2, "doc": "替补路数（含主请求）。accelerate 预设用 4。"},
                    "delay_ms": {"type": "int", "default": 320, "doc": "固定错峰间隔（毫秒）。"},
                    "adaptive": {"type": "bool", "doc": "自适应错峰：按最近 P50 延迟计算间隔。"},
                    "min_delay_ms": {"type": "int", "doc": "自适应错峰下限。"},
                    "max_delay_ms": {"type": "int", "doc": "自适应错峰上限。"},
                    "max_parallel": {"type": "int", "doc": "在飞请求硬上限。"},
                    "escalate_after": {"type": "int", "doc": "429 累计达该值后升档到更多路。"},
                },
            },
            "budget": {
                "type": "object", "doc": "重试预算护栏，防止无限放大请求。",
                "children": {
                    "max_wall_s": {"type": "int", "default": 120, "doc": "总墙钟预算（秒）。"},
                    "max_waves": {"type": "int", "default": 120, "doc": "最大重试轮数（轮≠路）。"},
                    "max_parallel": {"type": "int", "doc": "并行替补上限。"},
                },
            },
            "on": {
                "type": "object", "doc": "错误类 → 动作链。键为 8 个错误类之一，值为动作对象数组。",
                "enum_keys": list(ERROR_CLASSES),
                "child_enum": list(ACTION_KINDS),
            },
        },
    },
    "limits": {
        "type": "object", "doc": "限流配置（按 provider+account 分桶）。",
        "children": {
            "rpm": {"type": "int", "doc": "每分钟请求数上限。"},
            "tpm": {"type": "int", "doc": "每分钟 token 上限。"},
            "concurrency": {"type": "int", "doc": "并发上限。"},
        },
    },
    "notify": {
        "type": "object", "doc": "通知配置。events 为要通知的事件名数组，webhook 为回调 URL。",
        "children": {
            "events": {"type": "string[]", "doc": "事件名数组，如 rate_exhausted/auth_fail。"},
            "webhook": {"type": "string", "doc": "webhook URL（可选）。"},
        },
    },
    "graph": {
        "type": "object", "doc": "蓝图节点图：nodes[{id,type,x,y,props}] + edges[{from,to}]。与 retry/limits 二选一或共存（graph 编译时覆盖）。",
        "enum_node_types": list(NODE_TYPES),
    },
}


def schema_view() -> dict[str, Any]:
    """供前端编辑器消费的完整 schema（字段元数据 + 枚举 + 预设名）。含 handbook 摘要。"""
    return {
        "fields": FIELDS,
        "error_classes": list(ERROR_CLASSES),
        "action_kinds": list(ACTION_KINDS),
        "node_types": list(NODE_TYPES),
        "presets": ["instant", "accelerate", "hedged", "backoff", "cost-saver", "strict", "off"],
    }


def handbook(key: str) -> dict[str, Any]:
    """按点分路径返回字段手册：{key, title, type, default, doc, children}。"""
    parts = [p for p in str(key or "").split(".") if p]
    node: Any = FIELDS
    for p in parts:
        if not isinstance(node, dict):
            return {"key": key, "title": key, "doc": "未知字段", "found": False}
        if p in node:
            node = node[p]
        elif isinstance(node.get("children"), dict) and p in node["children"]:
            node = node["children"][p]
        elif node.get("type") == "object":
            return {"key": key, "title": key, "doc": f"「{p}」不是已知字段；用 Tab 查看候选。", "found": False}
        else:
            return {"key": key, "title": key, "doc": "未知字段", "found": False}
    if not isinstance(node, dict):
        return {"key": key, "title": key, "doc": "未知字段", "found": False}
    return {
        "key": key,
        "title": parts[-1] if parts else "配置",
        "type": node.get("type", "any"),
        "default": node.get("default"),
        "doc": node.get("doc", ""),
        "children": sorted(node.get("children", {}).keys()),
        "enum_keys": node.get("enum_keys") or [],
        "child_enum": node.get("child_enum") or [],
        "found": True,
    }


# ---------------------------------------------------------------- completion（LSP 式候选）

def _key_path_before(text: str, pos: int) -> tuple[list[str], str]:
    """从光标前的前缀推断父键路径与当前词干。

    '{"retry": {"ma'          → (['retry'], 'ma')
    '{"retry": {"hedge": {"ad' → (['retry','hedge'], 'ad')
    'retry.hedge.'             → (['retry','hedge'], '')
    """
    prefix = text[:max(0, min(pos, len(text)))]
    # 点分路径（Agent 友好写法）
    dm = re.search(r"([\w.]*)$", prefix)
    raw = dm.group(1) if dm else ""
    if raw and "." in raw and not re.search(r'"\w+"\s*:', prefix[-len(raw) - 2 :]):
        parts = raw.split(".")
        return parts[:-1], parts[-1]
    # JSON 写法：用花括号栈找当前仍打开的对象；每个 { 前最近的 "key": 即该层名字。
    # 只取未闭合的对象，避免把已闭合的 "graph": {...} 也算进路径。
    stack: list[str] = []
    for m in re.finditer(r'"(\w+)"\s*:\s*\{|\{|\}', prefix):
        if m.group(1) is not None:
            stack.append(m.group(1))
        elif m.group(0) == "{":
            stack.append("")
        elif m.group(0) == "}" and stack:
            stack.pop()
    parents = [p for p in stack if p]
    tail = prefix[prefix.rfind("{") + 1 :] if "{" in prefix else prefix
    sm = re.search(r'"?([\w.]*)$', tail)
    stem = sm.group(1) if sm else ""
    return parents, stem


def _resolve(parts: list[str]) -> Any:
    node: Any = FIELDS
    for p in parts:
        if not isinstance(node, dict):
            return None
        if p in node:
            node = node[p]
        elif isinstance(node.get("children"), dict) and p in node["children"]:
            node = node["children"][p]
        else:
            return None
    return node


def complete(text: str, pos: int) -> dict[str, Any]:
    """文本编辑器补全：按光标前的键路径给出字段/枚举/动作候选。

    返回 {items:[{label,kind,insert,doc}], prefix}。kind ∈ field|enum|value|node|action。
    """
    parts, stem = _key_path_before(text, pos)
    parent = _resolve(parts) if parts else FIELDS
    if parent is None:
        parent = FIELDS
    items: list[dict[str, Any]] = []

    def add(label: str, kind: str, insert: str, doc: str = "") -> None:
        if label.lower().startswith(stem.lower()):
            items.append({"label": label, "kind": kind, "insert": insert, "doc": doc})

    if isinstance(parent, dict):
        for k, meta in parent.get("children", {}).items():
            add(k, "field", k, str(meta.get("doc", ""))[:120])
        for k in parent.get("enum_keys", []) or []:
            add(k, "enum", f'"{k}": []', "错误类")
        for k in parent.get("child_enum", []) or []:
            add(k, "action", f'{{"kind": "{k}"}}', "动作")
        for k in parent.get("enum_node_types", []) or []:
            add(k, "node", f'{{"type": "{k}"}}', "节点类型")

    # 顶层：预设快捷片段
    if not parts and not stem:
        for p in ("instant", "accelerate", "hedged", "backoff"):
            add(f"preset:{p}", "value", f'"preset": "{p}"', "预设快捷方式")

    return {"items": items[:40], "prefix": stem}


# ---------------------------------------------------------------- lint（文本 → 诊断）

def lint(text: str) -> dict[str, Any]:
    """校验配置文本。返回 {ok, diagnostics:[{line,col,severity,message}]}。

    分两层：JSON 语法（定位行列）+ 结构校验（字段类型/枚举/graph 编译）。
    结构校验刻意宽松——只报硬错误，避免把合法扩展字段判死。
    """
    diags: list[dict[str, Any]] = []

    def diag(line: int, col: int, severity: str, message: str) -> None:
        diags.append({"line": line, "col": col, "severity": severity, "message": message})

    if not text or not text.strip():
        return {"ok": False, "diagnostics": [{"line": 1, "col": 1, "severity": "error", "message": "配置为空"}]}

    try:
        spec = json.loads(text)
    except json.JSONDecodeError as e:
        # 把字符偏移换算成行列
        before = text[:e.pos]
        line = before.count("\n") + 1
        col = e.pos - (before.rfind("\n") + 1) + 1
        diag(line, col, "error", f"JSON 语法：{e.msg}")
        return {"ok": False, "diagnostics": diags}

    if not isinstance(spec, dict):
        diag(1, 1, "error", "配置根节点必须是对象")
        return {"ok": False, "diagnostics": diags}

    # 顶层字段类型
    for key, meta in FIELDS.items():
        if key not in spec:
            continue
        val = spec[key]
        typ = meta.get("type", "")
        if typ == "object" and not isinstance(val, dict):
            diag(1, 1, "error", f"{key} 必须是对象")
        if typ == "string" and not isinstance(val, str):
            diag(1, 1, "error", f"{key} 必须是字符串")
        if typ == "[int, int]" and (not isinstance(val, list) or len(val) != 2):
            diag(1, 1, "error", f"{key} 必须是 [int, int]")

    # graph 结构：尝试编译（用纯 bluegraph，不依赖 gateway）
    graph = spec.get("graph")
    if graph is not None:
        try:
            from gateway import bluegraph as bg  # 脚本模式回落
        except ImportError:
            import bluegraph as bg  # type: ignore
        if isinstance(graph, dict):
            clean, err = bg.validate_graph(graph)
            if err or clean is None:
                diag(1, 1, "error", f"graph: {err or '结构非法'}")
            else:
                compiled, cerr = bg.compile_graph(clean)
                if cerr or compiled is None:
                    diag(1, 1, "error", f"graph 编译: {cerr or '失败'}")

    # retry.on 错误类白名单
    retry = spec.get("retry")
    if isinstance(retry, dict) and isinstance(retry.get("on"), dict):
        for cls in retry["on"]:
            if cls not in ERROR_CLASSES:
                diag(1, 1, "warning", f"未知错误类「{cls}」，可能被忽略")

    return {"ok": not any(d["severity"] == "error" for d in diags), "diagnostics": diags}
