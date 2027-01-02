//! 蓝图节点图编译器测试（P1.4 T1，镜像 tests/test_bluegraph.py）。

use olmr_gateway::bluegraph::{
    compile_graph, preset_graph, validate_graph, ACTION_KINDS, ERROR_CLASSES, NODE_TYPES,
};
use serde_json::{json, Value};

fn trig(classes: Option<Vec<&str>>, nid: &str) -> Value {
    json!({
        "id": nid,
        "type": "trigger",
        "x": 0,
        "y": 0,
        "props": {"classes": classes.unwrap_or_default()},
    })
}

fn act(kind: &str, nid: &str) -> Value {
    json!({
        "id": nid,
        "type": "action",
        "x": 0,
        "y": 0,
        "props": {"kind": kind},
    })
}

fn edge(from: &str, to: &str) -> Value {
    json!({"from": from, "to": to})
}

fn graph(nodes: Vec<Value>, edges: Vec<Value>) -> Value {
    json!({"nodes": nodes, "edges": edges})
}

fn fixture() -> Value {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../../contracts/fixtures/bluegraph_compile_graph.json"
    );
    let raw = std::fs::read_to_string(path).expect("read fixture");
    serde_json::from_str(&raw).expect("parse fixture")
}

#[test]
fn constants_match_python() {
    assert_eq!(ERROR_CLASSES.len(), 8);
    assert_eq!(ACTION_KINDS.len(), 6);
    assert_eq!(NODE_TYPES.len(), 6);
    assert_eq!(
        ERROR_CLASSES,
        [
            "rate_limit",
            "server",
            "auth",
            "model_missing",
            "bad_request",
            "timeout",
            "moderation",
            "other"
        ]
    );
    assert_eq!(
        ACTION_KINDS,
        [
            "retry",
            "next_provider",
            "stop",
            "strip_and_retry",
            "blacklist_model",
            "notify"
        ]
    );
    assert_eq!(
        NODE_TYPES,
        ["trigger", "condition", "action", "hedge", "budget", "limits"]
    );
}

#[test]
fn accelerate_preset_matches_fixture_compiled_exact() {
    let fx = fixture();
    assert_eq!(fx["ok"], json!(true));
    assert_eq!(fx["preset"], json!("accelerate"));
    assert_eq!(fx["errors"], json!([]));
    let compiled = compile_graph(&preset_graph("accelerate").unwrap()).unwrap();
    assert_eq!(compiled, fx["compiled"]);
}

#[test]
fn fixture_presets_checked_lists_seven_and_all_compile() {
    let fx = fixture();
    let checked = fx["presets_checked"].as_array().unwrap();
    let names: Vec<&str> = checked.iter().map(|v| v.as_str().unwrap()).collect();
    assert_eq!(
        names,
        vec![
            "accelerate",
            "backoff",
            "cost-saver",
            "hedged",
            "instant",
            "off",
            "strict"
        ]
    );
    for name in &names {
        let g = preset_graph(name).unwrap_or_else(|| panic!("preset {name} missing"));
        let spec = compile_graph(&g).unwrap_or_else(|e| panic!("preset {name}: {e}"));
        assert!(
            !spec["retry"]["on"].as_object().unwrap().is_empty(),
            "preset {name} on empty"
        );
    }
    assert!(preset_graph("nope").is_none());
}

