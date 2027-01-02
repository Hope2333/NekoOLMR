//! 蓝图节点图（Blender 式）编译器：graph JSON -> retry/limits/notify 配置。
//!
//! 纯函数、无 I/O，逐条移植 `gateway/bluegraph.py`（P1.4 T1）：
//! - `validate_graph`（`gateway/bluegraph.py:57`）
//! - `compile_graph`（`gateway/bluegraph.py:221`）
//! - `preset_graph`（`gateway/bluegraph.py:319`）
//!
//! 错误文案与 Python 逐字一致；输出结构为 `{retry, limits, notify}`，
//! 与 `contracts/fixtures/bluegraph_compile_graph.json` 的冻结面逐字段相等。

use serde_json::{json, Map, Value};
use std::collections::{HashMap, HashSet};

/// 八类错误（对齐 `gateway/bluegraph.py:23`）。
pub const ERROR_CLASSES: [&str; 8] = [
    "rate_limit",
    "server",
    "auth",
    "model_missing",
    "bad_request",
    "timeout",
    "moderation",
    "other",
];

/// 六种动作节点 kind（对齐 `gateway/bluegraph.py:33`）。
pub const ACTION_KINDS: [&str; 6] = [
    "retry",
    "next_provider",
    "stop",
    "strip_and_retry",
    "blacklist_model",
    "notify",
];

/// 六种节点类型（对齐 `gateway/bluegraph.py:41`）。
pub const NODE_TYPES: [&str; 6] = [
    "trigger",
    "condition",
    "action",
    "hedge",
    "budget",
    "limits",
];

fn int_props(ntype: &str) -> &'static [&'static str] {
    match ntype {
        "action" => &["wait_ms", "max"],
        "hedge" => &[
            "n",
            "delay_ms",
            "min_delay_ms",
            "max_delay_ms",
            "max_parallel",
            "escalate_after",
        ],
        "budget" => &["max_wall_s", "max_waves", "max_parallel"],
        "limits" => &["rpm", "tpm", "concurrency"],
        "condition" => &["attempt_gt"],
        _ => &[],
    }
}

fn bool_props(ntype: &str) -> &'static [&'static str] {
    match ntype {
        "action" => &["ignore_retry_after", "no_cooldown"],
        "hedge" => &["adaptive"],
        _ => &[],
    }
}

/// Python 真值语义（`or` / `if x:`）。
fn py_truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().map(|f| f != 0.0).unwrap_or(false),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

/// `x or ""` 后 `str(...)`：空值转空串，真值按 Python str 语义。
fn str_or_empty(v: Option<&Value>) -> String {
    match v {
        None => String::new(),
        Some(x) if !py_truthy(x) => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Bool(true)) => "True".to_string(),
        Some(Value::Number(n)) => {
            if let Some(i) = n.as_i64() {
                i.to_string()
            } else {
                n.to_string()
            }
        }
        Some(other) => other.to_string(),
    }
}

/// Python `str(v)`（f-string 内嵌；None → "None"，bool → "True"/"False"）。
fn py_display(v: &Value) -> String {
    match v {
        Value::Null => "None".to_string(),
        Value::Bool(true) => "True".to_string(),
        Value::Bool(false) => "False".to_string(),
        Value::String(s) => s.clone(),
        Value::Number(n) => n.to_string(),
        other => other.to_string(),
    }
}

/// Python `int(v)` 语义（bool → 0/1，float 向零截断，数字字符串可解析）。
fn py_int(v: &Value) -> Option<i64> {
    match v {
        Value::Bool(b) => Some(if *b { 1 } else { 0 }),
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                Some(i)
            } else if let Some(u) = n.as_u64() {
                i64::try_from(u).ok()
            } else {
                n.as_f64().filter(|f| f.is_finite()).map(|f| f.trunc() as i64)
            }
        }
        Value::String(s) => s.trim().parse::<i64>().ok(),
        _ => None,
    }
}

/// Python `float(v)` 语义（bool → 1.0/0.0，数字字符串可解析）。
fn py_float(v: &Value) -> Option<f64> {
    match v {
        Value::Bool(b) => Some(if *b { 1.0 } else { 0.0 }),
        Value::Number(n) => n.as_f64(),
        Value::String(s) => s.trim().parse::<f64>().ok(),
        _ => None,
    }
}

