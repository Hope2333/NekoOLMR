# conformance-harness — P0.2 语言无关黑盒一致性套件（rust-go-migration 子计划 2）

- **slug**: `conformance-harness`
- **parent**: `.omo/drafts/rust-go-migration.md`（P0.2；决策 D1/D2/D11/D12）
- **intent**: clear
- **review_required**: false
- **status**: plan-written
- **approved**: 2026-12-29（用户回「好」批准推进 P0.2）
- **workspace_root**: `/home/miao/Projects/NekoOLMR`
- **baseline_commit**: `06a5b61`（P0.1 收尾；HEAD 以 `git rev-parse --short HEAD` 为准）

---

## 0. 用户需求（逐字，不可改写）

> 「后端分步骤分别迁移到rust和go并进行多平台预留。同时最大程度减少外部依赖，但不允许功能降级。
> 同时建造一个mihomo分支nekomo，分别迁移到rust和go并进行多平台预留，最大程度减少外部依赖，高效轻量但不允许功能降级，且尽可能减少内存占用。
> 超大型任务规划，先制作plan draft。」
>
> 「决策。中后期软件要做成可分发打包的静态软件，不可能要求其他机器都自备带库，且能即开即用。python逐步会退出」

P0.1 `contract-export` 已产出契约资产（`docs/CONTRACT.md` 89 路由、`contracts/schemas/` 10 schema、`contracts/fixtures/` 16 golden + manifest、`tools/export_contract.py`、`tools/route_inventory.py`）。本子计划 P0.2 建**语言无关的黑盒一致性套件**，让「功能不降级」可以被命令证明：对任一实现（Python 现在 / Rust / Go 以后）以「启动命令或 --base」运行同一套契约探针 + 5 类故障注入，全绿才算通过，故意违约必须判红。

## 1. 目标

`tools/conformance.py` + `contracts/conformance/` + `tests/test_conformance.py` 存在且满足：

1. **黑盒运行器**（纯 stdlib，无第三方依赖）：`--base URL` 连已跑实例，或 `--impl python` / `--cmd "<启动命令>"` 启动隔离沙盒中的实现（临时目录、独立端口、`/health` 等待、退出清理）；产出 JSON 报告（每探针 passed/failed + 各检查点详情）与可读摘要；退出码 0=全绿 / 1=有失败。
2. **声明式探针清单** `contracts/conformance/probes.json`：覆盖只读核心契约面（路由/schema/错误体/头语义/SSE 帧边界）+ 5 类故障注入；字段名全部来自实测/已有 schema。
3. **5 类故障注入**（对齐 `contracts/fixtures/replay_golden.json` 的 5 个样本名）：mock 上游（本地 stdlib HTTP 服务）提供 `ok / 429 / 500 / hang / cut / slow` 六种模式；实现被启动时指向 mock 上游；断言：429/500/timeout 永不原样透传（网关自撰 503 `neko.upstream_error`）、mid-stream cut 产出错误帧 + 终止 `[DONE]`、slow-first-byte 正常 200。
4. **Python 基线全绿**：`~/.venvs/neko-test/bin/python tools/conformance.py --impl python`（或 oxr venv 任一）退出码 0，报告 `failed=0`、`total>0`；连续两次结果一致；结束后无残留监听端口/子进程。
5. **自检有效性**：故意违约的桩实现（返回错误 schema/错误体）被运行器判红（exit 1，报告指明失败探针与检查点）——写入 `tests/test_conformance.py` 自动化。
6. **Rust/Go 入口约定**写进 `contracts/conformance/README.md`：实现遵守环境变量 `GATEWAY_PORT`/`GATEWAY_REGISTRY`（Python 已支持），或用 `--cmd` 模板占位 `{registry}` `{port}` `{home}`；示例：
   - Rust：`--cmd "cargo run -p olmr-gateway -- --config {registry} --port {port}"`
   - Go：`--cmd "olmr-gateway --config {registry} --port {port}"`

