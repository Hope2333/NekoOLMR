//! PolicyEngine 测试（P1.4 T1，镜像 tests/test_policy.py + tests/test_retry_unlimited.py）。

use olmr_gateway::policy::{
    actions_to_json, default_policy, Action, PolicyEngine, ERROR_CLASSES,
};
use serde_json::{json, Value};

fn acts(e: &mut PolicyEngine, cls: &str, attempt: u32) -> Vec<Action> {
    e.actions_for(cls, attempt, false, None, false)
}

fn js(e: &mut PolicyEngine, cls: &str, attempt: u32) -> Vec<Value> {
    actions_to_json(&acts(e, cls, attempt))
}

#[test]
fn default_policy_shape_and_exact_sequences() {
    let p = default_policy();
    assert_eq!(p.len(), 8);
    assert_eq!(p.len(), ERROR_CLASSES.len());
    for cls in ERROR_CLASSES {
        let seq = p.get(cls).unwrap_or_else(|| panic!("missing {cls}"));
        assert!(!seq.is_empty(), "{cls}");
        let has_terminal = seq.iter().any(|a| {
            matches!(
                a["kind"].as_str(),
                Some("stop" | "next_provider" | "strip_and_retry")
            )
        });
        assert!(has_terminal, "{cls}");
    }
    assert_eq!(
        p["rate_limit"],
        vec![
            json!({"kind": "retry", "backoff_ms": [1000, 2000, 4000]}),
            json!({"kind": "next_provider"}),
            json!({"kind": "notify", "event": "rate_exhausted"}),
        ]
    );
    assert_eq!(
        p["server"],
        vec![
            json!({"kind": "retry", "backoff_ms": [1000, 2000, 4000]}),
            json!({"kind": "next_provider"}),
        ]
    );
    assert_eq!(
        p["auth"],
        vec![
            json!({"kind": "stop"}),
            json!({"kind": "notify", "event": "auth_fail"}),
        ]
    );
    assert_eq!(
        p["model_missing"],
        vec![
            json!({"kind": "blacklist_model"}),
            json!({"kind": "next_provider"}),
        ]
    );
    assert_eq!(p["bad_request"], vec![json!({"kind": "strip_and_retry"})]);
    assert_eq!(
        p["timeout"],
        vec![
            json!({"kind": "retry", "backoff_ms": [1000, 2000, 4000]}),
            json!({"kind": "next_provider"}),
        ]
    );
    assert_eq!(
        p["moderation"],
        vec![
            json!({"kind": "stop"}),
            json!({"kind": "notify", "event": "moderation"}),
        ]
    );
    assert_eq!(
        p["other"],
        vec![
            json!({"kind": "stop"}),
            json!({"kind": "notify", "event": "upstream_error"}),
        ]
    );
}

#[test]
fn rate_limit_default_backoff_ladder_and_ceiling() {
    let mut eng = PolicyEngine::new(&json!({}));
    assert_eq!(eng.max(), 2);
    assert_eq!(
        js(&mut eng, "rate_limit", 0),
        vec![json!({"kind": "retry", "wait_ms": 1000})]
    );
    assert_eq!(
        js(&mut eng, "rate_limit", 1),
        vec![json!({"kind": "retry", "wait_ms": 2000})]
    );
    // cap=2（max_chain 默认）：attempt=2 穷尽 → next_provider + notify
    assert_eq!(
        js(&mut eng, "rate_limit", 2),
        vec![
            json!({"kind": "next_provider"}),
            json!({"kind": "notify", "event": "rate_exhausted"}),
        ]
    );
    // 阶梯封顶：attempt 超过阶梯长度取最后一项 4000
    let mut eng3 = PolicyEngine::new(&json!({"retry": {"max": 5}}));
    assert_eq!(
        js(&mut eng3, "rate_limit", 2),
        vec![json!({"kind": "retry", "wait_ms": 4000})]
    );
    assert_eq!(
        js(&mut eng3, "rate_limit", 4),
        vec![json!({"kind": "retry", "wait_ms": 4000})]
    );
}