fn props_object<'a>(node: &'a Value, nid: &str) -> Result<&'a Map<String, Value>, String> {
    // Python: node.get("props") or {} —— 空值当空对象
    match node.get("props") {
        None => Ok(empty_props()),
        Some(v) if !py_truthy(v) => Ok(empty_props()),
        Some(Value::Object(m)) => Ok(m),
        Some(_) => Err(format!("节点 {nid} 的 props 必须是对象")),
    }
}

fn empty_props() -> &'static Map<String, Value> {
    static EMPTY: std::sync::OnceLock<Map<String, Value>> = std::sync::OnceLock::new();
    EMPTY.get_or_init(Map::new)
}

/// 结构校验 + 规整；返回规整后的 `{"nodes": [...], "edges": [...]}` 或错误文案。
/// 对齐 `gateway/bluegraph.py:57` `validate_graph`。
pub fn validate_graph(raw: &Value) -> Result<Value, String> {
    let raw_obj = match raw {
        Value::Object(m) => m,
        _ => return Err("graph 必须是对象".to_string()),
    };
    let nodes = match raw_obj.get("nodes") {
        Some(Value::Array(a)) if !a.is_empty() => a,
        _ => return Err("graph.nodes 必须是非空数组".to_string()),
    };
    // edges = raw.get("edges") or []
    let edges: Vec<Value> = match raw_obj.get("edges") {
        Some(v) if py_truthy(v) => match v {
            Value::Array(a) => a.clone(),
            _ => return Err("graph.edges 必须是数组".to_string()),
        },
        _ => Vec::new(),
    };

    let mut clean_nodes: Vec<Value> = Vec::with_capacity(nodes.len());
    let mut ids: HashSet<String> = HashSet::new();
    for (i, node) in nodes.iter().enumerate() {
        let node_obj = match node {
            Value::Object(m) => m,
            _ => return Err(format!("nodes[{i}] 必须是对象")),
        };
        let nid = str_or_empty(node_obj.get("id")).trim().to_string();
        let ntype = str_or_empty(node_obj.get("type")).trim().to_string();
        if nid.is_empty() {
            return Err(format!("nodes[{i}] 缺少 id"));
        }
        if ids.contains(&nid) {
            return Err(format!("节点 id 重复: {nid}"));
        }
        if !NODE_TYPES.contains(&ntype.as_str()) {
            let shown = if ntype.is_empty() { "(空)" } else { &ntype };
            return Err(format!(
                "节点 {nid} 类型非法: {shown}（可选 {}）",
                NODE_TYPES.join(", ")
            ));
        }
        let props_raw = props_object(node, &nid)?;
        let mut props = Map::new();
        match ntype.as_str() {
            "trigger" => {
                // classes = props_raw.get("classes") or []
                let classes: &[Value] = match props_raw.get("classes") {
                    Some(v) if py_truthy(v) => match v {
                        Value::Array(a) => a.as_slice(),
                        _ => return Err(format!("节点 {nid} 的 classes 必须是字符串数组")),
                    },
                    _ => &[],
                };
                let mut cls_strs: Vec<String> = Vec::with_capacity(classes.len());
                for c in classes {
                    match c {
                        Value::String(s) => cls_strs.push(s.clone()),
                        _ => return Err(format!("节点 {nid} 的 classes 必须是字符串数组")),
                    }
                }
                let bad: Vec<&str> = cls_strs
                    .iter()
                    .filter(|c| !ERROR_CLASSES.contains(&c.as_str()))
                    .map(|s| s.as_str())
                    .collect();
                if !bad.is_empty() {
                    return Err(format!("节点 {nid} 含未知错误类: {}", bad.join(", ")));
                }
                let mut dedup: Vec<String> = Vec::new();
                for c in cls_strs {
                    if !dedup.contains(&c) {
                        dedup.push(c);
                    }
                }
                props.insert("classes".into(), json!(dedup));
            }
            "condition" => {
                if let Some(cls) = props_raw.get("class") {
                    if !cls.is_null() {
                        match cls {
                            Value::String(s) if ERROR_CLASSES.contains(&s.as_str()) => {
                                props.insert("class".into(), Value::String(s.clone()));
                            }
                            _ => {
                                return Err(format!(
                                    "节点 {nid} 的 class 非法: {}",
                                    py_display(cls)
                                ))
                            }
                        }
                    }
                }
                if let Some(v) = props_raw.get("attempt_gt") {
                    match py_int(v) {
                        Some(n) => {
                            props.insert("attempt_gt".into(), json!(n));
                        }
                        None => {
                            return Err(format!("节点 {nid} 的 attempt_gt 必须是整数"))
                        }
                    }
                }
            }
            "action" => {
                let kind = str_or_empty(props_raw.get("kind")).trim().to_string();
                if !ACTION_KINDS.contains(&kind.as_str()) {
                    let shown = if kind.is_empty() { "(空)" } else { &kind };
                    return Err(format!("节点 {nid} 的 kind 非法: {shown}"));
                }
                props.insert("kind".into(), Value::String(kind));
            }
            _ => {}
        }
        // _INT_PROPS
        for key in int_props(ntype.as_str()) {
            if let Some(v) = props_raw.get(*key) {
                if v.is_null() {
                    continue;
                }
                let val = match py_int(v) {
                    Some(n) => n,
                    None => {
                        return Err(format!("节点 {nid} 的 {key} 必须是整数"));
                    }
                };
                if val < 0 && !(ntype == "action" && *key == "max") {
                    return Err(format!("节点 {nid} 的 {key} 不能为负"));
                }
                props.insert((*key).to_string(), json!(val));
            }
        }
        // _BOOL_PROPS
        for key in bool_props(ntype.as_str()) {
            if let Some(v) = props_raw.get(*key) {
                props.insert((*key).to_string(), Value::Bool(py_truthy(v)));
            }
        }
        let nx = match node_obj.get("x") {
            Some(v) if py_truthy(v) => match py_float(v) {
                Some(f) => f,
                None => return Err(format!("节点 {nid} 的坐标 x/y 必须是数字")),
            },
            _ => 0.0,
        };
        let ny = match node_obj.get("y") {
            Some(v) if py_truthy(v) => match py_float(v) {
                Some(f) => f,
                None => return Err(format!("节点 {nid} 的坐标 x/y 必须是数字")),
            },
            _ => 0.0,
        };
        clean_nodes.push(json!({
            "id": nid,
            "type": ntype,
            "x": nx,
            "y": ny,
            "props": Value::Object(props),
        }));
        ids.insert(nid);
    }

    let mut clean_edges: Vec<Value> = Vec::new();
    let mut seen_edges: HashSet<(String, String)> = HashSet::new();
    for (i, edge) in edges.iter().enumerate() {
        let edge_obj = match edge {
            Value::Object(m) => m,
            _ => return Err(format!("edges[{i}] 必须是对象")),
        };
        let src = str_or_empty(edge_obj.get("from"));
        let dst = str_or_empty(edge_obj.get("to"));
        for (side, reference) in [("from", &src), ("to", &dst)] {
            let node_id = reference.split_once(':').map(|(a, _)| a).unwrap_or(reference);
            if !ids.contains(node_id) {
                let shown = if reference.is_empty() {
                    "(空)".to_string()
                } else {
                    reference.clone()
                };
                return Err(format!(
                    "edges[{i}].{side} 指向不存在的节点: {shown}"
                ));
            }
        }
        let src_id = src.split_once(':').map(|(a, _)| a).unwrap_or(src.as_str());
        let dst_id = dst.split_once(':').map(|(a, _)| a).unwrap_or(dst.as_str());
        if src_id == dst_id {
            return Err(format!("edges[{i}] 不能自连: {src}"));
        }
        let key = (src.clone(), dst.clone());
        if !seen_edges.insert(key) {
            continue;
        }
        clean_edges.push(json!({"from": src, "to": dst}));
    }

    if !clean_nodes.iter().any(|n| n["type"] == "trigger") {
        return Err("graph 至少需要一个 trigger 节点".to_string());
    }
    if has_cycle(&clean_nodes, &clean_edges) {
        return Err("graph 存在环（动作链必须是 DAG）".to_string());
    }
    Ok(json!({"nodes": clean_nodes, "edges": clean_edges}))
}

