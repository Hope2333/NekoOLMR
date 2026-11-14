---
slug: nekorouter-merge
status: plan-written
intent: clear
review_required: false
pending-action: await user choice - start $ulw-execute now, or run dual high-accuracy review (momus + oracle) first
approach: 以 NekoOLMR 8100 为唯一网关，按用户裁定的 P1/P2/P3 分期吸收 NekoRouter 网络层：P1 迁 linkparser + net/{ctlclient,genconfig,process,nodeguard,ipcheck} 并由网关托管 mihomo 生命周期 + WebUI 网络页；P2 迁 supervisor + subscriptions 定时热刷 + modelsync（本地 opencode 模型库 → registry）；P3 迁 drift + usage 并入 METRICS + translate 按需。NekoRouter 的 aiohttp 网关、三套 TUI、跨平台 service 模板不迁。
---

# Draft: nekorouter-merge

## Affected user and ideal state

**受影响方**
- **用户本人**：每天经 8100 调模型；需要 Gemini / OpenRouter / sensenova 稳定出网，节点失效能自动换，能在一个页面看到「多少节点活着、我现在从哪个 IP 出去」。
- **opencode（程序消费者）**：经 `provider.neko-olmr` → `http://127.0.0.1:8100/v1`；合并后方言、SSE、`X-Session-ID` 亲和、404 黑名单行为**不得有任何回归**。
- **本机 systemd（运维面）**：不能出现两个 mihomo 抢 7890/9090，unit 依赖关系必须自洽。
- **未来接手的 agent/程序员**：能从仓内代码复现整条网络链路，不必猜测仓外脚本做过什么。

**理想态（IS-n）**

| id | 理想态属性 | 理由 |
|---|---|---|
| IS-1 | 只有 8100 一个网关入口，承载全部方言与网络运维 API | 用户不必记第二个端口 |
| IS-2 | mihomo 的配置生成、启停、自愈、订阅刷新全部由仓内代码 + `deploy/systemd/` 表达 | 仓外脚本 = 换机即失传 |
| IS-3 | 每节点延迟/存活/预算/出口 IP 可查，UI 显示真实计数 | 「代理开着但全死」是当前最大盲区 |
| IS-4 | mihomo 崩溃或节点全失效时自动重建并重启，网关不返回 HTTP 000 挂死 | 现失败模式是客户端静默等 60s |
| IS-5 | 默认全局 mixed-port；需要时可为单个在线后端指定独立出口节点 | Gemini 与 OpenRouter 最优出口不同 |
| IS-6 | 订阅可热刷，刷新不打断在途请求 | 手改 YAML 重启会断流 |
| IS-7 | 现有 18 端点、24 模型、T1、404 黑名单、session 亲和、四页零回归 | opencode 是每日依赖 |
| IS-8 | net 层携带 pytest 迁入并跑绿 | 无测试的移植 = 重写风险 |
| IS-9 | 模型上下文/能力元数据以 opencode 模型库为事实源固化进 registry | 现有 `ctx` 值与实际不符 |
| IS-10 | README/AGENTS 标明能力溯源与 NekoRouter 私有仓地址 | 已发生「以为迁移丢了」的误判 |

**差距（GAP-n）**

| id | 差 | 由哪个 todo 关闭 |
|---|---|---|
| GAP-1 | net 层代码不在本仓 | T1, T2, T4 |
| GAP-2 | mihomo unit 与 refresh 脚本在仓外 | T3, T6, T7 |
| GAP-3 | 无持续节点健康探测 | T5 |
| GAP-4 | 无出口 IP 视图 | T5, T8 |
| GAP-5 | 无 supervisor 自愈 | T10 |
| GAP-6 | 只能全局代理 | T9（schema）+ 后续 plan |
| GAP-7 | 无订阅热刷 | T11 |
| GAP-8 | WebUI 无网络页 | T8 |
| GAP-9 | 无 net 层测试基线 | T1–T5 随迁测试 + T16 |
| GAP-10 | registry 的 ctx 与真实不符 | T12 |
| GAP-11 | 文档/记忆未标能力溯源 | T17 |

## Components (topology ledger)

| id | outcome | status | evidence path |
|---|---|---|---|
| C1 | `net/` 具备订阅解析、配置生成、进程管理、节点守护、出口检测 | active | `net/*.py`、`tests/test_net_*.py` |
| C2 | mihomo 由网关托管（systemd unit 降级为可选 fallback） | active | `deploy/systemd/`、`docs/NET-LAYER.md` |
| C3 | `/api/net/*` 网络运维端点 | active | `gateway/gateway.py` |
| C4 | WebUI「网络」页 | active | `webui/*` |
| C5 | supervisor 自愈 + 订阅定时热刷 | active | `net/supervisor.py`、`net/subscriptions.py` |
| C6 | modelsync：opencode 模型库 → registry enrich | active | `tools/modelsync.py`、`.omo/evidence/nekorouter-merge/` |
| C7 | drift 契约漂移 + usage 并入 METRICS | active | `gateway/gateway.py` |
| C8 | 文档与记忆更正 | active | `README.md`、`AGENTS.md`、`docs/NET-LAYER.md` |
| C9 | TUI 三套按新 WebUI 设计完全重设计 | deferred | 后续 plan `nekorouter-tui-redesign` |
| C10 | 新内核（推理内核） | deferred | 后续 plan（未定义） |
| C11 | 提供商多帐号同时注册 | deferred | 后续 plan `registry-multi-account`；本计划 T9 只做 schema 预留 |
| C12 | 跨提供商同模型自动编组（自动出方案 + 人工确认 + 刷新重配） | deferred | 后续 plan `model-grouping`；本计划 T12 保证 schema 可承载（`canonical_model_id`） |
| C13 | 裸提供商暴露开关 / 提供商优先级 / 后代版本能力继承策略 | deferred | 后续 plan `provider-exposure-policy` |

