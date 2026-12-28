# NekoOLMR 对外契约面（CONTRACT）

> 语言/实现无关的契约镜像：HTTP 路由、SSE 帧、错误体、请求头与契约资产索引。
> 主机实现以 Python 网关（`gateway/gateway.py`）为准；Rust/Go 端口以本文件 + `contracts/schemas/` + `contracts/fixtures/` 为验收基准。
> 路由条目由 `tools/route_inventory.py` 从源码装饰器清点生成（`contracts/routes.json`），**禁止手改路由数量**。

# NekoOLMR 对外契约面（CONTRACT）

> 语言/实现无关的契约镜像：HTTP 路由、SSE 帧、错误体、请求头与契约资产索引。
> 主机实现以 Python 网关（`gateway/gateway.py`）为准；Rust/Go 端口以本文件 + `contracts/schemas/` + `contracts/fixtures/` 为验收基准。
> 路由条目由 `tools/route_inventory.py` 从源码装饰器清点生成（`contracts/routes.json`），**禁止手改路由数量**。

## 1. 路由总表（89 条）

口径：`@app.get/post/put/delete/patch/head/options("…")` 各 1 条；`@app.api_route("/zen/{tail:path}", methods=[…])` 按 6 个方法展开为 6 条（标 `api_route`）；`@app.middleware`（4 个）与 `@app.exception_handler`（3 个）不计入路由。源码 `@app.` 装饰器共 91 行 = 84 路由装饰行（83 method + 1 api_route）+ 7 非路由；展开后 `count` = **89**。

### 1.1 根与页面（3 条）

| METHOD | 路径 | handler | 行号 | 说明 |
|---|---|---|---|---|
| GET | `/` | `index` | 3588 | 服务自检/端点目录（service, ui, models, dialects） |
| GET | `/health` | `health` | 3605 | 健康检查 |
| GET | `/ui` | `ui_index` | 6540 | WebUI 入口 HTML（不存在时 503） |

### 1.2 OpenAI / Anthropic 对话方言（/v1）（10 条）

| METHOD | 路径 | handler | 行号 | 说明 |
|---|---|---|---|---|
| POST | `/v1/chat/completions` | `openai_chat` | 3718 | OpenAI 对话补全（流式 SSE/非流式；工具注入） |
| POST | `/v1/completions` | `openai_completions` | 4457 | OpenAI 文本补全 |
| POST | `/v1/images/edits` | `images_edits` | 5193 | 图像编辑（参考图 data-URL） |
| POST | `/v1/images/generations` | `images_generations` | 5172 | 图像生成（图像目录路由） |
| POST | `/v1/messages` | `anthropic_messages` | 4743 | Anthropic Messages 方言（含 tools/tool_use） |
| POST | `/v1/messages/count_tokens` | `anthropic_count_tokens` | 4904 | Anthropic 输入 token 计数（优先 tokenizer） |
| GET | `/v1/models` | `openai_models` | 3622 | 模型列表（OpenAI 格式；弱 ETag/304；/GP 镜像） |
| POST | `/v1/responses` | `openai_responses` | 4514 | OpenAI Responses API |
| POST | `/v1/videos` | `videos_create` | 5213 | 视频生成任务创建 |
| GET | `/v1/videos/{video_id}` | `videos_status` | 5233 | 视频生成任务状态 |

### 1.3 Gemini 方言（/v1beta）（2 条）

| METHOD | 路径 | handler | 行号 | 说明 |
|---|---|---|---|---|
| GET | `/v1beta/models` | `gemini_models` | 6057 | Gemini 模型列表 |
| POST | `/v1beta/models/{model_path:path}` | `gemini_generate` | 6079 | Gemini generateContent/streamGenerateContent 方言 |

### 1.4 Ollama 兼容（/api 无前缀子域）（5 条）

