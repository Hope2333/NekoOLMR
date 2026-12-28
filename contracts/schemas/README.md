# contracts/schemas — 载荷 JSON Schema（P0.1）

draft 2020-12 子集：仅 `type` / `required` / `properties` / `additionalProperties` / `items` / `enum` / `anyOf` / `description`（外加 `$schema` / `$id` / `title` 元数据）。
字段名全部来自源码或 `127.0.0.1:8100` 活体响应，未凭空猜测；金额类数值允许浮点，可空字段用 `anyOf: [..., {"type":"null"}]`。
`registry.schema.json` 只写属性名，不包含任何密钥值。

## 映射表

| Schema 文件 | 对应 fixture（P0.2 导出器产物） | 源码出处 |
|---|---|---|
| `error.schema.json` | `error_not_found.json` | `gateway/gateway.py:3512` `error_payload()`（openai / anthropic / ollama / gemini 四分支；L3517–3521 gemini status 映射） |
| `model-card.schema.json` | `model-card.deepseek-flash.json`、`v1_models.json`（data 条目）、`ui_models.json`（overview.models 条目） | `gateway/gateway.py:3622` `openai_models()`；`gateway/gateway.py:6655` `ui_overview()`（models 条目同构 + cfg/runtime） |
| `registry.schema.json` | 无独立 fixture（P0.2 导出器可校验临时副本的 `registry.json`） | `gateway/registry.json` 顶层 15 键；model 条目取自 `models`/`image_models`/`video_models` 键并集与公共键 |
| `costing.schema.json` | `costing_estimate.json`、`costing_aggregate.json` | `gateway/costing.py:273` `estimate()`；`gateway/costing.py:415` `aggregate()`（含 `_empty_bucket` L352） |
| `metrics.schema.json` | `ui_metrics.json` | `gateway/gateway.py:7796` `ui_metrics()` → `_metrics_agg()` L7603；字段取自活体 `/api/ui/metrics?window=3600` |
| `analysis.schema.json` | `ui_analysis.json` | `gateway/gateway.py:7870` `ui_analysis()`；字段取自活体 `/api/ui/analysis?dim=model&window=3600` |
| `overview.schema.json` | `ui_overview.json`、`ui_models.json` | `gateway/gateway.py:6655` `ui_overview()`；字段取自活体 `/api/ui/overview`。`models.items` 是 `anyOf` 两分支：registry 模型（含 `name`+完整 `runtime`）或插件注入模型（`plugin/free/provider_label`，`runtime` 为 `{online,available,plugin}`） |
| `billing.schema.json` | `ui_billing.json` | `gateway/gateway.py:10259` `ui_billing()`（`_billing_cfg`）；字段取自活体 `/api/ui/billing` |
| `settlement.schema.json` | `ui_settlement.json` | `gateway/gateway.py:10434` `ui_settlement()`；字段取自活体 `/api/ui/settlement` |
| `net-status.schema.json` | `api_net_status.json` | `gateway/gateway.py:11142` `net_status()`；字段取自活体 `/api/net/status` |

> fixture 均由 P0.2 导出器（`tools/export_contract.py`）离线生成，时间戳/耗时归一化后写入 `contracts/fixtures/`，不在本目录。

## 约束摘要

- `error.schema.json`：`anyOf` 覆盖四类错误体——OpenAI 默认 `{error:{message,type,code}}`、Anthropic `{type:"error",error:{type,message}}`、Ollama `{error:"…"}`、Gemini `{error:{code,message,status}}`。
- `model-card.schema.json`：宽松 `required` 仅 `id`/`name`/`object`，`additionalProperties: true`。
- `registry.schema.json`：顶层 15 键全列；`models` 条目 required `backend`/`kind`，其余 section 条目按源码公共键 required；全程 `additionalProperties: true`。
- `costing.schema.json`：`anyOf` 区分 `estimate`（含 `time_tier`/`discount`/`*_native`）与 `aggregate`（含 `priced_calls`/`by_model`/`by_time_tier`/`by_currency`）。
- `metrics.schema.json`：顶层 14 键（`window_seconds`、`range`、`calls`、`series`、`series_meta`、`calls_meta`、`rollup`、`summary`、`cache`、`cost`、`sessions`、`retry`、`usage`、`billing`）。
- `analysis.schema.json`：顶层 18 键含 `rows` 及 `cost`/`settlement`/`billing`；`rows` 条目 18 个字段。
- `overview.schema.json`：含 `t1`（`decision`/`ladder`/`history`）、`models`（含 `cfg`/`runtime`）、`sessions`、`blacklist`、`probes`、`online`、`metrics`、`metrics24h`。
- `billing.schema.json`：`currency`/`rate`/`rates`/`symbol`/`base`/`defaults`/`fx_source`/`fx`。
- `settlement.schema.json`：`period`/`billing`/`spend`/`cost`/`budget`。
- `net-status.schema.json`：`available`/`running`/`pid`/`mixed_port`/`ec_url`/`nodes`/`egress`/`updated_at`（降级时 `available:false` 仍为 200）。