## 2. 现状（代码事实，带出处）

- 已存在：`contracts/fixtures/` 16 golden（`manifest.json` 含 files/route_count=89/schema_count=10）；`contracts/schemas/` 10 schema；`tools/export_contract.py:155 validate(schema, value)`、`:162 load_schemas()`（可 importlib 复用为单源校验器）；`tools/route_inventory.py --check`；`tools/replay_diff.py`（5 类故障 golden 的旧离线实现，**非黑盒**）。
- 路由 89 条（`contracts/routes.json`）：`contracts/routes.json` 的 `meta` 含口径（83 method + 1 api_route 展开 6；91 装饰行 = 84 路由 + 7 非路由）。
- 网关启动：`gateway/gateway.py:11587` `__main__` → `uvicorn.run(app, host=_bind_host, port=PORT, log_level="warning")`；`PORT = int(os.environ.get("GATEWAY_PORT","8100"))`（`:89`）；`GATEWAY_REGISTRY` env 覆盖 registry 路径（`:77-80`）；`GATEWAY_BIND_HOST`（`:11591`）；`NEKO_NET_DISABLED=1` 可禁网络层。
- 隔离 env 键清单（`tools/export_contract.py:257-260` GatewayIsolation）：`HOME`、`NEKO_NET_DISABLED`、`GATEWAY_REGISTRY`、`NEKO_MODEL_COSTS_PATH`、`GATEWAY_METRICS_STATE`、`GATEWAY_TELEMETRY_DIR`、`NEKO_FX_STATE`、`NEKO_LOG_LEVEL`、`NEKO_PVL_HEALTH`；另有 `GATEWAY_OUTPUT_DIR`（`:5247`）。
- 上游 HTTP 客户端超时：`gateway/gateway.py:2765 _client_for(backend, timeout: float = 1800.0, …)` / `:2778 _with_proxy_fallback(..., timeout: float = 1800.0)`；chat 路径 `post_json`（`:2407`）与 `open_stream`（`:2437`）调用 `_with_proxy_fallback(backend, _send)` 不传 timeout → **默认 1800s**。→ 故障 `hang`（超时类）黑盒运行需要可配超时（见 T2：加 `NEKO_UPSTREAM_TIMEOUT` 测试 seam，默认仍 1800s 不变）。
- 429/5xx 不变量（`gateway/gateway.py:2010-2011`）：429/5xx 永不原样透传；穷尽后网关自撰 503 `neko.upstream_error`（内部对象见 `contracts/fixtures/replay_golden.json.samples[].error`：`{attempts, class, message, status:503, type:"neko.upstream_error"}`）；本地桶溢出 429 `neko.local_rate_limit`。
- 错误体构造：`error_payload(dialect, message, status)`（`gateway/gateway.py:3511-3523`）；`contracts/fixtures/error_not_found.json` = `{"error":{"code":404,"message":"model not found: no-such-model","type":"invalid_request_error"}}`。
- 响应格式实测：`GET /` → `{"service":"NekoOLMR","ui":"/ui","models":[…],"dialects":…?}`；`GET /v1beta/models` → `{"models":[{"name":"models/…","displayName":…,"inputTokenLimit":…,"outputTokenLimit":…,"supportedGenerationMethods":[…]}]}`；`GET /v1/models` → `{object:"list", data:[model-card…]}`。
- 流式：SSE 帧 `data: <JSON>\n\n`；终止 `data: [DONE]\n\n`；错误帧 `data: {"error":{"message":…,"type":"upstream_error"}}` 后仍发 `[DONE]`（`docs/CONTRACT.md §2`；源码 `gateway/gateway.py:3763/4449/4745/6123` StreamingResponse）。
- 已有测试：`tests/test_contract_export.py` / `test_contract_schemas.py` / `test_route_inventory.py`（19 passed，1.46s）；`tests/test_replay_diff.py`；`bash tools/check.sh` CHECK OK（pytest 1432 passed/4 skipped、bun、ui-audit 213）。
- 测试 venv：`~/.venvs/neko-test/bin/python`（py3.14；无 jsonschema、无 httpx？有 httpx fastapi）。生产 `gateway/registry.json` 有他人未提交改动（`M gateway/registry.json`）——**任何任务不得 `git add`/改写它**。