/// 迭代 DFS 环检测（对齐 `gateway/bluegraph.py:163` `_has_cycle`）。
fn has_cycle(nodes: &[Value], edges: &[Value]) -> bool {
    let mut succ: HashMap<String, Vec<String>> = HashMap::new();
    for n in nodes {
        if let Some(id) = n["id"].as_str() {
            succ.entry(id.to_string()).or_default();
        }
    }
    for e in edges {
        let src = e["from"]
            .as_str()
            .unwrap_or("")
            .split_once(':')
            .map(|(a, _)| a)
            .unwrap_or("");
        let dst = e["to"]
            .as_str()
            .unwrap_or("")
            .split_once(':')
            .map(|(a, _)| a)
            .unwrap_or("");
        succ.entry(src.to_string()).or_default().push(dst.to_string());
    }
    // state: 0=未访 1=访问中 2=完成
    let mut state: HashMap<String, u8> = HashMap::new();
    for start in succ.keys() {
        if state.get(start).copied().unwrap_or(0) != 0 {
            continue;
        }
        let mut stack: Vec<(String, usize)> = vec![(start.clone(), 0)];
        state.insert(start.clone(), 1);
        while let Some((node, idx)) = stack.last_mut() {
            let neighbors = succ.get(node).map(|v| v.as_slice()).unwrap_or(&[]);
            if *idx >= neighbors.len() {
                state.insert(node.clone(), 2);
                stack.pop();
                continue;
            }
            let nxt = neighbors[*idx].clone();
            *idx += 1;
            match state.get(&nxt).copied().unwrap_or(0) {
                1 => return true,
                0 => {
                    state.insert(nxt.clone(), 1);
                    stack.push((nxt, 0));
                }
                _ => {}
            }
        }
    }
    false
}