#[test]
fn retry_after_override_and_floor() {
    let mut eng = PolicyEngine::new(&json!({}));
    let a = eng.actions_for("rate_limit", 0, false, Some(3.0), false);
    assert_eq!(a, vec![Action::Retry { wait_ms: 3000 }]);
    let a = eng.actions_for("rate_limit", 0, false, Some(0.05), false);
    assert_eq!(a, vec![Action::Retry { wait_ms: 100 }]); // 下限 100ms
    let a = eng.actions_for("rate_limit", 0, false, Some(0.0), false);
    assert_eq!(a, vec![Action::Retry { wait_ms: 100 }]);
    // 非 rate_limit 类不受 retry_after_s 影响
    assert_eq!(
        eng.actions_for("server", 0, false, Some(3.0), false),
        vec![Action::Retry { wait_ms: 1000 }]
    );
    // ignore_retry_after=true 不采信上游 Retry-After
    let mut unlim = PolicyEngine::new(&json!({
        "retry": {
            "max": -1,
            "ignore_retry_after": true,
            "on": {"rate_limit": [{"kind": "retry", "wait_ms": 0}]},
        }
    }));
    assert!(unlim.ignore_retry_after());
    assert_eq!(
        unlim.actions_for("rate_limit", 5, false, Some(30.0), false),
        vec![Action::Retry { wait_ms: 0 }]
    );
    // 默认引擎 retry_after 30s → 30000
    let a = eng.actions_for("rate_limit", 0, false, Some(30.0), false);
    assert_eq!(a, vec![Action::Retry { wait_ms: 30000 }]);
}

#[test]
fn provider_override_and_unknown_class_fallback() {
    let mut eng = PolicyEngine::new(&json!({
        "retry": {"on": {"rate_limit": [{"kind": "stop"}]}}
    }));
    assert_eq!(js(&mut eng, "rate_limit", 0), vec![json!({"kind": "stop"})]);
    // 覆盖不影响其他类
    assert_eq!(
        js(&mut eng, "server", 0),
        vec![json!({"kind": "retry", "wait_ms": 1000})]
    );
    // 未知错误类回落 other 序列
    assert_eq!(
        js(&mut eng, "totally_unknown", 0),
        vec![
            json!({"kind": "stop"}),
            json!({"kind": "notify", "event": "upstream_error"}),
        ]
    );
}

#[test]
fn retry_max_caps_retries() {
    let mut eng = PolicyEngine::new(&json!({"retry": {"max": 1}}));
    assert_eq!(eng.max(), 1);
    assert_eq!(
        js(&mut eng, "rate_limit", 0),
        vec![json!({"kind": "retry", "wait_ms": 1000})]
    );
    assert_eq!(
        js(&mut eng, "rate_limit", 1),
        vec![
            json!({"kind": "next_provider"}),
            json!({"kind": "notify", "event": "rate_exhausted"}),
        ]
    );
    assert_eq!(
        js(&mut eng, "server", 0),
        vec![json!({"kind": "retry", "wait_ms": 1000})]
    );
    assert_eq!(
        js(&mut eng, "server", 1),
        vec![json!({"kind": "next_provider"})]
    );
    // max=0：attempt 0 即穷尽
    let mut zero = PolicyEngine::new(&json!({"retry": {"max": 0}}));
    assert_eq!(zero.max(), 0);
    assert_eq!(
        js(&mut zero, "server", 0),
        vec![json!({"kind": "next_provider"})]
    );
}

#[test]
fn unlimited_cap_keeps_retrying() {
    let unlim = json!({
        "max": -1,
        "ignore_retry_after": true,
        "on": {
            "rate_limit": [{"kind": "retry", "wait_ms": 0}],
            "server": [{"kind": "retry", "wait_ms": 0}],
            "timeout": [{"kind": "retry", "wait_ms": 0}],
        }
    });
    let mut eng = PolicyEngine::new(&json!({"retry": unlim, "model": "m", "id": "p"}));
    assert_eq!(eng.max(), -1);
    assert_eq!(eng.model(), "m");
    assert_eq!(eng.provider(), "p");
    for attempt in [0u32, 3, 1000, 1_000_000] {
        assert_eq!(
            acts(&mut eng, "rate_limit", attempt),
            vec![Action::Retry { wait_ms: 0 }],
            "attempt {attempt}"
        );
    }
    for cls in ["server", "timeout", "rate_limit"] {
        assert_eq!(acts(&mut eng, cls, 50), vec![Action::Retry { wait_ms: 0 }], "{cls}");
    }
    // 不采信 Retry-After，也不取 100ms 下限
    assert_eq!(
        eng.actions_for("rate_limit", 5, false, Some(30.0), false),
        vec![Action::Retry { wait_ms: 0 }]
    );
}

#[test]
fn pinned_never_returns_next_provider() {
    let mut eng = PolicyEngine::new(&json!({}));
    for cls in ERROR_CLASSES {
        for attempt in [0u32, 9] {
            let out = eng.actions_for(cls, attempt, true, None, false);
            assert!(
                !out.iter().any(|a| matches!(a, Action::NextProvider)),
                "{cls} attempt {attempt}"
            );
        }
    }
    assert_eq!(
        eng.actions_for("rate_limit", 9, true, None, false),
        vec![Action::Stop, Action::Notify { event: "rate_exhausted".into() }]
    );
    assert_eq!(eng.actions_for("server", 9, true, None, false), vec![Action::Stop]);
    assert_eq!(
        eng.actions_for("server", 9, false, None, false)[0],
        Action::NextProvider
    );
}

