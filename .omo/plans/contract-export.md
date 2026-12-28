# contract-export — P0.1 契约冻结与 golden fixtures 导出（rust-go-migration 子计划 1）

- **slug**: `contract-export`
- **parent**: `.omo/drafts/rust-go-migration.md`（P0.1；决策 D1/D2/D11/D12）
- **intent**: clear
- **review_required**: false
- **status**: plan-written
- **approved**: 2026-12-28（用户裁定 D11/D12，其余按推荐默认）
- **workspace_root**: `/home/miao/Projects/NekoOLMR`
- **baseline_commit**: `fe39170`

---

## 0. 用户需求（逐字，不可改写）

> 「后端分步骤分别迁移到rust和go并进行多平台预留。同时最大程度减少外部依赖，但不允许功能降级。
> 同时建造一个mihomo分支nekomo，分别迁移到rust和go并进行多平台预留，最大程度减少外部依赖，高效轻量但不允许功能降级，且尽可能减少内存占用。
> 超大型任务规划，先制作plan draft。」
>
> 「决策。中后期软件要做成可分发打包的静态软件，不可能要求其他机器都自备带库，且能即开即用。python逐步会退出」

本子计划是 P0（契约与工具）下的第一份：先把外部契约冻结为机器可读资产，后续 Rust/Go 实现与一致性套件都以它为准。

## 1. 目标

`docs/CONTRACT.md` + `contracts/schemas/*.json` + `contracts/fixtures/*.json`（含 `manifest.json` sha256）在仓内存在：

1. 全部 HTTP 路由（`gateway/gateway.py` 的 `@app.<method>("path")`，当前 91 条）被机器清点进 `contracts/routes.json`，并逐组写入 `docs/CONTRACT.md`。
2. 核心 JSON 载荷（registry、模型卡、错误体、costing、metrics、analysis、overview、billing、settlement、net status）有 JSON Schema 契约文件。
3. `tools/export_contract.py` 可从当前 Python 实现**离线**重生成全部 fixtures 与 manifest；重跑两遍产物逐字节一致（sqlite/时间戳不进入 fixture 或已归一化）；**不碰生产 registry、不连上游/网络**。
4. 质检断言：fixtures 按 schema 校验通过；manifest sha 自洽；路由清单 == 源码路由集合。

## 2. 现状（代码事实）

- 路由：`grep -c '^@app\.' gateway/gateway.py` = **91**（draft 中旧值 85 已过时）；`gateway/gateway.py` 约 9K+ 行（以 wc -l 为准）。
- 既有工具：`tools/check_contract.py`（compile_graph 字段冻结自省）、`tools/replay_diff.py`（5 类故障 golden，离线）、`tests/test_replay_diff.py`。
- 测试注入模式（tests/test_api_providers.py）：`TestClient(app)` + monkeypatch `gw.REG/MODELS/REG_PATH/BACKENDS` + temp registry，不碰真实 registry.json。
- 测试 venv：`~/.venvs/neko-test/bin/python`（py3.14；**无 jsonschema 包**）；`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`。
- 生产 `gateway/registry.json` 有他人未提交改动（`M gateway/registry.json`）——任何任务不得 `git add` 它，也不得改写它。

## 3. 非目标（Must-NOT-Have）

- 不改任何产品行为/契约语义（不改 `gateway/gateway.py` 路由实现；不新增端点；不改 registry 数据）。
- 不写 Rust/Go、不建 conformance runner（属于 P0.2 `conformance-harness`）。
- 不引入新第三方依赖（jsonschema 等不装；用 `tools/export_contract.py` 内的轻量校验器）。
- 不生成/保存任何密钥内容（`key_path` 只记路径）。
- 不提交 `gateway/registry.json`、`gateway/model_costs.json` 等他人改动或生产状态文件。

## 4. Todos

### Wave 1 — 路由清点与契约文档