#[test]
fn all_seven_presets_compile_to_python_equivalent() {
    let expected = [
        (
            "off",
            json!({
                "limits": {}, "notify": {},
                "retry": {"max": -1, "on": {
                    "rate_limit": [{"kind": "stop"}],
                    "server": [{"kind": "stop"}],
                    "timeout": [{"kind": "stop"}],
                }},
            }),
        ),
        (
            "backoff",
            json!({
                "limits": {}, "notify": {},
                "retry": {"max": -1, "on": {
                    "rate_limit": [{"kind": "retry", "wait_ms": 1000}],
                    "server": [{"kind": "retry", "wait_ms": 1000}],
                    "timeout": [{"kind": "retry", "wait_ms": 1000}],
                }},
            }),
        ),
        (
            "instant",
            json!({
                "limits": {}, "notify": {},
                "retry": {
                    "ignore_retry_after": true, "max": -1, "no_cooldown": true,
                    "on": {
                        "rate_limit": [{"ignore_retry_after": true, "kind": "retry", "max": -1, "no_cooldown": true, "wait_ms": 0}],
                        "server": [{"ignore_retry_after": true, "kind": "retry", "max": -1, "no_cooldown": true, "wait_ms": 0}],
                        "timeout": [{"ignore_retry_after": true, "kind": "retry", "max": -1, "no_cooldown": true, "wait_ms": 0}],
                    },
                },
            }),
        ),
        (
            "hedged",
            json!({
                "limits": {}, "notify": {},
                "retry": {
                    "hedge": {"delay_ms": 300, "n": 2},
                    "max": -1,
                    "on": {
                        "rate_limit": [{"kind": "retry", "max": -1, "wait_ms": 300}],
                        "server": [{"kind": "retry", "max": -1, "wait_ms": 300}],
                        "timeout": [{"kind": "retry", "max": -1, "wait_ms": 300}],
                    },
                },
            }),
        ),
        (
            "cost-saver",
            json!({
                "limits": {}, "notify": {},
                "retry": {"max": -1, "on": {
                    "rate_limit": [{"kind": "retry", "max": -1, "wait_ms": 300}],
                    "server": [{"kind": "retry", "max": -1, "wait_ms": 300}],
                    "timeout": [{"kind": "retry", "max": -1, "wait_ms": 300}],
                }},
            }),
        ),
        (
            "strict",
            json!({
                "limits": {}, "notify": {},
                "retry": {"max": -1, "on": {
                    "rate_limit": [{"kind": "retry", "max": -1, "wait_ms": 300}],
                    "server": [{"kind": "retry", "max": -1, "wait_ms": 300}],
                    "timeout": [{"kind": "retry", "max": -1, "wait_ms": 300}],
                }},
            }),
        ),
        (
            "accelerate",
            json!({
                "limits": {}, "notify": {},
                "retry": {
                    "budget": {"max_parallel": 4, "max_wall_s": 120, "max_waves": 120},
                    "hedge": {"adaptive": false, "delay_ms": 320, "max_parallel": 4, "n": 4},
                    "ignore_retry_after": true, "max": -1, "no_cooldown": true,
                    "on": {
                        "rate_limit": [{"ignore_retry_after": true, "kind": "retry", "max": -1, "no_cooldown": true, "wait_ms": 0}],
                        "server": [{"ignore_retry_after": true, "kind": "retry", "max": -1, "no_cooldown": true, "wait_ms": 0}],
                        "timeout": [{"ignore_retry_after": true, "kind": "retry", "max": -1, "no_cooldown": true, "wait_ms": 0}],
                    },
                },
            }),
        ),
    ];
    for (kind, exp) in expected {
        let spec = compile_graph(&preset_graph(kind).unwrap()).unwrap();
        assert_eq!(spec, exp, "preset {kind}");
    }
}

#[test]
fn preset_graph_shapes() {
    let off = preset_graph("off").unwrap();
    assert_eq!(off["nodes"].as_array().unwrap().len(), 2);
    assert_eq!(off["nodes"][1]["props"]["kind"], json!("stop"));
    assert_eq!(off["edges"][0]["from"], json!("t1:out"));
    assert_eq!(off["nodes"][0]["x"], json!(40));
    assert_eq!(off["nodes"][0]["y"], json!(120));

    let backoff = preset_graph("backoff").unwrap();
    assert_eq!(backoff["nodes"].as_array().unwrap().len(), 2);
    assert!(backoff["nodes"][1]["props"].get("max").is_none());
    assert_eq!(backoff["nodes"][1]["props"]["wait_ms"], json!(1000));

    let hedged = preset_graph("hedged").unwrap();
    assert_eq!(hedged["nodes"].as_array().unwrap().len(), 3);
    assert_eq!(hedged["nodes"][2]["id"], json!("h1"));
    assert_eq!(hedged["nodes"][2]["props"], json!({"n": 2, "delay_ms": 300}));

    let acc = preset_graph("accelerate").unwrap();
    assert_eq!(acc["nodes"].as_array().unwrap().len(), 4);
    assert_eq!(acc["nodes"][2]["type"], json!("hedge"));
    assert_eq!(acc["nodes"][3]["id"], json!("b1"));
    assert_eq!(acc["nodes"][3]["type"], json!("budget"));
    assert_eq!(
        acc["nodes"][3]["props"],
        json!({"max_wall_s": 120, "max_waves": 120, "max_parallel": 4})
    );
}