fn action_payload(node: &Value) -> Value {
    let props = node["props"].as_object();
    let kind = props
        .and_then(|p| p.get("kind"))
        .and_then(|v| v.as_str())
        .unwrap_or("");
    let mut out = Map::new();
    out.insert("kind".into(), Value::String(kind.to_string()));
    if kind == "retry" {
        let wait_ms = props
            .and_then(|p| p.get("wait_ms"))
            .map(|v| if py_truthy(v) { py_int(v).unwrap_or(0) } else { 0 })
            .unwrap_or(0);
        out.insert("wait_ms".into(), json!(wait_ms));
        if let Some(max) = props.and_then(|p| p.get("max")) {
            out.insert("max".into(), json!(py_int(max).unwrap_or(0)));
        }
    }
    if props
        .and_then(|p| p.get("ignore_retry_after"))
        .map(py_truthy)
        .unwrap_or(false)
    {
        out.insert("ignore_retry_after".into(), Value::Bool(true));
    }
    if props
        .and_then(|p| p.get("no_cooldown"))
        .map(py_truthy)
        .unwrap_or(false)
    {
        out.insert("no_cooldown".into(), Value::Bool(true));
    }
    Value::Object(out)
}

/// 沿单出边收集动作；条件节点按 class 过滤（不产出动作，只让链继续）。
/// 对齐 `gateway/bluegraph.py:198` `_chain_from`。
fn chain_from(
    start_id: &str,
    nodes: &HashMap<String, Value>,
    next_of: &HashMap<String, String>,
) -> Vec<Value> {
    let mut out: Vec<Value> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    let mut cur = next_of.get(start_id).cloned().unwrap_or_default();
    while !cur.is_empty() && seen.insert(cur.clone()) {
        if let Some(node) = nodes.get(&cur) {
            let ntype = node["type"].as_str().unwrap_or("");
            let props = node["props"].as_object();
            if ntype == "action" {
                out.push(action_payload(node));
            } else if ntype == "condition" {
                if let Some(cls) = props
                    .and_then(|p| p.get("class"))
                    .and_then(|v| v.as_str())
                {
                    if out.is_empty() {
                        out.push(json!({"kind": "condition", "class": cls}));
                    }
                }
            }
        }
        cur = next_of.get(&cur).cloned().unwrap_or_default();
    }
    out.into_iter()
        .filter(|a| a.get("kind").and_then(|v| v.as_str()) != Some("condition"))
        .collect()
}