## 3. 非目标（Must-NOT-Have）

- 不写 Rust/Go 实现；不改 `gateway/gateway.py` 任何默认行为/契约语义（唯一允许的改动：新增 `NEKO_UPSTREAM_TIMEOUT` 环境变量 seam，默认值 1800.0 不变，仅使黑盒 timeout 探针可在秒级运行）。
- 不新增第三方依赖（`requirements.txt`/`pyproject.toml` 不动；runner 只用 stdlib + importlib 复用 `tools/export_contract.py` 的 `validate`）。
- 不改 `contracts/fixtures/`/`contracts/schemas/` 既有 golden（有字段不一致改探针/校验口径，不改 schema 语义）。
- 不在 `tests/` 里放启动真实网关子进程的长耗时测试（`--impl python` 端到端基线作为验收命令/证据，不进 pytest 默认集）。
- 不提交 `gateway/registry.json`、`.omo/` 以外的 scratch；不 push 前先 `git status` 核对。
- 不覆盖其余方言（/v1/messages /v1/responses /v1beta）的流式探针——P0.2 只做 OpenAI chat 路径 SSE 帧基线；其余由 P1.3 子计划扩展。

## 4. Todos

### Wave 1 — 运行器骨架 + 只读探针（`--base` 模式）

- [x] 1. `tools/conformance.py` 骨架 + `contracts/conformance/probes.json`（只读探针组）+ `contracts/conformance/README.md` 初版
  - What to do:
    - `tools/conformance.py`（stdlib only）：CLI `--base URL | --impl python | --cmd TEMPLATE`、`--only id1,id2`、`--json-out PATH`、`--timeout N`；HTTP 用 `http.client`（保留原始字节以测 SSE/gzip，不自动解码）；`load_schema`/`validate` 复用 `tools/export_contract.py`（importlib 按路径加载，不复制校验器）。
    - `contracts/conformance/probes.json` 只读组（格式：`{version, probes:[{id, method, path, body?, headers?, expect:{status, schema?, schema_items?{path,schema}, keys?, fields?{dotted:value}, object?, etag?, sse?{...}, gzip?}}]}`）：
      `health`（GET /health→200）、`root`（GET /→200 keys 含 service/ui/models）、`v1_models`（GET /v1/models→object=list + data[] 每项 model-card schema）、`v1beta_models`（GET /v1beta/models→200 keys 含 models）、`ui_overview`（overview）、`ui_metrics`（GET /api/ui/metrics?window=3600→metrics）、`ui_analysis`（GET /api/ui/analysis?dim=model&window=3600→analysis）、`ui_billing`（billing）、`ui_settlement`（settlement）、`net_status`（GET /api/net/status→net-status）、`ui_metrics_history`（GET /api/ui/metrics/history→200 JSON）、`ui_storage`（GET /api/ui/storage→200 JSON）、`error_unknown_model`（POST /v1/chat/completions body `{"model":"no-such-model-conf","messages":[{"role":"user","content":"hi"}]}` → 404 + error schema）、`error_bad_json`（POST /v1/chat/completions 非 JSON 体 → 400 + error schema）。
      （字段名/值时以实测为准；探针期望只断言稳定契约，不断言运行态数值如 calls/uptime。）
    - 运行器输出：控制台每探针一行 `PASS/FAIL id (checks)` + 汇总；`--json-out` 写 `{impl, base, started_at, probes:[{id, method, path, ok, status, checks:[{name, ok, detail}]}], summary:{total, passed, failed}}`；exit 0/1。
    - README 初版：如何 `--base` 跑现有实例；探针清单字段含义；说明实现须遵守 `GATEWAY_PORT`/`GATEWAY_REGISTRY` 或 `--cmd` 模板占位。
  - Acceptance: `python tools/conformance.py --base http://127.0.0.1:8100 --json-out /tmp/conf-base.json` 退出 0（全部 PASS，total≥12）；`python -c` 断言 probes.json 为合法 JSON、15 条以上、id 唯一、每个 `schema` 引用存在于 `contracts/schemas/`；`--only health,v1_models` 只跑这 2 条。
  - QA: 上述命令 + 临时 HTTP 桩（stdlib server 返回坏 /v1/models，一条命令）→ `--base http://127.0.0.1:<port> --only v1_models` 退出码 1 且报告 failed 含 v1_models（自检有效性初证）。
  - Commit: `feat(conformance): 黑盒契约运行器骨架与只读探针清单`
  - Recommended task executor category: deep-low