## Open assumptions (announced defaults)

| assumption | adopted default | rationale | reversible? |
|---|---|---|---|
| net 层异步库 | 保留 aiohttp（仅 nodeguard/ipcheck/supervisor/subscriptions 用） | 不改写 = 不引入重写风险 | 是 |
| 生成配置的 socks-port | **取消**（只留 mixed-port 7890 + listeners 7891+） | `genconfig.LISTENER_BASE_PORT=7891` 与现网 `socks-port: 7891` 必然冲突 | 是 |
| listener 端口基数 | 7891（保持 NekoRouter 语义） | 取消 socks-port 后无冲突 | 是 |
| mihomo 二进制 | `/usr/bin/mihomo`，可用 `NEKO_MIHOMO_BIN` 覆盖 | 本机已存在，无需 `bin/get-mihomo.sh` | 是 |
| 现有 `nekorouter-mihomo.service` | 网关托管后 **disable --now**，unit 文件保留为回滚路径 | 避免双进程抢端口 | 是 |
| TUI | 不迁（另立重设计计划） | WebUI 已覆盖；重设计需新视觉语言 | 是 |
| 8317 aiohttp 网关 | 不迁 | 与 8100 能力重叠 | 是 |
| 跨平台 service 模板 | 不迁 | 本机只有 systemd | 是 |
| gateway 层 usage/cache/agents/attach/telemetry | 不迁（usage 概念并入现有 METRICS） | 与现有实现重叠 | 是 |
| modelsync 事实源 | 本地 `~/.cache/opencode/models.json`（9.1MB, 9128 条） | 用户指定；离线可重复 | 是 |
| modelsync 对本地独有模型 | 保留原值并标 `ctx_source: "local"` | `sensenova-6.8-flash` 在目录 0 命中，删了就是回归 | 是 |

## Findings (cited - path:lines)

- `~/Projects/nekorouter/src/nekorouter/net/genconfig.py:62`：`LISTENER_BASE_PORT = 7891`；`:126-151` `_assign_listener_ports` 缺省 7891+序号并校验重复/与 mixed-port 冲突。
- `~/Projects/nekorouter/src/nekorouter/net/ctlclient.py:84-104`：`get/put/get_proxies/get_proxy/put_proxy/get_connections`，**stdlib urllib**，零新依赖。
- `~/Projects/nekorouter/src/nekorouter/net/nodeguard.py:124-221`：`NodeGuard`、`pool:auto` 单飞、`budget_exhausted_until()`。
- `~/Projects/nekorouter/src/nekorouter/net/ipcheck.py:113-224`：`check_ip()` / `IpChecker.check_binding()` 经 listener 端口回显。
- `~/Projects/nekorouter/src/nekorouter/net/{supervisor,process,subscriptions}.py`：90 / 242 / 276 行。
- `~/Projects/nekorouter/pyproject.toml`：运行时依赖仅 `aiohttp` + `PyYAML`。
- `~/.local/share/nekorouter/mihomo/config.yaml:1,5,1261`：`socks-port: 7891` / `external-controller: 127.0.0.1:9090` / `mixed-port: 7890`。
- `~/.cache/opencode/models.json`（6.1MB）：236 provider / 9128 模型条目 / 7748 条带 `canonical_model_id` / `cost` 为 dict 的 8746 条 / context 分档 3950(≥1M) 2989(≥200k) 2042(<200k)；顶层结构 `{providerId: {id, env, npm, api, name, doc, models: {modelId: {id, name, description, family, attachment, reasoning, tool_call, temperature, knowledge, release_date, last_updated, modalities, open_weights, limit: {context, input, output}, cost, canonical_model_id}}}}`。
- 目录抽样命中：`gemini-2.5-flash` 15 provider / `glm-5.2` 29 / `deepseek-v4-flash` 25 / `kimi-k3` 32 / **`sensenova-6.8-flash` 0**。
- `~/Projects/NekoOLMR/gateway/gateway.py`：1823 行，18 端点（`/`、`/ui`、`/api/ui/{overview,metrics,action}`、`/health`、`/v1/*`、`/v1beta/models*`、`/api/{chat,generate,ps,show,tags}`）。
- NekoRouter 计划：6 个计划 0 open；`freetier-independent` 35/4、`x86-portability` 13/4，未完成项**仅为 F1–F4 终验**。

## Decisions (with rationale)