/// 把节点图编译成 `{retry, limits, notify}`；不合法时返回错误。
/// 对齐 `gateway/bluegraph.py:221` `compile_graph`。
pub fn compile_graph(graph: &Value) -> Result<Value, String> {
    let clean = validate_graph(graph)?;
    let clean_nodes = clean["nodes"].as_array().cloned().unwrap_or_default();
    let clean_edges = clean["edges"].as_array().cloned().unwrap_or_default();
    let mut nodes: HashMap<String, Value> = HashMap::new();
    let mut node_order: Vec<String> = Vec::new();
    for n in &clean_nodes {
        if let Some(id) = n["id"].as_str() {
            nodes.insert(id.to_string(), n.clone());
            node_order.push(id.to_string());
        }
    }
    let mut next_of: HashMap<String, String> = HashMap::new();
    for edge in &clean_edges {
        let src = edge["from"]
            .as_str()
            .unwrap_or("")
            .split_once(':')
            .map(|(a, _)| a)
            .unwrap_or("");
        let dst = edge["to"]
            .as_str()
            .unwrap_or("")
            .split_once(':')
            .map(|(a, _)| a)
            .unwrap_or("");
        // 单出边：后者覆盖前者（对齐 Python dict 赋值）
        next_of.insert(src.to_string(), dst.to_string());
    }

    let mut retry_on: Map<String, Value> = Map::new();
    let mut limits: Map<String, Value> = Map::new();
    let mut hedge: Map<String, Value> = Map::new();
    let mut budget: Map<String, Value> = Map::new();

    let triggers: Vec<String> = node_order
        .iter()
        .filter(|id| nodes[*id]["type"] == "trigger")
        .cloned()
        .collect();

    // 修饰器：任一 trigger 可达即生效；孤立修饰器也接受。
    let mut reachable: Vec<String> = Vec::new();
    let mut reachable_set: HashSet<String> = HashSet::new();
    let add_reachable = |id: &str, reachable: &mut Vec<String>, set: &mut HashSet<String>| {
        if set.insert(id.to_string()) {
            reachable.push(id.to_string());
        }
    };
    for trig in &triggers {
        let mut cur = Some(trig.clone());
        while let Some(id) = cur {
            if !reachable_set.insert(id.clone()) {
                break;
            }
            reachable.push(id.clone());
            cur = next_of.get(&id).cloned();
        }
    }
    for id in &node_order {
        let ntype = nodes[id]["type"].as_str().unwrap_or("");
        if matches!(ntype, "hedge" | "budget" | "limits") {
            add_reachable(id, &mut reachable, &mut reachable_set);
        }
    }

    for nid in &reachable {
        let node = &nodes[nid];
        let ntype = node["type"].as_str().unwrap_or("");
        let props = node["props"].as_object();
        match ntype {
            "hedge" => {
                let n = props
                    .and_then(|p| p.get("n"))
                    .map(|v| if py_truthy(v) { py_int(v).unwrap_or(2) } else { 2 })
                    .unwrap_or(2);
                let delay_ms = props
                    .and_then(|p| p.get("delay_ms"))
                    .map(|v| if py_truthy(v) { py_int(v).unwrap_or(300) } else { 300 })
                    .unwrap_or(300);
                hedge.insert("n".into(), json!(n));
                hedge.insert("delay_ms".into(), json!(delay_ms));
                for key in [
                    "adaptive",
                    "min_delay_ms",
                    "max_delay_ms",
                    "max_parallel",
                    "escalate_after",
                ] {
                    if let Some(v) = props.and_then(|p| p.get(key)) {
                        hedge.insert(key.into(), v.clone());
                    }
                }
            }
            "budget" => {
                for key in ["max_wall_s", "max_waves", "max_parallel"] {
                    let val = props
                        .and_then(|p| p.get(key))
                        .map(|v| if py_truthy(v) { py_int(v).unwrap_or(0) } else { 0 })
                        .unwrap_or(0);
                    budget.insert(key.into(), json!(val));
                }
            }
            "limits" => {
                for key in ["rpm", "tpm", "concurrency"] {
                    if let Some(v) = props.and_then(|p| p.get(key)) {
                        if py_truthy(v) {
                            limits.insert(key.into(), json!(py_int(v).unwrap_or(0)));
                        }
                    }
                }
            }
            _ => {}
        }
    }

    let all_classes: Vec<&str> = ERROR_CLASSES.to_vec();
    let mut max_seen: Option<i64> = None;
    let mut ignore_ra = false;
    let mut no_cooldown = false;
    let mut notify_events = false;

    for trig in &triggers {
        let props = nodes[trig]["props"].as_object();
        let classes: Vec<String> = match props
            .and_then(|p| p.get("classes"))
            .and_then(|v| v.as_array())
        {
            Some(arr) if !arr.is_empty() => arr
                .iter()
                .filter_map(|v| v.as_str().map(String::from))
                .collect(),
            _ => all_classes.iter().map(|s| s.to_string()).collect(),
        };
        let chain = chain_from(trig, &nodes, &next_of);
        if chain.is_empty() {
            continue;
        }
        for cls in &classes {
            retry_on.insert(cls.clone(), Value::Array(chain.clone()));
        }
        for action in &chain {
            let kind = action.get("kind").and_then(|v| v.as_str()).unwrap_or("");
            if kind == "retry" {
                let val = action
                    .get("max")
                    .and_then(|v| v.as_i64())
                    .unwrap_or(-1);
                let next_max = match max_seen {
                    None => Some(if val == -1 { -1 } else { val }),
                    Some(-1) => Some(-1),
                    Some(cur) => Some(if val == -1 { -1 } else { cur.max(val) }),
                };
                max_seen = next_max;
                ignore_ra = ignore_ra
                    || action
                        .get("ignore_retry_after")
                        .map(py_truthy)
                        .unwrap_or(false);
                no_cooldown = no_cooldown
                    || action
                        .get("no_cooldown")
                        .map(py_truthy)
                        .unwrap_or(false);
            }
            if kind == "notify" {
                notify_events = true;
            }
        }
    }

    if retry_on.is_empty() {
        return Err("图中没有任何 trigger 连到 action（至少一条链路）".to_string());
    }

    let mut retry = Map::new();
    retry.insert("on".into(), Value::Object(retry_on));
    let max_val = match max_seen {
        None | Some(-1) => -1,
        Some(v) => v,
    };
    retry.insert("max".into(), json!(max_val));
    if ignore_ra {
        retry.insert("ignore_retry_after".into(), Value::Bool(true));
    }
    if no_cooldown {
        retry.insert("no_cooldown".into(), Value::Bool(true));
    }
    if !hedge.is_empty() {
        retry.insert("hedge".into(), Value::Object(hedge));
    }
    if !budget.is_empty() {
        retry.insert("budget".into(), Value::Object(budget));
    }
    let mut notify = Map::new();
    if notify_events {
        notify.insert("events".into(), json!([]));
    }
    Ok(json!({
        "retry": Value::Object(retry),
        "limits": Value::Object(limits),
        "notify": Value::Object(notify),
    }))
}

