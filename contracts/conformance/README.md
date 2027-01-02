# contracts/conformance — 语言无关黑盒一致性套件（P0.2）

用途：对**任一实现**（Python 现状 / Rust / Go 以后）跑同一套黑盒契约探针，让「功能不降级」可以被一条命令证明。
运行器 `tools/conformance.py` 纯 stdlib（`http.client` / `json` / `argparse` / `importlib.util` / `http.server`），不引入第三方依赖；
schema 校验器直接 importlib 复用 `tools/export_contract.py` 的 `validate()` / `load_schemas()`（单源，不复制）。

## 用法

### `--base` 模式（对已跑实例）

```bash
# 对已跑实例跑只读探针组（退出码 0=全过 / 1=有失败 / 2=用法或清单错误）
python3 tools/conformance.py --base http://127.0.0.1:8100 --json-out /tmp/conf-base.json

# 只跑指定探针（逗号分隔）
python3 tools/conformance.py --base http://127.0.0.1:8100 --only health,v1_models

# 每探针超时秒（默认 10）
python3 tools/conformance.py --base http://127.0.0.1:8100 --timeout 10
```

`--base` 模式自动跳过 `sandbox_only: true` 的探针（`sse_ok` + 5 个故障注入，共 6 条），
并在 `SUMMARY` 末尾追加 `skipped=N`（当前清单 22 条：只读 16 + 沙盒 6）。

### `--impl python` / `--impl rust` / `--cmd TEMPLATE` 模式（隔离沙盒）

```bash
# 沙盒启动内置 Python 网关 + mock 上游，跑全量（只读 + 头语义 + SSE + 故障注入）探针
python3 tools/conformance.py --impl python --json-out /tmp/conf-impl.json

# Rust 实现（P1.3）：需先构建 release 二进制；默认跑全量 22 条
cargo build --release --manifest-path rust/Cargo.toml -p olmr-gateway
python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip,error_unknown_model,error_bad_json,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut,v1beta_models \
  --json-out /tmp/conf-rust.json

# 任意实现：模板占位替换后启动
python3 tools/conformance.py --cmd "cargo run -p olmr-gateway -- --config {registry} --port {port}"
python3 tools/conformance.py --cmd "olmr-gateway --config {registry} --port {port}"
```

- `--impl rust` 启动预构建的 `rust/target/release/olmr-gateway --config <sandbox registry> --port <port>`
  （不触发冷编译）；二进制缺失时报错 `rust 实现未构建：先运行 cargo build --release --manifest-path rust/Cargo.toml -p olmr-gateway` 并退出 2。
- **P1.1 + P1.2 + P1.3 范围**：P1.1 6 条 + P1.2 8 条 + P1.3 1 条（`v1beta_models`）= 15 条全绿
  （`--only health,root,v1_models,etag_304,ui_overview,gzip,error_unknown_model,error_bad_json,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut,v1beta_models`）；
  默认全量 22 条时其余 7 条预期 FAIL（归 P1.5/P2：`ui_metrics`、`ui_analysis`、`ui_billing`、`ui_settlement`、
  `ui_metrics_history`、`ui_storage`、`net_status`）。
- **P1.4 范围**：P1.4 起沙盒 `retry.max=1` 生效，`fault_429`/`fault_500` 的 `attempts` 为 2（探针不断言运行态数字）；
  探针集不变，仍为 15 条全绿（P1.3 加入 `v1beta_models`；策略语义由 Rust 单测/集成测试固化）。

- 端口默认 `8199`（`--port N` 可改；端口被占用时直接报错退出 2）。
- 子进程 `/health` 轮询最长 60s（间隔 0.3s）；启动失败/超时会打印子进程日志末 30 行并退出 2。
- 退出保证：`finally` 中 SIGTERM → 等 5s → SIGKILL，关闭 mock 线程，删除临时目录；`--keep` 保留临时目录用于调试。
- `--cmd` 模板 token 替换：`{python}` → `sys.executable`、`{registry}` → 沙盒 registry 路径、
  `{port}` → 沙盒端口、`{home}` → 沙盒 HOME 目录。

### 沙盒布局与环境变量

临时目录 `neko-conformance-*`（`--keep` 可见）：

```
home/.secrets/conf-key      dummy key（内容 sk-conf-dummy，0600）
registry.json               由 contracts/conformance/registry.json 模板占位替换生成
state/metrics.json          metrics 状态种子（retry_stats 带齐 schema 要求的键）
state/fx.json               汇率快照种子（provider 字符串 + 新鲜 fetched_at）
state/telemetry/            遥测目录
model_costs.json            复制 gateway/model_costs.json；不存在则空对象占位
outputs/                    输出目录
gateway.log                 子进程 stdout/stderr
```

