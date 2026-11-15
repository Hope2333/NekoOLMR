# registry-provider-teams — 提供者实体化 · 错误矩阵 · 团组 · GP 镜像 API

- **slug**: `registry-provider-teams`
- **intent**: clear（用户在 11 轮问答中逐条确认；"全默认" + Q4/GP/passthrough 三轮更正）
- **review_required**: false（用户未要求高精度复核；如需要另行派 momus + oracle）
- **status**: plan-written
- **approved**: 2026-11-14
- **workspace_root**: `/home/miao/Projects/NekoOLMR`
- **plan_path**: `.omo/plans/registry-provider-teams.md`
- **baseline_commit**: `e26b026`

---

## 0. 用户需求（逐字，不可改写）

> 「在线组不应该在APIs里，而是提供者及它们的模型，不应该完全分开编辑，应该首先编辑父组（提供者），而子（模型）默认是继承父祖规则，而自组需要激活编辑后在不出组的情况下解绑部分信息，然后可以编辑它们的重试和tpm、rpm规则，含对什么error类型进行什么样的做法（如停止、等待、提取信息、什么时候重试亦或是停止并发送给NekoOLMR通知管理系统等等）。提供者来源可以编辑，所以可以编辑和检测在线所提供的模型、代理方言等。模型和它们的上下文、模态、推理程度等可以通过表格编辑。」
>
> 「而应该新建一个"团组"页面，这个界面其实每缩起来的每一组右侧应该都给它们一个编辑按钮，可以群体编辑它们的重试和tpm、rpm、在什么上下文上使用比较好（滑条）、立即重试或重试规则等等。通过团组提供的是 GP/ 内置提供者。T1路由功能升级到团组。」
>
> 「原地址/GP/ 提供的API是来自GP的API，区别于整体提供的API。」
>
> 「GP团组透传到整体API默认关闭，但可在团组页面管理打开。」

---

## 1. 现状（代码事实，作为改造基线）

| 事实 | 位置 |
|---|---|
| `registry.json` 扁平：`models`(45) + `image_models`(5)，每个模型自带 `base_url/key_path/proxy/ctx/provider` | `gateway/registry.json` |
| 无 `providers` 实体，分组由 `base_url` host 反推 | `webui/app.js` `regGroupOf()` |
| 重试全局唯一：`RETRY` 常量 + 固定退避；401 不重试、404 进黑名单、pinned 直返 | `gateway/gateway.py` `_post_json_with_retry` / `_open_stream_with_retry` |
| 无限流：无 tpm/rpm/并发计数，无 429 冷却 | 全仓 grep 无命中 |
| 无错误→动作表：仅硬编码 if 分支 | `gateway/gateway.py` |
| 无通知系统 | 无 `/api/ui/notifications` |
| `accounts:[]` 字段已预留、未实现 | `gateway/gateway.py` `_RESERVED_FIELDS` |
| T1 纯 VRAM 选档，独立特殊路径 | `_tier_decision()` gateway.py:170 |
| 在线组仅为自由标签（`cfg.group`） | `registry.json online_groups` |
| 已有：`tool_mode` 注入、`/v1/messages` tools 方言、`/ui/{frag}` 深链、`/outputs` | 见 `6dc2428` / `0d9dc04` |

---

## 2. 目标架构

### 2.1 三层实体

```
Provider（父，唯一持有凭据与策略）
  ├ base_url / key_path / proxy / dialect / headers
  ├ retry{max,backoff,on{<error_class>:<action>}} / limits{tpm,rpm,concurrency} / notify{on,channel,webhook}
  ├ accounts[{id,key_path,limits,enabled}]        ← 多帐号，各自独立桶
  └ models{ <mid>: 仅覆盖项 }                     ← 继承 provider 默认
Model（子，可空——只存差异）
  └ upstream_model / ctx / max_output / modalities / reasoning / cost / tool_mode / note
Team（团组，跨提供者策略层）
  ├ kind: "policy" | "vram-tier" | "builtin" | "gp"
  ├ members[{provider, model?, weight, min_ctx}]
  ├ strategy{ctx_min, ctx_pref}                    ← 双控滑条
  ├ passthrough: bool                              ← 是否混入整体 /v1/models（GP 默认 false）
  └ retry{max_chain} / limits{...}                 ← 链级
```

