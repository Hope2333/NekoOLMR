//! `/GP/` 作用域 + 团组纯逻辑测试（P1.3 T1），镜像 `tests/test_gp_scope.py`
//! 与 `tests/test_teams.py` 的纯逻辑层（不依赖 http/网络）。

use olmr_gateway::dialect::{prepare, PrepareError};
use olmr_gateway::gp::{
    canonical_names, canonical_of, gp_translate, model_cards, passthrough_alias_cards, translate,
};
use olmr_gateway::teams::{
    ctx_range_of, get_team, list_teams, normalize_team, parse_member, score, select_member,
    ALL_COOLING, ALL_FILTERED, CTX_BASE, DEFAULT_MAX_CHAIN, NO_MEMBERS,
};
use olmr_registry::Registry;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};

static SEQ: AtomicUsize = AtomicUsize::new(0);

fn load_registry(value: Value) -> Registry {
    let n = SEQ.fetch_add(1, Ordering::SeqCst);
    let path: PathBuf = std::env::temp_dir().join(format!(
        "olmr_gp_scope_{}_{}.json",
        std::process::id(),
        n
    ));
    std::fs::write(&path, serde_json::to_vec(&value).unwrap()).unwrap();
    let reg = Registry::load(&path).expect("registry 加载成功");
    let _ = std::fs::remove_file(&path);
    reg
}

fn provider(pid: &str, models: Value, default: Option<&str>) -> Value {
    let mut obj = json!({
        "id": pid,
        "backend": "online",
        "base_url": format!("https://{pid}.example/v1"),
        "key_path": format!("~/.secrets/{pid}"),
        "models": models,
    });
    if let Some(d) = default {
        obj["default_model"] = json!(d);
    }
    obj
}

/// 镜像 `tests/test_teams.py` 的 registry 夹具。
fn selection_registry() -> Registry {
    load_registry(json!({
        "default": "small",
        "providers": {
            "p-small": provider("p-small", json!({"small": {"ctx": 1000}, "alpha": {"ctx": 1000}}), Some("small")),
            "p-mid": provider("p-mid", json!({"mid": {"ctx": 16000}}), Some("mid")),
            "p-big": provider("p-big", json!({"big": {"ctx": 200000}, "omega": {"ctx": 200000}}), Some("big")),
            "p-no-default": provider("p-no-default", json!({"orphan": {"ctx": 5000}}), None),
            "p-bad-default": provider("p-bad-default", json!({"real": {"ctx": 5000}}), Some("absent")),
            "p-flat": provider("p-flat", json!({"flat": {}}), Some("flat"))
        },
        "models": {},
        "teams": {
            "gp": {"kind": "gp", "members": []},
            "主力": {"kind": "policy", "members": []},
            "hidden": {"kind": "policy", "passthrough": false, "members": []},
            "chain": {"kind": "policy", "max_chain": 4, "members": []}
        }
    }))
}

fn gp_registry() -> Registry {
    load_registry(json!({
        "teams": {
            "gem": {"kind": "gp", "members": [{"ref": "model:m1"}, {"ref": "model:m2"}]},
            "vis": {"kind": "gp", "passthrough": true, "members": [{"ref": "model:v1"}]},
            "hidden": {"kind": "policy", "members": ["model:m1"]},
            "empty": {"kind": "gp", "members": []}
        },
        "models": {
            "m1": {"ctx": 32768},
            "m2": {"ctx": 65536},
            "v1": {"ctx": 4096, "kind": "vision"}
        }
    }))
}

fn empty_health() -> HashMap<String, f64> {
    HashMap::new()
}

// ---------------------------------------------------------------------------
// Pre-req 表：canonical_of / translate / gp_translate
// ---------------------------------------------------------------------------

#[test]
fn canonical_of_prefixed_and_bare() {
    assert_eq!(canonical_of("GP/gem"), ("gem".to_string(), true));
    assert_eq!(canonical_of("  GP/ gem  "), ("gem".to_string(), true));
    assert_eq!(canonical_of("gem"), ("gem".to_string(), false));
    assert_eq!(canonical_of("  gem "), ("gem".to_string(), false));
    assert_eq!(canonical_of("GP/"), ("".to_string(), true));
}