#[test]
fn bad_request_strip_once() {
    let mut eng = PolicyEngine::new(&json!({}));
    assert_eq!(
        eng.actions_for("bad_request", 0, false, None, false),
        vec![Action::StripAndRetry]
    );
    assert_eq!(
        eng.actions_for("bad_request", 0, false, None, true),
        vec![Action::Stop]
    );
}

#[test]
fn terminal_classes_never_retry() {
    let mut eng = PolicyEngine::new(&json!({}));
    for cls in ["auth", "moderation", "other"] {
        for attempt in [0u32, 1, 2, 9] {
            let out = acts(&mut eng, cls, attempt);
            assert!(
                !out.iter().any(|a| matches!(a, Action::Retry { .. })),
                "{cls} {attempt}"
            );
        }
    }
    assert_eq!(
        js(&mut eng, "auth", 0),
        vec![
            json!({"kind": "stop"}),
            json!({"kind": "notify", "event": "auth_fail"}),
        ]
    );
    assert_eq!(
        js(&mut eng, "moderation", 0),
        vec![
            json!({"kind": "stop"}),
            json!({"kind": "notify", "event": "moderation"}),
        ]
    );
    assert_eq!(
        js(&mut eng, "other", 0),
        vec![
            json!({"kind": "stop"}),
            json!({"kind": "notify", "event": "upstream_error"}),
        ]
    );
}

#[test]
fn simulation_429_429_200() {
    let mut eng = PolicyEngine::new(&json!({"id": "p1", "model": "m1"}));
    let upstream = [429u16, 429, 200];
    let mut waits: Vec<u64> = Vec::new();
    let mut outcome = "exhausted";
    for (attempt, status) in upstream.iter().enumerate() {
        if *status == 200 {
            outcome = "success";
            break;
        }
        let cls = olmr_gateway::errors::classify(*status, "");
        let out = eng.actions_for(cls, attempt as u32, false, None, false);
        assert_eq!(out.len(), 1, "attempt {attempt}: {out:?}");
        match &out[0] {
            Action::Retry { wait_ms } => waits.push(*wait_ms),
            other => panic!("unexpected {other:?}"),
        }
    }
    assert_eq!(waits, vec![1000, 2000]);
    assert_eq!(outcome, "success");
}

#[test]
fn exhaustion_all_providers_fail() {
    let providers = ["p1", "p2"];
    let mut events: Vec<String> = Vec::new();
    let mut all_notifications: Vec<Value> = Vec::new();
    for (idx, pid) in providers.iter().enumerate() {
        let mut eng = PolicyEngine::new(&json!({"id": pid, "model": "m1"}));
        for attempt in [0u32, 1] {
            let out = acts(&mut eng, "rate_limit", attempt);
            assert!(matches!(out.as_slice(), [Action::Retry { .. }]), "{pid} {attempt}");
        }
        let last = idx == providers.len() - 1;
        let terminal = eng.actions_for("rate_limit", 2, last, None, false);
        let kinds: Vec<String> = terminal
            .iter()
            .map(|a| a.to_json()["kind"].as_str().unwrap().to_string())
            .collect();
        if last {
            assert!(kinds.iter().any(|k| k == "stop"));
        } else {
            assert!(kinds.iter().any(|k| k == "next_provider"));
        }
        events.extend(
            eng.notifications
                .iter()
                .map(|n| n["event"].as_str().unwrap().to_string()),
        );
        all_notifications.extend(eng.notifications.clone());
    }
    assert_eq!(events, vec!["rate_exhausted", "rate_exhausted"]);
    for n in &all_notifications {
        assert_eq!(n["ts"], json!(0));
        assert_eq!(n["error_class"], json!("rate_limit"));
        assert_eq!(n["event"], json!("rate_exhausted"));
    }
}

#[test]
fn blacklist_model_fires_once() {
    let mut eng = PolicyEngine::new(&json!({"id": "p1", "model": "m1"}));
    assert!(!eng.blacklisted());
    let first = eng.actions_for("model_missing", 0, false, None, false);
    assert_eq!(first, vec![Action::BlacklistModel, Action::NextProvider]);
    assert!(eng.blacklisted());
    // 第二次不再产出 BlacklistModel（触发一次）
    let second = eng.actions_for("model_missing", 1, false, None, false);
    assert_eq!(second, vec![Action::NextProvider]);

    // pinned 首次同样产出 BlacklistModel + stop；重入不再产出
    let mut pinned = PolicyEngine::new(&json!({"id": "p1", "model": "m1"}));
    assert_eq!(
        pinned.actions_for("model_missing", 0, true, None, false),
        vec![Action::BlacklistModel, Action::Stop]
    );
    assert_eq!(
        pinned.actions_for("model_missing", 1, true, None, false),
        vec![Action::Stop]
    );
}