### Wave 2 — 沙盒启动 + conformance registry + 5 类故障注入

- [x] 2. 实现启动/清理（`--impl python`、`--cmd <template>`）+ `contracts/conformance/registry.json` + mock 上游 + 5 类故障探针 + `NEKO_UPSTREAM_TIMEOUT` seam
  - What to do:
    - `tools/conformance.py` 加 `Sandbox`：`tempfile.mkdtemp` 建 `home/ state/`；写 dummy key 文件；生成 conformance registry（模板 `contracts/conformance/registry.json` 替换 `{{MOCK_PORT}}`/`{{KEY_FILE}}`）；设 env：`HOME`、`GATEWAY_REGISTRY`、`GATEWAY_PORT`、`GATEWAY_METRICS_STATE`、`GATEWAY_TELEMETRY_DIR`、`NEKO_FX_STATE`、`NEKO_MODEL_COSTS_PATH`（复制 `gateway/model_costs.json` 或留空）、`NEKO_NET_DISABLED=1`、`NEKO_LOG_LEVEL=ERROR`、`NEKO_PVL_HEALTH=http://127.0.0.1:1/health`、`NEKO_UPSTREAM_TIMEOUT=2`；`--impl python` 预设在 `subprocess.Popen([sys.executable, "gateway/gateway.py"], env=…)`；`--cmd` 支持占位 `{python} {registry} {port} {home}`（用 `shlex.split` 后 fill）；轮询 `GET /health` 最多 60s；结束时 SIGTERM→5s→SIGKILL，清理临时目录；打印/记录启动日志到临时文件（失败时输出末 30 行）。
    - `contracts/conformance/registry.json`：最小 registry（`default: "conf-ok"`、`idle_seconds`、`models`: `conf-ok`、`conf-429`、`conf-500`、`conf-hang`、`conf-cut`、`conf-slow` 各 `{backend:"online", base_url:"http://127.0.0.1:{{MOCK_PORT}}/f/<mode>/v1", key_path:"{{KEY_FILE}}", ctx:8192, max_output:512, retry:{max:1, on:{rate_limit:[{kind:"retry",wait_ms:0}], server:[…], timeout:[…]}}}`；`providers` 空或按 v2 格式可选；**先实测 Python 网关能以此 registry 启动**；若最小 registry 不能启动，改为「运行时从 `gateway/registry.json` 复制 + 注入 conformance 模型/提供者」并在 README 注明）。
    - mock 上游（runner 内 stdlib `ThreadingHTTPServer` 127.0.0.1:0 端口）：`POST /f/<mode>/v1/chat/completions`：
      `ok`（按 body.stream 回 200 JSON 或 SSE：`data: {"id":"chatcmpl-conf","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"content":"ok"}}]}\n\n` ×1 + `data: [DONE]\n\n`；非流式回 `{"id":"chatcmpl-conf","object":"chat.completion","choices":[{"index":0,"message":{"role":"assistant","content":"ok"},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":1,"total_tokens":4}}`）
      `429`（429 + `Retry-After: 0` + `{"error":"rate limit exceeded"}`）、`500`（500 JSON）、`hang`（sleep 10 不回）、`cut`（200 SSE：写 1 个 chunk 后 `self.connection.close()`）、`slow`（sleep 0.8s 后按 ok）。
    - `gateway/gateway.py` seam：模块常量 `UPSTREAM_TIMEOUT = float(os.environ.get("NEKO_UPSTREAM_TIMEOUT", "1800") or 1800)`；`_with_proxy_fallback(backend, fn, *, timeout: float | None = None, stream=False)` → `timeout = UPSTREAM_TIMEOUT if timeout is None else timeout`；`_client_for` 同改默认 `timeout: float | None = None` → 同回退；**默认行为不变**（不设 env=1800s）。仅改超时 plumbing，不动逻辑。
    - 故障探针（probes.json 追加；body 为 `{model:<conf-*>, messages:[{role:user,content:"hi"}]}`，非流式）：
      `fault_429`→`status:503`+error schema+fields `error.type` 含 `upstream_error`；`fault_500` 同；`fault_hang`→503+error schema；`fault_cut`→`sse`（见 T3 断言口径；T2 只记录响应并标 `sse` 交由 T3 校验器，或 T3 追加该探针）；`fault_slow`→200 JSON+keys choices。
  - Acceptance: `python tools/conformance.py --impl python --only fault_429,fault_500,fault_hang,fault_slow`（含 `--base`/沙盒两路至少沙盒）退出 0；`--impl python` 结束后 `ss -ltn` 无 8199 监听、无遗留 gateway 子进程；`bash tools/check.sh` CHECK OK（seam 无回归）；注册表含 6 个 conf-* 模型可被 `/v1/models` 列出。
  - QA: 上述命令 + `python -c` 校验 registry.json 可 JSON 解析；手动 `--cmd` 模板跑一次（`--cmd "{python} gateway/gateway.py --config {registry}"`? 以实际支持为准——若不支持 `--config` CLI，则文档写「Python 用 env，Rust/Go 实现须支持 env 或 `--config {registry} --port {port}`」）。
  - Commit: `feat(conformance): 沙盒启动与 5 类故障注入探针（NEKO_UPSTREAM_TIMEOUT seam）`
  - Recommended task executor category: deep-low

