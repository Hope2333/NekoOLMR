# OLMR 重写预研：Go / Rust 的边界、契约与迁移路径

> **契约冻结于 2026-11-17**：§4 五组字段为数据面不可变契约，改动需 ADR（架构决策记录）。
> 冻结字段与 `bluegraph.compile_graph()` 实际输出的逐字段一致性由 `tools/check_contract.py` 离线自省校验
> （报告 `.omo/evidence/quality-design-uplift/contract-fields.json`）。
>
> 状态：预研（不改变现有实现）。目标是把「数据面热路径」从 Python 迁到编译型运行时，
> 控制面（registry/WebUI/蓝图编译）保留在 Python。本文给出可执行的切分与验收口径。

## 1. 为什么要动：当前测量的基线

| 指标 | 现状 | 来源 |
|---|---|---|
| 网关单进程常驻 | 73 MB（重启后）/ 152 MB（运行数小时，峰值 189 MB） | `systemctl --user show llm-gateway -p MemoryCurrent` |
| 控制面 QPS 上限 | `/v1/models` 1.6 ms 均值（单并发） | 10 次 curl 采样 |
| 热路径代码 | `gateway/gateway.py` 约 5700 行 / 51 端点，三套重试循环（已收敛为 `_plan_retry`） | `wc -l`, `grep` |
| 每请求开销 | 配置解析（已加缓存）、httpx 建连（已加连接池）、policy 引擎、SSE 转发 | `_live_cfg` / `_pool_client` |
| 并发模型 | asyncio 单线程；上游长连接 + 流式响应占 FD 与内存 | 代码结构 |

结论：**Python 侧的天花板是流式并发与 GC 抖动，不是功能**。系统内存的大头并不在网关：
`opencode` 三个进程合计约 4.5 GB、`baloo_file` 0.9 GB、`plasmashell` 0.9 GB（同一台机器实测）。
重写只解决数据面，不要指望它把整机内存降下来。

## 2. 划界：什么该迁、什么绝不能迁

| 组件 | 归属 | 理由 |
|---|---|---|
| HTTP 入口 / SSE 转发 / 上游连接池 | **迁移候选（Rust）** | 每请求必经，零业务语义，最适合 `hyper`/`tokio` |
| 策略引擎（8 类错误 × 动作）、重试预算、对冲 | **迁移候选（Rust）** | 纯函数 + 计时器，已由 `policy.py` + `bluegraph.compile_graph` 定义清楚 |
| 限流桶（rpm/tpm/并发） | **迁移候选（Rust）** | 原子计数即可，语义已固定（桶键 `(provider, account)`） |
| 方言翻译（OpenAI ↔ Anthropic ↔ Gemini） | **迁移（第二批）** | 逻辑量大且有 golden 用例，需先做一致性测试 |
| registry 读写 / WebUI / 蓝图编辑器 / 团组评分 | **保留 Python** | 状态机 + 人类交互，性能不敏感 |
| llama-server / mihomo 生命周期、modelsync、OCR 服务 | **保留 Python** | 进程编排与外部副作用，迁了只会增加耦合 |
| 遥测聚合（METRICS/SESSION_SEEN） | **可选第二批** | 目前是内存环形缓冲，迁过去要先定持久化契约 |

## 3. 三种方案与取舍

### A. Rust 边缘数据面（推荐）
客户端只连 Rust（默认 8100 端口，Python 退到内部环回端口）。Rust 负责：鉴权透传、限流、
重试/对冲、SSE 转发、上游连接池；控制面（registry/UI/蓝图编译）仍由 Python 提供，Rust 通过
**只读配置快照**获取编译结果。

- 优点：热路径零解释器开销；`tokio` 天然处理数千并发流；内存可预测。
- 代价：两进程部署；配置同步需要版本号；翻译逻辑若留在 Python 会多一跳（可先用「仅转发」版本）。

### B. Go 单体重写
`net/http` + `httputil.ReverseProxy` 起手快，工具链简单。

- 优点：一个二进制、部署最简、GC 压力可接受。
- 代价：SSE 与「首字节前重试/对冲」要自己写；翻译逻辑与 Python 版重复维护风险最高。

### C. 不迁移，继续优化 Python（当前路线）
已做：配置解析缓存、连接池、`_plan_retry` 单点化、遥测落盘节流。
还能做：`orjson`、`uvloop`、按 provider 预建客户端、`/v1/models` 结果缓存。

- 优点：零风险，收益立竿见影（本轮已把每模型配置深拷贝从每请求降为一次性）。
- 代价：流式并发到数千连接时仍受 GIL/内存碎片影响。

**建议路径**：先把 C 做满（本季度），同时按 A 的契约做 Rust 边缘原型；用同一套 conformance
用例证明两条路径行为一致，再决定切流。

## 4. 契约面（迁移前必须先冻结的东西）

