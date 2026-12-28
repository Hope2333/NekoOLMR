---
slug: rust-go-migration
status: drafting
intent: unclear
review_required: true
pending-action: 用户已裁定 D11 静态可分发打包 + D12 Python 逐步退出；Q1–Q2/Q4–Q8 按推荐默认。下一步拆 `.omo/plans/contract-export.md`（P0.1）子计划
approach: 契约冻结 → 语言无关一致性套件 → 增量 strangler 迁移（Rust 数据面 / Go 控制+网络层，默认推荐）→ nekomo（mihomo Go fork 裁剪 + Rust 子集实现）→ 影子对比与单开关切流 → 中后期静态可分发打包（自带全部依赖、开箱即用、无外部共享库/运行时）→ ML 去 Python 化、Python 逐步退出；每子计划 ≤4 任务、逐任务有验收命令。
---

# Draft: rust-go-migration

> 用户指令（2026-12-27，逐字）：
> 「后端分步骤分别迁移到rust和go并进行多平台预留。同时最大程度减少外部依赖，但不允许功能降级。
> 同时建造一个mihomo分支nekomo，分别迁移到rust和go并进行多平台预留，最大程度减少外部依赖，高效轻量但不允许功能降级，且尽可能减少内存占用。
> 超大型任务规划，先制作plan draft。」

超大型任务 → 按 plan-writing 失败模式拆为多个小计划（每个 2–4 任务、产出可独立验收的增量）。本文件是**草稿**，等用户裁定 §Open questions 后细化为 `.omo/plans/*.md` 与 todos。

## Affected user and ideal state

受影响者：
1. **操作者（用户）**：Linux 上 24/7 跑网关（当前 RSS ≈ 248 MiB）与 mihomo（≈ 9.6 MiB）；关心内存、启动速度、稳定与跨平台。
2. **下游调用方（opencode `neko-olmr` provider、multi-tools MCP/CLI、ocr 服务、WebUI 浏览器）**：消费 `/v1/*`、`/api/ui/*`、`/api/net/*`、`/ui/*` 与 SSE 流；必须看到完全一致的行为。
3. **未来维护者 / 跨平台开发者**：在 Linux/macOS/Windows 上能以单一工具链构建与运行。
4. **nekomo 使用者**：NekoOLMR 的 net 层 + 手工客户端用它当本地代理（mixed-port 7890、per-binding listeners、REST 切换）。

| id | 理想态属性 | 理由 |
|---|---|---|
| IS-1 | 线上 HTTP 契约（85 条路由、SSE 帧、错误体、/GP 镜像、registry/state 文件）与现 Python 实现逐字段一致 | 下游零感知迁移 |
| IS-2 | 编译型单二进制运行（Rust/Go），不再依赖 `~/.venvs/oxr` Python 3.12 运行时 | 部署/启动/内存可预测 |
| IS-3 | 外部依赖最小：核心二进制仅必要库；nvidia-smi/compsize/zfs/ffmpeg/git/chromium/curl 等外部命令改为**可选能力探测**，缺失时降级而非崩溃 | 「最大程度减少外部依赖」 |
| IS-4 | 跨平台：Linux/macOS/Windows × amd64/arm64 有构建与 CI；进程启动/信号/服务模板走抽象层 | 「多平台预留」 |
| IS-5 | 内存与延迟不劣化并达标：网关 RSS 目标（待 Q5）≤128 MiB（Go）/≤96 MiB（Rust），P95 首字节不劣于现 Python；nekomo 空闲 RSS ≤6 MiB（Go 裁剪）/≤3 MiB（Rust） | 高效轻量、减少内存占用 |
| IS-6 | 任一时刻可单开关回退 Python（`OLMR_EDGE=python|rust|go`），影子对比无差异才切流 | 迁移可回滚 |
| IS-7 | nekomo 对 NekoOLMR 使用的 mihomo 配置面 100% 行为等价（mixed-port、listeners、select 组、rules MATCH,GLOBAL、dns fake-ip/redir-host、external-controller+secret、config 校验、节点协议集合） | 「不允许功能降级」 |
| IS-8 | 所有一致性由同一套语言无关 conformance 套件证明（Python/Rust/Go 三实现同跑），无绿色不宣称等价 | 可复现验收 |