#[test]
fn validation_error_messages_verbatim() {
    let cases: Vec<(Value, &str)> = vec![
        (json!(null), "graph 必须是对象"),
        (json!([]), "graph 必须是对象"),
        (json!({"nodes": []}), "graph.nodes 必须是非空数组"),
        (json!({"nodes": "x", "edges": []}), "graph.nodes 必须是非空数组"),
        (json!({"nodes": [{"id": "t1", "type": "trigger"}], "edges": "oops"}), "graph.edges 必须是数组"),
        (json!({"nodes": [1], "edges": []}), "nodes[0] 必须是对象"),
        (json!({"nodes": [{"type": "trigger"}], "edges": []}), "nodes[0] 缺少 id"),
        (
            graph(vec![trig(None, "t1"), trig(None, "t1")], vec![]),
            "节点 id 重复: t1",
        ),
        (
            graph(vec![json!({"id": "x", "type": "nope", "props": {}})], vec![]),
            "节点 x 类型非法: nope（可选 trigger, condition, action, hedge, budget, limits）",
        ),
        (
            graph(vec![json!({"id": "x", "props": {}})], vec![]),
            "节点 x 类型非法: (空)（可选 trigger, condition, action, hedge, budget, limits）",
        ),
        (
            graph(vec![json!({"id": "t1", "type": "trigger", "props": "x"})], vec![]),
            "节点 t1 的 props 必须是对象",
        ),
        (
            graph(vec![json!({"id": "t1", "type": "trigger", "props": {"classes": "x"}})], vec![]),
            "节点 t1 的 classes 必须是字符串数组",
        ),
        (
            graph(vec![trig(Some(vec!["nope", "bad"]), "t1")], vec![]),
            "节点 t1 含未知错误类: nope, bad",
        ),
        (
            graph(
                vec![
                    trig(None, "t1"),
                    json!({"id": "c1", "type": "condition", "props": {"class": "nope"}}),
                ],
                vec![],
            ),
            "节点 c1 的 class 非法: nope",
        ),
        (
            graph(
                vec![
                    trig(None, "t1"),
                    json!({"id": "c1", "type": "condition", "props": {"attempt_gt": "abc"}}),
                ],
                vec![],
            ),
            "节点 c1 的 attempt_gt 必须是整数",
        ),
        (
            graph(
                vec![
                    trig(None, "t1"),
                    json!({"id": "c1", "type": "condition", "props": {"attempt_gt": -1}}),
                ],
                vec![],
            ),
            "节点 c1 的 attempt_gt 不能为负",
        ),
        (
            graph(vec![trig(None, "t1"), act("explode", "a1")], vec![]),
            "节点 a1 的 kind 非法: explode",
        ),
        (
            graph(
                vec![trig(None, "t1"), json!({"id": "a1", "type": "action", "props": {}})],
                vec![],
            ),
            "节点 a1 的 kind 非法: (空)",
        ),
        (
            graph(
                vec![
                    trig(None, "t1"),
                    json!({"id": "a1", "type": "action", "props": {"kind": "retry", "wait_ms": "x"}}),
                ],
                vec![],
            ),
            "节点 a1 的 wait_ms 必须是整数",
        ),
        (
            graph(
                vec![
                    trig(None, "t1"),
                    json!({"id": "a1", "type": "action", "props": {"kind": "retry", "wait_ms": -5}}),
                ],
                vec![],
            ),
            "节点 a1 的 wait_ms 不能为负",
        ),
        (
            graph(
                vec![
                    trig(None, "t1"),
                    json!({"id": "h1", "type": "hedge", "props": {"delay_ms": -1}}),
                ],
                vec![],
            ),
            "节点 h1 的 delay_ms 不能为负",
        ),
        (
            graph(
                vec![json!({"id": "t1", "type": "trigger", "x": "abc", "props": {}})],
                vec![],
            ),
            "节点 t1 的坐标 x/y 必须是数字",
        ),
        (
            json!({"nodes": [trig(None, "t1")], "edges": [1]}),
            "edges[0] 必须是对象",
        ),
        (
            graph(
                vec![trig(None, "t1"), act("retry", "a1")],
                vec![edge("t1:out", "zz:in")],
            ),
            "edges[0].to 指向不存在的节点: zz:in",
        ),
        (
            graph(vec![trig(None, "t1")], vec![json!({"from": "t1:out", "to": ""})]),
            "edges[0].to 指向不存在的节点: (空)",
        ),
        (
            graph(
                vec![trig(None, "t1"), act("retry", "a1")],
                vec![edge("t1:out", "t1:in")],
            ),
            "edges[0] 不能自连: t1:out",
        ),
        (
            graph(vec![act("retry", "a1")], vec![]),
            "graph 至少需要一个 trigger 节点",
        ),
        (
            graph(
                vec![trig(None, "t1"), act("stop", "a1"), act("stop", "a2")],
                vec![edge("t1:out", "a1:in"), edge("a1:out", "a2:in"), edge("a2:out", "a1:in")],
            ),
            "graph 存在环（动作链必须是 DAG）",
        ),
        (
            graph(vec![trig(None, "t1"), act("retry", "a1")], vec![]),
            "图中没有任何 trigger 连到 action（至少一条链路）",
        ),
        (
            graph(
                vec![trig(Some(vec!["rate_limit"]), "t1"), act("retry", "a1")],
                vec![edge("t1:out", "a1:in"), edge("a1:out", "t1:in")],
            ),
            "graph 存在环（动作链必须是 DAG）",
        ),
    ];
    for (raw, needle) in cases {
        if needle == "图中没有任何 trigger 连到 action（至少一条链路）" {
            // 结构合法、只在编译阶段报错
            validate_graph(&raw).expect("validate should pass");
            assert_eq!(compile_graph(&raw).unwrap_err(), needle, "compile raw={raw}");
            continue;
        }
        let err = validate_graph(&raw).unwrap_err();
        assert_eq!(err, needle, "raw={raw}");
        assert_eq!(compile_graph(&raw).unwrap_err(), needle, "compile raw={raw}");
    }
}

