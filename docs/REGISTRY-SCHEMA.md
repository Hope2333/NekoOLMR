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
| `video_models` | dict[str, cfg] | 视频模型注册表（Agnes 等；字段同 `image_models`，条目 `kind` 为 `video`） |
| `templates` | dict | 配置模板（`/api/ui/registry` 管理） |
| `tool_mode` | `"inject"` \| `"passthrough"` \| `"none"` | 非文本模态工具注入开关（默认 `inject`） |
| `providers` | dict[str, provider] | **v2 实体**：在线后端按连接三元组归并 |
| `provider_groups` | list[{id,name}] | 提供者分组（WebUI 提供者页/钥匙页 optgroup；可增改删，删除只清空成员 `provider_group`） |
| `online_groups` | — | 旧键，已迁为 teams 壳（不再读取） |
| `teams` | dict[str, team] | 团组：`policy` / `vram-tier`（T1）/ `gp`（自动编组） |
| `policy_global` | object | 全局错误矩阵 / 限流默认 / 通知回落（可缺省 = 内置默认） |
| `settings` | dict[str, scalar] | WebUI「设置 → 系统与存储」热改持久化项（13 键 spec 见下节；registry 侧仅存已覆盖项） |

> v1 兼容：无 `providers` 键的文件按原 `models` 活 dict 读（旧代码只读兼容，
> 可回滚）；`online_groups` 顶层键已由 `tools/migrate_providers.py` 迁为
> `teams` 壳，不再读取。

## provider 实体（`providers.<pid>`）

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | str | provider id（host-slug，如 `apihub-agnes-ai-com`） |
| `backend` | `"online"` | 固定 |
| `provider_group` | str | 所属 `provider_groups.id`（空 = 未分组；仅展示/筛选，不影响路由） |
| `enabled` | bool | 缺省 true；false → 子模型从路由/`/v1/models` 移除（WebUI 提供者页开关，builtin 不可删但可禁） |
| `provider_display_name` | str | 提供者显示名（WebUI/钥匙下拉优先展示，缺则回退 id） |
| `proxy_mode` | `"inherit"`/`"direct"`/`"always"`/`"on_error"` | 绕行模式（缺省 inherit；语义见 `gateway/proxy_mode.py`） |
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

**provider 管理（`POST /api/ui/providers`）**：内置提供者集合 `_BUILTIN_PROVIDERS`
（当前 4 个）不可 `remove`（409），但可 `set-enabled`/`set-group`/`set-provider-display`。
分组：`add-group`/`rename-group`/`remove-group`/`set-group`（provider_group 赋值）。
`/api/ui/keys`：`providers` 为对象数组 `{id,label,group,enabled,builtin}`（label = 显示名 > id），
每行 key 带 `provider_label/group/enabled/builtin`，顶层 `groups`；
新 op `update-account {provider, name, new_name?, key_path?}`（隐式「主」先实体化）。

**FROZEN 字段** `FROZEN_FIELDS = {base_url, key_path, proxy, dialect}`：
只能由 provider 基座决定，子条目携带即 400（`/api/ui/providers` update-model
拦截；`Registry` 层宽容 + 注释指路，端点为校验层）。改连接目标走
provider `update`。

## 生成模型条目（`image_models` / `video_models` 每项）

生成模态模型不进 `models` 派生镜像，按两个顶层键独立注册；网关目录由静态内置项
（`gateway.py` 的 `IMAGE_MODELS` / `VIDEO_MODELS`）与这两个顶层键合并而成，同名时
registry 胜出（`_image_catalog()` / `_video_catalog()`）。

| 字段 | 类型 | 说明 |
|------|------|------|
| `kind` | `image` / `video` | 模态标记 |
| `provider` | str | 后端展示标签（`sensenova` / `agnes` / `google-aistudio`）；`_modal_target` 据此经 `_provider_conn` 找在线后端 |
| `provider_id` | str | provider 实体 id（如 `apihub-agnes-ai-com`）；命中后精确继承该 provider 的 `retry` / `limits` / `account` 与 `enabled` 开关 |
| `upstream_model` | str | 真实上游模型名（兼容别名如 `sensenova-u1.5-lite` → `sensenova-u1.6-lite`） |