注入 env（其余继承父进程，PATH 等保留）：

| 变量 | 值 |
|---|---|
| `HOME` | `<tmp>/home` |
| `GATEWAY_REGISTRY` | `<tmp>/registry.json` |
| `GATEWAY_PORT` | `<port>`（默认 8199） |
| `GATEWAY_METRICS_STATE` | `<tmp>/state/metrics.json` |
| `GATEWAY_TELEMETRY_DIR` | `<tmp>/state/telemetry` |
| `NEKO_FX_STATE` | `<tmp>/state/fx.json` |
| `NEKO_MODEL_COSTS_PATH` | `<tmp>/model_costs.json` |
| `NEKO_NET_DISABLED` | `1` |
| `NEKO_LOG_LEVEL` | `ERROR` |
| `NEKO_PVL_HEALTH` | `http://127.0.0.1:<port>/health`（见下方说明） |
| `NEKO_UPSTREAM_TIMEOUT` | `2`（秒；压缩 hang 探针） |
| `GATEWAY_OUTPUT_DIR` | `<tmp>/outputs` |

**registry 方案（实测选定）**：沙盒使用 `contracts/conformance/registry.json` 的最小 v2 模板
（占位 `{{MOCK_PORT}}`、`{{KEY_FILE}}`，运行时替换），内含一个 `conf-mock` provider 与 6 个 `conf-*` 模型
（`conf-ok` / `conf-429` / `conf-500` / `conf-hang` / `conf-cut` / `conf-slow`），base_url 指向 mock 上游 `/f/auto`。
选它的原因：最小 v1 registry（无 `providers` 段）会让 `ui_overview` 的 `models[].cfg.kind` / `online[].provider` /
`online[].provider_label` 为 `null` 而失败；最小 v2 + 状态种子后 14 个只读探针全过，无需复制生产 `gateway/registry.json`。

**`NEKO_PVL_HEALTH` 说明**：`ui_overview` 的 schema 要求 `probes.pvl.status` 为 integer；
不可达地址（如 `http://127.0.0.1:1/health`）会得到 `status: null` 导致只读探针失败。
沙盒把它指向网关自身 `/health`（同样完全隔离，不触碰真实 PVL），换取只读组全绿。

## mock 上游（5 类故障注入 + 正常/慢响应）

运行器内 stdlib `ThreadingHTTPServer` 绑 `127.0.0.1:0`（daemon 线程），入口：
`POST /f/<mode>/v1/chat/completions`。`<mode>=auto` 时按请求体 `model` 名推导
（`conf-429` → `429`，其余 `conf-*` 同理，未知 → `ok`）。

| mode | 行为 |
|---|---|
| `ok` | `stream=false`：200 JSON（`choices[0].message.content="ok"`，usage 4 tokens）；`stream=true`：200 `text/event-stream`，1 个 content chunk + 1 个 stop chunk（带 usage）+ `data: [DONE]` |
| `429` | 429 + `Retry-After: 0`，body `{"error":{"message":"rate limit exceeded","type":"rate_limit"}}` |
| `500` | 500，body `{"error":{"message":"boom","type":"server_error"}}` |
| `hang` | 接受请求后 sleep 10s 不写响应（客户端由 `NEKO_UPSTREAM_TIMEOUT` 截断） |
| `cut` | 200 `text/event-stream`，写 1 个 chunk（`delta.content="par"`）后立刻关闭连接（模拟流中断） |
| `slow` | sleep 0.8s 后按 `ok` 回 |

`conf-*` 模型的 retry 策略（模板内）：`retry: {max: 1, on: {rate_limit/server/timeout: [{kind:"retry", wait_ms:0}]}}`
——最多重试 1 次后终止，429/500 穷尽后网关自撰 503 `neko.upstream_error`；hang 走传输层
`ReadTimeout`（不重试）→ 503 `backend_unavailable`。两者均在秒级返回。

## `NEKO_UPSTREAM_TIMEOUT` seam（`gateway/gateway.py`）

`UPSTREAM_TIMEOUT = float(os.environ.get("NEKO_UPSTREAM_TIMEOUT", "1800") or 1800)`：
`_client_for(backend, timeout=None)` / `_with_proxy_fallback(backend, fn, *, timeout=None)`
在 `timeout is None` 时回落该常量（默认仍 1800s，生产行为不变；显式传 timeout 的调用方不受影响）。
沙盒注入 `NEKO_UPSTREAM_TIMEOUT=2`，把 hang 探针从 1800s 压到 2s 量级。

## 输出

