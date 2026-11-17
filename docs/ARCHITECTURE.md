# NekoOLMR 架构与迭代记录

> 本文件是「系统为什么长这样」的权威说明。新增模块前先读它，并同步更新。
> 最近一次深度审计：2026-11-16。

## 1. 模块地图

| 模块 | 行数 | 职责 | 不该做什么 |
|---|---|---|---|
| `gateway/gateway.py` | ~6,100 | FastAPI 应用、对外 + UI 端点、上游调用、策略/限流接线 | 不该再长业务逻辑，新逻辑进独立模块 |
| `gateway/state.py` | ~70 | 可变状态容器工厂（12 个共享容器）+ `create_state()`；gateway 以模块别名绑定，测试缝零改 | 纯数据零 I/O；不 import gateway；不读文件/探测硬件 |
| `gateway/seams.py` | ~75 | seam 契约清单（27 核心 + 11 补充 patch 名）+ `assert_seams()` 自省 | 只声明名字、不迁函数、不 import gateway |
| `gateway/registry.py` | ~510 | registry v2：provider 实体、模型派生、覆盖项、原子写、备份 | 不 import fastapi；不做 HTTP 语义 |
| `gateway/teams.py` | ~380 | 团组选成员（policy / vram-tier / gp）、ctx 区间、权重打分 | 不直接读文件 |
| `gateway/bluegraph.py` | ~400 | 蓝图节点图：校验、编译成 retry/limits/notify、预设图 | 不感知 transport |
| `gateway/gp.py` | ~210 | GP 编组：规范化、提议、应用、手动保护 | 不写 registry（由调用方存盘） |
| `gateway/gp_scope.py` | ~170 | `/GP/*` 镜像作用域的 ASGI 中间件 | 不改路由表 |
| `gateway/policy.py` | ~250 | 错误分类 + 动作引擎（retry / next_provider / stop / strip / blacklist / notify） | 不 I/O |
| `gateway/limits.py` | ~270 | rpm/tpm/并发桶、冷却、状态落盘 | 不决定重试策略 |
| `gateway/notify.py` | ~200 | 通知收件箱（jsonl ring）+ webhook | 不发 HTTP 给模型 |
| `net/*` | ~2,600 | mihomo 生命周期、订阅、节点守护、自愈 | 不感知模型路由 |
| `webui/app.js` | ~3,000 | 全部 UI 行为（9 个页面） | 不做业务判断 |
| `webui/app.css` | ~2,350 | Prism v2 设计系统 | 不写死颜色（只用 token） |

## 2. 三条上游调用路径

```
非流式  /v1/chat/completions ─┐
流式    /v1/chat/completions ─┼─→ resolve() ─→ route() ─→ [限流桶] ─→ 上游
图像/视频 /v1/images, /videos ─┘                                   │
                                                                  ├─ 2xx → 计量/落库
                                                                  ├─ 401/403 → 原样 + 通知
                                                                  └─ 其它 → policy engine
                                                                        ├─ retry  → _plan_retry() → 顺序重试 / 对冲
                                                                        ├─ route  → 换后端（受 max_chain）
                                                                        └─ stop   → 网关自撰 503（429/5xx 永不透传）
```

三条路径共用：`_live_cfg()`（热配置）、`_plan_retry()`（预算+对冲）、`_run_policy_actions()`
（动作执行）、`_record_cooldown()`。**新增路径必须复用这四件套，不要再抄一份。**

共享状态由 `gateway/state.py` 的 `_state` 统一持有（METRICS / RETRY_STATS / TEAM_HEALTH /
MODEL_HEALTH / SESSION_SEEN / 连接池等 12 个容器），gateway.py 以模块别名绑定（见 §1），
使测试 patch `gw.<name>` 的缝零改生效。`gateway/seams.py` 登记全部稳定 seam 名，
`assert_seams(gw)` 供未来拆路由时的 CI 自省（拆完必须仍为 True）。

## 3. 概念地图（谁是真的）

| 概念 | 存储在 | 作用 | 状态 |
|---|---|---|---|
| provider | `registry.providers` | 谁（base_url/key/proxy/dialect/默认 retry+limits） | 权威 |
| model | `registry.providers[*].models` + 镜像 `registry.models` | 什么（ctx/模态/覆盖项） | 权威（镜像只读派生） |
| team | `registry.teams` | 路由到谁（policy / vram-tier / gp） | 权威 |
| blueprint | `registry.blueprints` | 规则包（节点图或表单） | 权威 |
| policy_global | `registry.policy_global` | 全局兜底规则 | 权威（可缺省） |
| template | `registry.templates` | 添加模型的表单预设 | **候选并入模型页** |
| online_groups | `registry.online_groups` | 模型标签词表 | **候选并入 team(kind=tag)** |
| tool_mode | `registry.tool_mode` | 模态工具注入开关 | 权威 |