#[test]
fn translate_none_and_bare_non_gp_pass_through() {
    let reg = gp_registry();
    let h = empty_health();
    assert_eq!(translate(&reg, None, 0, &h, 0.0), (None, None));
    // 裸名非 gp 团队 → 放行（不报错）
    assert_eq!(translate(&reg, Some("some-local-model"), 0, &h, 0.0), (None, None));
    assert_eq!(translate(&reg, Some("hidden"), 0, &h, 0.0), (None, None));
    // 空串 / GP/ 空 canon
    assert_eq!(translate(&reg, Some(""), 0, &h, 0.0), (None, None));
    assert_eq!(
        translate(&reg, Some("GP/"), 0, &h, 0.0),
        (None, Some("GP 模型不存在: GP/".to_string()))
    );
}

#[test]
fn translate_gp_prefix_errors_and_success() {
    let reg = gp_registry();
    let h = empty_health();
    // 未知 GP/ 前缀 / 非 gp 团队 GP/ 前缀 → 404 文案
    assert_eq!(
        translate(&reg, Some("GP/nope"), 0, &h, 0.0),
        (None, Some("GP 模型不存在: GP/nope".to_string()))
    );
    assert_eq!(
        translate(&reg, Some("GP/hidden"), 0, &h, 0.0),
        (None, Some("GP 模型不存在: GP/hidden".to_string()))
    );
    // 裸名非 gp 团队 → 放行
    assert_eq!(translate(&reg, Some("nope"), 0, &h, 0.0), (None, None));
    // 空成员 → 无可用成员（no_members）
    assert_eq!(
        translate(&reg, Some("GP/empty"), 0, &h, 0.0),
        (None, Some("GP 模型 empty 无可用成员（no_members）".to_string()))
    );
    assert_eq!(
        translate(&reg, Some("empty"), 0, &h, 0.0),
        (None, Some("GP 模型 empty 无可用成员（no_members）".to_string()))
    );
    // GP/ 前缀与裸名同解
    let a = translate(&reg, Some("GP/gem"), 0, &h, 0.0);
    let b = translate(&reg, Some("gem"), 0, &h, 0.0);
    assert_eq!(a, b);
    assert!(a.0.is_some() && a.1.is_none());
    assert!(matches!(a.0.as_deref(), Some("m1" | "m2")));
}

#[test]
fn gp_translate_scope_and_passthrough_gate() {
    let reg = gp_registry();
    let h = empty_health();
    // 作用域内 = translate（裸名 gem 可解析）
    assert_eq!(
        gp_translate(&reg, Some("GP/gem"), 0, true, &h, 0.0),
        translate(&reg, Some("GP/gem"), 0, &h, 0.0)
    );
    assert!(gp_translate(&reg, Some("gem"), 0, true, &h, 0.0).0.is_some());

    // 作用域外 GP/<passthrough=false> → 明确 404 文案
    assert_eq!(
        gp_translate(&reg, Some("GP/gem"), 0, false, &h, 0.0),
        (None, Some("GP 团队 gem 未开透传（passthrough=false）".to_string()))
    );
    // 作用域外 GP/<未知> → GP 模型不存在
    assert_eq!(
        gp_translate(&reg, Some("GP/nope"), 0, false, &h, 0.0),
        (None, Some("GP 模型不存在: GP/nope".to_string()))
    );
    // 作用域外 GP/<passthrough=true> → 正常选成员
    let (m, e) = gp_translate(&reg, Some("GP/vis"), 0, false, &h, 0.0);
    assert_eq!(e, None);
    assert_eq!(m.as_deref(), Some("v1"));
    // 作用域外裸名 / None → 零影响
    assert_eq!(gp_translate(&reg, Some("gem"), 0, false, &h, 0.0), (None, None));
    assert_eq!(gp_translate(&reg, None, 0, false, &h, 0.0), (None, None));
}