- **D1 单一网关**：NekoOLMR 8100 唯一入口；不迁 8317（用户按推荐默认确认）。
- **D2 按用户 P1/P2/P3 分期**：P1 = linkparser + net/{genconfig,nodeguard,ctlclient} + 网关托管 mihomo + UI 网络卡片；P2 = supervisor 自愈 + 订阅定时热刷 + modelsync；P3 = drift + usage 并入 METRICS + translate 按需。
- **D3 P1 必须补 `process.py` 与 `ipcheck.py`**：前者是「生命周期交给网关」的必要件；后者是 P1 UI「出口 IP」的必要件。用户 P1 清单未列，但缺此二者 P1 目标不可达。
- **D4 取消 socks-port**，解决 listener 7891 冲突。
- **D5 测试随迁**：`tests/test_{genconfig,nodeguard,ctlclient?,linkparser,ipcheck,supervisor,subscriptions}.py` 按分期随代码迁入。
- **D6 后续计划 deferred 登记在 C9–C13**，不在本计划实现；但 T9/T12 必须保证 schema 不堵死 C11/C12。
- **D7 modelsync 只 enrich 不删改**；本地独有模型保护；写前备份 + diff 证据。

## Scope IN

P1：T1–T9；P2：T10–T14；P3：T15–T17。详见 `.omo/plans/nekorouter-merge.md`。

## Scope OUT (Must NOT have)

- 不迁 NekoRouter aiohttp 网关（`gateway/*` 全部），不保留 8317。
- 不迁 TUI 三套（`tui/go`、`tui/rust`、`src/nekorouter/tui/`）。
- 不迁 `etc/service/{launchd,initd,termux,windows}`。
- 不迁 `bin/get-mihomo.sh`、`mihomo.lock` 或任何二进制。
- 不改现有 18 端点/24 模型/T1/黑名单/亲和/WebUI 四页的外部行为。
- 不引入 npm/打包链；WebUI 仍三文件 vanilla。
- 不入库订阅 URL 的鉴权 token、节点头、API key。
- 不在本计划实现多帐号、模型编组、裸提供商暴露（仅 schema 预留）。

## Open questions

已全部裁决（用户 2026-11-13 回复「按推荐默认且含我们的 P1/P2/P3」）：Q1 退役 / Q2 支持按后端绑定（默认全局）/ Q3 多源并存 FlClash 优先 / Q4 不保留 TUI。

## Approval gate
status: plan-written
- 计划已写：`.omo/plans/nekorouter-merge.md`（355 行，20 实现 todo + F1–F5）。
- 结构自查：20 行全部列零、编号 1–20 连续、每行含 `Recommended task executor category:`；F1–F5 位于 `## Final verification wave`。
- 待用户选择：立即 `$ulw-execute`，或先跑双重高精度复核（momus + oracle）。
- 用户以「按推荐默认且含我们的 P1/P2/P3」+ 后续 roadmap 明确批准。
- 批准仅授权写计划；执行由 `$ulw-execute` 独立会话启动。
## Review ledger（R1）
- round_identity: R1 | launch_identity: launch_1794536281 | artifact sha256: 9790e851c4a22c879580b25b723bb01995fa13ee56b5cf1e038f31dabe1d4c41
- 前两次尝试（momus bg_6758a9c3 / oracle bg_6cd3b50d，绑定 opencode/longcat-2.5-free）：tpm/rpm 限流，**无裁决，receipt 不成立，作废**。用户拍板方案 A：momus/oracle 换绑 `neko-olmr/bonsai2-t1`（备份 ~/.config/opencode/oh-my-openagent.json.bak-review-rebind；仅改两 agent 的 model 字段；本地 9B 类，零成本不限速；串行派发防 T1 running≥2 降档）。
- **momus（native lane）**：session `ses_e2d3c7e4affeHDM7Q7Xa0UWM6Z`（bg_72d4339e）。**VERDICT: APPROVE（with notes），blocker 0 条**。取证：read 计划 + 2 次 bash（02:38:27 / 02:38:44，含哈希步骤）+ echo 六字段全字面 + 引证 todo 号均真实存在；裁决 02:39:34 生成；其后的 "inference exceeds tpm/rpm limit" 是旧 boulder nudge 注入触发的**裁决之后**的 infra 噪声，裁决文本完整保留在会话内。
- momus 非阻塞 notes（6 条，执行时随任务派发，不改计划文件——改则 sha 漂移、双批准作废）：
  1. todo#20/IS-7：`/v1/models` body_sha256 全量比对 vs modelsync(todo#14) 富化 ≥20 条冲突——建议把 `/v1/models` 加入「允许变化」路径白名单（一行改动的语义澄清，留执行期处理）。
  2. todo#8：`ensure_running()` timeout=8s 冷盘可能偏紧（失败语义正确：available=false + /v1 仍 200），观察后调参。
  3. todo#9：`/api/net/status` QA 期望 200+available:false，但验收句写「5 个端点均 503」——**真实矛盾**；执行期以「GET 类端点 200（带 available 字段）、POST 类 503」为准。
  4. todo#15：exposure:'bogus' 验收「启动校验报错」vs 字段「预留=当前忽略」语义冲突；执行期以验收判据为准。
  5. F4：缺中途补 todo 的机制说明（执行器追加 + orchestrator 勾选即可，无行动项）。
  6. todo#11：键盘 1-5 切页加第 6 页后的编号细节。