### 2.2 两套 API 面

| 面 | 路径 | 模型空间 |
|---|---|---|
| 整体 | `/v1/*`、`/v1beta/*`、`/api/*` | 45 成员名（**不变**）+ 团队别名（仅 `passthrough:true`） |
| GP | `/GP/v1/*`、`/GP/v1beta/*` | 仅 GP 编组后的 canonical 名 |

`/GP/` 由 **ASGI 中间件**改写前缀（`/GP/<rest>` → `/<rest>`）+ `contextvar GP_SCOPE`，**不复制路由**；处理器仅在「模型列表 / 模型解析 / 错误文案」三点读作用域。

### 2.3 错误矩阵（默认值，可 per-provider 覆盖）

| error_class | 判定 | 默认动作 |
|---|---|---|
| `rate_limit` | 429 | 读 `Retry-After`；无则退避 1/2/4s；同提供者重试 ≤2 → `next_provider` + 记冷却 + `notify` |
| `server` | 5xx | 同提供者重试 ≤2（退避）→ `next_provider` |
| `auth` | 401/403 | **不重试**；禁用该 account → `notify(auth_fail)` → `next_provider` |
| `model_missing` | 404 + 模型不存在 | 记黑名单 → `next_provider` |
| `bad_request` | 400/422 | `strip_and_retry`（剥 `tools/response_format/modalities/tool_choice`）一次 → 仍失败 `stop` |
| `timeout` | 超时/连接重置 | 重试 1 → `next_provider` |
| `moderation` | 400 + 审核关键词 | **不重试不换** → `stop` + `notify` |
| `other` | 其余 | `stop` + `notify` |

动作集：`retry` / `next_provider` / `strip_and_retry` / `stop` / `blacklist_model` / `notify`（可组合）。

### 2.4 关键不变量

1. 迁移只**归并**，不改值：45 个模型的 `(base_url,key_path,proxy,upstream_model,ctx)` 迁移前后 sha256 **必须全等**。
2. `models` 顶层键保留为**只写镜像**（每次写盘后由 `providers` 重新生成），外部脚本仍可读。
3. `passthrough` 默认值：`gp` → `false`；`vram-tier`(T1) → `true`；`policy`(旧 online_groups 迁入) → `true`（保持今日可见性）。
4. 限流桶跨重启持久化到 `state/limits.json`；重启后 token 计数降级为「只计请求数」，不放大额度。
5. 重试永不叠加计费：每次重试前必须过桶。
6. **429 绝不原样透传**：上游 429 只作为策略输入；穷尽后由网关自撰 `503 + Retry-After + neko.upstream_error`（上游原文放 `detail`），客户端**永不**收到上游原始 429 报文。

---

## 3. 非目标（Must-NOT-Have）

- 不改 `net/`、`/api/net/*`、mihomo 生命周期、cutover 开关
- 不迁 NekoRouter TUI / 8317 四方言 / `get-mihomo.sh`
- 不引入 npm / 构建链 / 新 Python 依赖（PIL、httpx、aiohttp 已在；新代码仅用 stdlib + 现有栈）
- 不删除 45 个成员名在 `/v1/models` 的暴露
- 不让 GP 默认混入整体 API
- 不做成本硬闸（只记录 cost）、不做 A/B 流量实验、不做内容审核策略编辑
- 不改 `ocr/mcp_server.py`（工作树遗留，跨项目）
- 禁止 `git add -A`

---

## 4. Todos

### Wave 0 — 基线

