//! 模型卡构造（对齐 `gateway/gateway.py` `model_card` + 别名卡 + `gateway/gp_scope.py` + `plugin_card`）。

use olmr_registry::alias_entries;
use serde_json::{json, Map, Value};

/// Python 真值语义（None/0/""/False/空容器为假）。
fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64().map(|f| f != 0.0).unwrap_or(true),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// Python `or` 链：返回第一个为真值。
fn first_truthy<'a>(vals: &[Option<&'a Value>]) -> Option<&'a Value> {
    vals.iter().flatten().copied().find(|v| truthy(Some(v)))
}

/// Python `int(x or 0)` 近似（非数值类型按 0）。
fn py_int_or_zero(v: Option<&Value>) -> i64 {
    match v {
        Some(Value::Number(n)) => n
            .as_i64()
            .or_else(|| n.as_u64().map(|u| u.min(i64::MAX as u64) as i64))
            .or_else(|| n.as_f64().map(|f| f as i64))
            .unwrap_or(0),
        Some(Value::Bool(b)) => i64::from(*b),
        Some(Value::String(s)) => s.trim().parse::<f64>().map(|f| f as i64).unwrap_or(0),
        _ => 0,
    }
}

/// `cfg.get("ctx") or max(tiers ctx) or 32768`
fn context_length(name: &str, cfg: &Value, models: &Map<String, Value>) -> i64 {
    let ctx = cfg.get("ctx");
    if truthy(ctx) {
        return py_int_or_zero(ctx);
    }
    let tiers: Vec<&Value> = match cfg.get("tiers") {
        Some(Value::Array(items)) => items.iter().collect(),
        // 缺省 `[name]`：模型自身 ctx 此刻为假值，结果 0，等价于空集。
        _ => match models.get(name) {
            Some(self_cfg) => {
                let own_ctx = self_cfg.get("ctx");
                if truthy(own_ctx) {
                    return py_int_or_zero(own_ctx);
                }
                Vec::new()
            }
            None => Vec::new(),
        },
    };
    let mut max_ctx: i64 = 0;
    for t in tiers {
        if let Some(tname) = t.as_str() {
            if let Some(tctx) = models.get(tname).and_then(|m| m.get("ctx")) {
                let c = py_int_or_zero(Some(tctx));
                if c > max_ctx {
                    max_ctx = c;
                }
            }
        }
    }
    if max_ctx > 0 {
        max_ctx
    } else {
        32768
    }
}

/// vision 判定：`mmproj` 为真值或 `kind == "vision"`（对齐 `gateway/gateway.py`）。
pub fn cfg_vision(cfg: &Value) -> bool {
    truthy(cfg.get("mmproj"))
        || cfg.get("kind").and_then(|k| k.as_str()) == Some("vision")
}

/// `model_card(name)`：逐字段对齐 `gateway/gateway.py` `model_card`。
pub fn model_card(
    name: &str,
    cfg: &Value,
    gateway_name: &str,
    models: &Map<String, Value>,
) -> Value {
    let is_online = cfg.get("backend").and_then(|b| b.as_str()) == Some("online");
    let owned_by = if is_online {
        let provider = match cfg.get("provider") {
            Some(Value::String(s)) => s.clone(),
            Some(Value::Null) => "None".to_string(),
            Some(other) => other.to_string(),
            None => "online".to_string(),
        };
        format!("{gateway_name}/{provider}")
    } else {
        format!("{gateway_name}/local")
    };

    let display = first_truthy(&[
        cfg.get("display_name"),
        cfg.get("name"),
    ]);
    let card_name = match display {
        Some(Value::String(s)) => s.clone(),
        Some(other) => other.to_string(),
        None => name.to_string(),
    };

    let mut caps = vec![json!("completion"), json!("chat")];
    let vision = cfg_vision(cfg);
    if vision {
        caps.push(json!("vision"));
    }

    let meta = json!({
        "parameters": cfg.get("params").cloned().unwrap_or(Value::Null),
        "quantization": cfg.get("quant").cloned().unwrap_or(Value::Null),
        "backend": cfg.get("backend").cloned().unwrap_or(Value::Null),
        "provider": cfg.get("provider").cloned().unwrap_or(Value::Null),
    });

    json!({
        "id": name,
        "name": card_name,
        "object": "model",
        "created": 0,
        "owned_by": owned_by,
        "context_length": context_length(name, cfg, models),
        "capabilities": caps,
        "meta": meta,
    })
}