| METHOD | 路径 | handler | 行号 | 说明 |
|---|---|---|---|---|
| POST | `/api/chat` | `ollama_chat` | 5828 | Ollama 对话 |
| POST | `/api/generate` | `ollama_generate` | 5889 | Ollama 生成 |
| GET | `/api/ps` | `ollama_ps` | 5756 | Ollama 运行中模型 |
| POST | `/api/show` | `ollama_show` | 5769 | Ollama 模型信息 |
| GET | `/api/tags` | `ollama_tags` | 5734 | Ollama 模型列表 |

### 1.5 网络层（/api/net）（14 条）

| METHOD | 路径 | handler | 行号 | 说明 |
|---|---|---|---|---|
| POST | `/api/net/action` | `net_action` | 11159 | 生命周期动作（start/stop/restart） |
| GET | `/api/net/bindings` | `net_bindings` | 11125 | 后端→节点绑定查询（GET）/ 设置绑定（POST） |
| POST | `/api/net/bindings` | `net_set_binding` | 11134 | 后端→节点绑定查询（GET）/ 设置绑定（POST） |
| GET | `/api/net/contract-drift` | `net_contract_drift` | 11376 | 契约漂移检查 |
| GET | `/api/net/groups` | `net_groups` | 11082 | 代理组 |
| POST | `/api/net/ip` | `net_ip` | 11306 | 出口 IP 查询 |
| GET | `/api/net/logs` | `net_logs` | 11150 | 网络层日志 |
| GET | `/api/net/nodes` | `net_nodes` | 11229 | 节点列表与延迟 |
| POST | `/api/net/probe` | `net_probe` | 11091 | 节点探活 |
| POST | `/api/net/refresh` | `net_refresh` | 11282 | 刷新配置 |
| GET | `/api/net/status` | `net_status` | 11169 | 网络层状态（降级时 available:false） |
| GET | `/api/net/subscriptions` | `net_subscriptions` | 11104 | 订阅列表 |
| POST | `/api/net/subscriptions/refresh` | `net_refresh_subscriptions` | 11113 | 刷新订阅 |
| POST | `/api/net/switch` | `net_switch` | 11261 | 切换节点/组 |

### 1.6 NekoRouter 插件（/api/plugins/nekorouter）（4 条）

| METHOD | 路径 | handler | 行号 | 说明 |
|---|---|---|---|---|
| GET | `/api/plugins/nekorouter/config` | `nr_config_get` | 11483 | NekoRouter 插件配置 GET/POST |
| POST | `/api/plugins/nekorouter/config` | `nr_config_set` | 11499 | NekoRouter 插件配置 GET/POST |
| GET | `/api/plugins/nekorouter/status` | `nr_status` | 11471 | NekoRouter 插件状态 |
| POST | `/api/plugins/nekorouter/test` | `nr_test` | 11524 | NekoRouter 插件连通性测试 |

### 1.7 四方言透传（/zen）（6 条）

| METHOD | 路径 | handler | 行号 | 说明 |
|---|---|---|---|---|
| DELETE | `/zen/{tail:path}` *(api_route)* | `zen_proxy` | 11535 | 四方言透传网关（GET/POST/PUT/PATCH/DELETE/OPTIONS 共 6 条） |
| GET | `/zen/{tail:path}` *(api_route)* | `zen_proxy` | 11535 | 四方言透传网关（GET/POST/PUT/PATCH/DELETE/OPTIONS 共 6 条） |
| OPTIONS | `/zen/{tail:path}` *(api_route)* | `zen_proxy` | 11535 | 四方言透传网关（GET/POST/PUT/PATCH/DELETE/OPTIONS 共 6 条） |
| PATCH | `/zen/{tail:path}` *(api_route)* | `zen_proxy` | 11535 | 四方言透传网关（GET/POST/PUT/PATCH/DELETE/OPTIONS 共 6 条） |
| POST | `/zen/{tail:path}` *(api_route)* | `zen_proxy` | 11535 | 四方言透传网关（GET/POST/PUT/PATCH/DELETE/OPTIONS 共 6 条） |
| PUT | `/zen/{tail:path}` *(api_route)* | `zen_proxy` | 11535 | 四方言透传网关（GET/POST/PUT/PATCH/DELETE/OPTIONS 共 6 条） |