条目**不携带连接字段**（`base_url` / `key_path` / `proxy` / `dialect`）：连接与代理
计划由 provider 实体唯一决定。生成端点 POST 走 `_upstream_post` →
`_with_proxy_fallback`，GET 直接走 `_with_proxy_fallback`（`proxy_mode=always` /
`on_error` 均生效）；provider `enabled:false` 时其条目从目录消失。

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
| `display_name` | 主显示名（WebUI 与 `/v1/models` 的 `name` 优先；空 = 回退模型 ID；不改 ID/路由；可经 `update-model` 或模型行「显示名」设置） |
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

## settings（系统与存储热改项）

`registry.settings` 由 WebUI「设置」热改，持久化回写本键。**spec 真源**
在 `gateway/gateway.py:8266` 的 `_SETTINGS_SPEC`；registry 侧仅保存用户已覆盖的键，
未覆盖项取默认。spec 分两组：**系统与存储**（`system`/`local`/`telemetry`，15 键，经
env 映射 `_SETTING_TARGETS` 写全局变量；`telemetry` 组在设置页「遥测历史块（保留/分割/压制）」）+ **扩展 multi-tool**（`mt_img`/`mt_video`/
`mt_gen`/`mt_net`，只落 `registry.settings` 由网关/MCP 运行时读取，见下节）。
当前 registry 已覆盖 8 键（`metrics_max` / `metrics_flush_s` / `session_ttl_s` /
`team_probe_cooldown_s` / `model_hide_after` / `model_hide_ttl_s` / `idle_seconds` /
`t1_reserve_mib`），无孤儿键。

| 键 | 类型 | 范围（min–max） | 默认 | 组 | 用途 |
|----|------|-----------------|------|----|------|
| `metrics_max` | int | 200–50000 | 4000 | system | 指标原始行上限（超出压分钟聚合） |
| `metrics_flush_s` | float | 5–600 | 30 | system | 遥测落盘间隔（秒） |
| `session_ttl_s` | float | 60–86400 | 1800 | system | 会话活跃窗口（秒） |
| `team_probe_cooldown_s` | float | 30–3600 | 300 | system | 探活失败冷却（秒） |
| `model_hide_after` | int | 0–50 | 3 | system | 死模型隐藏阈值（次失败） |
| `model_hide_ttl_s` | float | 60–86400 | 600 | system | 死模型隐藏时长（秒） |
| `idle_seconds` | float | 30–7200 | 300 | local | 本地模型空闲卸载（秒） |
| `t1_reserve_mib` | int | 128–2048 | 384 | local | T1 显存安全余量（MiB） |
| `raw_keep_s` | float | 3600–7776000 | 604800 | telemetry | 原始调用保留时长（秒） |
| `raw_max_mib` | int | 8–4096 | 256 | telemetry | 原始调用容量上限（MiB） |
| `rollup_keep_s` | float | 0–31536000 | 2592000 | telemetry | 分钟聚合保留时长（秒）；0 = 永久保存（不自动删除，容量上限不生效） |
| `rollup_max_mib` | int | 8–2048 | 64 | telemetry | 分钟聚合容量上限（MiB；永久保存时忽略） |
| `rollup_split_s` | float | 0–604800 | 86400 | telemetry | 聚合文件分割周期（秒，默认按天；0 = 仅按块容量分块） |
| `rollup_xz_after_s` | float | 0–2592000 | 3600 | telemetry | 聚合文件压制期（秒）：封存超过此时长后逐个 `xz -9` 压制为 `.jsonl.xz`，仍可查询；0 = 关闭 |
| `telemetry_block_mib` | int | 1–64 | 1 | telemetry | 遥测块大小（MiB） |

