# NekoOLMR 全软件深度反刍（只读审计 → 改进清单）

> **审计基线**：`git HEAD = fa39976`，`gateway/gateway.py` 工作区版本 8810 行（审计期间该文件被并发修改：`git diff --stat` 显示 +129/−69，改动集中在 `_extract_usage`/`_record_call`/`_post_json_with_retry`/`_relay_sse`，另有新增 `tests/test_token_accounting.py`）。**行号以下文为准（对应 8810 行版本）；若漂移，按符号名 grep 即可。**

**总体判断**：这个仓的「防御性工程」明显超出同类本地网关水平——registry 原子写+版本契约+回滚、不变量 #6（429/5xx 永不透传）、11 轮 deep-audit 回归、`ui-audit.mjs` 三主题三视口门禁，都是真本事。但**三条主矛盾**同时存在：① 安全边界是"绑定 loopback + 零鉴权"，而 UI 写接口已能读任意本地文件并把内容当 Bearer 发往任意主机；② 性能热点上"池化/缓存"做了一半（`_pool_client` 只服务非流式），UI 每 4s 轮询会触发 3 次新建连接 + 4000 行全量聚合；③ 主文件 8810 行 / 76 路由 / 84 处宽泛 `except` 已把可观测性压到 45 处 `print`、0 处 `logging`。结论：**先补 P0 三个洞（鉴权/Host、key_path、事件循环阻塞），再做 P1 池化与拆分**；`costing.py` 已写好且有单测，只差接线，性价比最高。

## 性能

| 项 | 位置(文件:行) | 是什么问题/机会 | 收益 | 成本 | 优先级 |
|---|---|---|---|---|---|
| 流式请求每条新建连接 | `gateway/gateway.py:2398`（`_upstream_open_stream` 内 `httpx.AsyncClient(...)`）；池化函数 `_pool_client` 已存在 `gateway/gateway.py:2365`，却只被非流式 `_upstream_post` 用（`gateway/gateway.py:2389`） | 流式是 chat 热路径，每请求一次 TCP/TLS 握手 + FD 抖动 | 首字延迟与 FD 数下降，改动 ~10 行 | 低 | P1 |
| metrics 整包同步写盘在事件循环内 | `gateway/gateway.py:1173`（`_metrics_flush`，由 `_record_call` 在 `gateway/gateway.py:1481` 调用），30s 节流 `gateway/gateway.py:988`，上限 4000 行 `gateway/gateway.py:936` | 峰值时在事件循环里 `json.dump`+`os.replace` 全量 4000 行 | 消除请求抖动尖刺 | 低（`asyncio.to_thread`） | P1 |
| overview 重复采集 + 全量聚合 | `gateway/gateway.py:5560`（`ui_overview`）：`5561` gather 里取一次 GPU，`5571` 再取一次；`5608` 每请求 `_metrics_agg(86400)`（定义 `gateway/gateway.py:5919`）扫 4000 行；前端每 4s 轮询 `webui/ui/bind.js:544` | 一次 overview = 2×GPU + 3 次探活 + 4000 行扫描 | 服务端 CPU 与请求耗时显著下降 | 中（缓存/合并采集） | P1 |
| 探活每目标新建 client | `gateway/gateway.py:5238-5242`（`_probe_all` 内 `httpx.AsyncClient(timeout=httpx.Timeout(1.2, connect=0.6))`） | 每 4s × 3 目标 = 持续握手 | 低 | 低 | P2 |
| `_est_tokens` 重复全量遍历 | `gateway/gateway.py:3214` 定义，被 `3239`/`3254`/`3265` 同一请求算 2–3 次（`4761` 亦用） | 长 messages 上纯 CPU 浪费 | 低 | 极低（算一次） | P2 |
| 启动轮询每轮新建 client | `gateway/gateway.py:1527`（`ensure`）内 `for _ in range(360)`（`1630`），每轮 `httpx.AsyncClient(timeout=2.0)`（`1636`） | 后端冷启动窗口内最多 360 次连接建立 | 低 | 低 | P2 |
| `/ui` 每次读盘+正则 | `gateway/gateway.py:5412`（`_ui_entry_html` 每次 `open(index.html)` + mtime 戳替换） | 高频刷新页面时无谓 IO | 低 | 低 | P2 |
| 全请求过中间件 | `gateway/gateway.py:5430-5431`（`_ui_no_cache` 对**所有**请求 `await call_next`，只对 `/ui*` 加头） | 非 UI 热路径也付一层中间件开销 | 低 | 低 | P2 |

## 可靠性