// ---------------------------------------------------------------------------
// teams：规范化 / 打分 / ctx_range / 冷却
// ---------------------------------------------------------------------------

#[test]
fn team_defaults_and_normalization() {
    let reg = selection_registry();
    let gp = get_team(reg.data(), "gp").unwrap();
    assert_eq!(gp["kind"], "gp");
    assert_eq!(gp["passthrough"], false); // gp 默认不暴露
    assert_eq!(gp["members"], json!([]));
    assert_eq!(gp["id"], "gp");

    let main = get_team(reg.data(), "主力").unwrap();
    assert_eq!(main["passthrough"], true); // policy 默认暴露
    assert_eq!(main["max_chain"], DEFAULT_MAX_CHAIN);
    assert_eq!(DEFAULT_MAX_CHAIN, 2);
    assert_eq!(get_team(reg.data(), "hidden").unwrap()["passthrough"], false);
    assert_eq!(get_team(reg.data(), "chain").unwrap()["max_chain"], 4);
    assert!(get_team(reg.data(), "missing").is_none());

    // 原始字段保留；retry.max_chain 兜底
    let n = normalize_team(&json!({"kind": "gp", "members": ["model:x"], "note": "raw", "retry": {"max_chain": 5}}), "g1");
    assert_eq!(n["id"], "g1");
    assert_eq!(n["name"], "g1");
    assert_eq!(n["note"], "raw");
    assert_eq!(n["members"], json!(["model:x"]));
    assert_eq!(n["max_chain"], 5);
    // 非数组 members → []
    let n2 = normalize_team(&json!({"members": "not-a-list", "max_chain": true}), "g2");
    assert_eq!(n2["members"], json!([]));
    assert_eq!(n2["max_chain"], 2); // bool 不算整数

    let teams = list_teams(reg.data());
    assert_eq!(teams.len(), 4);
    assert!(teams.contains_key("主力") && teams.contains_key("gp"));
}

#[test]
fn parse_member_shorthands_and_ignored_fields() {
    assert_eq!(
        parse_member(&json!("model:x")),
        Some(olmr_gateway::teams::Member {
            ref_: "model:x".to_string(),
            weight: 1.0,
            min_ctx: 0,
            ctx_pref: 0.0
        })
    );
    assert_eq!(parse_member(&json!(42)), None);
    assert_eq!(parse_member(&json!({"weight": 2.0})), None);
    assert_eq!(parse_member(&json!("")), None);
    let m = parse_member(&json!({
        "ref": "model:small", "weight": "bad", "min_ctx": null,
        "ctx_pref": "x", "extra": {"ignored": true}
    }))
    .unwrap();
    assert_eq!(m.weight, 1.0);
    assert_eq!(m.min_ctx, 0);
    assert_eq!(m.ctx_pref, 0.0);
    // min_ctx 负数夹到 0
    assert_eq!(parse_member(&json!({"ref": "model:small", "min_ctx": -7})).unwrap().min_ctx, 0);
}