端点：`GET/POST /api/ui/settings`（`gateway.py:8438`/`:8457`，返回 `hot: true`）；写值经
`_coerce_setting(item, raw)`（`gateway.py:8372` 起 `_apply_settings` `:8393`）按上表 `min/max` 夹紧，
`persist=True` 时回写 `registry.settings`。

### 扩展 multi-tool 设置键（`mt_img` / `mt_video` / `mt_gen` / `mt_net`）

由 WebUI「设置 → 扩展 → 工具（multi-tool）」管理（`webui/ui/pages/settings.js` `renderExtPane`），
与「系统与存储」同属 `_SETTINGS_SPEC` 但**不进 `_SETTING_TARGETS` 全局变量**——`_apply_settings`
对 `group.startswith("mt_")` 的键 `continue`（`gateway.py:8412`），只持久化到 `registry.settings`，
由网关/MCP 每次调用运行时读取（热生效，无需重启 MCP 常驻进程）。键名与取值范围对拍
`gateway/gateway.py:8281-8308`，消费侧三层降级链见 `ocr/multi_tools.py` `_settings()`（
registry.settings → `ocr/config.json` 含旧键别名 → 内置 `_SPEC_DEFAULTS`）。

| 组 | 键 | 取值 | 默认 |
|----|----|------|------|
| `mt_img` | `img_mode` | `compressed`/`original` | `compressed` |
| | `img_format` | `JPEG`/`PNG`/`WEBP` | `WEBP` |
| | `img_container` | `auto`/`jpeg`/`png`/`webp` | `auto` |
| | `img_encoder` | `auto`/`ffmpeg`/`pil` | `auto`（ffmpeg 高压 webp/jpeg 省流量，缺 ffmpeg 回落 PIL；实测 1200×900 JPEG 397KB → webp 62KB / jpeg 105KB） |
| | `img_size_mode` | `bitrate`/`ratio` | `ratio` |
| | `img_bitrate_kbps` | 16–8192 | 512 |
| | `img_ratio_pct` | 10–100 | 70 |
| | `img_original_max_mib` | 4–64 | 20 |
| | `img_max_side` | 256–4096 | 1568 |
| `mt_video` | `vid_frame_mode` | `fps`/`frames` | `fps` |
| | `vid_fps` | 1–60 | 4 |
| | `vid_frames` | 1–256 | 24 |
| | `vid_container` | `mp4`/`webm`/`mkv` | `mp4` |
| | `vid_encoder` | `h264`/`h265`/`vp9`/`av1` | `h264` |
| | `vid_size_mode` | `bitrate`/`ratio` | `ratio` |
| | `vid_bitrate_kbps` | 128–20000 | 2048 |
| | `vid_ratio_pct` | 10–100 | 70 |
| | `vid_source_max_mib` | 16–4096 | 256 |
| | `vid_process_timeout_s` | 10–3600 | 300 |
| `mt_gen` | `gen_img_model` | `inherit` 或 registry `image_models` id | `inherit` |
| | `gen_img_size` | `512x512`…`2048x2048` | `1024x1024` |
| | `gen_img_n` | 1–4 | 1 |
| | `gen_edit_model` | `inherit` 或 registry `image_models` id | `inherit` |
| | `gen_vid_duration` | 1–30 秒 | 4 |
| | `gen_vid_fps` | 8–60 | 24 |
| | `gen_vid_resolution` | `480p`/`720p`/`1080p` | `720p` |
| `mt_net` | `net_proxy_mode` | `inherit`/`direct`/`always`/`on_error` | `inherit` |

绕行语义（四态 `inherit`/`direct`/`always`/`on_error`）、`on_error` 只重试连接级失败一次、
`net_bypass_retries` 计数、网络页与提供者编辑器两处同源、proxy 脱敏，见 README
「提供者绕行（proxy_mode）」节与 `gateway/proxy_mode.py`。保存走 `POST /api/ui/providers`
（`op: "update"`，provider 基座 + `proxy_mode`），无独立 `set-proxy-mode` 路由。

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
