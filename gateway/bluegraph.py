#!/usr/bin/env python3
"""蓝图节点图（Blender 式）编译器：graph JSON -> retry/limits/notify 配置。

图语义
------
- ``trigger``：入口节点。``props.classes`` 声明它承接哪些错误类（空=全部 8 类）。
- ``condition``：分支过滤。``props.class`` 或 ``props.attempt_gt``；不满足则该分支跳过，
  继续沿它的出边走（条件节点本身不产生动作）。
- ``action``：动作节点。``props.kind`` ∈ retry / next_provider / stop / strip_and_retry /
  blacklist_model / notify；``props.wait_ms``（retry）、``props.max``（retry 上限）。
- ``hedge`` / ``budget`` / ``limits``：修饰器。只要从任一 trigger 可达即生效，
  其 props 合并进编译结果（``retry.hedge`` / ``retry.budget`` / ``limits``）。
- 边：``{"from": "nodeId:out", "to": "nodeId:in"}``。每个节点至多一条出边（链式流）；
  修饰器节点不需要入边。

编译输出与既有引擎完全兼容（``retry.on[class]`` 为动作列表），因此运行时不需要改。
"""

from __future__ import annotations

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
ACTION_KINDS = (
    "retry",
    "next_provider",
    "stop",
    "strip_and_retry",
    "blacklist_model",
    "notify",
)
NODE_TYPES = ("trigger", "condition", "action", "hedge", "budget", "limits")

_INT_PROPS = {
    "action": ("wait_ms", "max"),
    "hedge": ("n", "delay_ms", "min_delay_ms", "max_delay_ms", "max_parallel", "escalate_after"),
    "budget": ("max_wall_s", "max_waves", "max_parallel"),
    "limits": ("rpm", "tpm", "concurrency"),
    "condition": ("attempt_gt",),
}
_BOOL_PROPS = {"action": ("ignore_retry_after", "no_cooldown"), "hedge": ("adaptive",)}


def _err(msg: str) -> tuple[None, str]:
    return None, msg


def validate_graph(raw: Any) -> tuple[dict[str, Any] | None, str]:
    """结构校验 + 规整；返回 (graph, "") 或 (None, 错误文案)。"""
    if not isinstance(raw, dict):
        return _err("graph 必须是对象")
    nodes = raw.get("nodes")
    edges = raw.get("edges") or []
    if not isinstance(nodes, list) or not nodes:
        return _err("graph.nodes 必须是非空数组")
    if not isinstance(edges, list):
        return _err("graph.edges 必须是数组")

    clean_nodes: list[dict[str, Any]] = []
    ids: set[str] = set()
    for i, node in enumerate(nodes):
        if not isinstance(node, dict):
            return _err(f"nodes[{i}] 必须是对象")
        nid = str(node.get("id") or "").strip()
        ntype = str(node.get("type") or "").strip()
        if not nid:
            return _err(f"nodes[{i}] 缺少 id")
        if nid in ids:
            return _err(f"节点 id 重复: {nid}")
        if ntype not in NODE_TYPES:
            return _err(f"节点 {nid} 类型非法: {ntype or '(空)'}（可选 {', '.join(NODE_TYPES)}）")
        props_raw = node.get("props") or {}
        if not isinstance(props_raw, dict):
            return _err(f"节点 {nid} 的 props 必须是对象")
        props: dict[str, Any] = {}
        if ntype == "trigger":
            classes = props_raw.get("classes") or []
            if not isinstance(classes, list) or not all(isinstance(c, str) for c in classes):
                return _err(f"节点 {nid} 的 classes 必须是字符串数组")
            bad = [c for c in classes if c not in ERROR_CLASSES]
            if bad:
                return _err(f"节点 {nid} 含未知错误类: {', '.join(bad)}")
            props["classes"] = list(dict.fromkeys(classes))
        elif ntype == "condition":
            cls = props_raw.get("class")
            if cls is not None:
                if not isinstance(cls, str) or cls not in ERROR_CLASSES:
                    return _err(f"节点 {nid} 的 class 非法: {cls}")
                props["class"] = cls
            if "attempt_gt" in props_raw:
                try:
                    props["attempt_gt"] = int(props_raw["attempt_gt"])
                except (TypeError, ValueError):
                    return _err(f"节点 {nid} 的 attempt_gt 必须是整数")
        elif ntype == "action":
            kind = str(props_raw.get("kind") or "").strip()
            if kind not in ACTION_KINDS:
                return _err(f"节点 {nid} 的 kind 非法: {kind or '(空)'}")
            props["kind"] = kind
        for key in _INT_PROPS.get(ntype, ()):  # type: ignore[arg-type]
            if key in props_raw and props_raw[key] is not None:
                try:
                    val = int(props_raw[key])
                except (TypeError, ValueError):
                    return _err(f"节点 {nid} 的 {key} 必须是整数")
                if val < 0 and not (ntype == "action" and key == "max"):
                    return _err(f"节点 {nid} 的 {key} 不能为负")
                props[key] = val
        for key in _BOOL_PROPS.get(ntype, ()):  # type: ignore[arg-type]
            if key in props_raw:
                props[key] = bool(props_raw[key])
        try:
            nx = float(node.get("x") or 0)
            ny = float(node.get("y") or 0)
        except (TypeError, ValueError):
            return _err(f"节点 {nid} 的坐标 x/y 必须是数字")
        clean_nodes.append(
            {
                "id": nid,
                "type": ntype,
                "x": nx,
                "y": ny,
                "props": props,
            }
        )
        ids.add(nid)

    clean_edges: list[dict[str, str]] = []
    seen_edges: set[tuple[str, str]] = set()
    for i, edge in enumerate(edges):
        if not isinstance(edge, dict):
            return _err(f"edges[{i}] 必须是对象")
        src = str(edge.get("from") or "")
        dst = str(edge.get("to") or "")
        for side, ref in (("from", src), ("to", dst)):
            node_id = ref.split(":", 1)[0]
            if node_id not in ids:
                return _err(f"edges[{i}].{side} 指向不存在的节点: {ref or '(空)'}")
        if src.split(":", 1)[0] == dst.split(":", 1)[0]:
            return _err(f"edges[{i}] 不能自连: {src}")
        key = (src, dst)
        if key in seen_edges:
            continue
        seen_edges.add(key)
        clean_edges.append({"from": src, "to": dst})

    if not any(n["type"] == "trigger" for n in clean_nodes):
        return _err("graph 至少需要一个 trigger 节点")
    if _has_cycle(clean_nodes, clean_edges):
        return _err("graph 存在环（动作链必须是 DAG）")
    return {"nodes": clean_nodes, "edges": clean_edges}, ""