- **oracle（independent lane）**：session `ses_e2d38051affe7kPIKX6gsoZp6y`（bg_7475e928）— **运行中，待 receipt**。
- 收口条件（收敛契约）：双 lane 均无条件批准（with-notes 算批准）→ 交接前 live canonical-path + sha256 复验匹配 9790e851…d4c41 → 双 receipt 齐备方可宣称「双复核通过」。

## Review ledger（R2）
- R1 双 receipt 齐。⚠️ **更正**：momus lane 持久化 receipt（`.omo/plans/nekorouter-merge.review-R1.md`，10:29 落盘）实为 **BLOCK×5**（B1 todo#9 矛盾 · B2 IS-7 探针缺口 · B3 IS-5 无交付 todo · B4 依赖矩阵矛盾+wave 统计 · B5 todo#11 hedge）+ 6 note——此前因信封 rate-limit 误判「无裁决」。oracle lane = BLOCK×3（todo#9 / IS-5 / IS-4-F3）+ 5 note。**全量 R1 台账 = 6 条 eligible findings**（并集去重）。 R1 digest 9790e851…d4c41 作废。
- **R1→R2 最小修复（不扩 scope，逐条对应 oracle blocker）**：
  - B1（todo#9 503/200 矛盾，两行）：What-to-do 行 + Acceptance 行均改为「GET 类（status/nodes）200 + available:false；POST 类（switch/refresh/ip）503 + 中文提示」，与 QA 场景一致（与 momus note #3 同源）。
  - B2（IS-5 无交付 todo）：Success-criteria 表 IS-5 行显式标 **deferred**，本计划只交付全局 mixed-port 默认 + schema 预留，按后端路由逻辑交叉引用 C11 后续 plan。
  - B3（IS-4 自愈唯一证明挂在人工生产 QA，违反零人工介入不变量）：F3 由 "Real manual QA" 改为 agent-executed "Real-path QA"——新增 `tests/test_f3_realpath.py`（独立 mihomo 子进程 + kill -9 + ≤10s 轮询恢复 + net_restarts≥1 断言 + 生产网关只读核对），证据落 `.omo/evidence/nekorouter-merge/f3-realpath.txt`；IS-4 行同步改指 F3。
- R2 digest：d4dffe8399c8f2152f82636f1bcab858effcda7fd6dfe7e0fbc38e6298fa6fbb（live 复验须匹配此值；两 lane receipt 齐 + 无条件批准（with-notes 算批准）+ live sha 匹配 9790e851…d4c41 的 R2 后继 digest 方可宣称双复核通过）。
- 派发策略：串行（R2-momus 先行；R2-oracle 待其 receipt 后派），本地 9B 满档。

## Review ledger（R2 收口）
- **R2-momus**（`ses_e2d308184ffeo9lFNGVvKoPb00`，2026-11-13 02:51:34）：**APPROVE**。B1/B2/B3 全 CLOSED（L200/204/206 GET-200/POST-503 三处一致；L351 IS-5 deferred+C11；L326–328 F3 agent-executed + L350 IS-4 指向 f3-realpath.txt）。5 处 touched region 无回归；0 新合格 blocker；3 条非阻塞 note（临时 state 目录措辞易误解析、`-d` 疑似日志旗标笔误、IS-5 C11 溯源）。
- **R2-oracle**（`ses_e2d2bc462ffe3mi6d66dUgeEV1`→实为 `ses_e2d2bc462ffe3mi6m66dUgeEV1`，02:57:26）：**APPROVE-WITH-NOTES**。三条闭合独立复证（含 grep 全文件无残留 blanket-503）；0 新合格 blocker；4 条非阻塞 note 与 momus 三条完全互认、无分歧。
- **收敛判定**：R2 双 lane 均无新合格 blocker 且均批准（with-notes 算批准）→ 按契约 review 终止（stop_on: round_without_new_blocker_eligible_finding_or_ledger_blocker_closure 未触发——本轮闭合了全部 3 条台账阻塞项）。
- **收口校验**：live sha256sum = d4dffe8399c8f2152f82636f1bcab858effcda7fd6dfe7e0fbc38e6298fa6fbb（匹配 R2 批准轮 digest）→ 双复核通过。
- **执行携带 note（不阻塞，写进执行期 QA 关注）**：① F3 临时 state 目录须与活的 `~/.local/share/neko-olmr/net` 分离（独立 tmp 目录，勿复用生产 state_dir）；② 写 test_f3_realpath.py 时按 `mihomo -h` 实际旗标消歧（后台 vs 日志文件，`-d` 双用是笔误）；③ C11 为后续 plan 编号，执行期引用即可；④ R1 momus 6 条 + R1 oracle 5 条 note 随执行携带（含 todo#20 body_sha256 与 modelsync 富化冲突、IS-7 回归基线等）。