### 1.8 UI 控制台（/api/ui）（45 条）

| METHOD | 路径 | handler | 行号 | 说明 |
|---|---|---|---|---|
| GET | `/api/ui/about` | `ui_about` | 7348 | 关于（版本/git/运行分级） |
| POST | `/api/ui/action` | `ui_action` | 8167 | 通用 UI 动作 |
| GET | `/api/ui/analysis` | `ui_analysis` | 7897 | 维度分析（model/source/backend/account/status/time/tool） |
| GET | `/api/ui/billing` | `ui_billing` | 10286 | 币种与汇率（含 fx 快照） |
| POST | `/api/ui/billing/fx/refresh` | `ui_billing_fx_refresh` | 10302 | 刷新上游汇率 |
| GET | `/api/ui/blueprints` | `ui_blueprints_view` | 9599 | 蓝图读取（GET）/ 编辑（POST） |
| POST | `/api/ui/blueprints` | `ui_blueprints_edit` | 9661 | 蓝图读取（GET）/ 编辑（POST） |
| GET | `/api/ui/check-key` | `ui_check_key` | 8430 | 校验 API key |
| POST | `/api/ui/config/complete` | `ui_config_complete` | 9634 | 配置补全 |
| GET | `/api/ui/config/handbook` | `ui_config_handbook` | 9628 | 配置手册 |
| POST | `/api/ui/config/lint` | `ui_config_lint` | 9646 | 配置 lint |
| GET | `/api/ui/config/schema` | `ui_config_schema` | 9622 | 配置 schema |
| POST | `/api/ui/gp/apply` | `ui_gp_apply` | 9119 | 应用编组 |
| GET | `/api/ui/gp/propose` | `ui_gp_propose` | 9108 | 编组建议 |
| POST | `/api/ui/gp/refresh` | `ui_gp_refresh` | 9137 | 刷新编组 |
| GET | `/api/ui/keys` | `ui_keys` | 8897 | 账号密钥查看（GET）/ 操作（POST） |
| POST | `/api/ui/keys` | `ui_keys_op` | 8978 | 账号密钥查看（GET）/ 操作（POST） |
| GET | `/api/ui/logs` | `ui_logs` | 7362 | 日志查询（GET）/ 操作（POST） |
| POST | `/api/ui/logs` | `ui_logs_op` | 7381 | 日志查询（GET）/ 操作（POST） |
| GET | `/api/ui/metrics` | `ui_metrics` | 7823 | 指标汇总/序列（window | since/until） |
| GET | `/api/ui/metrics/history` | `ui_metrics_history` | 7836 | 历史指标（rollup） |
| GET | `/api/ui/model-cost-db` | `ui_model_cost_db` | 10425 | 模型成本库查询 |
| GET | `/api/ui/model-health` | `ui_model_health` | 9762 | 模型健康 GET/POST |
| POST | `/api/ui/model-health` | `ui_model_health_edit` | 9778 | 模型健康 GET/POST |
| GET | `/api/ui/notifications` | `ui_notifications` | 11015 | 通知列表 |
| POST | `/api/ui/notifications/read-all` | `ui_notifications_read_all` | 11031 | 全部标记已读 |
| POST | `/api/ui/notifications/{ntf_id}/read` | `ui_notification_read` | 11025 | 单条标记已读 |
| GET | `/api/ui/opencode-catalog` | `ui_opencode_catalog` | 8460 | opencode 模型目录搜索 |
| GET | `/api/ui/overview` | `ui_overview` | 6682 | 总览快照 |
| GET | `/api/ui/plugins` | `ui_plugins_list` | 11440 | 插件列表（GET）/ 编辑（POST） |
| POST | `/api/ui/plugins` | `ui_plugins_edit` | 11446 | 插件列表（GET）/ 编辑（POST） |
| POST | `/api/ui/policy` | `ui_policy_edit` | 10570 | 策略编辑 |
| GET | `/api/ui/providers` | `ui_providers` | 9086 | 提供者列表（GET）/ 编辑（POST） |
| POST | `/api/ui/providers` | `ui_providers_edit` | 10779 | 提供者列表（GET）/ 编辑（POST） |
| GET | `/api/ui/registry` | `ui_registry` | 8225 | registry 读取（GET）/ 编辑（POST） |
| POST | `/api/ui/registry` | `ui_registry_edit` | 8767 | registry 读取（GET）/ 编辑（POST） |
| GET | `/api/ui/rules` | `ui_rules_view` | 9793 | 路由规则读取（GET）/ 编辑（POST） |
| POST | `/api/ui/rules` | `ui_rules_edit` | 9837 | 路由规则读取（GET）/ 编辑（POST） |
| GET | `/api/ui/settings` | `ui_settings_view` | 10536 | 设置读取（GET）/ 编辑（POST） |
| POST | `/api/ui/settings` | `ui_settings_edit` | 10555 | 设置读取（GET）/ 编辑（POST） |
| GET | `/api/ui/settlement` | `ui_settlement` | 10461 | 结算/预算 |
| GET | `/api/ui/storage` | `ui_storage` | 7190 | 存储占用（GET）/ 操作（POST） |
| POST | `/api/ui/storage` | `ui_storage_op` | 7222 | 存储占用（GET）/ 操作（POST） |
| GET | `/api/ui/teams` | `ui_teams_view` | 9209 | 团队读取（GET）/ 编辑（POST） |
| POST | `/api/ui/teams` | `ui_teams_edit` | 10707 | 团队读取（GET）/ 编辑（POST） |