控制台每探针一行 `PASS id` / `FAIL id (原因...)`，末尾 `SUMMARY total=N passed=N failed=N[ skipped=N]`。
`--json-out` 报告结构：
`{impl, base, started_at, elapsed_seconds, probes:[{id, method, path, ok, status, checks:[{name, ok, detail}]}], summary:{total, passed, failed, skipped}}`。
`impl` 取值：`base` / `python` / `rust` / `cmd`。

## 探针清单格式（`probes.json`）

顶层 `{"version": 1, "probes": [...]}`，`id` 必须唯一。

| 字段 | 含义 |
|---|---|
| `id` | 探针唯一标识（`--only` 用） |
| `sandbox_only` | 可选 bool。`true` 表示依赖 mock 故障注入，`--base` 模式跳过并计入 `skipped` |
| `method` | HTTP 方法（`GET` / `POST` …） |
| `path` | 请求路径，可带查询串（如 `/api/ui/metrics?window=3600`） |
| `body` | 可选。对象/数组 → 按 JSON 编码并自动加 `Content-Type: application/json`；字符串 → 原样字节发送（用于非 JSON 体探针） |
| `headers` | 可选。附加请求头（对象） |
| `expect.status` | 期望 HTTP 状态码，精确相等 |
| `expect.schema` | 对整个响应体用 `contracts/schemas/<name>.schema.json` 校验（写 schema 名，如 `overview`） |
| `expect.schema_items` | 数组：`[{path, schema}]`。取 body 的 `path`（点分，支持下标）须为数组，每项按该 schema 校验 |
| `expect.keys` | 响应体顶层对象必须含这些键 |
| `expect.fields` | 对象 `{点分路径: 期望值}`，取值类型敏感精确相等（`True` ≠ `1`） |
| `expect.object` | 响应体 `object` 字段精确相等（如 `"list"`） |
| `expect.sse` | SSE 帧边界校验。`true` 等价于 `{}`；对象子键见下表（默认 `min_data_frames=1`）。跳过隐含 `json` 检查 |
| `expect.etag_304` | `true` 时两步头语义：先断言首个响应有 `etag` 头，再带 `If-None-Match: <etag>` 复查同一路径 → 304 且 body 为空 |
| `expect.gzip` | `true` 时：断言响应头 `content-encoding` 含 `gzip`，原始字节用 `gzip` 解压并解析为 JSON（`http.client` 不自动解压）。若同时给 `expect.schema`，对解压后的 JSON 校验 |

### `expect.sse` 子键（T3）

| 子键 | 默认 | 含义 / 检查点 |
|---|---|---|
| `min_data_frames` | `1` | JSON data 帧数 ≥ N → 检查点 `sse.min_data_frames` |
| `require_done` | `false` | 最后一个 data 帧必须为 `[DONE]` → 检查点 `sse.require_done` |
| `require_error_frame` | `false` | 至少一个 JSON 帧顶层含 `error` 字段 → 检查点 `sse.require_error_frame` |
| `allow_error_frames` | `false` | `false` 时出现未预期的 error 帧判失败（`require_error_frame: true` 时不算未预期）→ 检查点 `sse.error_frames` |

SSE 解析口径：原始字节按 `\n\n` 切帧（行尾 `\r\n`/`\r` 归一），取每帧 `data:` 行载荷（多行 `data:` 以 `\n` 连接，`data:` 后可选一个空格）；
非 `[DONE]` 的载荷必须是合法 JSON（检查点 `sse.data_json`）。恒定检查点：
`sse.content_type`（`content-type` 含 `text/event-stream`）、`sse.data_json`、`sse.min_data_frames`、`sse.error_frames`；
按需检查点：`sse.require_done`、`sse.require_error_frame`。

除含 `sse`/`gzip` 的探针外，响应体必须能按 UTF-8 解析为 JSON（隐含 `json` 检查）。
每个检查点记入 `checks[]`：`status` / `json` / `schema:<name>` / `schema_items:<path>:<name>` / `keys` / `fields` / `object` /
`sse.content_type` / `sse.data_json` / `sse.min_data_frames` / `sse.require_done` / `sse.require_error_frame` / `sse.error_frames` /
`etag.header` / `etag.304_status` / `etag.304_empty_body` / `gzip.content_encoding` / `gzip.decompress` / `gzip.json`。

约定：探针只断言**稳定契约**（状态码、schema、键名、固定字段值），不断言运行态数字（calls/uptime/金额等）。

## 故障注入探针（`sandbox_only: true`）