### Wave 3 — SSE 帧边界 + 头语义 + `--impl python` 端到端基线

- [x] 3. SSE 校验与头语义探针（ETag/304、gzip、content-type）+ `--impl python` 全量基线
  - 完成（2026-12-29，`5acba1b`）：`--impl python` 22/22；fault_cut 暴露网关注流截断真 bug（`_relay_sse` 无 error 帧、`_relay_sse_with_tools` 合成 stop）→ 已修（同批提交）；probe 升级为 `require_error_frame: true`，routes/CONTRACT 同步；证据 `T3-*`、`fault-cut-fix.txt`。
  - What to do:
    - runner 加 SSE 解析：对 `expect.sse` 的探针读取原始流（`http.client` handshake 后按行/按块读，带整体超时），按 `\n\n` 切帧，解析 `data:` 载荷（JSON 或 `[DONE]`）；检查项：`status==200`、`content-type` 含 `text/event-stream`、`min_data_frames`（≥1 个 JSON 帧）、`require_done`（最后一帧 `[DONE]`）、`require_error_frame`（任一 JSON 帧含 `error` 字段；用于 fault_cut）、`allow_error_frames`。
    - 头语义探针：`etag_304`（先 GET /v1/models 断言有 ETag 头 → 再带 `If-None-Match` 得 304 且空体）；`gzip`（GET `/api/ui/overview` 带 `Accept-Encoding: gzip` → `content-encoding: gzip` 且响应可解压为 JSON——用 gzip 模块解压校验）；`sse_ok`（POST /v1/chat/completions `{model:"conf-ok", stream:true, messages:[…]}` → SSE 校验 sse{min_data_frames:1, require_done:true}）；`fault_cut` 探针在 `faults` 组里用 `sse{require_done:true, require_error_frame:true}`；`fault_slow` 用 `stream:true` 或非流式均可（以实测为准）。
    - `--impl python` 端到端基线：全量探针（含 5 故障 + SSE + 头语义）通过，输出汇总表与 JSON 报告；`--json-out` 写 `.omo/evidence/conformance-harness/T3-impl-python.json`（或 /tmp + 证据复制）。
  - Acceptance: `~/.venvs/neko-test/bin/python tools/conformance.py --impl python` 退出码 0 且 `summary.failed==0`、`total>=20`；再跑一次 `--json-out` 两次结果（除 `started_at`/耗时）一致；`--base http://127.0.0.1:8100` 全只读组 + sse_ok（指向真实上游？**不**——sse_ok 只在沙盒 conf-ok 上跑；`--base` 组标记 `mode:"sandbox-only"`，不连真实上游）退出 0。
  - QA: 上述命令 + `python -c` 校验报告 JSON 结构；`ss -ltn` 无残留端口；`bash tools/check.sh` CHECK OK。
  - Commit: `feat(conformance): SSE 帧边界与头语义探针 + Python 基线全绿`
  - Recommended task executor category: deep-low