| id | 差距（今天→理想） | 理由 | 由哪些计划关闭 |
|---|---|---|---|
| GAP-1 | 无任何 Rust/Go 实现；`gateway/gateway.py` 16,518 行 / 85 路由单体 Python | 需要编译型实现 | P1–P2 全部 |
| GAP-2 | 隐含 Linux-only：0 处平台分支；systemd 5 unit、`os.killpg`/`start_new_session`/`preexec_fn`、`/proc/mounts`、`nvidia-smi`、`compsize/zfs`、`ffmpeg`、`git`、`/usr/bin/chromium`、bash 脚本 | 「多平台预留」 | P0.3、P2.4 |
| GAP-3 | 一致性工具仅 Python 内部：`tools/replay_diff.py`（5 类故障 golden）、`tools/check_contract.py`（compile_graph 字段）、pytest 1371 条全 Python | 跨语言验收基础 | P0.1、P0.2 |
| GAP-4 | nekomo 不存在：跑的是上游 `/usr/bin/mihomo`（Mihomo Meta 1.19.33 linux amd64，go1.27.3，tags with_gvisor），无 fork、无裁剪、无 Rust 版 | 需要 fork+裁剪+双语言 | P3 全部 |
| GAP-5 | 依赖现状：Python 侧 fastapi/uvicorn/httpx/PyYAML/aiohttp/pytest（+torch 可选）；nekomo 继承 mihomo 全量依赖与 gvisor 标签 | 「最大程度减少外部依赖」 | P0.3 依赖预算、P3.1/P3.3 |
| GAP-6 | 迁移范围未划界：ML 推理（ocr/pvl/oxr/llama-server，torch/Vulkan 系）与 WebUI 静态资产是否参与 | 防范围爆炸 | scope OUT + Q6 |

## Components (topology ledger)

| id | 组件 | 产出（一句话） | 状态 |
|---|---|---|---|
| C1 | 契约与样例（contracts/） | 语言无关契约文档 + JSON Schema + 从 Python 导出的 golden fixtures（HTTP/SSE/错误/registry/net state/costing/tokenizer） | active（P0.1） |
| C2 | 一致性套件（conformance runner） | 黑盒启动任一实现、回放 fixture、逐字段 diff、故障注入；Python/Rust/Go 同跑 | active（P0.2） |
| C3 | 平台能力层（capabilities） | 外部命令/OS 读取的统一探测+降级；进程启动/信号/service 模板抽象 | active（P0.3） |
| C4 | Rust 网关数据面 | HTTP/SSE 入口、方言翻译、/GP、策略/重试/对冲、限流、成本记账、token 计数 | active（P1，待 Q1） |
| C5 | Go 后端控制/网络层 | registry/UI API/静态服务、net/ 13 模块迁移、进程编排（mihomo/llama 等） | active（P2，待 Q1） |
| C6 | 切流与回滚 | `OLMR_EDGE` 单开关、影子对比、灰度、soak、回滚 | active（P4） |
| C7 | nekomo（Go） | mihomo fork 裁剪（去 gvisor 等未用标签）、依赖最小化、内存下调、多平台构建 | active（P3.1–P3.2） |
| C8 | nekomo（Rust） | NekoOLMR 配置面子集的行为等价实现（入站/出站协议/规则/controller） | active（P3.3–P3.5） |
| C9 | ML 推理服务（ocr/pvl/oxr/llama-server） | 保留 Python/现有二进制，作为外部 sidecar 被调用（HTTP/stdio） | deferred（不迁，Q6） |
| C10 | WebUI 静态资产（webui/） | 不动；由 C4/C5 托管静态目录 | active（scope OUT） |
| C11 | 跨平台发布与 CI 矩阵 | 三平台×两架构构建产物、launchd/windows service 模板、安装/升级脚本 | active（P2.4/P4.2） |

## Open assumptions (announced defaults)