## 2. SSE 流式语法

- 流式端点：`POST /v1/chat/completions`、`POST /v1/completions`、`POST /v1/messages`、`POST /v1beta/models/{model_path:path}`（`gateway/gateway.py:3763, 4476, 4772, 6150` 返回 `StreamingResponse(..., media_type="text/event-stream")`）。
- 帧格式：每个事件一帧 `data: <JSON>\n\n`（JSON 后跟一个空行）。示例：`data: {"id":"…","choices":[…]}\n\n`。
- 终止帧：`data: [DONE]\n\n`（`_relay_sse` L3941/3948/3952/3958/3963；`_relay_sse_with_tools` L4094/4118/4125/4133/4164/4171/4205/4224）。
- 错误帧：`data: {"error": {"message": "...", "type": "upstream_error"}}\n\n`（`_relay_sse` L3946/3956/3961；`_relay_sse_with_tools` L4092/4116/4123/4203/4222），随后仍发 `data: [DONE]` 让客户端正常收尾。
- 流终止语义（`tests/test_stream_premature_eof.py` 固化）：
  - 上游在转发开始后**干净 EOF**（无 `finish_reason` 且无 `[DONE]`，或读流异常）→ 补 `error` 帧（`error.type="upstream_error"`）+ `[DONE]`；**不得**用 `finish_reason:"stop"` 伪装正常完成（conformance `fault_cut` 探针）。
  - 上游给了 `finish_reason` 但没发 `[DONE]` → `_relay_sse` 只补 `[DONE]`（不发错误帧）。
  - 上游零字节关闭 → `upstream stream closed without data` 错误帧 + `[DONE]`。
  - 正常 `[DONE]` 流原样透传，行为不变。
- 非流式：同路径直接返回 JSON，错误体按 §3。
- 压缩：SSE 不压缩（注释 L2337；`GZipMiddleware` `minimum_size=1024` L2338 的 `DEFAULT_EXCLUDED_CONTENT_TYPES` 排除 `text/event-stream`）。
- 工具注入：流式由 `_relay_sse_with_tools`（L4013）接管/回放客户端工具帧（调用点 L3757）。

## 3. 错误体形状