/// `/v1/models` 的 data 列表：可见模型卡 + 别名卡 + GP 透传卡。
///
/// 对齐 `gateway/gateway.py` `openai_models`（P1.1 不做隐藏模型，
/// 可见即 registry 派生模型全量）。
pub fn models_payload(reg_data: &Value, models: &Map<String, Value>, gateway_name: &str) -> Value {
    let mut data: Vec<Value> = Vec::new();
    for (name, cfg) in models {
        data.push(model_card(name, cfg, gateway_name, models));
    }
    for (name, cfg) in models {
        for a in alias_entries(cfg) {
            let mut card = model_card(name, cfg, gateway_name, models);
            if let Some(obj) = card.as_object_mut() {
                obj.insert("id".to_string(), json!(a.id));
                obj.insert("name".to_string(), json!(a.name));
                obj.insert("alias_of".to_string(), json!(name));
            }
            data.push(card);
        }
    }
    data.extend(passthrough_alias_cards(reg_data, models));
    json!({"object": "list", "data": data})
}

/// team 成员的模型名列表（对齐 `gateway/gp_scope.py` `_member_names`）。
fn member_names(team: &Map<String, Value>) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    if let Some(Value::Array(members)) = team.get("members") {
        for raw in members {
            let ref_val = match raw {
                Value::Object(m) => m.get("ref"),
                other => Some(other),
            };
            let r = match ref_val.and_then(|v| v.as_str()) {
                Some(s) if !s.is_empty() => s,
                _ => continue,
            };
            let name = match r.split_once(':') {
                Some((_, rest)) => rest,
                None => r,
            };
            if !name.is_empty() && !out.iter().any(|x| x == name) {
                out.push(name.to_string());
            }
        }
    }
    out
}

/// 单张 GP 卡（对齐 `gateway/gp_scope.py` `_card_for`，注意：无 `name` 字段）。
fn gp_card(canon: &str, team: &Map<String, Value>, models: &Map<String, Value>) -> Value {
    let names = member_names(team);
    let mut max_ctx: i64 = 0;
    let mut vision = false;
    for n in &names {
        if let Some(cfg) = models.get(n) {
            let c = py_int_or_zero(cfg.get("ctx"));
            if c > max_ctx {
                max_ctx = c;
            }
            if truthy(cfg.get("mmproj"))
                || cfg.get("kind").and_then(|k| k.as_str()) == Some("vision")
            {
                vision = true;
            }
        }
    }
    let mut caps = vec![json!("completion"), json!("chat")];
    if vision {
        caps.push(json!("vision"));
    }
    json!({
        "id": format!("GP/{canon}"),
        "object": "model",
        "created": 0,
        "owned_by": "neko-olmr/gp",
        "context_length": if max_ctx > 0 { max_ctx } else { 32768 },
        "capabilities": caps,
        "meta": {"kind": "gp", "members": names.len()},
    })
}

/// 整体面 `/v1/models` 的 GP 透传卡：`kind=="gp"` 且 `passthrough` 为真（升序）。
/// 对齐 `gateway/gp_scope.py` `passthrough_alias_cards` / `gateway/teams.py` `normalize_team`。
pub fn passthrough_alias_cards(reg_data: &Value, models: &Map<String, Value>) -> Vec<Value> {
    let teams = match reg_data.get("teams").and_then(|v| v.as_object()) {
        Some(t) => t,
        None => return Vec::new(),
    };
    let mut tids: Vec<&String> = teams.keys().collect();
    tids.sort();
    let mut out = Vec::new();
    for tid in tids {
        let team = match teams.get(tid).and_then(|v| v.as_object()) {
            Some(t) => t,
            None => continue,
        };
        let kind = team
            .get("kind")
            .and_then(|v| v.as_str())
            .filter(|s| !s.is_empty())
            .unwrap_or("policy");
        if kind != "gp" {
            continue;
        }
        // normalize_team: 缺省 passthrough = (kind != "gp") = false；显式值按真值语义。
        let passthrough = match team.get("passthrough") {
            Some(v) => truthy(Some(v)),
            None => kind != "gp",
        };
        if !passthrough {
            continue;
        }
        out.push(gp_card(tid, team, models));
    }
    out
}

