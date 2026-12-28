# contracts/conformance — 语言无关黑盒一致性套件（P0.2）

用途：对**任一实现**（Python 现状 / Rust / Go 以后）跑同一套黑盒契约探针，让「功能不降级」可以被一条命令证明。
运行器 `tools/conformance.py` 纯 stdlib（`http.client` / `json` / `argparse` / `importlib.util`），不引入第三方依赖；
schema 校验器直接 importlib 复用 `tools/export_contract.py` 的 `validate()` / `load_schemas()`（单源，不复制）。

## 用法（T1：`--base` 模式）

```bash
# 对已跑实例跑全部探针（退出码 0=全过 / 1=有失败 / 2=用法或清单错误）
python3 tools/conformance.py --base http://127.0.0.1:8100 --json-out /tmp/conf-base.json

# 只跑指定探针（逗号分隔）
python3 tools/conformance.py --base http://127.0.0.1:8100 --only health,v1_models

# 每探针超时秒（默认 10）
python3 tools/conformance.py --base http://127.0.0.1:8100 --timeout 10
```

控制台每探针一行 `PASS id` / `FAIL id (原因...)`，末尾 `SUMMARY total=N passed=N failed=N`。
`--json-out` 报告结构：
`{impl, base, started_at, probes:[{id, method, path, ok, status, checks:[{name, ok, detail}]}], summary:{total, passed, failed}}`。

`--impl python` / `--cmd TEMPLATE`（隔离沙盒启动实现）在 Todo 2 实装，本版传了会直接报错退出 2。

## 探针清单格式（`probes.json`）

顶层 `{"version": 1, "probes": [...]}`，`id` 必须唯一。

| 字段 | 含义 |
|---|---|
| `id` | 探针唯一标识（`--only` 用） |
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
| `expect.etag` / `expect.gzip` / `expect.sse` | 头语义 / 压缩 / SSE 帧边界（Todo 2 实装；本版清单里出现会报清单错误退出 2） |

除含 `sse`/`gzip` 的探针外，响应体必须能按 UTF-8 解析为 JSON（隐含 `json` 检查）。
每个检查点记入 `checks[]`：`status` / `json` / `schema:<name>` / `schema_items:<path>:<name>` / `keys` / `fields` / `object`。

约定：探针只断言**稳定契约**（状态码、schema、键名、固定字段值），不断言运行态数字（calls/uptime/金额等）。

## 如何加探针

1. 用活体实测确认字段名与状态码（如 `curl http://127.0.0.1:8100/...`），不要凭猜测写断言。
2. 在 `probes.json` 的 `probes` 数组追加一项，`id` 不得重复；需要 schema 时复用 `contracts/schemas/` 现有文件（新增 schema 另开任务）。
3. 跑 `python3 tools/conformance.py --base http://127.0.0.1:8100 --only <新id>` 验证。

## 实现入口约定（Todo 2 实装）

被运行器启动的实现必须遵守：读环境变量 `GATEWAY_PORT` / `GATEWAY_REGISTRY`（Python 已支持），
或由 `--cmd` 模板占位 `{registry}` / `{port}` / `{home}` 注入。示例：

- Rust：`--cmd "cargo run -p olmr-gateway -- --config {registry} --port {port}"`
- Go：`--cmd "olmr-gateway --config {registry} --port {port}"`