### Wave 4 — 回归测试、入口约定文档与收尾

- [x] 4. `tests/test_conformance.py` + 文档（`contracts/conformance/README.md`、`docs/CONTRACT.md` §7、`docs/DEVELOPING.md`）+ 证据
  - What to do:
    - `tests/test_conformance.py`（pytest，快速、不启真网关）：① probes.json 结构合法、id 唯一、schema 引用均存在；② `parse_sse`/帧断言函数单测（ok 帧、缺 DONE、错误帧、空流）；③ 桩检测：起 stdlib HTTP 桩（/v1/models 回坏数据、/health 回 200）→ 运行器 `--base http://127.0.0.1:<port> --only health,v1_models` 必须 exit 1，报告 failed 含 v1_models、passed 含 health；④ `--only` 过滤与 `--json-out` 报告结构。
    - `contracts/conformance/README.md`：完整用法（`--base`/`--impl python`/`--cmd`）、探针字段表、故障模式表、Rust/Go 入口约定（env `GATEWAY_PORT`/`GATEWAY_REGISTRY` + CLI `--config`/`--port` 示例）、已知限制（只覆盖 OpenAI chat 路径 SSE；timeout 依赖 `NEKO_UPSTREAM_TIMEOUT` seam；真实上游不参与）。
    - `docs/CONTRACT.md` 新增 §7「一致性套件（conformance）」：命令、报告、故障 5 类、与 fixtures/schemas 关系；`docs/DEVELOPING.md`「契约资产再生成」小节追加 conformance 命令一行。
    - 证据 `.omo/evidence/conformance-harness/`：T1–T4 命令输出 + 报告 JSON。
  - Acceptance: `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_conformance.py -q` 全绿；全量 pytest 0 failed；`bun test tests/ui/` 绿；`bash tools/check.sh` CHECK OK；文档 grep 命中 conformance。
  - QA: 上述命令 + `git show --stat HEAD`（只含预期文件）。
  - Commit: `test(conformance): 运行器回归与入口约定文档`
  - Recommended task executor category: quick

## 5. Final verification wave

