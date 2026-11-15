# REGISTRY-SCHEMA — gateway/registry.json 字段说明（v2）

NekoOLMR 网关（8100）的模型注册表 `gateway/registry.json`。v2 起，在线模型
以 **provider 实体 + 子级覆盖** 组织（`gateway/registry.py` 加载，`models`
为派生镜像）；团队（`teams`）承载编组/档位/透传策略；`policy_global`
承载全局错误矩阵与限流默认。字段名与代码逐字一致（`grep` 可核）。

## 顶层键

| 键 | 类型 | 说明 |
|----|------|------|
| `default` | str | 默认模型名（`resolve(None)` 返回它） |
| `idle_seconds` | int | 本地后端空闲回收秒数（`GATEWAY_IDLE` 可覆盖） |
| `port_pool` | list[int] | 本地后端端口池 |
| `models` | dict[str, cfg] | **派生镜像**：v2 下由 `providers` 合成（`Registry.models()`）；v1 文件直接读活 dict |
| `image_models` | dict[str, cfg] | 图像模型注册表（`/v1beta` 域；v2 条目带 `provider_id`） |
| `templates` | dict | 配置模板（`/api/ui/registry` 管理） |
| `tool_mode` | `"inject"` \| `"passthrough"` \| `"none"` | 非文本模态工具注入开关（默认 `inject`） |
| `providers` | dict[str, provider] | **v2 实体**：在线后端按连接三元组归并 |
| `teams` | dict[str, team] | 团组：`policy` / `vram-tier`（T1）/ `gp`（自动编组） |
| `policy_global` | object | 全局错误矩阵 / 限流默认 / 通知回落（可缺省 = 内置默认） |

> v1 兼容：无 `providers` 键的文件按原 `models` 活 dict 读（旧代码只读兼容，
> 可回滚）；`online_groups` 顶层键已由 `tools/migrate_providers.py` 迁为
> `teams` 壳，不再读取。

## provider 实体（`providers.<pid>`）

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | str | provider id（host-slug，如 `apihub-agnes-ai-com`） |
| `backend` | `"online"` | 固定 |
| `base_url` | str | 上游 OpenAI 兼容根 URL |
| `key_path` | str | API key 文件路径（`~` 展开；缺失 = 匿名） |
| `proxy` | str \| null | 出站代理（仅在线后端生效；本地恒 None） |
| `retry` | object | 该 provider 的矩阵覆盖（缺省 → `policy_global` → 内置默认） |
| `limits` | object | `rpm` / `tpm` / `concurrency` 滑动窗口桶（0 = 不限；缺省 → `policy_global.limits`） |
| `notify` | object | `events`（白名单）/ `webhook`（缺省回落全局） |
| `accounts` | list | 多帐号池（**预留**，接受与保留，当前无轮换逻辑） |
| `models` | dict[str, 覆盖] | 子模型：仅存与基座不同的键（diff） |

**继承规则**（`Registry.resolve_model`）：全局 `policy_global` < provider 基座
< 子覆盖，深合并。`LIFT_CANDIDATES = (backend, base_url, key_path, proxy,
retry, limits, notify, accounts)` 归并到基座；**`model_prefix` 故意不自动上移**
（pin 语义：被 registry 精确键或前缀钉住的模型不可 failover，上移会改变
路由行为，违反零回归）。

**FROZEN 字段** `FROZEN_FIELDS = {base_url, key_path, proxy, dialect}`：
只能由 provider 基座决定，子条目携带即 400（`/api/ui/providers` update-model
拦截；`Registry` 层宽容 + 注释指路，端点为校验层）。改连接目标走
provider `update`。

## 模型字段（镜像 / image_models 每项，参与路由的加粗）

