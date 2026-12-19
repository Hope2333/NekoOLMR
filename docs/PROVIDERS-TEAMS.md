# PROVIDERS-TEAMS — 错误矩阵 / 限流 / GP 镜像 / 迁移回滚

registry v2 的行为语义文档（字段表见 `docs/REGISTRY-SCHEMA.md`；网络层见
`docs/NET-LAYER.md`）。端点面：`/api/ui/providers`（7 ops）· `/api/ui/teams`
（`update` / `probe` / `manual`）· `POST /api/ui/policy`（`get-global` /
`set-global` / `reset-global`）· `/api/ui/gp/{propose,apply,refresh}` ·
`GET /api/ui/notifications`（收件箱）。

## 1. 错误矩阵（`gateway/policy.py`）

`classify()` 把上游失败裁决为 8 类：

| 类 | 触发 |
|---|---|
| `rate_limit` | 429 |
| `auth` | 401 / 403（**永不重试**） |
| `model_missing` | 404（404 学习黑名单 → failover 不再反复打） |
| `server` | 500–599（正文无限流标记） |
| `bad_request` | 400 / 422（无审核标记） |
| `timeout` | 连接层异常（非合法 HTTP 状态码） |
| `moderation` | 400 / 422 正文含审核标记 |
| `other` | 其余 |

每类一个**有序动作序列**（`DEFAULT_POLICY`；`retry.on` 逐类整体覆盖，
`retry.max` 封顶次数，缺省 2）：

| 类 | 内置序列 |
|---|---|
| `rate_limit` | `retry`(1s→2s→4s) → `next_provider` → `notify(rate_exhausted)` |
| `server` | `retry`(1s→2s→4s) → `next_provider` |
| `auth` | `stop` → `notify(auth_fail)` |
| `model_missing` | `blacklist_model` → `next_provider` |
| `bad_request` | `strip_and_retry`（每请求一次，剥离 `tools` / `tool_choice` / `response_format`） |
| `timeout` | `retry`(1s→2s→4s) → `next_provider` |
| `moderation` | `stop` → `notify(moderation)` |
| `other` | `stop` → `notify(upstream_error)` |

动作 kind：`retry`（`wait_ms` 或 `backoff_ms` 阶梯）· `next_provider` ·
`stop` · `strip_and_retry` · `blacklist_model`（写会话黑名单，见
`/api/ui/sessions` 可查可清）· `notify`（`event`；落 `gateway/notify.py`
收件箱 `notifications.jsonl`，`cfg.notify.webhook` 非空则 fire-and-forget
POST 最新一条）。

**优先级**：全局 `policy_global` < provider `retry` < 模型 `retry`
（`_global_retry_cfg`：`on` 逐类替换、标量回落全局）。退避封顶
`retry.backoff_cap_ms`；429 冷却封顶 `retry.cooldown_cap_s`
（`_record_cooldown` → `rps_cooldown_until`）。

**429 永不原样透传（不变量 #6）**：上游限流穷尽 → 自撰 503
`neko.upstream_error`（正文含 `class` / `attempts` / `retry_after_s`）；
本地限流桶拒绝 → 自撰 429 `neko.local_rate_limit` + `Retry-After` 头。
客户端 400/401/403 原样返回（`auth` 类额外发通知）。

## 2. 限流语义（`gateway/limits.py`）

- 桶键 `(provider, account)`，三维滑动 60s 窗口：`rpm` / `tpm` /
  `concurrency`（0 = 不限；检查序 concurrency → rpm → tpm）。
- 配置面：provider `limits`，缺省回落 `policy_global.limits`（全局默认桶）；
  多帐号（`accounts`，预留）未来按帐号独立桶。
- 状态落盘 `state/limits.json`（`LimitManager`，`GATEWAY_LIMITS_STATE`
  可覆盖）；重启后按滑动窗口降级——只保留请求数（rpm 有效），**不放大**
  tpm 额度（tpm 归 0）。
- 429 冷却：上游 429 带 `Retry-After` 时对该 provider 冷却
  （`_record_cooldown`），冷却内请求直走 `next_provider`。

## 3. GP 镜像与 passthrough（`gateway/gp_scope.py`）

- 中间件：`/GP` → 307 `/GP/v1/models`；`/GP/<rest>` → 改写 `/<rest>` +
  `GP_SCOPE=True`（contextvar，`finally` reset）；非 GP 路径零影响。
  裸 ASGI 包装层（`install(app)` 返回包装器，模块尾重绑 `app`），
  路由表零改动。
- **GP 面**：`/GP/v1/models` 只列 `GP/<canonical>` 卡（`kind=gp` 团队；
  `model_cards` 取成员最大 ctx，meta 不含成员名 = GP 隔离）；模型解析走
  `gp_scope.translate`（`GP/<canon>` 与裸 canonical 同解；未知 → 404
  「GP 模型不存在」；团队无成员 → 404「无可用成员（reason）」）。
- **整体面**：45 成员名不变；团队 `passthrough=true` 时其 canonical 别名
  **追加**进 `/v1/models`（`gp` 团队默认 `false`，`policy` / `vram-tier`
  默认 `true`——`_default_passthrough(kind)`）。开关：WebUI 团组页
  `.switch` 或 `POST /api/ui/teams {op:"update", name, cfg:{passthrough}}`。
- GP 编组：`POST /api/ui/gp/propose`（按 `canonical_model_id` 出方案）→
  `apply`（写 `teams`，`manual` 保护位跳过）→ `refresh`（重配，manual 不动）。
- 冷却接线：团队选成员传 `health=TEAM_HEALTH`（`probe` 回写，
  `TEAM_PROBE_COOLDOWN=300s`）。