/// 把 RULE_PRESETS 的等价形态展开成节点图（UI「快捷预设」用）。
/// 对齐 `gateway/bluegraph.py:319` `preset_graph`；未知 kind 返回 `None`。
pub fn preset_graph(kind: &str) -> Option<Value> {
    const KINDS: [&str; 7] = [
        "off",
        "instant",
        "accelerate",
        "hedged",
        "backoff",
        "cost-saver",
        "strict",
    ];
    if !KINDS.contains(&kind) {
        return None;
    }
    let base_nodes = vec![json!({
        "id": "t1",
        "type": "trigger",
        "x": 40,
        "y": 120,
        "props": {"classes": ["rate_limit", "server", "timeout"]},
    })];
    if kind == "off" {
        let mut nodes = base_nodes;
        nodes.push(json!({
            "id": "a1",
            "type": "action",
            "x": 320,
            "y": 120,
            "props": {"kind": "stop"},
        }));
        return Some(json!({
            "nodes": nodes,
            "edges": [{"from": "t1:out", "to": "a1:in"}],
        }));
    }
    let wait_ms = if kind == "instant" || kind == "accelerate" {
        0
    } else {
        300
    };
    let mut action_props = Map::new();
    action_props.insert("kind".into(), Value::String("retry".into()));
    action_props.insert("wait_ms".into(), json!(wait_ms));
    action_props.insert("max".into(), json!(-1));
    if kind == "instant" || kind == "accelerate" {
        action_props.insert("ignore_retry_after".into(), Value::Bool(true));
        action_props.insert("no_cooldown".into(), Value::Bool(true));
    }
    if kind == "backoff" {
        action_props.remove("max");
        action_props.insert("wait_ms".into(), json!(1000));
    }
    let mut nodes = base_nodes;
    nodes.push(json!({
        "id": "a1",
        "type": "action",
        "x": 320,
        "y": 120,
        "props": Value::Object(action_props),
    }));
    if kind == "hedged" || kind == "accelerate" {
        let hedge_props = if kind == "hedged" {
            json!({"n": 2, "delay_ms": 300})
        } else {
            json!({"n": 4, "delay_ms": 320, "adaptive": false, "max_parallel": 4})
        };
        nodes.push(json!({
            "id": "h1",
            "type": "hedge",
            "x": 560,
            "y": 120,
            "props": hedge_props,
        }));
    }
    if kind == "accelerate" {
        nodes.push(json!({
            "id": "b1",
            "type": "budget",
            "x": 560,
            "y": 280,
            "props": {"max_wall_s": 120, "max_waves": 120, "max_parallel": 4},
        }));
    }
    Some(json!({
        "nodes": nodes,
        "edges": [{"from": "t1:out", "to": "a1:in"}],
    }))
}