| 项 | 位置(文件:行) | 是什么问题/机会 | 收益 | 成本 | 优先级 |
|---|---|---|---|---|---|
| 同步等待阻塞事件循环 10s | `gateway/gateway.py:6258`（`ui_action`(`6240`) 的 stop 分支 `proc.wait(timeout=10)`）；同文件 `gateway/gateway.py:1657` 已有正确写法 `asyncio.wait_for(asyncio.to_thread(backend.proc.wait, 10), timeout=11)` | 停后端期间整个网关卡死，在途流式请求全停 | 高（可用性） | 极低 | P0 |
| registry 写盘无 fsync | `gateway/registry.py:387-388`（`tmp.write_text` → `tmp.replace`；已读 `save()` 全文，无 `os.fsync`） | 原子性有、持久性弱，掉电可能丢最后一次写 | 中 | 低 | P2 |
| telemetry 缓冲不落盘 | `gateway/telemetry.py:57-68`（`append` 只 `_fh.write`）；内存队列上限 `gateway/gateway.py:1477`（5000 行） | 崩溃丢最近一批遥测 | 中 | 低（定期 flush） | P2 |
| webhook 任务无背压 | `gateway/gateway.py:2028`（`_WEBHOOK_TASKS: set = set()`）、`2041`/`2044`（只 add + done 时 discard） | 事件风暴时任务无限堆积 | 中 | 低 | P2 |
| 写接口同步写盘 | `gateway/gateway.py:6315`（`_registry_save` 定义），26 处调用中多为 async 路由，如 `gateway/gateway.py:6935`（`ui_keys_op` 结尾） | 每次改配置在事件循环里做备份+全量 JSON 序列化 | 中 | 低（to_thread） | P2 |
| 宽泛异常捕获 | `gateway/gateway.py` 共 84 处 `except Exception:`（例 `239`、`580`、`1010`、`1051`） | 掩盖故障、失败无分类 | 中 | 中（逐处分级） | P2 |

## 安全

| 项 | 位置(文件:行) | 是什么问题/机会 | 收益 | 成本 | 优先级 |
|---|---|---|---|---|---|
| 零入站鉴权 | `gateway/gateway.py:57`（`HOST` 默认 `127.0.0.1`）；全仓无鉴权中间件；76 个路由含写接口 | 唯一防线是 loopback；本机任意进程可改 registry/key/provider | 高 | 中（1 依赖+中间件） | P0 |
| 任意路径当 key 读取并外发 | `gateway/gateway.py:6879`（`ui_keys_op`）接受 body `key_path`；`gateway/gateway.py:67-87`（`_load_api_keys` 直接 `open(expand(part))`）；内容作为 Bearer 发往 body 控制的 `base_url`（`gateway/gateway.py:6899-6900`） | 本地任意文件读取 + 出网外带（读 `~/.secrets/*` 即拿全量密钥） | 高 | 低（白名单前缀 + 校验） | P0 |
| 无 Host 头校验 | 全仓 grep `TrustedHost`/`headers.get("host")` 零命中 | DNS rebinding 可绕过 loopback 绑定直接打 UI 写接口 | 高 | 低 | P0 |
| SSRF 仅 6 主机黑名单 | `gateway/gateway.py:2031-2039`（`_url_allowed`），名单 `gateway/gateway.py:2024`；用于 webhook `2041` 与探活 | 任意内网 IP/端口可达（注释自承"内网中转放行"） | 中 | 低（私网段拒绝 + 显式 allow） | P1 |
| 前端插值未统一转义 | 27 处 `innerHTML` 模板插值；`esc()` 极少的页：`webui/ui/pages/metrics.js:99`、`webui/ui/pages/investigate.js:49`、`webui/ui/pages/analysis.js:29` | 上游模型名/错误文本回显可能注入 | 中 | 低（逐处核验） | P1（待验证） |
| 无 CORS/Origin 策略 | 全仓无 `CORSMiddleware` | 现在靠 JSON preflight 挡跨站写，一旦加 CORS 就敞开 | 低 | 低 | P2 |

## 架构

| 项 | 位置(文件:行) | 是什么问题/机会 | 收益 | 成本 | 优先级 |
|---|---|---|---|---|---|
| 单文件 8810 行 / 76 路由 | `gateway/gateway.py`（`gateway/` 包合计 ~13k 行） | 改动半径大、评审不可读、import 期副作用多（`gateway/gateway.py:117-157` 循环导入保护段） | 高 | 高（拆 APIRouter） | P1 |
| 重试循环两份实现 | `gateway/gateway.py:2885`（非流式 `_post_json_with_retry`）与 `gateway/gateway.py:3448`（`_open_stream_with_retry`） | 两份 ~500 行的 route/ensure/桶/重试/failover 逻辑重复，改一处漏一处 | 高 | 中（抽 attempt 生成器） | P1 |
| `state.py` 已抽但主文件未拆 | `gateway/state.py:1-59`（`GatewayState` + `registry_write_lock`）；gateway.py 顶部别名绑定（如 `gateway/gateway.py:939` `METRICS_ROLLUP_KEEP_S` 紧邻的 `METRICS_ROLLUP`） | 为拆分准备好的地基只用了小部分 | 中 | 中 | P1 |
| costing 写好未接线 | `gateway/costing.py`（`git status` 未跟踪 `??`），单测 `tests/test_costing.py:5`；网关零引用；UI 只有价目编辑 `webui/ui/pages/models.js:209` | "理论费用 vs 实际花费"空转，成本视图缺失（注意：token 账目正被并发改造，接线需对齐 `tests/test_token_accounting.py`） | 高（用户可见） | 低（接线+一个视图） | P1 |
| 各处各自 new client | `gateway/gateway.py:4262`、`5371`、`6862`、`6899`、`8553` | 与 `_pool_client`(2365) 重复，抽象未被采用 | 中 | 低 | P2 |
| 兼容壳残留 | `webui/app.js` 仅 2 行（`export * from "./ui/core.js"`） | 双入口易误导 | 低 | 极低 | P2 |