- [x] 1. 迁移前指纹快照：新增 `tools/snapshot_registry.py`（只读）导出 45 个模型的 `(backend,base_url,key_path,proxy,upstream_model,ctx)` 及其 `sha256`，写 `.omo/evidence/registry-provider-teams/registry-before.json`，并备份 `gateway/registry.json.bak-<ts>`
  - What to do: 脚本纯 stdlib；输出 `{ts, count, models:{name:{...fields, sha256}}, aggregate_sha256}`；对 key_path 只记**路径**不记内容；再跑一次断言字节级一致（幂等只读）。
  - Acceptance: 文件存在且 `count==45`；`aggregate_sha256` 可复算一致；`git diff --stat` 仅新增证据文件。
  - QA: `~/.venvs/neko-test/bin/python tools/snapshot_registry.py --check` 退出码 0；再跑一次 `--check` 仍 0。
  - Commit: `test(baseline): 注册表迁移前指纹快照`
  - Recommended task executor category: quick

### Wave 1 — 提供者实体层（地基）

- [x] 2. `registry` schema v2 加载器：新增 `providers` 实体与 `teams` 占位，`models` 降级为写盘镜像；`MODELS` 改为从 `providers` 派生
  - What to do: `gateway/registry.py`（新模块，纯逻辑，不 import fastapi）提供 `load(path)->Registry`、`Registry.resolved(name)`、`Registry.derived_models()`、`Registry.save()`（先备份、写 `providers` 后重算镜像）。`gateway.py` 改为 `REG = load(REG_PATH)`，保留模块级 `MODELS`/`BACKENDS` 别名指向派生结果，确保现有 60+ 处读取不改。无 `providers` 键时**只读兼容**（按三元组即时合成视图，不写盘）。
  - Acceptance: `/v1/models` 仍 45；`registry.json` 未含 `providers` 时服务正常；含时 `derived_models()` 与旧 `models` 逐字段相等（除 `base_url/key_path/proxy` 上移到 provider）。
  - QA: `tests/test_registry_v2.py`（派生相等、镜像写回、只读兼容、save 幂等）；全量 pytest ≥433 passed。
  - Commit: `refactor(gateway): registry v2 提供者实体与派生镜像`
  - Recommended task executor category: deep-low

- [x] 3. `tools/migrate_providers.py`：按 `(base_url,key_path,proxy)` 三元组归并为 provider，模型字段上移/下沉，`online_groups` → `teams(kind=policy,passthrough=true)`
  - What to do: provider id = `slug(host)`，冲突加 `-2`；`image_models` 按 `provider` 字段归入同一 provider 的 `models`（带 `kind:"image"`）；`templates` 保留原样但字段目标改为 provider+model；`--dry-run` 输出归并方案；`--apply` 前备份；**不改任何值**。
  - Acceptance: 迁移后 `snapshot_registry.py --compare registry-before.json` 对 45 个模型**逐条 sha256 全等**；provider 数 = 三元组去重数；`teams` 含原 4 个在线组且 `passthrough:true`。
  - QA: `tests/test_migrate_providers.py`（归并、冲突后缀、值不变、幂等二次运行 changes=0、--dry-run 不写盘）；迁移脚本在临时副本上跑 2 次字节一致。
  - Commit: `feat(tools): registry 提供者实体迁移（值不变，逐条指纹校验）`
  - Recommended task executor category: deep-low

- [x] 4. 继承解析与覆盖集：`resolve_model(name)` 深合并 provider 默认 → 模型覆盖；覆盖集 `overrides(name)` 供 UI 显示「覆盖 N 项 / 恢复继承」
  - What to do: 合并优先级 `全局默认 < provider < model`；`base_url/key_path/proxy/dialect` **不可被子覆盖**（出现即报 `ValueError`）；`overrides()` 返回字段名集合；`restore_inherit(name, fields=None)` 删除覆盖项。
  - Acceptance: 父改 ctx → 未覆盖子跟随、已覆盖子不变；覆盖 `base_url` 被拒；`restore_inherit()` 后 `overrides()` 为空。
  - QA: `tests/test_inheritance.py`（4 组矩阵 + 拒绝路径 + 恢复）；全量 pytest。
  - Commit: `feat(gateway): 模型继承解析与覆盖集`
  - Recommended task executor category: deep-low