- [x] F1. Plan compliance：4 个 todo 全 `[x]`；每 todo 有实现 commit + `.omo/evidence/conformance-harness/` 证据文件；`git log --stat` 显示改动只落在 `tools/conformance.py`、`contracts/conformance/*`、`tests/test_conformance.py`、`docs/CONTRACT.md`、`docs/DEVELOPING.md`、`gateway/gateway.py`（`NEKO_UPSTREAM_TIMEOUT` seam 的 plumbing；执行期修订：+ `fault_cut` 提前 EOF 错误帧修复（T3 发现真缺陷，commit 36c8372）+ 脚本模式 `capabilities` 导入回落（T4 沙盒发现 crash-loop，commit c339131））、`tests/test_stream_premature_eof.py`（执行期修订：提前 EOF 回归）、`contracts/routes.json`（执行期修订：gateway.py 行数变化需重生成，内含 handler 行号）、`tests/test_capabilities_integration.py`（执行期修订：脚本模式导入回归），以及 `.omo/plans/conformance-harness.md`、`.omo/evidence/conformance-harness/`；**不含 `gateway/registry.json`**。
- [x] F2. 可复现全绿：`~/.venvs/neko-test/bin/python tools/conformance.py --impl python` 连跑两次 exit 0 且 `failed==0`；`python tools/conformance.py --base http://127.0.0.1:8100` 只读组 exit 0；`pytest tests/test_conformance.py -q` 绿；`bash tools/check.sh` CHECK OK；`python tools/route_inventory.py --check` 与 `python tools/export_contract.py --check` 仍 exit 0；结束后 `ss -ltn` 无 8199 残留。
- [x] F3. 安全/边界：无第三方依赖新增（`git diff --stat` 无 requirements/pyproject）；不连接真实上游/外网（沙盒探针只对 mock 上游与 `--base` 只读组；`grep` 断言 conformance 探针不含真实厂商 host 调用）；`NEKO_UPSTREAM_TIMEOUT` 未设时默认 1800s 不变（对照 `_with_proxy_fallback` 默认）；生产网关活体 `/health`=200 不受影响；`contracts/fixtures` 与 `contracts/schemas` 未被修改（`git diff --stat` 空）。

## 6. 依赖矩阵

| Todo | Depends on | Blocks |
|---|---|---|
| 1 | — | 2, 3, 4 |
| 2 | 1 | 3, 4 |
| 3 | 1, 2 | 4 |
| 4 | 1, 2, 3 | F1–F3 |
| F1–F3 | 4 | — |

## 7. 风险与回滚

- **风险**：最小 `contracts/conformance/registry.json` 无法让 Python 网关正常启动（缺少必需字段/迁移逻辑/blueprint 继承）。缓解：T2 先实测；不行则沙盒在运行时复制 `gateway/registry.json` 并注入 conformance 模型/提供者（README 记录）；不碰生产 registry。
- **风险**：`NEKO_UPSTREAM_TIMEOUT` seam 触碰 `gateway.py` 热路径。缓解：只改默认参数与一处常量，默认 1800s 不变；`tests/test_ctx_estimate.py`/`test_replay_diff.py` 等既有全量 pytest + check.sh 回归；若怕风险可把 seam 做成 `_with_proxy_fallback` 的局部读取而非全局默认（实现时以最小 diff 为准）。
- **风险**：故障重试策略（retry.max / hedge）在 conformance registry 下行为不可控导致探针耗时过长/无限。缓解：conformance 模型显式 `retry:{max:1, on:{…wait_ms:0}}`；hang 模式 `NEKO_UPSTREAM_TIMEOUT=2` 秒级触发；探针整体 `--timeout` 上限；运行器单探针硬超时。
- **风险**：`--impl python` 使用的解释器依赖（`sys.executable` 无 fastapi）。缓解：文档与验收统一用 `~/.venvs/neko-test/bin/python tools/conformance.py --impl python`（该 venv 有 fastapi/httpx/uvicorn）；`--impl python` 启动子进程用 `sys.executable`。
- **回滚**：全部为新增文件 + 一处 timeout seam；单笔 `git revert`；不触碰生产 registry；不改 schema/fixtures。