## R2（窄台账 3 条）—— 有效但不构成全量收口
- 修复 B1(todo#9)/B3(IS-5)/B3-oracle(IS-4/F3) → digest d4dffe83…fbb；R2-momus APPROVE（02:51:34，5 处 touched region 无回归，3 note）、R2-oracle APPROVE-WITH-NOTES（02:57:26，互认 momus 3 note）。live sha MATCH，commit 337d9c0。
- ⚠️ R2 冻结的是误记的 3 条台账；momus 持久化 receipt 的 B2(IS-7)/B4(矩阵)/B5(todo#11) 未修 → R2 批准仅对该 3 条有效。

## R3（全量台账 6 条）
- 最小修复 11 条编辑 + 矩阵重写（digest d4dffe83…fbb → **bc86e62735f03ca029409b7b87f9faee99274363a5129f7f4ab3359a85fa3377**，commit 2c75f6c 起）：
  - **B2（IS-7）**：t1 基线加 `baseline_commit` + `state_probes`（/api/ui/overview 的 sessions/blacklist 归一化集合）+ `routing_fingerprints`（gateway.py 五函数 `record_model_404`/`_model_404_blacklisted`/`pick_online_backend`/`session_affinity_get`/`session_affinity_set` 的 AST 源码 sha256）；t20 加两项零回归断言（学习态 ⊆ 不删 + 指纹相等）并入 regression-report；消 t1 验收「12 条全 200」自相矛盾。
  - **B4（矩阵）**：依赖矩阵重写为 Todo|Depends|Blocks 两列（删「Can parallelize with」矛盾列），与 per-todo 行逐一一致 + 事实源规则 + intra-wave 顺序注；Wave 2 = 4 todos（7–10）；TL;DR 6→7 waves。
  - **B5（todo#11）**：hedge 删除，截图 URL 钉死 `http://127.0.0.1:8100/ui#net`（app.js:635/652 hash 路由已存在；`?theme=light` 浅色）；What-to-do 同步声明。
  - 非阻塞顺手三项（不扩 scope）：t14 去 hedge；F1 加 `ss -ltnpH 'sport = :8317'` 空输出探针；t19 验收 diff 限定 README.md。
- 收口条件：R3 双 lane（momus 先行、oracle 串行，本地 9B）均无条件批准（with-notes 算）+ 全量 6 条台账逐条 CLOSED 复核 + live sha 匹配 bc86e627…377 → 方可宣称双复核通过。

## R3 收口（全量 6 条）—— 双 lane 批准
- **R3-momus**：`ses_e2ced9384ffec4Y5Jcuotp4nAv` / `bg_1f4f79c1`，2026-11-13T04:02:53Z → **APPROVE-WITH-NOTES**。6/6 CLOSED；sweep 13/13 PASS；0 新 eligible blocker；receipt `.omo/plans/nekorouter-merge.review-R3.md`（逐字转录）。notes：F3 临时 state 目录须 mktemp -d 隔生产、mihomo `-d` 语义须 `mihomo -h` 消歧、C11 仅编号预留、t19 Blocks=20 与 t20 Depends 不含 19 的不对称边（非阻塞）。
- **R3-oracle**（独立，未告知 momus 结论）：`ses_e2cead597ffebIy0FnY7KfZDYu` / `bg_b67260ed`，04:05:49Z → **APPROVE-WITH-NOTES**。6/6 CLOSED；sweep 13/13 PASS；0 新 eligible blocker；receipt `.omo/plans/nekorouter-merge.review-R3-oracle.md`（逐字转录）。notes：G-1 t9 Blocks 11,16,17 与 t11/16/17 Blocked by 8 非互反（wave 序保护，非阻塞）；G-2 F3 自愈在独立实例验证、生产为只读核对；G-3 state_probes ⊆ 依赖"学习态只增"，窗口内合法过期会误报。
- **收敛判定**：R3 闭合全部台账 blocker、双 lane 无新 eligible finding 且均批准（with-notes 计批准）→ 按契约 review 终止。
- **收口校验**：live sha256 = bc86e62735f03ca029409b7b87f9faee99274363a5129f7f4ab3359a85fa3377（与双 receipt 的 artifact_identity 一致）→ **双复核通过**。
- **执行携带（非阻塞）**：R1 momus 6 note + R1 oracle 5 note + R2 3 note + R3 4 note + R3-oracle 3 note；其中实现期硬约束：F3 隔离 state 目录、`mihomo -h` 消歧 `-d`、modelsync 不删模型、`/api/net` GET 200/POST 503 语义、IS-7 指纹相等闸门。

## 环境事实（本轮排障所得，供后续复用）
- **生效 agent 配置 = 项目级 `/home/miao/.omo/omo.jsonc`**（cwd=/home/miao），优先于 `~/.config/opencode/oh-my-openagent.json`；agent 的 `model` 字段在此文件 `agents.<name>.model`。
- 复核 lane 在本轮被限流/中断的根因：agents 绑定 `sensenova/deepseek-flash`（免费档）；长上下文复核会撞 tpm/rpm。已把 momus/oracle 改为 `neko-olmr/bonsai2-t1`（备份 `omo.jsonc.bak-review-model-20261113-115245`），**需重启 serve 才生效**；本轮未重启以免打断会话。
- 子代理 session **不落 opencode.db**（session 表 count=0），仅存于 magazine kv.json → 结束后不可 resume；`task_id` 续接仅在同一 bg 任务存活期内可用。
- 子代理回合边界：模型若输出**无工具调用的文本**（如"I'll start by reading…"），代理框架视为终局 → 复核类长任务须用「零工具 + 内联证据」或强制工具调用。
- `BOULDER COMPLETE / VERIFICATION_REMINDER` 是已完成计划（organoid-colony-research）的**重放注入**，`boulder.json` 已不存在，无法从状态层清除；在子代理 prompt 中显式免疫。

## ledger 2026-11-14 10:45 — task 8 completed (f6a17fd)
- netctl.py 273 行（NetLayer 编排层，只 import net.*+stdlib）+ gateway.py +23 行（双模式 import + lifespan 接线）+ tests/test_netctl.py 7 测试（325 passed/4 skipped，基线 318+7）
- 关键：脚本模式（生产 `python gateway/gateway.py`）gateway.py 遮蔽 gateway 包 → 回落顶层 netctl 的 try/except（仅 gateway/netctl 缺失才回落，netctl 自身导入错误照常抛）
- 验收全过：oxr import OK、scratch 8199 降级证明（/health=200 + 模型转发 200 + available=False + 路径收敛 neko-olmr/net + mihomo 单进程）
- 生产部署：NEKO_NET_DISABLED=1 写入 ~/.config/neko-olmr/gateway.env（仓外，不入库）+ restart；/health=200、models=45、mihomo=1、nekorouter-mihomo active
- deviations 8 条（证据 D1-D8）：egress_ip 用 check_binding；绕开 wait_ready（读上游路径）；双模式 import；缺二进制提示文案引用 nekorouter 路径（外观，不改）；降级验收用 oxr static 替代 bonsai-2b（确定性 200）；nekorouter 目录实测存在但零写入；EnvironmentFile 替代 unit edit；pyright LSP 缺 libada.so.3 以 py_compile+import 替代
- handoff 交接（t10 消费）：生产当前【不启用】网络层；t10 验收后翻开关（删 gateway.env 该行 + restart），需处理 7890/7891/9090 与生产 nekorouter-mihomo 的共存
- 对抗核验（orchestrator 实跑）：f6a17fd 恰 4 文件 685 insertions；test_netctl 7 passed；oxr import OK；/health=200、models=45、mihomo=1、nekorouter-mihomo active；gateway.py diff 仅 import+lifespan 区段

## ledger 2026-11-14 11:05 — task 9 completed (27ffa65)
- gateway_api_net.py 新模块 + gateway.py +187 行纯新增（5 端点路由+异常降级）+ tests/test_api_net.py 258 行；全套 340 passed/4 skipped
- GET /api/net/{status,nodes} → 200 + available:false（R1 裁决分治语义）；POST /api/net/{switch,refresh,ip} → 503 + 可操作中文提示（TestClient 实测 body：`{'ok': False, 'error': '网络层不可用：无法完成该操作。请确认 mihomo 正在运行…'}`）
- 生产 404 定性：运行进程跑 f6a17fd 时代代码（t9 未重启，重启属 t10 计划内）
- **反幻影记录**：worker 首报 commit 5e98c1f 为编造 sha（真实 27ffa65）；首幻影（6b54f96 无文件）后自驱动二次完成。教训：t9 起 sha 一律 orchestrator `git log -1` 实证
- **QA 标准修订（plan-amended）**：测试解释器升级 = `~/.venvs/neko-test/bin/python`（py3.14 基线 + fastapi+uvicorn+httpx+pyyaml+aiohttp；系统 py3.14 缺 fastapi 致 test_api_net 无法 collect，oxr 缺 pytest）。F1 门改用此解释器跑 `pytest tests/ -q`。worker 的 /tmp/opencode/nettest-venv 一次性，勿再依赖

## ledger 2026-11-14 11:20 — task 10 completed (29d94fb, orchestrator 内联)
- t10 子代理（bg_d11b0c44 / ses_e27f5f002ffePhxvq75woyjZiB）**第三次全盘幻影**（零盘写、声称 4 文件交付）→ 收回内联完成（纯配置+文档，编排者域）
- config/net.json：enabled=true（cutover 前生产仍受 gateway.env 降级位门禁）、socks_port=null（7891 弃用裁决）、flclash 源=342551272508887040.yaml（实查最新 mtime 11/14 07:25、164 节点；refresh 脚本 currentProfileId 逻辑同向）、nekorouter URL 无 token 保持原样
- unit：deploy/systemd/nekorouter-mihomo.service 迁入 + ConditionPathExists=!哨兵（condtest 副本实测 ConditionResult=no 跳过成立；生产 unit 状态未动，双开协调留 cutover）
- docs/NET-LAYER.md 5 节（接管/回滚/端口表/订阅源优先级/NEKO_NET_DISABLED 关系）；systemd-analyze verify exit=0（仅系统级 zram ordering 警告，与本 unit 无关）
- 纪律记录：t9/t10 连续子代理幻影 → t11 起视觉类任务改 orchestrator 主导（截图验收必须 look_at 实证，子代理自报截图不可信）

## ledger 2026-11-14 14:52 — task 11 completed (4bdc0ce, subagent visual-engineering)
- webui 三文件 +292 行：rail 第 6 键（globe SVG）+ page-net（降级条/4 磁贴/动作条/6 列节点表）；TITLES.net、键盘 6（plan 原文「键盘 5」已失配——5 被 apis 页占用，amended 为 6，无其它冲突）、refreshNet/netAct、全 var() token 零新色值
- 三视口截图取证（scratch 8199 GATEWAY_PORT，8100 未动）：1440 dark/light + 390 mobile（PIL 复扫：非背景 7.0/7.1/15.9%，底栏最右 x=368/390 不溢出，末项未挤出）
- /api/net 端点 t9 后已可用（scratch 实例 200+available:false 降级态）；生产 8100 重启（加载 t9-t11 代码）留 cutover/F3 前统一做
- math-assets-mirror boulder F1 审查残留：重跑 ses_e27f591c6ffeQi2Vno6BECKKjd 取明确 VERDICT（与该计划收口后 boulder 陈化状态一并清理）

## ledger 2026-11-14 15:30 — task 12/13 completed (48fea1b / da470f3, 双子代理并行)
- t12（48fea1b，5 文件 +1055）：net/subscriptions.py 525 行（唯一功能改动 import 改 net 域 + refresh_subscriptions 热刷编排：priority 取源→解析→临时配置 mihomo -t→PUT /configs?force=true→原子替换/回退，同步 IO 全 to_thread）+ tests 391 行（上游 17 + 8 新增）+ gateway.py +53（lifespan `_subscription_refresher`，interval 读 config/net.json，降级 no-op）。验收：并发 20 请求 0 失败、failure 场景 503+history error+旧配置完好。偏差：LSP 损坏改 py_compile 验证、并发验收函数级探针+降级 scratch。
- t13（da470f3，5 文件 +795）：net/supervisor.py 267 行（退避 3/6/12/30 封顶、net_restarts/net_force_refresh COUNTERS、哨兵判位、连续 3 空探活 force refresh）+ test_net_supervisor 259 行（11）+ test_f3_realpath.py 227 行。F3 真实路径：spawn→kill -9→10s 内 recovered new_pid、net_restarts=1、生产 /ui=200、/api/net 404=已知态。偏差：S6 serve 外层守护未迁（归 cutover）、METRICS 落本模块 COUNTERS（cutover 并网关）、f3-mihomo.log 被 gitignore 挡（证据走 txt）。
- 并行域隔离核验：两 commit 文件面零交叉；合跑 37 passed（subscriptions 17+8 + supervisor 11 + f3 1）。工作树剩：f3/task-12 证据 M（复跑回填）+ task-8 M + ocr legacy。

## ledger 2026-11-14 15:45 — 噪声处置
- math-assets-mirror F1 审查残留重放：审查 session ses_e27f591c6ffeQi2Vno6BECKKjd 已失（子代理 session 不落库，task_id 续接必失败——已知环境事实）；其 boulder 态/计划文件不在本仓（.omo/boulder.json 仅 nekorouter-merge）。该计划 16/16 + F1–F5 全勾且**用户已验收**（强于 verdict）→ 走 boulder 选项 1「确认工作可接受」，不重跑审查。
- t14（modelsync，bg_fc464503 / ses_e271132ecffeq4hYMRxriRqJWF）+ t15（schema 预留，bg_d364f733 / ses_e2710bf40ffeFv0t0q4NgIm6tR）并行运行中，域隔离（tools/registry vs gateway.py/docs）+ git lock 重试指令已发。

## ledger 2026-11-14 15:58 — task 14/15 completed
- t14 `4e1e594`（subagent deep-low 交付成功）：tools/modelsync.py 340 行（三阶匹配 exact→canonical→alias；上游官方 provider 用「其余 provider canonical 前缀众数」反推——google 自身 canonical=None 的坑已修；ENRICH_FIELDS 9 字段白名单；--dry-run 写 modelsync-diff.json、--apply 前 bak-<ts> 幂等）。验收 4/4：enriched=24≥20、sensenova-6.8-flash ctx_source=local 且 ctx 不变、幂等 changes=0、截断假 catalog apply 不删模型 45→45 exit 0。
  - **orchestrator 对抗核验**：git 实证 commit 存在；值变化 215 处**非白名单 0**（脚本 /tmp/regdiff.py，156b99a vs 4e1e594 双 blob 对比）；模型集合/顶层键不变。注意：`gateway/registry.json.bak-20261114-152759` 未跟踪留工作树（check-ignore 报 NOT-IGNORED，暂不入 .gitignore，F1 前清）
- t15 `93ed510`（subagent quick 交付成功）：gateway.py +37（_RESERVED_FIELDS + _validate_reserved_fields + 启动校验环 + ui_registry_edit 400）；tests/test_registry_schema.py 115 行 13 测；docs/REGISTRY-SCHEMA.md 70 行。验收：全量 pytest 390 passed/4 skipped（orchestrator 自跑 neko-test venv 复核）；bogus exposure 子进程 import 报 ValueError（实测）；scratch 8199+8198 双实例对账 `/v1/models` 45=45 且 `[route]` 行完全一致（accounts 不参与路由铁证）；gateway.py diff 路由区零触碰（grep 复核）。
  - 偏差在案：计划锚「24 模型」实测 45（本地系已并入，按现状处理）；notepad 目录 worker 自建（未 commit）
- 勾选 commit 见本条；t16（bg_8b3af6fb/ses_e26feb2b4ffe0iZIHJMk3mW8sw）+ t17（bg_fd711f9b/ses_e26fe3f7affeHuoNcfBIOPabhJ）并行运行中，gateway.py 区段隔离指令已发（t16=/api/net/ip 后新增区段，t17=METRICS 区段）；t18 待两者收口后串行派发

## ledger 2026-11-14 16:04 — math-assets-mirror 真实状态纠正（推翻 156b99a 的「用户已验收」误记）
- 实盘核验（~/.omo/plans/math-assets-mirror.md + ~/Projects/wsprobe/data/math-assets/）：
  - todo 勾选 11/16；**todo 11 = [~] partial**（README/刷新流程「始终可用」未收口）
  - boulder `math-assets-mirror-064d1d37` = **BLOCKED 待用户决策**：todo 11 的子代理（bg_f1e9d12e/ses_e281021c4ffe）幻影交付——commit f73e299 不存在、git 历史无 math-assets 提交；在盘资产（README.md/index/corpus.jsonl/probes_*/lean/pdf/text/manifest.json/fetch.sh/guard.sh/tools/）存在但**未提交**
  - F1–F5 全未开始（被 todo 11 阻塞）
  - 选项（boulder 原文）：「换新子代理」（重派 todo 11 收口）或「你自己来」（orchestrator 直接写 README/STATUS.json/refresh.sh 三产物并提交）
- 处置：按纪律不代用户决策（非用户命令禁止新派子代理）→ 上表用户拍板。在此之前 math-assets-mirror 维持暂停，本仓 boulder 提醒视为该 paused 工作的重放。

## ledger 2026-11-14 16:38 — task 16/17 收口（53b8a42 + 1f87d7b）
- **t16**（53b8a42）：GET /api/net/contract-drift（28 后端真实漂移：google-aistudio d=18 a=64 miss=1 extra=47；`models/` 前缀已归一化防假漂移；坏 base_url 记 error 整体 200；`git diff gateway/registry.json` 空只读铁证；395→402 passed）。
- **t17**（1f87d7b）：/api/ui/metrics 增 usage 键（METRICS entry 内联 tokens_in/out，_usage_rollup 按 {backend,model} 聚合 calls/tokens/errors/p50/p95/last_ts；scratch 8299 3 调 calls==3 tokens_in=387；entries≤1500 语义不变；test_usage_rollup.py 9 测）。
- **共享文件暂存碰撞**（已定性，不做历史手术）：53b8a42 全文件暂存把 t17 在途的 gateway.py 区段裹入同一 commit（git log -S 证实 _usage_rollup 首现于 53b8a42）；t17 的 1f87d7b 只落了 evidence+test。代码态一致且 402 全绿——归属瑕疵记此，后续并行任务改「区段过滤 patch 或串行提交」纪律。
- t18（translate 按需：3 跨方言用例证缺口，无失败 N/A 关）派发中。

## ledger 2026-11-14 16:52 — task 18/19 收口（18/20 [x]）
- **t18 = N/A 关**（3fe52c3）：3 跨方言探针（TestClient+猴补，未打生产）：(a) Anthropic tool_use→OpenAI tool_calls **真缺口**（assistant tool_use 块被 anthropic_to_openai 丢弃、tools 不透传、tool_result 降 text；上游 translate.py 仅文本且**显式拒 tools**→迁它修不了，N/A 不迁；缺口如实记录留独立后续项）；(b) image_url↔image/source 已工作；(c) **简报「无 Gemini 端点」与事实不符**——/v1beta/models/{path} 在 gateway.py:1777，text/inlineData 已工作。402 passed=基线。
- **t19 = docs**（1311607）：README「网络层」（端点表 6/端口表/降级位如实）+「能力溯源」16 行表；AGENTS.md 47–51 行更正；grep 验收 api/net=9/nekorouter=3/AGENTS=1，git diff 仅 README.md，无 token 泄漏、无「已接管」声称；「4 服务」核实仍准确（net 不新增第 5 服务）。
- t20（零回归对比 + regression-report）派发中。

## ledger 2026-11-14 16:30 — task 20 收口（orchestrator 内联，t20 worker 第四次幻影后收回）
- t20 worker（bg_54481d51 / ses_e26e0eaa0ffe9FuiuuYfLGp3ju）零盘写（regression-report.md/after.json/截图均未生成，HEAD 未动）→ 内联完成
- 执行链：重启生产（NEKO_NET_DISABLED=1 保持，nekorouter-mihomo 仍 active）→ tools/baseline.py --out after.json（12 targets）→ 逐项比对 + 双闸门独立重算 + 8317 ss=0 + /v1/models=45
- **豁免修订（plan-amended，最小）**：t20 原文白名单 4 路径 + 新增 4 豁免（/health、/api/tags=非确定性；/v1/models、/v1beta=models.dev 富化传播 context_length 13 模型仅该字段）。根因证据：scratch 8299 + 基线时代 registry 对照实验（45=45 集合、diff 仅 13×context_length）+ /api/tags 自比不稳定实证。t20 行已加注记。
- 双闸门：state_probes sessions 0→0 ⊆ PASS / blacklist 0→0 ⊆ PASS；routing_fingerprints 5/5 HEAD 重算 MATCH
- regression-report.md 落盘（FAIL=0，4 豁免全带根因）；UI 三视口重拍（look_at infra 坏，PIL 代验注明偏差）
- **20/20 实现 todos 全部 [x]，进入 F1–F5 终验波**