#[test]
fn compile_chain_maps_classes_and_default_all_eight() {
    let g = graph(
        vec![
            trig(Some(vec!["rate_limit", "server"]), "t1"),
            json!({"id": "a1", "type": "action", "props": {"kind": "retry", "wait_ms": 0, "max": -1}}),
        ],
        vec![edge("t1:out", "a1:in")],
    );
    let spec = compile_graph(&g).unwrap();
    let on = spec["retry"]["on"].as_object().unwrap();
    assert_eq!(on.len(), 2);
    assert_eq!(
        spec["retry"]["on"]["rate_limit"],
        json!([{"kind": "retry", "wait_ms": 0, "max": -1}])
    );
    assert_eq!(spec["retry"]["max"], json!(-1));

    // classes 为空 → 全部 8 类
    let g2 = graph(
        vec![trig(None, "t1"), act("stop", "a1")],
        vec![edge("t1:out", "a1:in")],
    );
    let spec2 = compile_graph(&g2).unwrap();
    let on2 = spec2["retry"]["on"].as_object().unwrap();
    assert_eq!(on2.len(), 8);
    for cls in ERROR_CLASSES {
        assert_eq!(spec2["retry"]["on"][cls], json!([{"kind": "stop"}]));
    }
    assert_eq!(spec2["limits"], json!({}));
    assert_eq!(spec2["notify"], json!({}));
    assert_eq!(spec2["retry"]["max"], json!(-1));
}