#[test]
fn score_formula_and_tie_break() {
    let reg = selection_registry();
    let h = empty_health();
    assert_eq!(CTX_BASE, 8192.0);
    assert_eq!(score(1.5, 100.0, 0), 0.0);
    assert_eq!(score(1.5, 100.0, 1000), 1.5); // ctx <= 8192 无增益
    let expected = 1.0 * (1.0 + (16000.0_f64 / 8192.0).log2());
    assert!((score(1.0, 100.0, 16000) - expected).abs() < 1e-12);

    // 纯权重：alpha(weight2) > omega(weight1)
    let team = json!({"kind": "policy", "members": [
        {"ref": "model:alpha", "weight": 2.0, "ctx_pref": 0},
        {"ref": "model:omega", "weight": 1.0, "ctx_pref": 0}
    ]});
    assert_eq!(select_member(&reg, &team, 0, &h, 0.0), Ok("alpha".to_string()));

    // 同 ctx_pref 时大 ctx 翻转
    let team_hi = json!({"kind": "policy", "members": [
        {"ref": "model:alpha", "weight": 2.0, "ctx_pref": 100},
        {"ref": "model:omega", "weight": 1.0, "ctx_pref": 100}
    ]});
    assert_eq!(select_member(&reg, &team_hi, 0, &h, 0.0), Ok("omega".to_string()));

    // ctx_pref 单调性：pref 0 → 同分字典序 alpha；pref 100 → omega
    let mut winners = Vec::new();
    for pref in (0..=100).step_by(10) {
        let team = json!({"kind": "policy", "members": [
            {"ref": "model:alpha", "ctx_pref": 0},
            {"ref": "model:omega", "ctx_pref": pref}
        ]});
        winners.push(select_member(&reg, &team, 0, &h, 0.0).unwrap());
    }
    assert_eq!(winners[0], "alpha");
    assert_eq!(winners[10], "omega");
    let mut saw_omega = false;
    for w in &winners {
        if w == "omega" {
            saw_omega = true;
        } else {
            assert!(!saw_omega, "ctx_pref 单调性被破坏: {winners:?}");
        }
    }

    // 同分 tie-break：ref 字典序小者（alpha < small，且稳定）
    let tie = json!({"kind": "policy", "members": ["model:small", "model:alpha"]});
    for _ in 0..3 {
        assert_eq!(select_member(&reg, &tie, 0, &h, 0.0), Ok("alpha".to_string()));
    }
}

#[test]
fn provider_shorthand_and_ctx_filters() {
    let reg = selection_registry();
    let h = empty_health();
    let team = |members: Value| json!({"kind": "policy", "members": members});

    // provider 简写 → default_model
    assert_eq!(
        select_member(&reg, &team(json!(["provider:p-mid"])), 0, &h, 0.0),
        Ok("mid".to_string())
    );
    // default_model 缺失 / 不在 children → filtered
    assert_eq!(
        select_member(&reg, &team(json!(["provider:p-no-default"])), 0, &h, 0.0),
        Err(ALL_FILTERED)
    );
    assert_eq!(
        select_member(&reg, &team(json!(["provider:p-bad-default"])), 0, &h, 0.0),
        Err(ALL_FILTERED)
    );
    // 缺 ctx 视为 0：分数 0；有 ctx 成员胜出
    assert_eq!(
        select_member(&reg, &team(json!(["model:flat", "model:small"])), 0, &h, 0.0),
        Ok("small".to_string())
    );
    // ctx_hint 过滤
    assert_eq!(
        select_member(&reg, &team(json!(["model:small"])), 2000, &h, 0.0),
        Err(ALL_FILTERED)
    );
    // 成员 min_ctx 过滤；门槛取 max(ctx_hint, min_ctx)
    assert_eq!(
        select_member(
            &reg,
            &team(json!([{"ref": "model:small", "min_ctx": 2000}])),
            0,
            &h,
            0.0
        ),
        Err(ALL_FILTERED)
    );
    assert_eq!(
        select_member(
            &reg,
            &team(json!([
                {"ref": "model:small", "min_ctx": 8000},
                {"ref": "model:mid", "min_ctx": 2000}
            ])),
            5000,
            &h,
            0.0
        ),
        Ok("mid".to_string())
    );

    // 空成员 / 全不可解析
    assert_eq!(select_member(&reg, &team(json!([])), 0, &h, 0.0), Err(NO_MEMBERS));
    assert_eq!(select_member(&reg, &json!({}), 0, &h, 0.0), Err(NO_MEMBERS));
    assert_eq!(
        select_member(
            &reg,
            &team(json!(["model:nope", "provider:nope", "plain-name", 42, {"weight": 2.0}])),
            0,
            &h,
            0.0
        ),
        Err(ALL_FILTERED)
    );
}