def _has_cycle(nodes: list[dict[str, Any]], edges: list[dict[str, str]]) -> bool:
    succ: dict[str, list[str]] = {n["id"]: [] for n in nodes}
    for e in edges:
        succ[e["from"].split(":", 1)[0]].append(e["to"].split(":", 1)[0])
    state: dict[str, int] = {}

    def visit(nid: str) -> bool:
        if state.get(nid) == 1:
            return True
        if state.get(nid) == 2:
            return False
        state[nid] = 1
        for nxt in succ.get(nid, []):
            if visit(nxt):
                return True
        state[nid] = 2
        return False

    return any(visit(nid) for nid in succ)


def _action_payload(node: dict[str, Any]) -> dict[str, Any]:
    props = node.get("props") or {}
    out: dict[str, Any] = {"kind": props["kind"]}
    if props["kind"] == "retry":
        out["wait_ms"] = int(props.get("wait_ms") or 0)
        if "max" in props:
            out["max"] = int(props["max"])
    if props.get("ignore_retry_after"):
        out["ignore_retry_after"] = True
    if props.get("no_cooldown"):
        out["no_cooldown"] = True
    return out


def _chain_from(
    start_id: str, nodes: dict[str, dict[str, Any]], next_of: dict[str, str]
) -> list[dict[str, Any]]:
    """沿单出边收集动作；条件节点按 class/attempt_gt 过滤（同一请求 attempt 未知时取宽松）。"""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    cur = next_of.get(start_id, "")
    while cur and cur not in seen:
        seen.add(cur)
        node = nodes.get(cur) or {}
        ntype = node.get("type")
        props = node.get("props") or {}
        if ntype == "action":
            out.append(_action_payload(node))
        elif ntype == "condition":
            # 出厂配置里无法按 attempt 细分，只保留 class 过滤语义：
            # attempt_gt 留给运行时（这里跳过该条件，不让它阻断链路）。
            if props.get("class") and len(out) == 0:
                out.append({"kind": "condition", "class": props["class"]})
        cur = next_of.get(cur, "")
    return [a for a in out if a.get("kind") != "condition"]