/// 插件侧载模型行（调用方已按启用/缓存/free_only 过滤；本函数仅构造卡片）。
#[derive(Debug, Clone)]
pub struct PluginRow {
    pub id: String,
    pub ctx: i64,
    pub free: bool,
    pub free_only: bool,
    pub upstream_base: String,
}

/// 插件模型卡（对齐 `gateway/gateway.py` `_plugin_model_entries`，仅单测调用，
/// 运行时不联网、不产出任何插件模型）。
pub fn plugin_card(row: &PluginRow, gateway_name: &str) -> Value {
    let host = if row.upstream_base.is_empty() {
        String::new()
    } else {
        let after = match row.upstream_base.split_once("://") {
            Some((_, rest)) => rest,
            None => row.upstream_base.as_str(),
        };
        after.split('/').next().unwrap_or("").to_string()
    };
    let src_label = if row.free_only {
        "OpenCode Free"
    } else {
        "OpenCode Zen"
    };
    json!({
        "id": row.id,
        "object": "model",
        "created": 0,
        "provider_label": format!("NekoRouter · {src_label}"),
        "plugin_name": "NekoRouter",
        "owned_by": format!("{gateway_name}/nekorouter"),
        "context_length": if row.ctx > 0 { row.ctx } else { 131072 },
        "capabilities": ["completion", "chat"],
        "meta": {
            "backend": "online",
            "provider": "nekorouter",
            "plugin": "nekorouter",
            "free": row.free,
        },
        "cfg": {
            "backend": "online",
            "provider": "nekorouter",
            "ctx": if row.ctx > 0 { json!(row.ctx) } else { Value::Null },
            "quant": null,
            "params": null,
            "kind": "online",
            "estimate": null,
            "host": if host.is_empty() { Value::Null } else { json!(host) },
            "file": null,
            "vision": false,
        },
        "runtime": {"online": true, "available": true, "plugin": "nekorouter"},
        "plugin": "nekorouter",
        "free": row.free,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use olmr_registry::alias_entries;

    fn models_fixture() -> Map<String, Value> {
        let mut m = Map::new();
        m.insert(
            "local-k".into(),
            json!({"display_name": "本地 K", "backend": "local", "ctx": 4096, "kind": "vision"}),
        );
        m.insert(
            "online-k".into(),
            json!({"name": "Online K", "backend": "online", "provider": "prov", "tiers": ["local-k"], "aliases": [{"id": "ok-alias", "name": "OK 别名"}]}),
        );
        m.insert(
            "plain".into(),
            json!({"backend": "local"}),
        );
        m
    }

    #[test]
    fn model_card_fields_match_python() {
        let models = models_fixture();
        let local = model_card("local-k", &models["local-k"], "NekoOLMR", &models);
        assert_eq!(local["id"], "local-k");
        assert_eq!(local["name"], "本地 K");
        assert_eq!(local["object"], "model");
        assert_eq!(local["created"], 0);
        assert_eq!(local["owned_by"], "NekoOLMR/local");
        assert_eq!(local["context_length"], 4096);
        assert_eq!(local["capabilities"], json!(["completion", "chat", "vision"]));
        assert_eq!(
            local["meta"],
            json!({"parameters": null, "quantization": null, "backend": "local", "provider": null})
        );

        let online = model_card("online-k", &models["online-k"], "NekoOLMR", &models);
        assert_eq!(online["name"], "Online K");
        assert_eq!(online["owned_by"], "NekoOLMR/prov");
        // tiers = ["local-k"] → ctx 4096
        assert_eq!(online["context_length"], 4096);
        assert_eq!(online["capabilities"], json!(["completion", "chat"]));

        // 无 ctx/tiers → 32768 回落
        let plain = model_card("plain", &models["plain"], "NekoOLMR", &models);
        assert_eq!(plain["context_length"], 32768);
        assert_eq!(plain["name"], "plain");
    }

    #[test]
    fn alias_entries_and_payload() {
        let models = models_fixture();
        let alias = alias_entries(&models["online-k"]);
        assert_eq!(alias.len(), 1);
        let payload = models_payload(&json!({}), &models, "NekoOLMR");
        let data = payload["data"].as_array().unwrap();
        // 3 模型 + 1 别名
        assert_eq!(data.len(), 4);
        let aliased = data
            .iter()
            .find(|c| c["id"] == "ok-alias")
            .expect("别名卡存在");
        assert_eq!(aliased["name"], "OK 别名");
        assert_eq!(aliased["alias_of"], "online-k");
        assert_eq!(aliased["context_length"], 4096);
    }

    #[test]
    fn gp_passthrough_cards() {
        let models = models_fixture();
        let reg = json!({
            "teams": {
                "z-gp": {"kind": "gp", "passthrough": true, "members": ["model:local-k", {"ref": "model:online-k"}, "model:local-k", {"ref": "model:missing"}]},
                "a-gp": {"kind": "gp", "passthrough": true, "members": [{"ref": "model:plain"}]},
                "hidden-gp": {"kind": "gp", "members": ["model:local-k"]},
                "policy": {"kind": "policy", "members": ["model:local-k"]}
            }
        });
        let cards = passthrough_alias_cards(&reg, &models);
        // 升序：a-gp, z-gp；hidden-gp 缺省 passthrough=false 排除
        assert_eq!(cards.len(), 2);
        assert_eq!(cards[0]["id"], "GP/a-gp");
        assert_eq!(cards[0]["context_length"], 32768);
        assert_eq!(cards[0]["meta"], json!({"kind": "gp", "members": 1}));
        assert!(cards[0].get("name").is_none(), "Python GP 卡无 name 字段");
        assert_eq!(cards[1]["id"], "GP/z-gp");
        assert_eq!(cards[1]["context_length"], 4096);
        assert_eq!(cards[1]["capabilities"], json!(["completion", "chat", "vision"]));
        assert_eq!(cards[1]["meta"], json!({"kind": "gp", "members": 3}));
        assert_eq!(cards[1]["owned_by"], "neko-olmr/gp");
    }

    #[test]
    fn plugin_card_fields() {
        let row = PluginRow {
            id: "free-x".into(),
            ctx: 0,
            free: true,
            free_only: true,
            upstream_base: "https://opencode.ai/zen/v1".into(),
        };
        let card = plugin_card(&row, "NekoOLMR");
        assert_eq!(card["provider_label"], "NekoRouter · OpenCode Free");
        assert_eq!(card["owned_by"], "NekoOLMR/nekorouter");
        assert_eq!(card["context_length"], 131072);
        assert_eq!(card["cfg"]["ctx"], Value::Null);
        assert_eq!(card["cfg"]["host"], "opencode.ai");
        assert_eq!(card["meta"]["free"], true);
        assert_eq!(card["plugin"], "nekorouter");
        assert_eq!(card["runtime"], json!({"online": true, "available": true, "plugin": "nekorouter"}));

        let row2 = PluginRow {
            id: "zen-y".into(),
            ctx: 200000,
            free: false,
            free_only: false,
            upstream_base: "".into(),
        };
        let card2 = plugin_card(&row2, "NekoOLMR");
        assert_eq!(card2["provider_label"], "NekoRouter · OpenCode Zen");
        assert_eq!(card2["context_length"], 200000);
        assert_eq!(card2["cfg"]["ctx"], 200000);
        assert_eq!(card2["cfg"]["host"], Value::Null);
    }
}