#[test]
fn notify_events_are_recorded_deterministically() {
    let mut eng = PolicyEngine::new(&json!({}));
    let _ = acts(&mut eng, "auth", 0);
    let _ = acts(&mut eng, "auth", 0);
    assert_eq!(
        eng.notifications,
        vec![
            json!({"event": "auth_fail", "error_class": "auth", "ts": 0}),
            json!({"event": "auth_fail", "error_class": "auth", "ts": 0}),
        ]
    );
    // 穷尽事件 + 自定义 event
    let mut eng2 = PolicyEngine::new(&json!({
        "retry": {"on": {"server": [{"kind": "notify", "event": "custom"}]}}
    }));
    let out = acts(&mut eng2, "server", 0);
    assert_eq!(out, vec![Action::Notify { event: "custom".into() }]);
    assert_eq!(
        eng2.notifications,
        vec![json!({"event": "custom", "error_class": "server", "ts": 0})]
    );
    // notify 缺 event → 默认 upstream_error
    let mut eng3 = PolicyEngine::new(&json!({
        "retry": {"on": {"server": [{"kind": "notify"}]}}
    }));
    let out = acts(&mut eng3, "server", 0);
    assert_eq!(out, vec![Action::Notify { event: "upstream_error".into() }]);
}

#[test]
fn backoff_cap_truncates_waits() {
    let mut eng = PolicyEngine::new(&json!({"retry": {"max": 5, "backoff_cap_ms": 1500}}));
    assert_eq!(
        js(&mut eng, "rate_limit", 0),
        vec![json!({"kind": "retry", "wait_ms": 1000})]
    );
    assert_eq!(
        js(&mut eng, "rate_limit", 1),
        vec![json!({"kind": "retry", "wait_ms": 1500})]
    );
    assert_eq!(
        js(&mut eng, "rate_limit", 2),
        vec![json!({"kind": "retry", "wait_ms": 1500})]
    );
    // retry_after 超过上限也被截断
    let a = eng.actions_for("rate_limit", 0, false, Some(5.0), false);
    assert_eq!(a, vec![Action::Retry { wait_ms: 1500 }]);
}

#[test]
fn empty_override_sequence_falls_back_to_terminal() {
    let mut eng = PolicyEngine::new(&json!({
        "retry": {"on": {"server": [], "auth": [{"kind": "retry", "wait_ms": 5}]}}
    }));
    // 空序列 → 兜底 next_provider
    assert_eq!(js(&mut eng, "server", 0), vec![json!({"kind": "next_provider"})]);
    assert_eq!(
        eng.actions_for("server", 0, true, None, false),
        vec![Action::Stop]
    );
    // 纯 retry 覆盖序列：cap 内 retry；穷尽后兜底终止
    assert_eq!(
        js(&mut eng, "auth", 0),
        vec![json!({"kind": "retry", "wait_ms": 5})]
    );
    assert_eq!(
        js(&mut eng, "auth", 2),
        vec![json!({"kind": "next_provider"})]
    );
}

#[test]
fn determinism_byte_identical() {
    fn drive(cfg: &Value) -> Vec<u8> {
        let mut eng = PolicyEngine::new(cfg);
        let mut out: Vec<Value> = Vec::new();
        for cls in ERROR_CLASSES {
            out.push(Value::Array(actions_to_json(&eng.actions_for(
                cls,
                0,
                false,
                None,
                false,
            ))));
            out.push(Value::Array(actions_to_json(&eng.actions_for(
                cls, 3, true, None, true,
            ))));
            out.push(Value::Array(actions_to_json(&eng.actions_for(
                "rate_limit",
                1,
                false,
                Some(2.5),
                false,
            ))));
        }
        out.push(Value::Array(eng.notifications.clone()));
        serde_json::to_vec(&Value::Array(out)).unwrap()
    }
    let cfg = json!({
        "id": "p1",
        "model": "m1",
        "retry": {"max": 1, "on": {"rate_limit": [{"kind": "stop"}]}}
    });
    assert_eq!(drive(&cfg), drive(&cfg));
    assert_eq!(drive(&json!({"retry": {}})), drive(&Value::Null));
}

#[test]
fn action_to_json_shapes() {
    assert_eq!(
        Action::Retry { wait_ms: 7 }.to_json(),
        json!({"kind": "retry", "wait_ms": 7})
    );
    assert_eq!(Action::NextProvider.to_json(), json!({"kind": "next_provider"}));
    assert_eq!(Action::Stop.to_json(), json!({"kind": "stop"}));
    assert_eq!(Action::StripAndRetry.to_json(), json!({"kind": "strip_and_retry"}));
    assert_eq!(Action::BlacklistModel.to_json(), json!({"kind": "blacklist_model"}));
    assert_eq!(
        Action::Notify { event: "x".into() }.to_json(),
        json!({"kind": "notify", "event": "x"})
    );
}