1. **编译结果 JSON**：`bluegraph.compile_graph()` 的输出就是 Rust 的输入结构，禁止两侧各自解释蓝图。
   字段冻结为（= `compile_graph()` 实际输出；可选字段可缺省，出现时键名必须在此表内）：
   `retry{max, ignore_retry_after, no_cooldown, on{rate_limit|server|timeout:[{kind,wait_ms,max,ignore_retry_after,no_cooldown}]}, hedge{n,delay_ms,adaptive,max_parallel}, budget{max_wall_s,max_waves,max_parallel}}`、
   `limits{}`（空对象透传）、`notify{}`（空对象透传）；`ctx_range{min,max}` 属蓝图层字段
   （`gateway._validate_blueprint_spec` 消费，不进 compile 输出），一并冻结。
   注：`hedge` 的输入侧扩展键 `min_delay_ms/max_delay_ms/escalate_after` 由规则编辑器校验后
   在编译期归一为 `delay_ms`+`max_parallel`，**不进**数据面编译结果（M0 与 check_contract.py 一致）。
2. **错误形状**：`neko.upstream_error` / `neko.local_rate_limit` / `neko.retry_budget_exhausted`
   三个 `error.type` 与 `Retry-After` 语义不可变；429 永不透传（不变量 #6）。
3. **流式帧**：SSE 事件切分、`data: [DONE]`、Anthropic `event:` 行、Gemini 增量字段；
   首字节前允许重试/对冲，首字节后只允许转发。
4. **路由键**：`(model, sid)` 亲和、`/GP` 镜像语义、`passthrough` 团队追加规则。
5. **配置版本**：registry 写盘时递增 `version`；数据面只接受 `version >= 本地` 的快照并原子替换。

### 4.6 契约资产（机读索引）

上列冻结面已落为机读资产，位于 `contracts/`，权威说明见 `docs/CONTRACT.md`：

- `contracts/routes.json`：全部 HTTP 路由的机读清单（`count`/`meta`/`routes[]`），由 `tools/route_inventory.py` 从 `gateway/gateway.py` 装饰器清点。
- `contracts/schemas/*.json`：10 份 JSON Schema 载荷契约（字段按真实响应取值），映射见 `contracts/schemas/README.md`。
- `contracts/fixtures/`：离线 golden 响应（16 个 fixture）+ `contracts/fixtures/manifest.json`（sha256 / `schema_count` / `route_count`），由 `tools/export_contract.py` 导出。
- 再生成与校验命令见 `docs/DEVELOPING.md`「契约资产再生成」；`docs/CONTRACT.md` §5/§6 为资产索引与再生成口径。

迁移（§3 方案 A/B）实现侧的数据结构应与上述契约资产一一对应；一致性验证（§5）以 `contracts/fixtures/` 为 golden 基准。

## 5. 一致性验证（迁移的验收方式）

- **回放语料**：从 `METRICS` 与网关访问日志抽取 (请求, 上游响应序列)；回放给两套实现，逐字节比对
  响应头（白名单字段）、状态码、错误体、SSE 分片边界。
- **故障注入**：上游 429/500/超时/半途断流/慢速首字节；断言重试波数、`attempts`、预算耗尽行为一致。
- **差分压测**：同一批并发（如 200 路流式 × 5 分钟）比较 P50/P99 首字节延迟、RSS、FD 峰值；
  数据面迁移的准入线建议为：P99 首字节不劣化、RSS ≤ 现有 50%、零响应差异。
- **回滚**：端口切换 + 环境变量（`OLMR_EDGE=none|rust`）单开关回退，Python 网关始终保留可运行。

## 6. 里程碑（建议）

| 阶段 | 交付 | 验收 |
|---|---|---|
| M0（当前） | C 路线优化 + 契约冻结文档 | ✅ 已完成（2026-11-17）：§4 字段固化 + `tools/check_contract.py` 离线自省 + registry `version` 递增；测试全绿 |
| M1（当前） | 回放语料与差分工具（Python 侧实现） | ✅ 已完成（2026-11-17）：`tools/replay_diff.py` 离线跑 5 类故障（持续 429/500/超时/半途断流/慢速首字节），golden JSON 确定性（字节一致），不切流 |
| M2 | Rust 边缘「纯转发 + 限流 + 重试」原型 | 差分压测通过；不支持翻译（限定 OpenAI 面） |
| M3 | 方言翻译迁移 + `/GP` 镜像 | 端点级一致性全绿 |
| M4 | 灰度切流 10% → 100% | 一周无回退；RSS/FD 指标达标 |

## 7. 明确不做

- 不用重写换取「新功能」；重写期间冻结数据面语义。
- 不迁 registry 写路径与 WebUI：它们是人类交互，迁过去只会带来双写风险。
- 不在没有差分工具之前切换任何生产流量。