- [x] 5. `/api/ui/providers` CRUD + 旧 op 兼容映射
  - What to do: `GET /api/ui/providers`（含 `models`、`overrides`、`health`）、`POST /api/ui/providers {op:"add|update|remove|add-model|update-model|remove-model|restore-inherit"}`；写盘统一走 `Registry.save()`（自动备份）；`remove` 有子模型时 409 除非 `cascade=true`；旧 `POST /api/ui/registry {op:"add-model"...}` 全部映射到 providers 下（默认 provider 由 `(base_url,key_path,proxy)` 反查，缺失则建 `adhoc-<n>`）。
  - Acceptance: 旧 op 与新 op 产生同一最终 `providers` 结构；删除有子模型返回 409；每个写操作生成备份；`remove` 后 `/v1/models` 相应减少。
  - QA: `tests/test_api_providers.py`（CRUD、409、级联、旧 op 映射、备份计数）；TestClient 注入 temp registry。
  - Commit: `feat(gateway): /api/ui/providers CRUD 与旧 op 兼容映射`
  - Recommended task executor category: unspecified-high

### Wave 2 — 错误矩阵 · 限流 · 通知

- [x] 6. `gateway/policy.py`：错误分类器 + 动作表 + 链级重试
  - What to do: `classify(status, body, exc)->error_class`；`action_for(provider_cfg, error_class)->list[Action]`；`Action` = `{kind, wait_ms?, strip?}`；默认表见 §2.3 硬编码为 `DEFAULT_POLICY`；provider `retry.on` 覆盖单类；`max_chain` 由 team 提供（默认 2）。**不触碰** 现有 404 黑名单与 pinned 语义，改为经由本模块表达且行为等价。
  - Acceptance: 8 类错误各 1 例映射正确；provider 覆盖生效；`strip_and_retry` 每请求最多一次；`moderation` 不重试；**429 不得原样透传**——现存三处泄露点必须改由本模块裁决：`gateway.py:861`（非 online 后端 429 直接返回）、`gateway.py:868-870`（pinned 三次后返回上游 429）、`gateway.py:874-875`（仅非 pinned 才换后端）；穷尽后返回网关自撰 503（含 `Retry-After` 与 `neko.upstream_error`，上游原文置于 `detail`）。
  - QA: `tests/test_policy.py`（分类表、覆盖、次数上限、幂等）；对 `/v1/chat/completions` 打桩上游依次返回 429→200 断言 2 次调用。
  - Commit: `feat(gateway): 错误分类与重试动作矩阵`
  - Recommended task executor category: deep-low

- [x] 7. `gateway/limits.py`：tpm/rpm/concurrency 三重桶 + 冷却
  - What to do: 滑动窗口计数（deque of `(ts, tokens)`）；`acquire(provider, account, est_tokens)->Lease`（不足则 `RateLimited(wait_ms)`）；`record(lease, actual_tokens)`；`cooldown(provider, seconds)`；持久化 `state/limits.json`（写节流 5s）；团队级 `limits` 作为链级上限。
  - Acceptance: 超 rpm 时 `acquire` 抛 `RateLimited` 且 `wait_ms>0`；并发 4 的第 5 个阻塞；`cooldown` 期间 `select` 跳过该 provider（全冷却时才放行并告警）。
  - QA: `tests/test_limits.py`（窗口滑动、并发、冷却跳过、持久化重载、无 tpm 时只计请求）。
  - Commit: `feat(gateway): provider/account 级 tpm-rpm-并发限流`
  - Recommended task executor category: deep-low

- [x] 8. `gateway/notify.py` + `/api/ui/notifications` + webhook
  - What to do: `state/notifications.jsonl`（环形 500）；`emit(kind,severity,provider,model,message)`；端点 `GET`（`?since&limit&unread`）、`POST /{id}/read`、`POST /read-all`；webhook 仅当 provider `notify.webhook` 非空，`asyncio.create_task` + 5s 超时 + 失败静默记日志。
  - Acceptance: 401 场景产生 1 条 `auth_fail`；未读计数正确；read-all 后归零；webhook 失败不影响主请求。
  - QA: `tests/test_notify.py`（写入、环形截断、未读、webhook 超时不影响响应）。
  - Commit: `feat(gateway): 站内通知与 webhook`
  - Recommended task executor category: deep-low