| 方言/来源 | 形状 | 出处 |
|---|---|---|
| OpenAI（默认） | `{"error": {"message": "…", "type": "invalid_request_error", "code": 400}}` | `error_payload("openai")` L3523 |
| Anthropic | `{"type": "error", "error": {"type": "invalid_request_error", "message": "…"}}` | `error_payload("anthropic")` L3512–3513 |
| Ollama | `{"error": "…"}` | `error_payload("ollama")` L3515 |
| Gemini | `{"error": {"code": 400, "message": "…", "status": "INVALID_ARGUMENT"}}`（status 映射：400 INVALID_ARGUMENT / 401 UNAUTHENTICATED / 403 PERMISSION_DENIED / 404 NOT_FOUND / 408 DEADLINE_EXCEEDED / 429 RESOURCE_EXHAUSTED / ≥500 UNAVAILABLE，其余 INTERNAL） | `error_payload("gemini")` L3517–3521 |
| FastAPI 校验 | `{"detail": [ … ]}`（pydantic 422 默认） | FastAPI 默认异常处理器 |
| 全局 JSON 畸形 | 结构化 400（`_bad_json_handler`） | L2341 |
| 后端不可用（RuntimeError） | `{"error": {"message": "…", "type": "backend_unavailable", "code": 503}}` | L6130 `runtime_error_handler` |
| 代理配置错误 | `{"error": {"message": "…", "type": "proxy_config_error", "code": 400}}` | L6138 |
| 网络层降级 | `GET /api/net/*` 返回 200 且 `"available": false`；`POST`（switch/refresh/ip 等动作）返回 503 + 中文可操作提示 `{"error": "网络层不可用：无法完成该操作。请确认 mihomo 正在运行（systemctl --user status …）"}` | L11014–11030 |
| WebUI 未构建 | `{"error": "webui not built", "expected": "…"}` 503 | L6519 |
| 请求体超限 | `{"error": "请求体超过上限 <N> 字节"}` 413 | L6504–6509 |
| Host/LAN 拒绝 | 403；`{"error": "缺少 Host 头" / "Host 不允许：…" / "局域网访问未开启（设置 → 系统 → 开放到局域网）" / "来源地址不允许：…"}` | L6468–6488 |

## 4. 请求/响应头与中间件

| 项 | 语义 | 出处 |
|---|---|---|
| `X-Session-ID` | 请求头；缺省取 `body.session_id`。用于会话级统计（`_note_session` / `max_ctx`）。9 个方言入口各自读取 | L3727、4439、4496、4725、4880、5745、5804、5865、6063 |
| `Host` 白名单 | 默认 `127.0.0.1` / `localhost` / `[::1]` / `::1`；环境变量 `NEKO_ALLOWED_HOSTS`（逗号分隔）可追加；pytest 下自动加 `testserver` | L6399–6414 |
| Host/LAN 来源校验 | `_host_check` 中间件：缺 Host → 403；非回环来源必须 `LAN_ACCESS` 开启且为私网地址；Host 不在白名单 → 403 | L6467–6488 |
| 写请求 CSRF 校验 | `POST/PUT/PATCH/DELETE` 且路径前缀 `/api/ui/`、`/api/plugins/`、`/api/net/` 必须 `Content-Type: application/json` | L6487–6498 |
| 请求体上限 | `_MAX_BODY_BYTES`（Content-Length 超出 → 413） | L6500–6510 |
| `Content-Encoding: gzip` | `GZipMiddleware(minimum_size=1024)`；`text/event-stream` 除外 | L2337–2338 |
| `ETag` / `If-None-Match` → 304 | 弱 ETag `W/"<sha1>"`，命中返回 304 空体：`/v1/models`、`/api/ui/overview`、`/api/ui/about`、`/api/ui/registry` | `_etag_json` L6636–6654；使用点 L3626/3635、6669、6721、8214 |
| `/ui` 模块缓存 | `_ui_no_cache`：no-cache + ETag 协商，避免升级后浏览器跑旧 ES 模块 | L6387–6398 |
| `/GP` 镜像作用域 | `_gp_scope.install(app)` 挂载 `/GP/` 作用域：路由解析、`/v1/models` 与 `/v1beta/models` 卡片走 GP 编组 | L2380、3624–3634、6032–6041、11584 |