#[test]
fn ctx_range_parsing_upper_soft_lower_fallback() {
    assert_eq!(ctx_range_of(&json!({"ctx_range": [1000, 8000]})), (1000, 8000));
    assert_eq!(ctx_range_of(&json!({"ctx_range": [8000, 1000]})), (1000, 8000)); // 反序交换
    assert_eq!(ctx_range_of(&json!({"ctx_range": [5000, 0]})), (5000, 0));
    assert_eq!(ctx_range_of(&json!({"ctx_range": [-9, -3]})), (0, 0));
    assert_eq!(ctx_range_of(&json!({"ctx_range": [1]})), (0, 0));
    assert_eq!(ctx_range_of(&json!({})), (0, 0));

    let reg = selection_registry();
    let h = empty_health();

    // 上界软约束：区间内有成员就用区间内（即使区间外成员分数更高）
    let team = json!({"kind": "policy", "ctx_range": [2000, 32000], "members": [
        {"ref": "model:alpha", "weight": 10.0, "ctx_pref": 100},
        {"ref": "model:mid", "weight": 1.0},
        {"ref": "model:big", "weight": 10.0, "ctx_pref": 100}
    ]});
    assert_eq!(select_member(&reg, &team, 0, &h, 0.0), Ok("mid".to_string()));

    // 上界区间清空 → 忽略上界回到原有行为
    let team_hi = json!({"kind": "policy", "ctx_range": [0, 500], "members": [
        {"ref": "model:mid", "weight": 1.0},
        {"ref": "model:big", "weight": 2.0}
    ]});
    assert_eq!(select_member(&reg, &team_hi, 0, &h, 0.0), Ok("big".to_string()));

    // 下界硬约束但清空时回退（可用性优先）
    let team_lo = json!({"kind": "policy", "ctx_range": [50000, 0], "members": ["model:alpha"]});
    assert_eq!(select_member(&reg, &team_lo, 0, &h, 0.0), Ok("alpha".to_string()));
}

#[test]
fn health_cooldown_and_reasons() {
    let reg = selection_registry();
    let empty = empty_health();
    let team = json!({"kind": "policy", "members": [
        {"ref": "model:alpha", "weight": 2.0, "ctx_pref": 0},
        {"ref": "model:omega", "weight": 1.0, "ctx_pref": 0}
    ]});
    assert_eq!(select_member(&reg, &team, 0, &empty, 1000.0), Ok("alpha".to_string()));

    // alpha 冷却中 → 退到 omega；冷却结束恢复
    let mut health = HashMap::new();
    health.insert("alpha".to_string(), 1030.0);
    assert_eq!(select_member(&reg, &team, 0, &health, 1000.0), Ok("omega".to_string()));
    assert_eq!(select_member(&reg, &team, 0, &health, 1031.0), Ok("alpha".to_string()));

    // 全冷却 → all_cooling
    let mut both = HashMap::new();
    both.insert("alpha".to_string(), 20.0);
    both.insert("omega".to_string(), 20.0);
    assert_eq!(select_member(&reg, &team, 0, &both, 10.0), Err(ALL_COOLING));
    // 有成员通过 ctx 但全冷却 → all_cooling；全被 ctx 过滤 → all_filtered
    let filtered_team = json!({"kind": "policy", "members": [
        {"ref": "model:small", "min_ctx": 5000},
        {"ref": "model:omega", "ctx_pref": 100}
    ]});
    let mut omega_cool = HashMap::new();
    omega_cool.insert("omega".to_string(), 20.0);
    assert_eq!(select_member(&reg, &filtered_team, 0, &omega_cool, 10.0), Err(ALL_COOLING));

    // 无 — 仅验证 team 不被修改
    let raw = json!({"kind": "policy", "members": [
        {"ref": "model:small", "weight": 1.0, "min_ctx": 0, "ctx_pref": 0}
    ]});
    let before = raw.to_string();
    let _ = select_member(&reg, &raw, 0, &empty, 0.0);
    assert_eq!(raw.to_string(), before);
}

// ---------------------------------------------------------------------------
// GP 模型卡 / 透传卡 / 列表隔离
// ---------------------------------------------------------------------------