## 可观测性

| 项 | 位置(文件:行) | 是什么问题/机会 | 收益 | 成本 | 优先级 |
|---|---|---|---|---|---|
| 45 处 print、0 处 logging | `gateway/gateway.py`（如 `551`、`605`、`782`、`898-915`）；对比 `gateway/registry.py:35` 正常用 `logging` | 无级别/格式，`log_level="warning"` 下 print 仍刷屏 | 高 | 低（机械替换） | P1 |
| 无请求 ID / 追踪 | 全仓 grep `trace_id`/`request_id`/`X-Request-Id` 零命中 | 一次失败无法串起 route→upstream→记录 | 高 | 中 | P1 |
| 成本不可见 | 见架构节 `gateway/costing.py`；`_record_call`(`gateway/gateway.py:1456`) 已存 usage 但不折算金额 | 用户看不到"花了多少" | 高 | 低 | P1 |
| 长周期只有 24h | `gateway/gateway.py:939`（`METRICS_ROLLUP_KEEP_S = 25*3600`）、`936`（4000 行上限） | 周/月趋势无数据 | 中 | 中 | P2 |
| 结构化调用记录（好） | `gateway/gateway.py:1456`（`_record_call` 记 backend/ms/status/tokens_*） | 保持 | — | — | — |
| 遥测分块轮转（好） | `gateway/telemetry.py:29-68`（`BlockStore` 固定块 + 字节上限 + 保留期） | 保持 | — | — | — |

## 前端 UX

| 项 | 位置(文件:行) | 是什么问题/机会 | 收益 | 成本 | 优先级 |
|---|---|---|---|---|---|
| 固定 4s/6s 轮询 | `webui/ui/bind.js:544-545`（overview 4s、metrics 6s） | 无退避、无 SSE；后端被拖（见性能节） | 高 | 中 | P1 |
| 自定义控件不可键盘激活 | `webui/ui/pages/providers.js:147`（`role="button" tabindex="0"`），但全仓 0 处 Enter/Space 处理器（grep 已核） | WCAG 2.1.1 不达标，键盘用户点不动分组折叠 | 中 | 低 | P1 |
| tabindex 仅 3 处 | `webui/index.html:798`、`webui/ui/pages/providers.js:147`、`webui/ui/core.js:117`（focus 选择器） | 大量可交互 div 不在 tab 序 | 中 | 中 | P1 |
| 无按页 UI 测试 | `tests/ui/` 10 个 bun 测试全在框架/皮肤/主题/shell 层，0 个按页（16 页） | 页面逻辑回归裸奔 | 中 | 中 | P2 |
| 骨架/溢出已有门禁（好） | `tools/ui-audit.mjs`（13 页 × 3 主题 × 3 视口，exit 0/1） | 保持 | — | — | — |
| 可访问性基数尚可（好） | `webui/index.html` 117 处 `aria-*`；`webui/app.css` 40 处 `@media` | 保持 | — | — | — |

## 测试

| 项 | 位置(文件:行) | 是什么问题/机会 | 收益 | 成本 | 优先级 |
|---|---|---|---|---|---|
| 无 CI | 无 `.github/`（已核）；95 个 pytest 文件 / 10 个 bun / 117 项 audit 全靠手动 | 回归靠自觉，等于没有 | 高 | 低 | P1 |
| 薄覆盖模块 | 按测试文件名命中统计：`gateway/telemetry.py` 1、`gateway/bluegraph.py` 2、`gateway/config_api.py` 2、`gateway/gp_scope.py` 2、`gateway/plugins.py` 2、`gateway/seams.py` 2 | 改动这些模块缺护栏 | 中 | 中 | P2 |
| 11 轮 deep-audit 回归（好） | `tests/test_deep_audit_round2.py` … `round12.py` + `tests/test_deep_audit_regressions.py` | 保持，最值钱的资产 | — | — | — |
| 性能测试存在但无门禁 | `tests/test_gateway_perf.py` | 有基准没阈值告警 | 中 | 低 | P2 |
| 契约校验工具（好） | `tools/check_contract.py`、`tests/test_registry_schema.py` | 保持 | — | — | — |