#[test]
fn hedge_budget_limits_modifiers_and_isolated() {
    let g = graph(
        vec![
            trig(None, "t1"),
            json!({"id": "a1", "type": "action", "props": {"kind": "retry", "wait_ms": 0, "max": -1}}),
            json!({"id": "h1", "type": "hedge", "props": {"n": 3, "delay_ms": 120, "adaptive": true}}),
            json!({"id": "b1", "type": "budget", "props": {"max_wall_s": 45, "max_waves": 8}}),
            json!({"id": "l1", "type": "limits", "props": {"rpm": 60, "tpm": 0, "concurrency": 2}}),
        ],
        vec![edge("t1:out", "a1:in")],
    );
    let spec = compile_graph(&g).unwrap();
    assert_eq!(spec["retry"]["hedge"]["n"], json!(3));
    assert_eq!(spec["retry"]["hedge"]["delay_ms"], json!(120));
    assert_eq!(spec["retry"]["hedge"]["adaptive"], json!(true));
    assert_eq!(
        spec["retry"]["budget"],
        json!({"max_wall_s": 45, "max_waves": 8, "max_parallel": 0})
    );
    assert_eq!(spec["limits"], json!({"rpm": 60, "concurrency": 2}));

    // hedge 默认值：n=2, delay_ms=300；budget 全缺省 → 0
    let g2 = graph(
        vec![
            trig(None, "t1"),
            act("stop", "a1"),
            json!({"id": "h1", "type": "hedge", "props": {}}),
            json!({"id": "b1", "type": "budget", "props": {}}),
        ],
        vec![edge("t1:out", "a1:in")],
    );
    let spec2 = compile_graph(&g2).unwrap();
    assert_eq!(spec2["retry"]["hedge"], json!({"n": 2, "delay_ms": 300}));
    assert_eq!(
        spec2["retry"]["budget"],
        json!({"max_wall_s": 0, "max_waves": 0, "max_parallel": 0})
    );
    assert!(spec2["limits"].as_object().unwrap().is_empty());
}

#[test]
fn condition_skips_but_chain_continues() {
    let g = graph(
        vec![
            trig(Some(vec!["rate_limit"]), "t1"),
            json!({"id": "c1", "type": "condition", "props": {"class": "server"}}),
            act("stop", "a1"),
        ],
        vec![edge("t1:out", "c1:in"), edge("c1:out", "a1:in")],
    );
    let spec = compile_graph(&g).unwrap();
    assert_eq!(spec["retry"]["on"]["rate_limit"], json!([{"kind": "stop"}]));

    // 动作后接条件节点：条件不阻断、也不出现在动作序列里
    let g2 = graph(
        vec![
            trig(Some(vec!["rate_limit"]), "t1"),
            act("stop", "a1"),
            json!({"id": "c1", "type": "condition", "props": {"attempt_gt": 1}}),
            act("strip_and_retry", "a2"),
        ],
        vec![
            edge("t1:out", "a1:in"),
            edge("a1:out", "c1:in"),
            edge("c1:out", "a2:in"),
        ],
    );
    let spec2 = compile_graph(&g2).unwrap();
    assert_eq!(
        spec2["retry"]["on"]["rate_limit"],
        json!([{"kind": "stop"}, {"kind": "strip_and_retry"}])
    );
}