## 4. 请求期热配置

`Backend.cfg` 是**启动快照**。任何规则类字段（retry/limits/notify/hedge/budget）
读取都必须走 `_live_cfg(name, backend)`，否则 UI 改完不重启不生效——这是 429 透传
问题的根因，已修。

## 5. 已知债务（按优先级）

| 优先级 | 债务 | 影响 | 处置 |
|---|---|---|---|
| P1 | `app.js` 3,300 行单文件（`<script type="module">`） | 任何 UI 改动都要读全量；冲突高发 | 拆分需显式 `import/export`（模块作用域，不是全局脚本）：`ui/core.js` + `ui/pages/*.js` + `ui/bind.js`，按页懒加载；未拆前以文件内 section 注释为边界 |
| P1 | `gateway.py` ~6,100 行 / 53 端点 | 同上 | 拆 `routes/*.py` 前必须先解决测试缝：~166 处 monkeypatch 打在 `gw.<name>`；**地基已建、routes 未拆**：共享容器已收敛到 `gateway/state.py`（`_state` + 模块别名，缝零改），稳定 seam 名已登记 `gateway/seams.py`（`assert_seams(gw)` CI 自省）；拆路由时须保持 `SEAM_NAMES` 全部仍挂在 gateway 模块上，测试无需改写 |
| ~~P1~~ | ~~`online_groups` 与 `teams` 重叠~~ | 两个「组」概念 | ✅ 已迁移：`teams[kind=tag]`，顶层键删除；`/api/ui/registry` 派生兼容、团组页过滤 tag |
| P2 | `templates`（模型字段模板）与 `blueprints`（规则包）名字易混 | 用户看到两个「模板」 | UI 文案统一定名「模型模板」/「规则蓝图」；registry 键不动 |
| ~~P0~~ | 三条重试路径语义漂移 | 已三次不一致 | ✅ `_plan_retry` 统一（2026-11-16） |
| ~~P0~~ | 429/5xx/503 透传给客户端 | 客户端重复重试、双倍放大 | ✅ 网关自撰 503 + 冷却开关 + 预算 |
| ~~P0~~ | 规则三处可写（rules/blueprint/provider） | 重复规则 | ✅ 蓝图绑定 `blueprint=<id>` + 生效层来源标注 |

## 6. 导航 IA（2026-11-16 收敛）

- rail 7 入口：总览 / 模型 / 团组 / 蓝图 / 网络 / 会话 / 指标。
- 「提供者」并入模型页分栏（`.mtabs`，`#providers` 深链），旧的 `#apis` 兼容重定向。
- 「全局规则」从 rail 移入蓝图页工具条（`#rules-open`），抽屉不变。
- 在线组降级为 `teams[kind=tag]`，只在提供者页做归类词表。

## 6. 导航信息架构（提案，未实施）

现顶部/底栏 9 个入口：总览 / 模型 / 会话 / 指标 / APIs / 网络 / 团组 / 蓝图 / 规则。
其中「APIs」= 提供者 + 模板，「规则」= 全局蓝图。建议收敛为 7 个：

```
总览   模型   团组   蓝图   网络   会话   指标
```

- 「APIs」→ 改名 **提供者**（模板收进模型页「添加模型」弹窗）
- 「规则」抽屉 → 收进 **蓝图** 页的「全局默认」卡（与蓝图同一心智模型）
- 「在线组」→ 併入 **团组**（kind=tag 的轻量团组）

迁移步骤见 `docs/PROVIDERS-TEAMS.md` §迁移回滚。

## 7. 验证基线

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q   # 716 passed / 4 skipped
bun -e "new Function(require('fs').readFileSync('webui/app.js','utf8'))"
tools/snapshot_registry.py --compare .omo/evidence/registry-before.json   # aggregate 03aaf589…（45 模型）
```

## 重写预研

数据面（转发/策略/限流/流式）与 Go/Rust 的边界分析、契约冻结项与灰度路径见
`docs/REWRITE-STUDY.md`。控制面（registry/WebUI/蓝图编译）不进入迁移范围。