## 工程卫生

| 项 | 位置(文件:行) | 是什么问题/机会 | 收益 | 成本 | 优先级 |
|---|---|---|---|---|---|
| 依赖未声明 | 根目录无 `requirements.txt`/`pyproject.toml`/`setup.cfg`（已核）；依赖藏在 `deploy/systemd/oxr-model.service:18`（`ExecStart=%h/.venvs/oxr/bin/python`）与 `deploy/neko-olmr/gateway.env` | 新机器无法复现环境 | 高 | 低 | P1 |
| `costing.py` 未入库 | `git status` 显示 `?? gateway/costing.py`（`tests/test_costing.py` 同样未跟踪） | 已写好的资产有丢失风险 | 高 | 极低 | P1 |
| 无 Makefile/任务入口 | `scripts/` 只有 `smoke.sh` | 常用命令靠记 | 中 | 低 | P2 |
| 零 TODO/FIXME（好） | `gateway/`+`ocr/`+`tools/` grep 零命中 | 无腐化标记 | — | — | — |
| 文档齐全（好） | `docs/` 16 篇（ARCHITECTURE / DESIGN-* / NET-LAYER / REGISTRY-SCHEMA / TOKENS …） | 保持 | — | — | — |

## Top 8（按 收益/成本 排序）

1. **`proc.wait` 移出事件循环** — `gateway/gateway.py:6258`，一行级，堵住整站卡死。P0/极低成本。
2. **key_path 白名单 + base_url 校验** — `gateway/gateway.py:6879` + `67-87`，堵住"读任意文件当密钥外发"。P0/低成本。
3. **入站鉴权 + Host 校验** — `gateway/gateway.py:57` + 新增中间件，把 loopback 信任换成真凭据。P0/中成本。
4. **流式复用 `_pool_client`** — `gateway/gateway.py:2398`，热路径握手与 FD 归零。P1/低成本。
5. **costing 接线 + 费用视图** — `gateway/costing.py` 已有单测，接进 `_record_call`(`1456`) 与 overview/metrics 页。P1/低成本、用户可见。
6. **metrics_flush 与 overview 采集去重异步化** — `gateway/gateway.py:1173`、`5561/5571/5608`、`5919`，消除轮询放大。P1/中成本。
7. **print → logging + 请求 ID** — `gateway/gateway.py` 45 处 print；补 `trace_id` 串起 route→upstream→记录。P1/中成本。
8. **依赖清单 + CI 门禁** — 加 `requirements.txt`，把 95 pytest / `tools/ui-audit.mjs` / `tools/check_contract.py` 串成一条命令。P1/低成本、长期收益最大。

## 已经做得好的（别回退）

1. **registry 原子写 + 版本契约 + 失败回滚 + 备份剪枝** — `gateway/registry.py:362-402`（tmp+replace、version 递增、json 失败回滚内存、`_prune_backups(keep=10)`），`gateway/registry.py:379` 还拒绝伪装高版本。
2. **不变量 #6：429/5xx 永不透传** — `gateway/gateway.py:2885` 起的 docstring 明示，自撰 `neko.upstream_error`/`neko.local_rate_limit`；`tests/test_correctness_hardening.py` 守着。
3. **传输重试预算 + failover + 对冲池** — `gateway/gateway.py:2215-2216`（3 次 / 20s 墙钟），`tests/test_hedge_pool.py`、`tests/test_transport_retry.py` 覆盖。
4. **退化输出守护** — `gateway/degenerate.py` + `tests/test_degenerate*.py` 三套（blanks/corpus/guard）。
5. **密钥永不回显** — `gateway/gateway.py:6783`（`_keys_view` 只给 path + exists）。
6. **视觉/交互门禁** — `tools/ui-audit.mjs` 13 页 × 3 主题 × 3 视口，检查溢出/骨架残留/console 异常，退出码可进 CI。

## 未验证/待确认

- 前端 27 处 `innerHTML` 插值中哪几处真能注入上游数据：需逐处核（`metrics.js:99` 等疑似安全；`investigate.js` 的 SVG 属性需看来源）。
- `webui/app.js` 兼容壳是否还有外部深链依赖。
- 薄覆盖统计用"测试文件名含模块名"的粗指标，可能低估（如 `tests/test_state.py` 间接覆盖多模块）。
- registry 无 fsync 的实际断电损失窗口：未做掉电测试。
- `gateway/gateway.py` 审计期间被并发修改（+129/−69），本文行号以 8810 行版本为准；复核时以符号名为锚。