- [x] 9. 将 policy/limits 接入全部上游调用点
  - What to do: `openai_chat`、`_post_json_with_retry`、`_open_stream_with_retry`、`images_generations`、`images_edits`、`videos_create`、`anthropic_messages`、`gemini` 路径统一走 `execute_with_policy(...)`；路由前 `limits.acquire`；成功后 `limits.record(usage)` 并 `_record_call` 增加 `tokens_in/out`。
  - Acceptance: 429→冷却→下一次请求跳过该 provider；401 触发通知且不重试；400 触发 strip 一次；流式路径同样过桶；**pinned 模型同样走策略，不得因 pinned 短路**；429 不泄露回归覆盖「非流式 / 流式 / pinned / 非 online」四路径。
  - QA: `tests/test_policy_integration.py`（4 条路径 × 3 类错误）；全量 pytest；生产 `gemini-2.5-flash` 一条回归 200。
  - Commit: `feat(gateway): 策略与限流接入全部上游调用点`
  - Recommended task executor category: deep-low

### Wave 3 — 模型表与批量编辑

- [x] 10. 模型页表格化：可排序/筛选、覆盖徽标、恢复继承
  - What to do: `#page-models` 由卡片列表改为 `<table class="data">`；列：名称 / 提供者 / ctx / 模态 / 推理 / 覆盖项 / 状态 / 操作；表头点击排序；工具条筛选（提供者、模态、仅覆盖项）；行内「恢复继承」只在有覆盖时出现。
  - Acceptance: 45 行全部渲染；排序三列可逆；筛选组合生效；覆盖徽标数与 `overrides()` 一致；无 console 错误。
  - QA: DOM 断言 45 行 + 排序后首行变化 + 筛选后计数；截图 1440 与 390。
  - Commit: `feat(webui): 模型表格化与覆盖徽标`
  - Recommended task executor category: visual-engineering

- [x] 11. 批量编辑 + 「编辑范围：父 / 子」开关
  - What to do: 多选（含全选）；`#edit-scope` 单选 `parent|child`；父模式写 provider 默认（影响全部未覆盖子），子模式写覆盖（选中行）；字段：`ctx` / `modalities` / `reasoning` / `max_output`；提交前预览「将影响 N 个模型（其中 M 个已覆盖）」。
  - Acceptance: 父模式改 ctx → 未覆盖子跟随、已覆盖子不动；子模式 → 仅选中行出现覆盖徽标；预览计数与后端一致。
  - QA: 端到端注入 temp registry 后 UI 操作 + 断言 registry 内容；`tests/test_bulk_edit.py` 覆盖两种模式。
  - Commit: `feat(webui): 批量编辑与父/子编辑范围`
  - Recommended task executor category: visual-engineering

### Wave 4 — 团组 · GP · T1

- [x] 12. `teams` 解析器：成员=提供者或模型、权重、ctx 双控、链级重试
  - What to do: `gateway/teams.py` `select_member(team, ctx_hint, health)->member|None`：过滤 `min_ctx` → 权重 × `ctx_pref` 打分（`w * (1 + pref/100 * log(ctx/ctx_min))`）→ 结合 `limits` 与冷却 → 取最高；`passthrough` 决定是否在 `/v1/models` 暴露团队别名；`max_chain` 供 policy 用。
  - Acceptance: `min_ctx` 不足被过滤；理想排序变化随 `ctx_pref` 单调；全冷却时返回 `None` 并触发通知；`passthrough:false` 不出现在 `/v1/models`。
  - QA: `tests/test_teams.py`（过滤、打分单调性、冷却、passthrough、空成员）。
  - Commit: `feat(gateway): 团组解析器（权重/ctx 双控/链级）`
  - Recommended task executor category: deep-low