| id | model | 断言 |
|---|---|---|
| `fault_429` | `conf-429` | 503 + `error` schema + `error.type=neko.upstream_error` |
| `fault_500` | `conf-500` | 503 + `error` schema + `error.type=neko.upstream_error` |
| `fault_hang` | `conf-hang` | 503 + `error` schema + `error.type=backend_unavailable`（`NEKO_UPSTREAM_TIMEOUT=2`） |
| `fault_slow` | `conf-slow` | 200 JSON + 顶层含 `choices` |
| `fault_cut` | `conf-cut`（`stream:true`） | 200 + SSE：`min_data_frames≥1` + `require_done` + `require_error_frame`（上游写 1 个 content 帧后干净 EOF → 网关补 `error` 帧（`error.type=upstream_error`）+ `[DONE]`，不得补 `finish_reason:"stop"` 伪装正常完成；由 `tests/test_stream_premature_eof.py` 固化） |
| `sse_ok` | `conf-ok`（`stream:true`） | 200 + SSE：`min_data_frames≥1` + `require_done`（正常流基线） |

## 头语义探针（非 `sandbox_only`）

| id | 断言 |
|---|---|
| `etag_304` | GET `/v1/models` → 200 + `etag` 头；带 `If-None-Match: <etag>` 再 GET → 304 + 空 body |
| `gzip` | GET `/api/ui/overview`（`Accept-Encoding: gzip`）→ 200 + `content-encoding: gzip`；解压后合法 JSON 且通过 `overview` schema |

## 已知限制

- SSE 探针只覆盖 **OpenAI chat 路径**（`POST /v1/chat/completions`）；`/v1/completions`、`/v1/messages`、`/v1beta` 流式由后续子计划扩展。
- `fault_cut` 的切流形态是「干净 EOF」（mock 上游写完 1 个 content 帧后正常关闭连接，httpx 不抛异常）。网关现检测
  「流结束但既无 `finish_reason` 也无 `[DONE]`」并补 `error` 帧（`error.type=upstream_error`）+ `[DONE]`
  （`docs/CONTRACT.md §2`；`tests/test_stream_premature_eof.py`）。
- `etag_304` 仅覆盖 `/v1/models`；`gzip` 仅覆盖 `/api/ui/overview`（>1024 bytes 才压缩）；其余路由的头语义未纳入。
- 沙盒探针依赖 `NEKO_UPSTREAM_TIMEOUT=2` 压缩 `fault_hang`；`--base` 模式不连真实上游。

## 如何加探针

1. 用活体实测确认字段名与状态码（如 `curl http://127.0.0.1:8100/...`），不要凭猜测写断言。
2. 在 `probes.json` 的 `probes` 数组追加一项，`id` 不得重复；需要 schema 时复用 `contracts/schemas/` 现有文件（新增 schema 另开任务）。
3. 只读探针跑 `python3 tools/conformance.py --base http://127.0.0.1:8100 --only <新id>`；
   故障注入探针（带 `sandbox_only: true`）跑 `python3 tools/conformance.py --impl python --only <新id>`。

## 实现入口约定

被运行器启动的实现必须遵守：读环境变量 `GATEWAY_PORT` / `GATEWAY_REGISTRY`（Python 已支持），
或由 `--cmd` 模板占位 `{registry}` / `{port}` / `{home}` / `{python}` 注入。示例：

- Rust：`--impl rust`（预构建 `rust/target/release/olmr-gateway`，传 `--config {registry} --port {port}`），
  或 `--cmd "cargo run -p olmr-gateway -- --config {registry} --port {port}"`
- Go：`--cmd "olmr-gateway --config {registry} --port {port}"`

## 回归测试

运行器本身有快速离线回归（pytest，不起真网关、不访问外网）：

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_conformance.py -q
```

覆盖：`probes.json` 结构/id 唯一/schema 引用存在/未知 expect 键拒绝、`parse_sse` 帧解析单测（多帧、多 data 行、`\r\n` 归一、注释帧、空流、`data:` 后可选空格）、`run_probe` 的 SSE 断言（正常流、缺 DONE、error 帧需/不许、空流）——内起 stdlib `ThreadingHTTPServer` 桩；`--base` 桩检测（`/health` 200 + `/v1/models` 回坏数据 → 运行器 exit 1、报告 `failed` 含 `v1_models`、`passed` 含 `health`）；`--only` 过滤、`--json-out` 报告结构、未知 `--only` id 退出码 2、`--impl rust` 的 CLI 解析（不启动进程）。

`bash tools/check.sh` 的 pytest 步骤包含 `tests/test_conformance.py`（随全量 pytest 一起跑）。每次改 `tools/conformance.py`、`probes.json`、`contracts/conformance/registry.json` 后必须跑上面这条回归。