#[test]
fn model_cards_gp_projection_and_no_leak() {
    let reg = gp_registry();
    assert_eq!(
        canonical_names(&reg),
        vec!["empty".to_string(), "gem".to_string(), "vis".to_string()]
    );
    let cards = model_cards(&reg);
    assert_eq!(cards.len(), 3);
    assert_eq!(cards[0]["id"], "GP/empty");
    assert_eq!(cards[1]["id"], "GP/gem");
    assert_eq!(cards[1]["object"], "model");
    assert_eq!(cards[1]["created"], 0);
    assert_eq!(cards[1]["owned_by"], "neko-olmr/gp");
    assert_eq!(cards[1]["context_length"], 65536); // 取成员最大 ctx
    assert_eq!(cards[1]["capabilities"], json!(["completion", "chat"]));
    assert_eq!(cards[1]["meta"], json!({"kind": "gp", "members": 2}));
    assert!(cards[1].get("name").is_none(), "Python GP 卡无 name 字段");
    // 空成员 → 32768 回落
    assert_eq!(cards[0]["context_length"], 32768);
    // vision 成员 → capabilities 含 vision
    assert_eq!(cards[2]["id"], "GP/vis");
    assert_eq!(cards[2]["context_length"], 4096);
    assert_eq!(cards[2]["capabilities"], json!(["completion", "chat", "vision"]));
    // 成员名不外泄
    let blob = serde_json::to_string(&cards).unwrap();
    assert!(!blob.contains("m1") && !blob.contains("m2") && !blob.contains("v1"));
}

#[test]
fn passthrough_cards_only_for_passthrough_gp() {
    let reg = gp_registry();
    let cards = passthrough_alias_cards(&reg);
    assert_eq!(cards.len(), 1);
    assert_eq!(cards[0]["id"], "GP/vis");
    assert_eq!(cards[0]["meta"], json!({"kind": "gp", "members": 1}));
    // 显式 passthrough=false 的 gp 不出现在整体面
    let reg2 = load_registry(json!({
        "teams": {
            "a": {"kind": "gp", "passthrough": false, "members": ["model:m1"]},
            "b": {"kind": "policy", "passthrough": true, "members": ["model:m1"]}
        },
        "models": {"m1": {"ctx": 1000}}
    }));
    assert!(passthrough_alias_cards(&reg2).is_empty());
    assert_eq!(canonical_names(&reg2), vec!["a".to_string()]);
    // 无 teams 键 → 空
    let reg3 = load_registry(json!({"models": {}}));
    assert!(model_cards(&reg3).is_empty());
    assert!(passthrough_alias_cards(&reg3).is_empty());
    assert!(canonical_names(&reg3).is_empty());
}

// ---------------------------------------------------------------------------
// dialect::prepare：GP 解析 → 路由 → 代理计划
// ---------------------------------------------------------------------------

#[test]
fn prepare_gp_and_passthrough_route() {
    let reg = load_registry(json!({
        "default": "m1",
        "settings": {"net_proxy_mode": "direct"},
        "providers": {
            "p1": {
                "id": "p1",
                "backend": "online",
                "base_url": "https://p1.example/v1",
                "models": {"m1": {"ctx": 32768}},
                "default_model": "m1"
            }
        },
        "models": {},
        "teams": {
            "gem": {"kind": "gp", "passthrough": true, "members": ["model:m1"]},
            "hidden": {"kind": "gp", "members": ["model:m1"]}
        }
    }));
    let p = prepare(&reg, Some("GP/gem"), false, 0).expect("prepare 成功");
    assert_eq!(p.route.name, "m1");
    assert_eq!(p.route.upstream, "m1");
    assert_eq!(p.route.cfg["backend"], "online");
    assert_eq!(p.plan.mode, "direct");

    // 作用域外未开透传 → PrepareError::Gp(文案)
    assert!(matches!(
        prepare(&reg, Some("GP/hidden"), false, 0),
        Err(PrepareError::Gp(ref m)) if m == "GP 团队 hidden 未开透传（passthrough=false）"
    ));
    // 作用域内裸 canonical 可解析
    let p2 = prepare(&reg, Some("gem"), true, 0).expect("作用域内解析成功");
    assert_eq!(p2.route.upstream, "m1");
}