| id | 假设 | 采用默认 | 理由 | 可逆？ |
|---|---|---|---|---|
| A1 | 语言分工 | **分工**：Rust=数据面热路径（C4）；Go=控制面+net/进程编排（C5）；不是两个语言各写完整后端 | `REWRITE-STUDY.md` 结论「Python 天花板是流式并发/GC」；Rust 负责热路径、Go 天然适合 fork mihomo 与进程编排；总成本≈1× 而非 2× | 可，若 Q1 要求双轨再拆 Rust 全量/Go 全量两份计划 |
| A2 | ML 推理不迁 | ocr/pvl/oxr/llama-server 保持现状（Python/独立二进制），网关闭环调用 | torch 系体量大且非热路径；迁了收益低风险高 | 可，后续单独计划 |
| A3 | WebUI 不重写 | webui/ 三文件+ui/ 模块原样被新后端托管 | 已是零构建静态，无语言耦合 | 可 |
| A4 | 迁移方式 | strangler：新实现独立进程，同端口协议；Python 始终可运行作参考 oracle；`OLMR_EDGE` 切流 | 可回滚；REWRITE-STUDY 已建议单开关回退 | 否（核心决策） |
| A5 | 契约冻结先于编码 | 先抽语言无关契约+golden，再写 Rust/Go | 现有 `tools/check_contract.py`、`tools/replay_diff.py` 可扩展 | 否 |
| A6 | 依赖预算 | 核心二进制：Rust 直接依赖 ≤ 20 crate、Go ≤ 3 第三方模块（yaml 等），禁止 CGO；每加一个需 ADR | 「最大程度减少外部依赖」 | 可调 |
| A7 | 平台目标 | Linux amd64/arm64 必选；macOS arm64 必选（amd64 随构建）；Windows amd64 best-effort（打包+CI，运行时尽量） | 用户现机 Linux x86_64；多平台预留 | 可（Q4） |
| A8 | nekomo 形态 | 独立仓 `Hope2333/nekomo`（fork 自 mihomo）；Go=保留 NekoOLMR 配置面全功能并裁剪未用特性/依赖；Rust=同配置面等价实现 | mihomo 是 Go 项目，fork 成本最低；Rust 版从子集起步 | 可（Q2/Q8） |
| A9 | 内存验收线默认 | 网关：Go ≤128 MiB、Rust ≤96 MiB（对照现 248 MiB）；nekomo 空闲：Go ≤6 MiB、Rust ≤3 MiB（对照现 9.6 MiB） | 与现状同量级下降，可测可守 | 可（Q5） |
| A10 | 不保留 Python 运行时 | 迁移完成后生产不跑 Python 网关；仓内保留 Python 仅作 golden 生成器/历史参考与回退开关 | 彻底减少依赖 | 可 |

## Findings (cited - path:lines)