- [x] 13. GP 自动编组：canonical 提议 + 手动确认 + 刷新
  - What to do: `gateway/gp.py` 用 `canonical_model_id`（缺失则归一化 family+能力）聚合在线模型，产出提议 `{canonical: [members]}`；`GET /api/ui/gp/propose`、`POST /api/ui/gp/apply`（写 `teams.<canonical>` `kind:"gp"`, `passthrough:false`）、`POST /api/ui/gp/refresh`（重新提议，不覆盖已手动改过的组，标 `manual:true`）。
  - Acceptance: 45 成员聚成 N 组（N≥3）；手工改组后 refresh 不覆盖；`apply` 幂等。
  - QA: `tests/test_gp.py`（聚合正确性、手工保护、幂等、passthrough 默认 false）。
  - Commit: `feat(gateway): GP 自动编组与提议确认`
  - Recommended task executor category: deep-low

- [ ] 14. `/GP/` 镜像 API 作用域（中间件）
  - What to do: ASGI 中间件：`/GP` → 307 `/GP/v1/models`；`/GP/<rest>` → 改写 `/<rest>` + `contextvar GP_SCOPE=True`；作用域生效点：`/v1/models` 列表（仅 GP canonical）、模型解析（`<canonical>` ↔ 团队）、错误文案（`GP 模型不存在`）；覆盖 `/v1/chat/completions`、`/v1/messages`、`/v1/responses`、`/v1beta/models/{model_path}`、`/v1/images/*`、`/v1/videos*`。
  - Acceptance: `/GP/v1/models` **不含**任何 45 成员名；用 canonical 名可路由到正确上游；`/v1/models` 仍 45；同 canonical 在两面解析到同一 `(provider,upstream_model)`；非 GP 路径零影响。
  - QA: `tests/test_gp_scope.py`（前缀改写、列表隔离、解析等价、四种方言入口、`/GP` 307、非法 `/GP/v1/unknown` 404 不崩）。
  - Commit: `feat(gateway): /GP 镜像 API 作用域`
  - Recommended task executor category: unspecified-high

- [ ] 15. 团组页：卡片 + 组行编辑按钮 + 双滑条 + 立即重试 + passthrough 开关
  - What to do: 新页 `#teams`（rail 第 5 键，键盘 `5`；`#apis` 与 `#providers` 深链 307 到 `#providers`）；每张团队卡右上「编辑」→ 就地弹批量面板（重试/限流/`ctx_min`+`ctx_pref` 双滑条/成员权重/「立即重试」）；`passthrough` 开关（GP 卡片默认 off）；GP 分组提议区（刷新/确认）。
  - Acceptance: 三张内置团队卡（T1 / GP / 旧在线组迁入）渲染；双滑条数值写入 registry；passthrough 切换后 `/v1/models` 计数相应变化；「立即重试」对成员并发探活并回写健康。
  - QA: 端到端 temp registry；DOM + registry 双断言；截图 1440/390 亮暗。
  - Commit: `feat(webui): 团组页与组级编辑面板`
  - Recommended task executor category: visual-engineering

- [ ] 16. T1 升级为 `kind:"vram-tier"` 团组
  - What to do: 把 `bonsai2-t1` 从特殊条目改为 `teams.T1{kind:"vram-tier", members:[bonsai-2b/4b/9b/27b], passthrough:true}`；`_tier_decision()` **原样保留**为 `kind=="vram-tier"` 的专属选择器；`ALIASES` 中 `t1` 继续可用；`/api/ui/overview` 的档位/历史字段不变。
  - Acceptance: 原 T1 的 5 条断言原样通过；`/v1/models` 含 `bonsai2-t1` 与四档；VRAM 选档日志格式不变；`_tmp_router` 类通用团队不受影响。
  - QA: `tests/test_tier_team.py`（kind 分派、旧断言复跑、别名、overview 字段）。
  - Commit: `refactor(gateway): T1 升级为 vram-tier 团组（行为不变）`
  - Recommended task executor category: unspecified-high

### Wave 5 — 同步 · 规则面板 · 文档