#[test]
fn retry_max_accumulates_across_actions_and_triggers() {
    fn spec_for(actions: Vec<Value>) -> Value {
        let mut nodes = vec![trig(Some(vec!["rate_limit"]), "t1")];
        let mut edges = vec![];
        let mut prev = "t1".to_string();
        for (i, props) in actions.into_iter().enumerate() {
            let id = format!("a{}", i + 1);
            nodes.push(json!({"id": id, "type": "action", "props": props}));
            edges.push(edge(&format!("{prev}:out"), &format!("{id}:in")));
            prev = id;
        }
        compile_graph(&graph(nodes, edges)).unwrap()
    }
    // 缺省 max → -1
    assert_eq!(spec_for(vec![json!({"kind": "retry"})])["retry"]["max"], json!(-1));
    // max = -1 → -1
    assert_eq!(
        spec_for(vec![json!({"kind": "retry", "max": -1})])["retry"]["max"],
        json!(-1)
    );
    // max = 0 → 0（计划要求；Python 侧 max_seen 未赋值属实现缺陷，按计划语义取 0）
    assert_eq!(
        spec_for(vec![json!({"kind": "retry", "max": 0})])["retry"]["max"],
        json!(0)
    );
    assert_eq!(
        spec_for(vec![json!({"kind": "retry", "max": 5})])["retry"]["max"],
        json!(5)
    );
    // 多动作取 max
    assert_eq!(
        spec_for(vec![
            json!({"kind": "retry", "max": 3}),
            json!({"kind": "retry", "max": 5})
        ])["retry"]["max"],
        json!(5)
    );
    // -1 粘滞（后续正数不覆盖）
    assert_eq!(
        spec_for(vec![
            json!({"kind": "retry", "max": 5}),
            json!({"kind": "retry", "max": -1})
        ])["retry"]["max"],
        json!(-1)
    );
    // retry 动作上的 ignore_retry_after / no_cooldown 汇总到 retry 顶层
    let s = spec_for(vec![json!({
        "kind": "retry",
        "wait_ms": 10,
        "ignore_retry_after": true,
        "no_cooldown": true
    })]);
    assert_eq!(s["retry"]["ignore_retry_after"], json!(true));
    assert_eq!(s["retry"]["no_cooldown"], json!(true));
    assert_eq!(
        s["retry"]["on"]["rate_limit"][0],
        json!({"kind": "retry", "wait_ms": 10, "ignore_retry_after": true, "no_cooldown": true})
    );
}

#[test]
fn notify_action_marks_notify_events() {
    let g = graph(
        vec![trig(Some(vec!["auth"]), "t1"), act("notify", "a1")],
        vec![edge("t1:out", "a1:in")],
    );
    let spec = compile_graph(&g).unwrap();
    assert_eq!(spec["notify"], json!({"events": []}));
    assert_eq!(spec["retry"]["on"]["auth"], json!([{"kind": "notify"}]));
}

#[test]
fn normalize_coords_dedupe_classes_edges_and_last_out_edge_wins() {
    let g = json!({
        "nodes": [
            {"id": " t1 ", "type": "trigger", "x": "40", "y": 120.5, "props": {"classes": ["server", "server", "auth"]}},
            {"id": "a1", "type": "action", "x": 320, "props": {"kind": "stop"}},
            {"id": "a2", "type": "action", "props": {"kind": "retry", "wait_ms": "7", "max": -9}},
        ],
        "edges": [
            {"from": "t1:out", "to": "a1:in"},
            {"from": "t1:out", "to": "a1:in"},
            {"from": "t1:out", "to": "a2:in"},
        ],
    });
    let clean = validate_graph(&g).unwrap();
    assert_eq!(clean["nodes"][0]["id"], json!("t1"));
    assert_eq!(clean["nodes"][0]["x"], json!(40.0));
    assert_eq!(clean["nodes"][0]["y"], json!(120.5));
    assert_eq!(clean["nodes"][0]["props"]["classes"], json!(["server", "auth"]));
    assert_eq!(clean["nodes"][2]["x"], json!(0.0));
    assert_eq!(clean["nodes"][2]["props"], json!({"kind": "retry", "wait_ms": 7, "max": -9}));
    assert_eq!(clean["edges"].as_array().unwrap().len(), 2);
    // 单出边后者覆盖前者
    let spec = compile_graph(&g).unwrap();
    assert_eq!(spec["retry"]["on"]["server"][0]["kind"], json!("retry"));
    assert_eq!(spec["retry"]["on"]["server"][0]["wait_ms"], json!(7));
    assert_eq!(spec["retry"]["on"]["server"][0]["max"], json!(-9));
    assert!(spec["retry"]["on"].get("auth").is_some());
    assert!(spec["retry"]["on"].get("rate_limit").is_none());
}