- `gateway/gateway.py` 单文件 16,518 行；`@app.*` 路由共 **85** 条：`/api/ui` 45、`/api/net` 14、`/api/plugins` 4、`/v1/videos` 2、`/v1/messages` 2、`/v1/images` 2、`/v1beta/models` 2、`/v1/responses` 1、`/v1/models` 1、`/v1/completions` 1、`/v1/chat` 1、`/ui/*` 3、其余健康/ollama 兼容路由。
- 代码规模（语言/平台兼容报告）：Python 48,705 行（tests 22,329 / gateway 16,518 / net 4,293 / ocr 2,786 / tools 2,043 / oxr-serving 444 / pvl 202）；JS 16,891；CSS 4,969；HTML 1,434；Bash 122；systemd 100。
- `docs/REWRITE-STUDY.md`（2026-11-17，契约冻结）：§4 契约面=compile_graph 输出字段/`neko.upstream_error`/`neko.local_rate_limit`/`neko.retry_budget_exhausted`/SSE 帧语义/路由键 `(model,sid)`/`/GP` 镜像/config `version`；M0=`tools/check_contract.py`、M1=`tools/replay_diff.py`（5 类故障 golden）已完成；§3 推荐「Rust 边缘数据面」；§2 明确不迁 registry/WebUI/蓝图编译/进程编排/OCR（本轮 Q1 可能扩大）。
- `net/genconfig.py`（mihomo 配置面）：`mixed-port: 7890`、每 binding 一个 `listeners`（mixed，`listen`+`bind-address: 127.0.0.1`）、`proxy-groups`（每 binding 一个 select 组，DIRECT 兜底+全部节点）、`rules: ["MATCH,GLOBAL"]`、`dns`（`enhanced-mode: fake-ip`，不支持时回退 `redir-host`）、`external-controller: 127.0.0.1:9090` + `secret`、`mode: rule`、`validate_config` 调 `mihomo -t`。
- 运行基线（2026-12-27）：网关 PID 3055814 RSS **254,120 KB**（`~/.venvs/oxr/bin/python`）；mihomo PID 553476 RSS **9,864 KB**（`/usr/bin/mihomo -d ~/.local/share/neko-olmr/net/run -f …/run/mihomo.yaml`）；`mihomo -v` = Mihomo Meta 1.19.33 linux amd64 go1.27.3-X:nodwarf5，tags `with_gvisor`。另有 pytest 残留 mihomo 进程（PID 456913，9,052 KB）。
- 外部依赖：`requirements.txt` = fastapi 0.162.7 / uvicorn 0.54.0 / httpx 0.28.1 / PyYAML 6.0.3 / aiohttp 3.14.5 / pytest 9.2.0（torch 仅 OCR）；`.github/workflows/ci.yml` 只跑 ubuntu-latest + py3.12 + bun（pytest + bun test）。
- 平台硬耦合（全文 0 处 `sys.platform`/`os.name` 分支）：systemd user units ×5；POSIX 进程控制 `net/process.py:226,293,300`、`gateway/gateway.py:1917`；`/proc/mounts` `gateway/gateway.py:6929`；`nvidia-smi` `gateway/gateway.py:696,6068`；`compsize/zfs` `gateway/gateway.py:6964,6979`；`ffmpeg` `ocr/multi_tools.py:743,804`；`git` `gateway/gateway.py:7155`；`/usr/bin/chromium` `tools/ui-audit.mjs:21`；`tools/check.sh`、`scripts/smoke.sh` 为 bash。
- 测试基线：pytest 1371 passed / 4 skipped；bun 438 tests；ui-audit 213 检查；`bash tools/check.sh` CHECK OK。
- `gateway/gateway.py` 多语/多模态特性面（迁移不可漏）：`/v1/chat/completions`（SSE + 模态工具注入 + 流式工具循环）、`/v1/messages`（Anthropic 方言含 tools）、`/v1/responses`、`/v1/completions`、`/v1/images/{generations,edits}`、`/v1/videos`、`/GP/` 镜像、`/v1beta`（Gemini）、gzip + ETag/304、`/api/ui/*`（overview/models/media/sessions/metrics/providers/keys/net/teams/investigate/blueprints/analysis/nr/components/wsprobe/settings/storage/about/billing/settlement/model-cost-db/opencode-catalog/…）。

## Decisions (with rationale)