- [ ] 17. `tools/sync_opencode.py`：从 registry v2 生成 `~/.config/opencode/opencode.json` 的 `neko-olmr` 模型段
  - What to do: 保持 `limit.context/output` 必填；`id` 用成员名；GP canonical 仅在 `passthrough:true` 时写入；写前备份 `opencode.json.bak-<ts>`；`--dry-run` 打印 diff；**不写 key**（opencode 侧只引用本机 key 文件）。
  - Acceptance: dry-run 与当前文件差异为 0（迁移不改可见性）；生成后 `opencode models` 仍列出 31+；缺 `limit.output` 条目为 0。
  - QA: `tests/test_sync_opencode.py`（幂等、dry-run、limit 必填、备份）。
  - Commit: `feat(tools): registry v2 → opencode.json 同步器`
  - Recommended task executor category: deep-low

- [ ] 18. 全局规则设定面板（顶栏主题按钮右侧）：编辑默认错误矩阵 / 全局限流 / 通知默认，落 `registry.policy_global`
  - What to do: `.topbar-inner` 在 `#theme-toggle` **之后**新增 `#rules-toggle`（SVG 齿轮 + `aria-label="规则设定"`），点开右侧抽屉 `#rules-panel`（走既有 overlay 栈：Esc 关闭、焦点归还、body 锁滚动）；三区：① **错误矩阵**（8 类错误 × 动作下拉 + 等待毫秒 + 剥离开关）② **全局默认限额**（tpm/rpm/concurrency/退避上限/冷却上限）③ **通知默认**（哪些事件入收件箱、webhook URL）；新增 `POST /api/ui/policy {op:"set-global", global:{...}}` 与 `{op:"reset-global"}`，写盘前备份、热应用不重启；优先级链 `全局 < provider < model`。
  - Acceptance: 改矩阵立即生效（把 429 改为 `stop` 后，下一次 429 不再重试而返回自撰 503）；`reset-global` 后回到内置默认；`registry.json` 出现 `policy_global` 且可清除；顶栏 1440/390 宽度下 `#rules-toggle` 排在 `#theme-toggle` 右侧且不换行、不溢出。
  - QA: `tests/test_policy_global.py`（默认值合并、三级优先级、reset、备份、热应用）+ 注入 temp registry 的 UI 端到端断言；截图 `.omo/evidence/registry-provider-teams/rules-panel-{1440,390}.png`。
  - Commit: `feat(webui+gateway): 全局规则设定面板（错误矩阵/限流/通知）`
  - Recommended task executor category: visual-engineering

- [ ] 19. 文档：`docs/REGISTRY-SCHEMA.md` v2、`docs/PROVIDERS-TEAMS.md`、README、`docs/DESIGN-LANGUAGE.md` 增量
  - What to do: SCHEMA 写 provider/model/team 字段表与继承规则；PROVIDERS-TEAMS 写错误矩阵表、限流语义、GP 镜像与 passthrough、迁移回滚步骤；README 加「两套 API 面」与「提供者/团组」两节；DESIGN-LANGUAGE 加团队卡与滑条组件规格。
  - Acceptance: 文档与代码字段名逐字一致（grep 校验每个字段名在代码中存在）；无 token/无绝对个人路径；回滚步骤可执行。
  - QA: `grep` 双向核对字段名；`markdown` 链接无死链（相对路径存在）。
  - Commit: `docs: 提供者/团组/GP 镜像与错误矩阵`
  - Recommended task executor category: writing

### Wave 6 — 零回归

- [ ] 20. 零回归对比报告
  - What to do: 迁移前（`registry-before.json`）与迁移后逐模型指纹比对；`tools/baseline.py` 12 targets 逐项 status/sha；`/v1/models` 45 不变；`/GP/v1/models` 只含 canonical；`ss :8317`=0；UI 四视口截图（1440 暗/亮、390 暗、团组页）。
  - Acceptance: 指纹比对 **0 差异**；FAIL 行数 0；`/v1/models`=45；`/GP/v1/models` 与 45 集合**交集为空**。
  - QA: 报告落 `.omo/evidence/registry-provider-teams/regression-report.md`；每条 FAIL 必须附根因。
  - Commit: `test(regression): 提供者/团组改造零回归报告`
  - Recommended task executor category: unspecified-high