## 5. 契约资产索引

- `contracts/routes.json`：§1 路由总表的机读版（`count` / `meta` / `routes[]`）。
- `contracts/schemas/*.json`（10 份，JSON Schema draft 2020-12 子集；字段按真实响应取值）：`error`、`model-card`、`registry`、`costing`、`metrics`、`analysis`、`overview`、`billing`、`settlement`、`net-status`；映射见 `contracts/schemas/README.md`。
- `contracts/fixtures/`：P0.2 子计划 `conformance-harness` 的离线 golden 响应，共 **16 个 fixture + `manifest.json`**，由 `tools/export_contract.py` 生成（再生成命令见 §6 / `docs/DEVELOPING.md`）：
  - HTTP 面：`v1_models.json`、`model-card.deepseek-flash.json`、`error_not_found.json`、`api_net_status.json`
  - 控制台 `/api/ui` 面：`ui_overview.json`、`ui_models.json`、`ui_providers.json`、`ui_billing.json`、`ui_settlement.json`、`ui_analysis.json`、`ui_metrics.json`
  - 离线纯函数面：`costing_estimate.json`、`costing_aggregate.json`、`bluegraph_compile_graph.json`
  - 工具/回放面：`token_count.json`、`replay_golden.json`
  - `manifest.json`：`{files: {<fixture 名>: sha256}, schema_count, route_count}`（当前 16 项 sha256、`schema_count=10`、`route_count=89`）；导出器每次重写。
  - 消费方：P0.2 子计划 `conformance-harness` 以 `contracts/fixtures/` 为 golden 基准逐字节比对 Rust/Go 实现。
- `tools/check_contract.py`：蓝图 `compile_graph` 字段冻结自省。
- `tools/replay_diff.py`：5 类故障 golden（离线重放）。

## 6. 维护与再生成

### 6.1 路由清点（`contracts/routes.json`）

- `python3 tools/route_inventory.py` → 从 `gateway/gateway.py` 装饰器重新清点并重写 `contracts/routes.json`（`count` / `meta` / `routes[]`）。
- `python3 tools/route_inventory.py --check` → 重新清点结果与仓内文件比对；一致 exit 0，漂移 exit 1（打印 `+added / -removed` 明细）。
- 新增/删除路由：**同 commit 重生成 `contracts/routes.json` 并更新 §1 表格与本文件 `count` 口径说明**。
- **禁止手改路由数量**；口径：`@app.<method>` 各 1 条 + `@app.api_route` 按 methods 展开；`@app.middleware` / `@app.exception_handler` 不计。

### 6.2 契约资产导出（`contracts/fixtures/`）

- `python3 tools/export_contract.py --out contracts/fixtures` → 离线重生成 §5 列出的全部 16 个 fixture 与 `manifest.json`。不联网、不写生产 `gateway/registry.json`（运行前后 sha256 校验）；时间戳/耗时字段默认 `--normalize-ts` 置换为固定占位（`--no-normalize-ts` 关闭）。
- `python3 tools/export_contract.py --check` → 重新生成到**临时目录**，与仓内目录**逐字节比较**；一致 exit 0，漂移 exit 1。
- 导出器内置轻量 schema 校验器（`type`/`required`/`enum`/`items`/`anyOf`，不依赖 `jsonschema` 包）：按 `contracts/schemas/README.md` 映射对每个 fixture 校验，失败 exit 1。
- **何时必须重生成**：增删路由、改响应形状/字段、改 schema 契约 —— 同 commit 重生成 `contracts/routes.json`（路由变化时）与全部 fixture + `manifest.json`，并同步本文件 §1 / §5。
- 消费方：P0.2 子计划 `conformance-harness`。
- 门禁：`bash tools/check.sh`（见 `docs/DEVELOPING.md`）的 pytest 步骤覆盖契约测试（`tests/test_route_inventory.py`、`tests/test_contract_schemas.py`、`tests/test_contract_export.py`）。