## 4. 迁移与回滚（可执行步骤）

**前置**：快照在仓（`.omo/evidence/registry-provider-teams/registry-before.json`，
45 模型指纹 `aggregate_sha256=03aaf589f4…`）；`gateway/registry.json.bak-*`
备份链（gitignore 覆盖，本地留档）。

1. **v1→v2 迁移**：`python3 tools/migrate_providers.py --dry-run`（只打印
   三元组归并方案 + 指纹对照，默认）→ 核对无误后 `--apply`（备份
   `.bak-<ts>` 后写盘）。幂等：对已迁移文档再 `--apply` → `changes=0`
   不写盘。
2. **校验**：`python3 tools/snapshot_registry.py --compare
   .omo/evidence/registry-provider-teams/registry-before.json` →
   逐模型指纹（`base_url+key_path+proxy` 聚合）全等才放行。
3. **回滚 registry**：`git checkout -- gateway/registry.json`（回到 v1 /
   上一个提交态）；或取最近 `registry.json.bak-<ts>` 覆盖。旧代码对 v2
   文件**只读兼容**（无 `providers` 键走活 dict；有则忽略派生镜像），
   不会崩。
4. **回滚代码**：provider 实体化 / 错误矩阵 / GP 镜像相互独立成提交，
   按 `git revert <sha>` 粒度回退；回退后
   `systemctl --user restart llm-gateway.service`。
5. **网络层（正交）**：生产仍 `NEKO_NET_DISABLED=1` 降级位，mihomo 由
   `nekorouter-mihomo.service` 托管；回滚网络层 = 删哨兵
   `~/.local/share/neko-olmr/net/.gateway-owned` + 恢复 unit 原状
   （`docs/NET-LAYER.md`「回滚」节），与 registry 回滚互不影响。

## 客户端规则去重（opencode）

规则只应在网关侧维护，客户端不得再定义一套 provider 级重试：

| 客户端 provider | baseURL | 模型面 | 说明 |
|---|---|---|---|
| `neko-olmr` | `http://127.0.0.1:8100/v1` | 约 53（本地 + 在线 + 团组别名，以 `tools/sync_opencode.py` 生成结果为准） | 唯一完整入口 |
| `sensenova` | `http://127.0.0.1:8100/v1` | 2（`deepseek-flash`、`sensenova-6.9-flash`） | 仅为兼容既有绑定保留，仍经网关 |
| `agnes` | `https://apihub.agnes-ai.com/v1` | 5（image / video） | 仅直连图像视频；聊天模型走 `neko-olmr` |
| 其它（bailing / openrouter / modelscope …） | 各自上游 | — | 不经本网关，不适用本仓规则 |

- `~/.omo/omo.jsonc` 的 agent/category 绑定统一指向 `neko-olmr/<模型>`（历史上 18 处 `agnes/agnes-3.0-flash` 已迁移）。
- 改完 `opencode.json` / `omo.jsonc` **需重启 opencode** 才生效；网关侧规则改完即时热生效（`_live_cfg` 每次调用现取）。
- 客户端自带重试（如 3 次）是最后兜底；若网关已启用 `accelerate`，正常不会走到客户端重试。

## 规则生效层（谁在生效）

`GET /api/ui/rules` 的每个提供者带 `sources` / `child_overrides`，`GET /api/ui/teams` 的每个团组带 `rule_sources`：

```
team > provider > global > default
```

- `provider`：该提供者自带 `retry/limits/notify`（蓝图 apply 或手工写入）。
- `child_overrides`：有多少子模型自带同名规则（子级覆盖优先于提供者）。
- 团组的 `provider`：团组自身没写规则，但**成员的提供者**写了（按成员反查所属 provider）。
- `default`：三层都没有，用内置默认（policy.py `DEFAULT_POLICY`）。
- UI：规则抽屉的提供者行显示「重试来自提供者/全局/内置默认（N 个子模型覆盖）」；团组卡显示「规则 团组/提供者/全局/内置默认」。

## 死模型过滤

连续失败达到阈值的模型会从 `/v1/models` 隐去，避免客户端反复选中必然失败的模型：

| 项 | 默认 | 说明 |
|---|---|---|
| `NEKO_MODEL_HIDE_AFTER` | `3` | 连续失败次数阈值 |
| `NEKO_MODEL_HIDE_TTL_S` | `600` | 隐藏有效期（秒），过期自动恢复可见 |
| 计入失败的类 | `model_missing` / `server` / `timeout` | 429 属提供者限流，不计入模型健康；401/403 属凭据问题，不计入 |
| 默认模型 | 永不隐藏 | 防止客户端整体不可用 |

- 成功一次即清零计数（`_note_model_ok`）。
- 观测/恢复：`GET /api/ui/model-health`（hidden/stats/total/visible）· `POST /api/ui/model-health {op:"reset", model?}`（省略 model 全清）。
- UI：模型页工具条显示「已隐藏 N 个失败模型」（悬停看名单），旁边「恢复隐藏模型」一键清零。

### 客户端重试归零

指向本网关的两个 provider（`neko-olmr`、`sensenova`）已写入 `options.maxRetries = 0`，
让 AI SDK 层不再自行重试——重试策略只有网关一处（`accelerate` 蓝图）。

- 网关对 429/5xx/timeout 一律内部消化，成功才返回；客户端只会在**预算耗尽**
  （`neko.retry_budget_exhausted`，503）或凭据错误时看到失败。
- 若客户端仍显示 `retrying in … attempt #N`，说明 opencode 该版本未读取 `maxRetries`；
  这不影响正确性（网关不会再回 429），只多一层兜底。