---

## 5. Final verification wave

- [ ] F1. Plan compliance 审计：20 个实现 todo 全 `[x]`；每 todo 有实现 commit + 证据文件；Must-NOT grep（`net/` 未改、无 npm、无 `git add -A` 痕迹、`ocr/mcp_server.py` 未入库）；`ss :8317` 空
- [ ] F2. 代码质量：`pytest tests/ -q` ≥433 passed / 0 failed；`bun -e new Function(app.js)` PARSE OK；全部改动 py `py_compile`；`net/*` 与 `gateway/*` import 无副作用（临时 HOME）；无秘钥/`as any`/空 catch
- [ ] F3. 真实路径 QA：`tests/test_gp_scope.py` + `tests/test_policy_integration.py` + `tests/test_tier_team.py` 由 agent 执行；生产只读核对 `/v1/models`=45、`/GP/v1/models` 无成员名、`/api/ui/providers` 200、`/api/ui/notifications` 200
- [ ] F4. 理想态逐条：45 指纹全等；父改继承生效/覆盖不动；8 类错误动作正确；限流超限被拦；GP 默认不 passthrough；T1 行为不变；团组页三卡可编辑；模型表 45 行可批量
- [ ] F5. 文档真值：README/SCHEMA/PROVIDERS-TEAMS 中每个字段名、端点名、默认值均在代码中存在且一致（grep 双向）

---

## 6. 依赖矩阵

| Todo | Depends on | Blocks |
|---|---|---|
| 1 | — | 3, 19 |
| 2 | 1 | 3, 4, 5, 12 |
| 3 | 2 | 4, 5, 19 |
| 4 | 3 | 5, 10, 11, 16 |
| 5 | 4 | 10, 11, 15 |
| 6 | — | 9, 12 |
| 7 | — | 9, 12 |
| 8 | — | 9, 15 |
| 9 | 6, 7, 8 | 12 |
| 10 | 4, 5 | 11 |
| 11 | 10 | 15 |
| 12 | 5, 9 | 13, 14, 15, 16 |
| 13 | 12 | 14, 15 |
| 14 | 13 | 15, 19 |
| 15 | 11, 12, 13, 14 | 19 |
| 16 | 12 | 19 |
| 17 | 4, 13 | 19 |
| 18 | 6, 7, 8, 15 | 20 |
| 19 | 9, 12, 14 | F5 |
| 20 | 1, 3, 14, 15, 16, 17, 18 | F1 |

---

## 7. 回滚

1. `cp gateway/registry.json.bak-<ts> gateway/registry.json` → `systemctl --user restart llm-gateway`
2. `cp ~/.config/opencode/opencode.json.bak-<ts> ~/.config/opencode/opencode.json`
3. 新代码可通过 `git revert <commit-range>` 回退；`providers` 键被旧代码忽略（只读兼容），因此**数据先回滚或代码先回滚都安全**。
4. 限流桶态 `state/limits.json` 可直接删除（重建为空桶）。

---

## 8. 风险

| 风险 | 对策 |
|---|---|
| 迁移把 key/base_url 配错 → 全线 401 | 逐模型 `sha256` 全等断言（todo 3、19 双重） |
| 重试引擎引入死循环/双倍计费 | 每次重试前过桶；`max` 封顶；`strip_and_retry` 每请求一次 |
| `/GP/` 中间件影响既有 18 端点 | 只在 `/GP` 前缀改写；`tests/test_gp_scope.py` 断言非 GP 路径零影响 |
| 团组解析碰坏 T1 VRAM 路径 | `kind` 早退分派 + 原 T1 断言原样复跑（todo 16） |
| 批量编辑打穿继承体系 | 父/子双模式 + 覆盖集快照测试 |
| 限流桶重启放大额度 | 重启后 token 计数降级为只计请求 |
| UI 增页导致移动端溢出 | 复用既有 rail 6 项滚动方案 + 390 截图验收 |