- [x] 1. 路由清点器 `tools/route_inventory.py` + `contracts/routes.json` + 路由契约文档 `docs/CONTRACT.md`
  - What to do: `tools/route_inventory.py` 用正则解析 `gateway/gateway.py` 的 `@app.<method>("<path>")` 装饰器（含多行、相同 path 多方法、`/GP` 镜像不重复计）→ 输出 `contracts/routes.json`: `{count, routes:[{method, path, handler, line}]}`（排序稳定：按 path, method）；`--check` 与源码重算比对，漂移 exit 1。`docs/CONTRACT.md`：① 路由总表（按组：/v1 对话方言、/v1 媒体、/GP 镜像、/api/ui、/api/net、/ui、/outputs 等），每行 method path + 简要请求/响应/错误；② SSE 帧语法；③ 三种错误体形状；④ 认证/头（X-Session-ID、gzip、ETag/304）；⑤ 指向 `contracts/schemas/*.json` 与 `contracts/fixtures/` 的索引；⑥ 明确「本文件由 route_inventory 校验，不手写维护路由数」。
  - Acceptance: `contracts/routes.json` 的 `count` == 装饰器重新清点（当前 **89** 条路由 = 83 个 method 装饰行 + 1 个 `@app.api_route("/zen/{tail:path}", methods=[GET,POST,PUT,PATCH,DELETE,OPTIONS])` 展开 6 条；`grep -c '^@app\.' gateway/gateway.py` = 91 行 = 84 路由装饰行 + 7 非路由行[4 middleware + 3 exception_handler]，口径记录在 routes.json `meta`）；`python tools/route_inventory.py --check` 退出码 0；`docs/CONTRACT.md` 含全部 89 条路径字符串（脚本 grep 断言 0 缺失）。
  - QA: `~/.venvs/neko-test/bin/python tools/route_inventory.py --check`；`python - <<` 断言每条 `routes.json` 路径都出现在 `docs/CONTRACT.md`（自动化测试归 Todo 4 `tests/test_route_inventory.py`）。
  - Commit: `docs(contracts): 路由清点器与契约面清单`
  - Recommended task executor category: deep-low

### Wave 2 — Schema 契约

- [x] 2. JSON Schema 文件族 `contracts/schemas/*.json`
  - What to do: 新建 10 个 schema（draft 2020-12 子集：`type/required/properties/additionalProperties/items/enum/anyOf`）：`error.schema.json`（三种错误体）、`model-card.schema.json`（/v1/models 条目）、`registry.schema.json`（顶层键 + provider/model 必要字段，宽松允许扩展）、`costing.schema.json`（estimate/aggregate 输出）、`metrics.schema.json`（/api/ui/metrics 响应含 summary/series/sessions）、`analysis.schema.json`、`overview.schema.json`、`billing.schema.json`、`settlement.schema.json`、`net-status.schema.json`。字段名必须来自源码/实测（不得凭空）；`contracts/schemas/README.md` 列每个 schema 对应哪个 fixture 与出处函数/行号。
  - Acceptance: 10 个文件均 `json.load` 成功且含 `$schema`/`type`/`properties`；每个 schema 至少被 Todo 3 的一个 fixture 校验（见 `schemas/README.md` 映射表）；`docs/CONTRACT.md` 索引列出 10 个文件名。
  - QA: `python -c` 遍历 `contracts/schemas/*.json` 断言 JSON 合法与必备键；`pytest tests/test_contract_schemas.py -q`。
  - Commit: `docs(contracts): 十份 JSON Schema 载荷契约`
  - Recommended task executor category: deep-low

### Wave 3 — 导出器

- [ ] 3. `tools/export_contract.py`：离线导出 fixtures + manifest + 轻量 schema 校验器
  - What to do: 新建 `tools/export_contract.py`（stdlib + fastapi TestClient；不联网）。流程：① 复制 `gateway/registry.json` 到临时目录，`gw.REG/MODELS/REG_PATH/BACKENDS` monkeypatch 到临时副本（不写生产）；② 通过 `TestClient(app)` 获取（或调用 handler/纯函数）以下 fixtures：`v1_models.json`、`model-card.deepseek-flash.json`、`ui_overview.json`、`ui_models.json`、`ui_providers.json`、`ui_billing.json`、`ui_settlement.json`、`ui_analysis.json`（since/until 固定）、`ui_metrics.json`（window 固定、ts 归一化）、`api_net_status.json`、`error_not_found.json`（或错误体构造函数输出）；③ 离线函数 fixture：`costing_estimate.json`（固定 at_ts，覆盖 time_tiers/holiday/CNY）、`costing_aggregate.json`、`bluegraph_compile_graph.json`（复用/对齐 check_contract.py 字段）、`token_count.json`（固定样例文本，可跳过若 tokenizer 不可用则用可用性标记 `available:false` 写入 fixture 说明）、`replay_golden.json`（调用 tools/replay_diff.py 的离线管线或读取既有）；④ `--normalize-ts`：所有时间戳/耗时字段置换为固定占位（如 0 / "T"）避免抖动；⑤ `--out contracts/fixtures` 默认写仓；`manifest.json` 含 `{files:{name:sha256}, schema_count, route_count}`；`--check` 重新生成到临时目录，与仓内逐字节比较，漂移 exit 1；⑥ 内置 `validate(schema, value)` 轻量递归校验器（type/required/enum/items/anyOf），对每个 fixture 按 `schemas/README.md` 映射校验，失败 exit 1。UTF-8、`json.dumps(indent=2, ensure_ascii=False, sort_keys=True)` + 尾随换行。
  - Acceptance: 首跑生成 `contracts/fixtures/` 全部文件与 `manifest.json`；第二次 `--check` 退出码 0（逐字节一致）；生产 `gateway/registry.json` sha256 运行前后不变；无网络调用（可用 `socket` 禁连或断言无外呼）；每个 schema 至少校验 1 个 fixture 通过；fixture 内无 `api_key`/`sk-`/`bearer` 明文（grep 断言）。
  - QA: `~/.venvs/neko-test/bin/python tools/export_contract.py --out contracts/fixtures` 两次；`... --check`；`pytest tests/test_export_contract.py -q`。
  - Commit: `tools(contracts): 离线契约 fixtures 导出器与 schema 校验`
  - Recommended task executor category: deep-low