#[test]
fn action_max_may_be_negative_others_may_not() {
    let g = graph(
        vec![
            trig(None, "t1"),
            json!({"id": "a1", "type": "action", "props": {"kind": "retry", "max": -1}}),
        ],
        vec![edge("t1:out", "a1:in")],
    );
    assert!(compile_graph(&g).is_ok());

    for (ntype, key) in [
        ("action", "wait_ms"),
        ("hedge", "n"),
        ("hedge", "max_parallel"),
        ("hedge", "escalate_after"),
        ("budget", "max_wall_s"),
        ("budget", "max_waves"),
        ("limits", "rpm"),
        ("limits", "tpm"),
        ("condition", "attempt_gt"),
    ] {
        let mut props = json!({});
        if ntype == "action" {
            props["kind"] = json!("retry");
        }
        props[key] = json!(-2);
        let mut nodes = vec![trig(None, "t1")];
        nodes.push(json!({"id": "n1", "type": ntype, "props": props}));
        let err = validate_graph(&graph(nodes, vec![])).unwrap_err();
        assert_eq!(err, format!("节点 n1 的 {key} 不能为负"), "{ntype}.{key}");
    }
}

#[test]
fn bool_props_coerced_and_condition_null_class_ignored() {
    let g = graph(
        vec![
            trig(None, "t1"),
            json!({"id": "c1", "type": "condition", "props": {"class": null, "attempt_gt": null}}),
            json!({"id": "a1", "type": "action", "props": {"kind": "retry", "ignore_retry_after": 1, "no_cooldown": "yes"}}),
            json!({"id": "h1", "type": "hedge", "props": {"adaptive": 0}}),
        ],
        vec![edge("t1:out", "a1:in")],
    );
    // attempt_gt: null → int(None) 失败（Python 语义："必须是整数"）
    let err = validate_graph(&g).unwrap_err();
    assert_eq!(err, "节点 c1 的 attempt_gt 必须是整数");

    let g2 = graph(
        vec![
            trig(None, "t1"),
            json!({"id": "c1", "type": "condition", "props": {"class": null}}),
            json!({"id": "a1", "type": "action", "props": {"kind": "retry", "ignore_retry_after": 1, "no_cooldown": "yes"}}),
            json!({"id": "h1", "type": "hedge", "props": {"adaptive": 0}}),
        ],
        vec![edge("t1:out", "a1:in")],
    );
    let spec = compile_graph(&g2).unwrap();
    assert_eq!(
        spec["retry"]["on"]["rate_limit"][0],
        json!({"kind": "retry", "wait_ms": 0, "ignore_retry_after": true, "no_cooldown": true})
    );
    assert_eq!(spec["retry"]["hedge"]["adaptive"], json!(false));
}

#[test]
fn trigger_without_chain_skipped_and_second_trigger_maps() {
    let g = graph(
        vec![
            trig(Some(vec!["auth"]), "t1"),
            trig(Some(vec!["server"]), "t2"),
            act("stop", "a1"),
        ],
        vec![edge("t2:out", "a1:in")],
    );
    let spec = compile_graph(&g).unwrap();
    let on = spec["retry"]["on"].as_object().unwrap();
    assert_eq!(on.len(), 1);
    assert!(on.contains_key("server"));
    assert!(!on.contains_key("auth"));
}

#[test]
fn deep_chain_500_nodes_does_not_overflow() {
    let mut nodes = vec![trig(Some(vec!["rate_limit"]), "t1")];
    let mut edges = vec![];
    let mut prev = "t1".to_string();
    for i in 1..=500 {
        let id = format!("a{i}");
        nodes.push(json!({
            "id": id,
            "type": "action",
            "props": {"kind": if i == 500 { "stop" } else { "notify" }},
        }));
        edges.push(edge(&format!("{prev}:out"), &format!("{id}:in")));
        prev = id;
    }
    let spec = compile_graph(&graph(nodes, edges)).unwrap();
    let chain = spec["retry"]["on"]["rate_limit"].as_array().unwrap();
    assert_eq!(chain.len(), 500);
    assert_eq!(chain[0]["kind"], json!("notify"));
    assert_eq!(chain[499]["kind"], json!("stop"));
    assert_eq!(spec["notify"], json!({"events": []}));
}