- D1 **契约先行**：先冻结并机器可读化全部对外契约（HTTP 状态/头/体、SSE 帧、错误体、registry.json、net state、`/v1/messages` count_tokens 语义、costing 输出），再由 Rust/Go 实现对齐。理由：现有 `check_contract.py`/`replay_diff.py` 已开这个头，pytest 1371 条是现成语料。
- D2 **同套一致性套件三实现同跑**（Python 参考 / Rust / Go），任何「功能不降级」声明必须有该套件绿。理由：避免「看起来一样」。
- D3 **strangler + 影子对比 + 单开关**（`OLMR_EDGE`），Python 参考实现保留至 100% 一致 + 一周 soak。理由：迁移事故可回滚。
- D4 **平台抽象层 + 能力探测降级**：外部命令（nvidia-smi/compsize/zfs/ffmpeg/git/curl/chromium）全部转「可选能力」：有则用、无则明示降级（字段置 null / 返回 503 语义），不 panic。理由：跨平台 + 外部依赖最小。
- D5 **依赖预算**（Rust 直接依赖 ≤20 crate；Go 第三方 ≤3；禁 CGO；静态/交叉编译；可复现构建）。理由：用户「最大程度减少外部依赖」。
- D6 **nekomo = mihomo fork 双轨**：Go 轨先做（保留 NekoOLMR 配置面全功能 + 裁剪 gvisor/未用特性 + 依赖瘦身 + 内存预算）；Rust 轨实现同配置面等价（入站 mixed/socks/http、订阅中实际出现的全部出站协议、select 组、rules、dns fake-ip/redir-host、external-controller API）。理由：mihomo 本身 Go，fork 风险最低；Rust 轨是「迁移到 rust」诉求。
- D7 **ML 推理服务不迁**（ocr/pvl/oxr/llama-server 保留现状，作为外部 sidecar）。理由：torch/Vulkan 生态体量大、非热路径、迁移收益低。
- D8 **语言分工默认**：Rust = 数据面；Go = 控制面/网络层/进程编排（见 A1，Q1 可推翻为双轨全量）。
- D9 **registry.json 保持唯一事实源**，各语言实现读同一文件并共享 schema 校验测试；写路径同一时刻只有一个属主（迁移期间 Python 写，切流后由 Go 写）。理由：防双写漂移。
- D10 **DeepSeek tokenizer**：`gateway/tokenizers/deepseek_v4/tokenizer.json` 6.37MB 作为数据文件随二进制分发；Rust/Go 侧需等价 BPE/Unigram 计数（验收：与 `gateway/token_count.py` 在样例句集上 0 差异）。
- D11 **交付形态 = 可分发打包的静态软件（用户裁定 2026-12-28）**：最终产物是自带全部依赖、开箱即用的静态可分布包——单二进制或自包含归档（Linux/macOS/Windows × amd64/arm64），**不要求目标机器自备共享库/运行时**（Rust 静态链接 musl/无 glibc 依赖，Go CGO_ENABLED=0），内嵌 webui、tokenizer、schema、model-costs 等资源，一条命令即启（P5 负责打包、安装器/服务模板、干净环境 smoke 验收）。原话：「中后期软件要做成可分发打包的静态软件，不可能要求其他机器都自备带库，且能即开即用」。
- D12 **Python 逐步退出（用户裁定）**：Python 实现只在迁移期充当参考/golden 生成器与回退（`OLMR_EDGE=python`）；P4 soak 通过后删除 Python 运行路径，P5 打包产物不得依赖 Python；golden fixtures 必须在移除前完整入仓（不能依赖运行 Python 再生成）。ML 服务（ocr/pvl/oxr-serving/llama-server 的 Python 壳）在 P6 去 Python 化（改编译型/静态二进制，功能不降级）。原话：「python逐步会退出」。

## Scope IN

1. 迁移规划与实施：NekoOLMR 后端全部对外面（85 路由、SSE、方言、策略/重试/限流、成本、metrics、registry/settings API、net 层、媒体/DL、MCP）/ 或分工范围（Q1）。
2. nekomo：mihomo fork（Go）+ Rust 等价实现（Q2 范围）；裁剪与内存优化；多平台构建。
3. 契约冻结、golden fixtures、一致性套件、影子对比、切流开关、回滚。
4. 跨平台抽象：进程/信号/服务模板/能力探测/构建与 CI 矩阵。
5. 依赖最小化与可复现构建、发布产物与安装文档。

## Scope OUT (Must NOT have)

- 不以迁移为名新增功能、不改 `/v1/*` 与 `/api/ui/*` 对外契约语义（除非用户单独要求）。
- 不重写 WebUI（webui/ 原样）；ML 推理服务（ocr/pvl/oxr-serving/llama-server）不在 P1 数据面迁移范围内，但作为 P6 去 Python 化的对象（D12），不得永久依赖 Python。
- 不引入 CGO/重型运行时（除非开 ADR）；不引入遥测、不引入远程构建依赖。
- Python 参考实现仅保留至 soak 结束（D12：逐步退出，期间作 golden/回退）；P5 静态包中不得出现 Python 依赖。
- 不在一致性套件未绿前切生产流量。

## 分阶段计划骨架（待裁定后展开为子计划）

> 每个子计划将按 plan-writing 写成 `.omo/plans/<slug>.md`（todos 形式：`- [ ] N. <title>` + `Recommended task executor category:`），每子计划 2–4 任务、每条含验证命令。数字为粗估，非承诺。