### Wave 4 — 测试与门禁接线

- [ ] 4. 测试 `tests/test_contract_export.py` + `tests/test_route_inventory.py` + `tests/test_contract_schemas.py` 与 `tools/check.sh` 接线（可选）
  - What to do: 写三个 pytest 文件：① `test_route_inventory.py`：`route_inventory --check` 退出 0、count==91、每条路径在 CONTRACT.md 中出现；② `test_contract_schemas.py`：10 个 schema 可解析、必备键在、README 映射表覆盖全部；③ `test_contract_export.py`：调用 `export_contract` 到 tmp_path 两次结果一致、`--check` 通过、manifest sha 与文件一致、敏感串 grep 为空、生产 registry sha 未变（前后读）。若 3 个测试都安全快速，可在 `tools/check.sh` 的 pytest 步骤自动覆盖（不新增步骤）；不要在此 todo 改 `docs/` 以外生产文件。
  - Acceptance: `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_route_inventory.py tests/test_contract_schemas.py tests/test_contract_export.py -q` 全绿；全量 pytest 0 failed；`--check` 二次仍 0。
  - QA: 上述命令 + `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q | tail -2`。
  - Commit: `test(contracts): 契约清点/schema/fixtures 导出回归门禁`
  - Recommended task executor category: quick

### Wave 5 — 文档收尾

- [ ] 5. 文档索引：`docs/CONTRACT.md` 补 fixtures/schema 清单与再生成命令；`docs/REWRITE-STUDY.md` 增加指向 `contracts/` 的引用一节（仅加链接说明，不改既有冻结表）；`docs/DEVELOPING.md` 加「契约资产再生成」小节（`python tools/export_contract.py`、`--check`）
  - What to do: 只在 docs 加/改说明段；列出命令、产物路径、消费方（P0.2 conformance runner）；不得修改既有冻结表字段。
  - Acceptance: 三份文档含命令与路径，grep 可证；`bash tools/check.sh` 不因文档改动失败（至少 pytest + ui-audit 不引入寄存器数据变更；ui-audit 全量可另外跑）。
  - QA: `grep -n 'export_contract\|contracts/fixtures\|contracts/schemas' docs/CONTRACT.md docs/DEVELOPING.md docs/REWRITE-STUDY.md` 均命中；`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q | tail -2`。
  - Commit: `docs(contracts): 契约资产再生成与索引`
  - Recommended task executor category: writing

## 5. Final verification wave

- [ ] F1. Plan compliance：5 个 todo 全 `[x]`、每 todo 有实现 commit + 证据文件（`.omo/evidence/contract-export/` 存命令输出）；`git status` 不含 `gateway/registry.json` 被本计划提交的痕迹；`contracts/` 下文件齐全
- [ ] F2. 可复现：`export_contract.py --check` 退出 0；`route_inventory.py --check` 退出 0；全量 pytest 0 failed；manifest sha 与文件逐项一致
- [ ] F3. 安全/边界：fixtures 无秘钥明文；生产 registry sha 未变；未新增第三方依赖（`git diff` 检查无 requirements/pyproject 改动）

---

## 6. 依赖矩阵

| Todo | Depends on | Blocks |
|---|---|---|
| 1 | — | 2, 3, 4, 5 |
| 2 | 1 | 3, 4 |
| 3 | 1, 2 | 4, 5 |
| 4 | 1, 2, 3 | F1–F3 |
| 5 | 3 | F1–F3 |
| F1–F3 | 4, 5 | — |

## 7. 风险与回滚

- **风险**：TestClient 导入 gateway 可能有模块级副作用（读 prod registry/state）。缓解：导出器在独立进程运行，先临时 HOME/state 目录或 monkeypatch 路径并在运行前后断言 prod registry sha 不变；若不可避，降级为「只导出纯函数/构造器 fixture + 标注入参」。
- **风险**：fixtures 时间敏感字段抖动。缓解：`--normalize-ts` 统一占位；`--check` 双跑比对。
- **风险**：新增 10 个 schema 字段与真实输出不一致。缓解：以导出 fixture 实测校验为门禁（每 schema 至少校验一个 fixture），发现不一致改 schema 不改产品。
- **回滚**：本计划只新增 `contracts/`、`tools/route_inventory.py`、`tools/export_contract.py`、`tests/test_contract_*.py` 与 docs 段落；单笔 `git revert` 即可，无生产状态改动。
