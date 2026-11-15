# draft — registry-provider-teams

- **slug**: `registry-provider-teams`
- **intent**: clear
- **review_required**: false
- **status**: plan-written
- **plan_path**: `.omo/plans/registry-provider-teams.md`
- **approved**: 2026-11-14（"全默认" + Q4 更正 + GP 前缀更正 + passthrough 默认关闭）
- **pending-action**: 等用户决定是否开执行会话（`$ulw-execute registry-provider-teams`）

## 决策台账

| # | 问题 | 结论 | 依据 |
|---|---|---|---|
| Q1 | 在线组是提供者别名还是标签 | **提供者实体化**（base_url/key/retry/limits 挂在 provider 上，模型只存覆盖） | 用户「首先编辑父组（提供者），子默认继承」 |
| Q2 | 模型能否覆盖 `base_url` | **不能**（要换上游就换提供者） | 保 key/限流归属不失效 |
| Q3 | tpm/rpm 记在谁头上 | **min(provider, model)；多帐号各自独立桶** | `accounts[]` 预留字段 |
| Q4 | `GP/` 是什么 | **Grouped Provider** — 内置提供者，编组后的 canonical 模型；并且是**独立 API 前缀** `/GP/v1/*` | 用户两轮更正 |
| Q5 | 团组成员粒度 | **提供者 或 单个模型混合 + weight** | ctx 滑条需模型级打分 |
| Q6 | 上下文滑条语义 | **双控：硬门槛 `min_ctx` + 偏好 `ctx_pref`** | 用户「在什么上下文上使用比较好（滑条）」 |
| Q7 | 错误矩阵 | 按计划 §2.3 的 8 类 × 6 动作默认表 | 用户列举「停止/等待/提取信息/重试/停止并通知」 |
| Q8 | 通知渠道 | **站内收件箱 + 环形 500 + 可选 webhook** | 用户「通知管理系统」 |
| Q9 | T1 处理 | **`kind:"vram-tier"` 团组，保留专属 VRAM 选档器** | 实时显存无法用静态策略表达 |
| Q10 | 实施顺序 | 提供者 → 策略/限流/通知 → 模型表 → 团组/GP/T1 → 同步/文档 → 回归 | 依赖倒置最小 |
| M1 | APIs 页去留 | **拆成三页**（`#providers` / `#models` / `#teams`），旧 `#apis` 307→`#providers` | 用户「在线组不应该在 APIs 里」 |
| M2 | 批量改 ctx 算不算覆盖 | **表头「编辑范围：父/子」开关**；父=写提供者默认，子=写覆盖 | 防继承体系退化 |
| M3 | `/v1/models` 暴露什么 | **45 成员名不变**；团队别名为只读，仅 `passthrough:true` 时出现 | 客户端零改动 |
| G1 | GP 是否进整体 API | **默认不进**（`passthrough:false`），团组页可开 | 用户最新一轮 |
| G2 | GP 路径形态 | `/GP/v1/*`、`/GP/v1beta/*` 镜像；中间件改写 + `contextvar`，**不复制路由** | 保持 18 端点契约 |
| G3 | `/GP/v1/models` 内容 | **只列 canonical 编组名**，不含 45 成员名 | 用户「原地址/GP/ 提供的API…区别于整体」 |
| G4 | 上游 429 泄露 | **绝不原样透传**：429 只作策略输入，穷尽后网关自撰 `503 + Retry-After + neko.upstream_error`。现存三处泄露点 `gateway.py:861 / 868-870 / 874-875` 必须收口 | 用户实测「过了 OLMR 还会把 tpm exhausted 透给调用方」 |
| G5 | 规则设定面板 | 顶栏 `#theme-toggle` **右侧**加齿轮，抽屉式面板：错误矩阵 / 全局限额 / 通知默认，落 `registry.policy_global`，热应用 | 用户「关于特别的规则，建议制作一个设定面板（位置在现在的亮/暗色按钮后）」 |

## 不变量（执行/复核时逐条核验）

1. 迁移前后 45 个模型 `(base_url,key_path,proxy,upstream_model,ctx)` sha256 **全等**
2. `models` 顶层键保留为写盘镜像（外部脚本可读）
3. `passthrough` 默认：`gp=false`、`vram-tier=true`、`policy=true`
4. 限流桶持久化 `state/limits.json`；重启降级为只计请求
5. 每次重试前必须过桶（不叠加计费）
6. **429 绝不原样透传**（穷尽后自撰 503 + `Retry-After` + `neko.upstream_error`）

## 已知未定（执行时可再确认，不阻塞）

- webhook 协议形态（本计划定为 `POST JSON`，无签名）
- GP 归一化算法细节（`canonical_model_id` 优先，缺失时 family+能力归一化）——todo 13 内先实现再让用户看提议
- 视频余额不足仍为已知限制（无关本计划）

## 环境备注

- 本会话 `bash` 工具不可用 → 无法运行 `scaffold-plan.mjs`，两份产物按模板手写；也无法自动 `git add/commit` 计划文件
- 执行会话需 `~/.venvs/neko-test/bin/python`（测试）与 `~/.venvs/oxr/bin/python`（网关）
- 工作树遗留：`M ocr/mcp_server.py`（不入库）、`?? .omo/notepads/`（草稿）