**P0 契约与工具（2 个子计划，前置）**
- P0.1 `contract-export`：把 §Findings 契约面写成 `docs/CONTRACT.md` + `contracts/*.json` JSON Schema + `contracts/fixtures/`（从 Python 导出：85 路由请求/响应样例、SSE 帧序列、错误体、registry.json、net state 文件、costing 输出、tokenizer 样例、model-cost-db 等）。验收：`tools/check_contract.py` 扩展或新 `tools/export_contract.py` 可重生成；fixtures 与现 pytest 快照一致。
- P0.2 `conformance-harness`：语言无关黑盒 runner（给一个「启动命令 + 端口」，跑 fixtures：状态码/白名单头/JSON 结构/SSE 帧边界/错误体），+ 故障注入（429/500/超时/半途断流/慢速首字节，沿用 replay_diff 的 5 类）；先对 Python 自身跑出 baseline；约定 Rust/Go 入口（`cargo run -p olmr-gateway -- --config …` / `olmr-gateway --config …`）。验收：`python tools/conformance.py --impl python` 全绿；故意打破 Python 一处契约 → 红（自检有效）。

**P1 Rust 网关数据面（约 7–9 个子计划）**
- P1.1 `rust-gateway-skeleton`：crate 结构（`rust/`）、读 registry 快照、/health /v1/models、静态文件（/ui）、配置热读版本号；conformance 基础组绿。
- P1.2 `rust-proxy-streaming`：/v1/chat/completions 非流式+SSE 转发、上游连接池、代理四模式（inherit/direct/always/on_error）、connect timeout 10s、gzip/ETag 语义对齐。
- P1.3 `rust-dialects`：/v1/completions、/v1/responses、/v1/messages（含 Anthropic tools 方言、count_tokens）、/v1beta/*（Gemini）、/GP 镜像、上游模型名映射（upstream_model）、错误形状对齐。
- P1.4 `rust-policy-retry`：bluegraph 编译结果消费（`compile_graph` JSON 合约）、`_plan_retry` 八类错误×动作、hedge/adaptive、预算、cooldown/429 不变式（429 永不透传）、限流（rpm/tpm/并发，桶键 (provider,account)）——按 fixtures 验证。
- P1.5 `rust-costing-metrics`：costing.py 移植（tiers/time_tiers/holidays/多币种/快照/by_currency）、token 计数（DeepSeek tokenizer JSON）、METRICS 记录/滚动聚合/window/since-until/bucket 语义、`/api/ui/metrics`、`/api/ui/settlement`、`/api/ui/billing` 等数据面 JSON。
- P1.6 `rust-modalities-tools`：images/videos 端点、模态工具注入（流式循环 `_relay_sse_with_tools`）、/outputs 落盘与静态、media 目录。
- P1.7 `rust-token-sessions`：/v1/messages count_tokens（DeepSeek tokenizer）、会话追踪、黑名单/失败学习（若依赖数据面状态）。
- P1.8 `rust-shadow-cutover`：`OLMR_EDGE` 开关（python/rust）、影子镜像对比（发请求给 Python→重放到 Rust 或双发）、灰度；并入 P4。
- （若 Q1=双轨全量：再追加「Rust 控制面 45 个 /api/ui 路由」子计划。）

**P2 Go 后端控制/网络层（约 6–8 个子计划）**
- P2.1 `go-net-port`：`net/` 13 模块移植（store/linkparser/genconfig/process/ctlclient/ipcheck/nodeguard/subscriptions/supervisor/constants/preflight/log），产出的 yaml 对 Python 版逐字段一致；`net` CLI 或库 API。
- P2.2 `go-process-supervisor`：mihomo/llama-server/oxr 等子进程编排（跨平台进程启动/信号/停止抽象）；systemd 之外 launchd/windows 模板。
- P2.3 `go-registry-api`：registry 读写（同 schema）、`/api/ui/*` 45 路由（若 Q1=Go 控制面）、settings 热更新、静态托管 webui。
- P2.4 `go-platform-ci`：三平台构建矩阵（`go build` GOOS/GOARCH）、能力探测降级（nvidia-smi/compsize/zfs/ffmpeg/git/chromium）、CI 加 darwin/windows job。
- P2.5 `go-ocr-bridge`（若包含）：ocr/multi-tools 调用的 HTTP 客户端与 MCP 兼容层（服务本体不迁）。

**P3 nekomo（约 5–7 个子计划）**
- P3.1 `nekomo-go-fork`：fork mihomo → 独立仓 `Hope2333/nekomo`；锁定基线版本 1.19.33；实测 NekoOLMR 配置面（genconfig 生成的 yaml + 全部订阅节点协议类型清单）；裁剪未用特性/构建标签（gvisor 等）；`nekomo -t` 校验入口兼容。
- P3.2 `nekomo-go-lean`：依赖瘦身+编译参数+内存基线（空闲 RSS、100/1000 并发下内存/吞吐）；多平台产物（linux/darwin/windows × amd64/arm64）；配置兼容测试（同 yaml）。
- P3.3 `nekomo-rust-core`：Rust 实现：YAML 配置解析、mixed/socks5/http 入站、出站协议集合（以 P3.1 清单为准）、select 组、rules、DNS fake-ip/redir-host、external-controller REST（select/get），`-t` 校验、多平台构建。
- P3.4 `nekomo-parity`：同一组 yaml + 同一批节点（本地 mock 上游）跑 Go/Rust 对比：配置校验、代理连通、REST 切换、故障回退；内存/CPU 基准；验收目标见 A9。
- P3.5 `nekomo-packaging-docs`：安装/替换 `/usr/bin/mihomo` 的切换开关、回滚、发布产物。

**P4 切流与收尾（2 个子计划）**
- P4.1 `shadow-soak-cutover`：生产影子对比 ≥7 天（响应差异=0、错误率、延迟、RSS），灰度 10%→100%，`OLMR_EDGE` 单开关回退演练。
- P4.2 `release-crossplatform`：三平台产物/安装脚本/文档（DEVELOPING/ARCHITECTURE/REWRITE-STUDY 更新）、CI matrix 全绿、Python 退出清理（D12）。

**P5 静态分发打包（2–3 个子计划，中后期；D11）**
- P5.1 `static-packaging`：定义产物形态（单二进制/自包含归档，Linux/macOS/Windows × amd64/arm64）；静态链接（Rust musl/无 glibc、Go CGO_ENABLED=0）；内嵌资源（webui、tokenizer、schema、model-costs、服务模板）并校验无动态库依赖（ldd 无 dynamic）、无外部运行时需求。
- P5.2 `installer-service`：安装/升级/回滚命令 + systemd/launchd/Windows service 模板；一条命令启动与自检。
- P5.3 `offline-smoke`：干净环境（无 Python、无 venv、无共享库）CI 冒烟 + conformance，证明即开即用。

**P6 ML 去 Python 化（后期，D12 硬前提）**
- P6.1 `ml-python-inventory`：盘点 ocr/pvl/oxr-serving/llama-server 的 Python 用量与依赖（哪些只是 Python HTTP 壳、哪些是模型推理本体）。
- P6.2 `oxr-serving-port`：oxr-serving 轻壳改 Rust/Go（调用 llama-server 二进制）；等价验收。
- P6.3 `ocr-pvl-depython`：PaddleOCR-VL / OXR docparse 去 Python 化路线（ORT/ONNX/candle 或静态打包运行时），功能等价验收。
- P6.4 `python-retire`：删除 Python 运行路径与 venv 依赖；打包产物零 Python 验收。

### 第一份子计划示例（P0.1 `contract-export`，2–4 任务）
- T1：列契约面清单 → `docs/CONTRACT.md`（85 路由 × 方法/入参/出参/错误；SSE 帧语法；错误体三个 type；registry.json schema 等）。验证：清单与 `grep @app.` 数一致（85），评审勾完。
- T2：`contracts/schemas/*.json`（parse 自 registry.json、net state、costing 输出、analysis/metrics/settlement/billing JSON）。验证：`python -c json.load` + 样例校验。
- T3：`tools/export_contract.py` 生成 `contracts/fixtures/`（从 Python 现实现/现有测试快照导出）。验证：重跑幂等、`pytest tests/test_export_contract.py` 绿。
- T4：把导出的 fixtures 接入 P0.2 runner（`--impl python` 基线）。验证：`python tools/conformance.py --impl python` 全绿且改坏契约变红。

## Acceptance（总体验收口径，待细化）

1. conformance 套件：Python/Rust/Go 三实现同一套 fixtures 全绿；故障注入 5 类全一致；85 路由覆盖清单逐条打勾。
2. 性能/内存：基线对比（同一机同一模型桩）：P95 首字节不劣于 Python ±5%（或目标值）、RSS：Go ≤128 MiB / Rust ≤96 MiB（网关）；nekomo 空闲 Go ≤6 MiB / Rust ≤3 MiB；1000 并发健康。
3. 多平台：`cargo build`/`go build` 交叉编译成功；CI 至少 linux+macos 跑通 conformance；windows 构建产物存在。
4. 依赖：`cargo tree --depth 1 | wc` ≤20 直接依赖；`go list -m all` 第三方 ≤3；无 CGO；依赖 ADR 记录。
5. 切流：影子对比差异 0 + soak 7 天 + 回退演练（`OLMR_EDGE=python` 一键回滚）通过。

## Open questions（需用户裁定）

- **Q1 语言分工**：按推荐 A1「Rust 数据面 + Go 控制/网络层」？还是「Rust 与 Go 各自完整重写全部后端」（双轨全量，约 2× 工作量）？
- **Q2 nekomo 语言范围**：A8 的「Go fork 保留全量 + Rust 实现 NekoOLMR 配置面子集」可行？还是要求 Rust 也全量 mihomo 特性？
- **Q3 Python 去留**：**已裁定（D12）**——Python 逐步退出：迁移期作 golden/回退，soak 后删除，P5 打包零 Python。
- **Q4 平台优先级**：Linux amd64/arm64 + macOS arm64 必选、Windows best-effort（默认，未修订）；D11 要求静态可分发产物覆盖三平台构建（Windows 构建产物存在）。
- **Q5 内存目标**：A9 的默认线（网关 Rust≤96/Go≤128 MiB；nekomo Rust≤3/Go≤6 MiB）接受吗？（默认未改）
- **Q6 ML 服务**：**已裁定（D12）**——不能永久保留 Python；P1 不迁，P6 做去 Python 化（静态二进制/端口化），功能不降级。
- **Q7 节奏**：先 Rust 数据面（P1）再做 Go 控制/net（P2）与 nekomo（P3）的串行（默认），还是 Rust 与 Go 两轨并行？
- **Q8 仓库形态**：Rust/Go 放本仓子目录（`rust/`、`go/`）+ nekomo 独立仓 `Hope2333/nekomo`（默认）？

## Approval gate

status: drafting — 等待用户对 Q1–Q8 裁定（或一句话「按推荐默认」）后：
1. 更新本台账 `Decisions/Open assumptions`（把裁定写成 D-n/A-n）；
2. 创建 `.omo/plans/contract-export.md`（P0.1）作为首个子计划，写入 todos 与 waves；
3. 逐个推进子计划（每子计划独立验收、独立提交），不一次性把全部子计划塞进一个 plan。

## Risks

- 双轨（若 Q1/Q2 选双轨）工作量翻倍；先做 P0（契约+harness）是任何选项的共同前置。
- Rust 生态 tokenizer（HF tokenizers crate 依赖多）与 YAML/serde 依赖体积：需 ADR 评估，必要时自研最小 BPE/Unigram。
- 85 路由中 `/api/ui` 45 个是控制面（含蓝图层、providers 管理、settings 热更）——若 Go 控制面接管写路径，必须保证单写者（D9）。
- mihomo 全量协议支持面很大（gvisor/TUN/rule-providers 等）；必须先做 P3.1 的真实配置面+节点协议清单，再裁定 Rust 实现边界，避免「不降级」变成无限范围。
- 跨平台：systemd/launchd/Windows service 与 `/proc`/`nvidia-smi` 等硬编码需系统性替换；Windows 运行时行为差异（路径/信号/权限）风险最高。
- 迁移期间用户日常功能演进（如新端点/新设置）会同时触碰契约：需在 P0.2 建立契约快照更新流程（新契约必先入 fixtures）。

## 后续工作（非本计划）

- 时段分价设定入口（成本系统）：见并行任务 t991（模型抽屉时段分价编辑器 + 设置提示）+ 后端 `_validate_cost_cfg`（工作树未提交，待与 t991 一起提交）。