| 字段 | 说明 |
|------|------|
| `backend` | `llama` / `online` / `router` / `auto` |
| `model_prefix` | 在线后端前缀匹配（`resolve()` / `pick_online_backend` 用；钉住即不可 failover） |
| `upstream_model` | registry 键 ≠ 上游模型名时的真实上游名 |
| `tiers` / `prefer` | router 档位（低→高）与偏好档（`_pick_router_tier`；T1 走 VRAM 选档） |
| `path` | 本地模型文件路径 |
| `ctx` / `ctx_source` | 上下文长度与来源（`modelsync` 写 `models.dev`；缺键不谎报 32768） |
| `max_output` | 输出上限 |
| `kind` | `text` / `image` / `video`（模态） |
| `modalities` / `reasoning` / `tool_call` / `attachment` | 能力位（modelsync enrich） |
| `cost` | 单价记录（只记不拒） |
| `canonical_model_id` | 上游规范 id（GP 编组归并键；仅记录，不参与路由） |
| `group` | 在线编组名（`teams` 壳成员线索） |
| 其余 | `params`/`quant`/`estimate`/`mmproj`/`note`/`provider` 等元数据（展示/记录） |

## team（`teams.<tid>`）

| 字段 | 说明 |
|------|------|
| `kind` | `policy`（在线组壳/策略组）/ `vram-tier`（T1 显存选档）/ `gp`（GP 自动编组，`canonical_model_id` 归并） |
| `passthrough` | 透传：`true` = 团队别名混入整体 `/v1/models`（gp 默认 `false`，其余默认 `true`） |
| `members` | `[{ref: "model:<名>" | "provider:<pid>", weight, min_ctx?, ctx_pref?}]` |
| `ctx_min` / `ctx_pref` | 组级双控：门槛（成员 ctx 过滤）与偏好（打分权重） |
| `max_chain` | 链级重试上限（缺省 2） |
| `retry` / `limits` | 组级矩阵/限流覆盖 |
| `manual` | `true` = 手动保护位（GP refresh 不重排该组） |
| `notes` | 自由文本 |

选成员公式（`teams.select_member`）：`score = weight * (1 + ctx_pref/100 *
max(log2(ctx/8192), 0))`（`_CTX_BASE=8192`；t12 amended：同组同 ctx_pref 时
排序向大 ctx 单调翻转）。`vram-tier` 走 `select_for_kind` → `vram_selector`
（nvidia-smi 选档，`_tier_decision` 保留原样）。

## policy_global（全局错误矩阵 / 限流 / 通知）

`retry.on` 八类 × 动作序列（`gateway/policy.py` `DEFAULT_POLICY`）：

| 类 | 触发 | 内置默认序列 |
|----|------|--------------|
| `rate_limit` | 429 | retry[1s,2s,4s] → next_provider → notify(rate_exhausted) |
| `server` | 5xx | retry[1s,2s,4s] → next_provider |
| `auth` | 401/403 | stop → notify(auth_fail)（**永不重试**） |
| `model_missing` | 404 | blacklist_model → next_provider |
| `bad_request` | 400/422 | strip_and_retry（仅一次） |
| `timeout` | 连接层 | retry[1s,2s,4s] → next_provider |
| `moderation` | 400 审核标记 | stop → notify(moderation) |
| `other` | 其余 | stop → notify(upstream_error) |

动作 kind：`retry(wait_ms|backoff_ms)` / `next_provider` / `stop` /
`strip_and_retry` / `blacklist_model` / `notify(event)`。全局标量
`max` / `backoff_cap_ms` / `cooldown_cap_s` 封顶。优先级：全局 < provider <
模型。429 永不原样透传：本地限额超 → 自撰 429 `neko.local_rate_limit`
（Retry-After）；上游限流穷尽 → 自撰 503 `neko.upstream_error`。

端点面：`POST /api/ui/policy`（`get-global` / `set-global` /
`reset-global`）；`GET/POST /api/ui/teams`（`update` 白名单
`ctx_min ctx_pref passthrough retry limits weight notes` / `probe` 立即重试探活
回写 `TEAM_HEALTH`（300s 冷却）/ `manual`）；`/api/ui/gp/{propose,apply,refresh}`。

## 预留 = 当前忽略（设计契约）

1. **不实现多帐号轮换**：`accounts` 仅接受与保留。
2. **不实现编组自动暴露**：GP 编组靠 `apply`（自动出方案）+ `manual`（保护位）
   + `passthrough`（开关），不自动混入 `/v1/models`。
3. **不改 `/v1/models` 基础输出形状**：`model_card()` 不输出预留字段；
   透传别名在 passthrough=true 时**追加**，基础 45 模型集合不变。