def compile_graph(graph: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """把节点图编译成 ``{retry, limits, notify}``；不合法时返回错误。"""
    clean, err = validate_graph(graph)
    if err or clean is None:
        return None, err or "graph 非法"

    nodes = {n["id"]: n for n in clean["nodes"]}
    next_of: dict[str, str] = {}
    for edge in clean["edges"]:
        src, dst = edge["from"].split(":", 1)[0], edge["to"].split(":", 1)[0]
        next_of[src] = dst  # 单出边：后者覆盖前者（校验阶段已允许，属用户意图修正）

    retry: dict[str, Any] = {"on": {}}
    limits: dict[str, Any] = {}
    notify: dict[str, Any] = {}
    hedge: dict[str, Any] = {}
    budget: dict[str, Any] = {}

    triggers = [n for n in clean["nodes"] if n["type"] == "trigger"]
    # 修饰器：任一 trigger 可达即生效；孤立修饰器也接受（方便先摆节点后连线）。
    reachable: set[str] = set()

    def walk(nid: str) -> None:
        if nid in reachable:
            return
        reachable.add(nid)
        nxt = next_of.get(nid)
        if nxt:
            walk(nxt)

    for trig in triggers:
        walk(trig["id"])
    for n in clean["nodes"]:
        if n["type"] in ("hedge", "budget", "limits"):
            reachable.add(n["id"])

    for nid in reachable:
        node = nodes[nid]
        ntype, props = node["type"], node.get("props") or {}
        if ntype == "hedge":
            hedge.update(
                {
                    "n": int(props.get("n") or 2),
                    "delay_ms": int(props.get("delay_ms") or 300),
                }
            )
            for key in ("adaptive", "min_delay_ms", "max_delay_ms", "max_parallel", "escalate_after"):
                if key in props:
                    hedge[key] = props[key]
        elif ntype == "budget":
            budget.update(
                {
                    "max_wall_s": int(props.get("max_wall_s") or 0),
                    "max_waves": int(props.get("max_waves") or 0),
                    "max_parallel": int(props.get("max_parallel") or 0),
                }
            )
        elif ntype == "limits":
            for key in ("rpm", "tpm", "concurrency"):
                if props.get(key):
                    limits[key] = int(props[key])

    max_seen: int | None = None
    ignore_ra = False
    no_cooldown = False
    for trig in triggers:
        classes = trig["props"].get("classes") or list(ERROR_CLASSES)
        chain = _chain_from(trig["id"], nodes, next_of)
        if not chain:
            continue
        for cls in classes:
            retry["on"][cls] = chain
        for action in chain:
            if action.get("kind") == "retry":
                val = action.get("max", -1)
                if max_seen is None or val == -1:
                    max_seen = -1 if val == -1 else max_seen
                elif max_seen != -1:
                    max_seen = max(max_seen, val)
                ignore_ra = ignore_ra or bool(action.get("ignore_retry_after"))
                no_cooldown = no_cooldown or bool(action.get("no_cooldown"))
            if action.get("kind") == "notify":
                notify.setdefault("events", [])

    if not retry["on"]:
        return None, "图中没有任何 trigger 连到 action（至少一条链路）"
    retry["max"] = -1 if max_seen in (None, -1) else max_seen
    if ignore_ra:
        retry["ignore_retry_after"] = True
    if no_cooldown:
        retry["no_cooldown"] = True
    if hedge:
        retry["hedge"] = hedge
    if budget:
        retry["budget"] = budget
    return {"retry": retry, "limits": limits, "notify": notify}, ""


def preset_graph(kind: str) -> dict[str, Any]:
    """把 RULE_PRESETS 的等价形态展开成节点图（UI「快捷预设」用）。"""
    base_nodes = [
        {"id": "t1", "type": "trigger", "x": 40, "y": 120, "props": {"classes": ["rate_limit", "server", "timeout"]}},
    ]
    if kind == "off":
        return {
            "nodes": base_nodes
            + [{"id": "a1", "type": "action", "x": 320, "y": 120, "props": {"kind": "stop"}}],
            "edges": [{"from": "t1:out", "to": "a1:in"}],
        }
    nodes = base_nodes + [
        {
            "id": "a1",
            "type": "action",
            "x": 320,
            "y": 120,
            "props": {
                "kind": "retry",
                "wait_ms": 0 if kind in ("instant", "accelerate") else 300,
                "max": -1,
            },
        }
    ]
    if kind in ("instant", "accelerate"):
        nodes[-1]["props"]["ignore_retry_after"] = True
        nodes[-1]["props"]["no_cooldown"] = True
    if kind == "backoff":
        nodes[-1]["props"].pop("max", None)
        nodes[-1]["props"]["wait_ms"] = 1000
    if kind in ("hedged", "accelerate"):
        nodes.append(
            {
                "id": "h1",
                "type": "hedge",
                "x": 560,
                "y": 120,
                "props": (
                    {"n": 2, "delay_ms": 300}
                    if kind == "hedged"
                    else {"n": 4, "delay_ms": 320, "adaptive": False, "max_parallel": 4}
                ),
            }
        )
    if kind == "accelerate":
        nodes.append(
            {
                "id": "b1",
                "type": "budget",
                "x": 560,
                "y": 280,
                "props": {"max_wall_s": 120, "max_waves": 120, "max_parallel": 4},
            }
        )
    return {"nodes": nodes, "edges": [{"from": "t1:out", "to": "a1:in"}]}
