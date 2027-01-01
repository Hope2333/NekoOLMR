# rust-gateway-skeleton — P1.1 Rust 网关骨架（rust-go-migration 子计划 1）

- **slug**: `rust-gateway-skeleton`
- **parent**: `.omo/drafts/rust-go-migration.md`（P1.1；A6 / A7 / A9 / D11 / D12 / Q1 / Q4 / Q5）
- **intent**: clear
- **review_required**: false
- **status**: plan-written
- **approved**: 2026-12-29（用户指示按计划并行推进）
- **workspace_root**: `/home/miao/Projects/NekoOLMR`
- **baseline_commit**: `fa9365e`（HEAD 以 `git rev-parse --short HEAD` 为准；证据采集时工作区有 `M gateway/registry.json` 与多个未跟踪 `.omo/evidence/*`、`.omo/notepads/`、`.omo/research/audit-round*.md`，**不得触碰**）

---

## 0. 用户需求（逐字，不可改写）

> 「后端分步骤分别迁移到rust和go并进行多平台预留。同时最大程度减少外部依赖，但不允许功能降级。
> 同时建造一个mihomo分支nekomo，分别迁移到rust和go并进行多平台预留，最大程度减少外部依赖，高效轻量但不允许功能降级，且尽可能减少内存占用。
> 超大型任务规划，先制作plan draft。」
>
> 「决策。中后期软件要做成可分发打包的静态软件，不可能要求其他机器都自备带库，且能即开即用。python逐步会退出」

P0.1 `contract-export` 已冻结对外契约资产（89 路由、10 schema、16 golden），P0.2 `conformance-harness` 让「功能不降级」可被一条命令证明（`contracts/conformance/README.md`），P0.3 `platform-capabilities` 已给出平台能力与 3 平台 × 2 架构测试基线。本子计划 P1.1 建 **Rust 网关骨架**：在 `rust/` 工作区落最小 crate 结构，只实现**只读面**（registry 快照 + 热读版本号、`/health`、`/`、`/v1/models`、静态 `/ui`、`/outputs`、`/api/ui/overview` 最小骨架），并把 `tools/conformance.py --impl rust` 接进同一套黑盒探针，使 P1.1 范围内的只读探针全绿；不做代理转发/方言/重试/costing/模态工具/UI 数据面（那些是 P1.2–P1.8）。

## 1. 目标

`rust/` 工作区 + `tools/conformance.py --impl rust` 入口存在且满足：

1. **工作区与最小依赖**：`rust/Cargo.toml`（workspace：`crates/olmr-registry` 库 + `crates/olmr-gateway` 二进制 `olmr-gateway`），Rust edition 2021；直接依赖 ≤ 20（A6 预算），且每条依赖在 `rust/DEPS.md` 有「用途 + 许可证 + 为何不可省 + 替代方案被否理由」；**不引入任何 OpenSSL / 动态系统库依赖**（禁止 `openssl-sys`、`native-tls`；P1.1 无出站 TLS，P1.2 起 TLS 只允许 `rustls` + `webpki-roots`）。
2. **registry 快照与热读版本号**：`olmr-registry` 读取 `GATEWAY_REGISTRY` / `--config` 指向的 JSON（v1 `models` 活 dict 与 v2 `providers` 派生镜像两种形态都认，`gateway/registry.py:133-158`、`:237-345`），按 `(mtime_ns, size)` 检测文件变化后**重读**并递增对外可见的 `config_version`（取文件 `version` 整数，缺省 0，对齐 `gateway/registry.py:110-112`）；重读失败（JSON 损坏/不可读）保留上一份好快照并记日志，**不崩、不 5xx**。
3. **只读 HTTP 面对齐**：`/health`、`/`、`/v1/models`（含弱 ETag/304、别名卡 `alias_of`、GP 透传卡、插件卡形态函数）、`/ui` + `/ui/assets/{path}`（磁盘 `webui/`，与 Python 同源；`?v=<mtime>` 版本戳；目录穿越防护）、`/outputs` 静态挂载、`/api/ui/overview` 最小骨架（schema 合法、模型列表真实来自 registry、无伪造指标：空数组/零值）。响应字段与 `gateway/gateway.py:3574-3639`、`:3592-3607`、`:3609-3623`、`:6544-6598`、`:6667-6684` 逐字段对齐；schema 用 `contracts/schemas/model-card.schema.json`、`contracts/schemas/overview.schema.json` 校验。
4. **conformance 接入**：`tools/conformance.py` 新增 `--impl rust`（启动沙盒，argv = `rust/target/release/olmr-gateway --config {registry} --port {port}`，未构建时明确报错并给构建命令）；`--impl rust --only health,root,v1_models,etag_304,ui_overview,gzip` 退出码 0、`failed==0`；`--impl python` 仍全绿（双跑并存，不切流）。
5. **三平台构建矩阵**：`.github/workflows/ci.yml` 新增 `rust-skeleton` job，覆盖 Linux x86_64/aarch64（musl 静态）、macOS arm64/x86_64、Windows x86_64（best-effort，`continue-on-error`）；Linux musl 产物 `file` 断言 `statically linked` / `ldd` 报 `not a dynamic executable`；本机 `cargo check --workspace`、`cargo test --workspace` 可复现。
6. **证据落盘**：`.omo/evidence/rust-gateway-skeleton/` 含依赖 ADR、registry 热读单测输出、conformance JSON 报告（rust/python 各一份）、CI 矩阵配置与本地 `cargo` 输出、`README.md` 索引；Python 侧门禁（`pytest tests/test_conformance.py`、`route_inventory --check`、`export_contract --check`）保持全绿。

### 1.1 conformance 只读探针 × 本计划归属（P1.1 目标子集 = 6 条）

`contracts/conformance/probes.json` 共 22 条 = 只读 16 + `sandbox_only` 6（`contracts/conformance/README.md`）。P1.1 只做骨架，故只把其中 **6 条**列为 P1.1 验收目标，其余 10 条只读探针按归属留给后续子计划，**不得为变绿而伪造数据**：

| 探针 id | 断言（`probes.json`） | P1.1 | 归属 |
|---|---|---|---|
| `health` | `GET /health` → 200 | ✅ T2 | P1.1 |
| `root` | `GET /` → 200 + keys `service,ui,models` | ✅ T2 | P1.1 |
| `v1_models` | `GET /v1/models` → 200 + `object=list` + `data[]` 过 `model-card` schema | ✅ T2 | P1.1 |
| `etag_304` | `GET /v1/models` 有 `etag` 头；带 `If-None-Match` → 304 空体 | ✅ T2 | P1.1 |
| `ui_overview` | `GET /api/ui/overview` → 200 + 过 `overview` schema | ✅ T3 | P1.1（最小骨架） |
| `gzip` | `GET /api/ui/overview` + `Accept-Encoding: gzip` → `content-encoding: gzip` + 解压过 `overview` schema（body >1024 字节才压） | ✅ T3 | P1.1 |
| `v1beta_models` | `GET /v1beta/models` → 200 + keys `models` | ❌ | P1.3 `rust-dialects` |
| `ui_metrics` / `ui_analysis` / `ui_billing` / `ui_settlement` / `ui_metrics_history` / `ui_storage` | 各 UI 数据面 + schema | ❌ | P1.5 `rust-costing-metrics` |
| `net_status` | `/api/net/status` + `net-status` schema | ❌ | P2 Go 控制面 |
| `error_unknown_model` / `error_bad_json` | `/v1/chat/completions` 错误体 | ❌ | P1.2 `rust-proxy-streaming` |
| `sse_ok` / `fault_*`（6 条 `sandbox_only`） | 流式与故障注入 | ❌ | P1.2 / P1.4 |

## 2. 现状（代码事实，带出处）

> **行号口径**：以下行号以证据采集时工作区为准（`fa9365e` + 未提交改动 `M gateway/registry.json`；`gateway/gateway.py` 未被本会话改动）。实施前请用 `grep -n` 重新定位，勿把行号当稳定锚点。

- **环境与仓库现状**：
  - `rust/` 目录**不存在**（`ls rust` → No such file or directory）；仓库内无任何 `Cargo.toml`（`git ls-files | grep -c Cargo.toml` = 0）。
  - 工具链：`/usr/bin/cargo`、`/usr/bin/rustc`，`rustc 1.101.0 (4fe83d837 2026-12-22)`、`cargo 1.101.0`（Arch 系统包）；**`rustup` 不存在**（`which rustup` 空）→ 本机无法 `rustup target add`，交叉目标（musl / aarch64 / macOS / Windows）只能靠 CI 或用户另行安装工具链验证（写进 T5 与 §7 风险 1）。
  - 工作树：`git status --short` 有 `M gateway/registry.json` + 多个未跟踪 `.omo/evidence/*`、`.omo/notepads/`、`.omo/research/audit-round*.md` → 本计划**不碰** `gateway/registry.json`。
- **契约资产（P0.1，只读引用，不改）**：
  - `contracts/routes.json`：`count: 89`；本计划相关条目 `GET /` handler `index` line 3592、`GET /health` handler `health` line 3609、`GET /v1/models` handler `openai_models` line 3626、`GET /ui` handler `ui_index` line 6544、`GET /api/ui/overview` handler `ui_overview` line 6686。`docs/CONTRACT.md:13` 「路由总表（89 条）」、`:17` §1.1 根与页面、`:35` `/v1/models` 说明「弱 ETag/304；/GP 镜像」。
  - `contracts/schemas/`：10 个 schema（`analysis/billing/costing/error/metrics/model-card/net-status/overview/registry/settlement`）+ `README.md`（`model-card.schema.json` required 仅 `id/name/object`、`additionalProperties: true`；`overview.schema.json` required 12 键 `service,uptime_seconds,default,gpu,t1,models,sessions,blacklist,probes,online,metrics,metrics24h`，`models.items` 为 `anyOf` 两支：registry 模型 `required [id,name,object,cfg,runtime]` 或插件卡 `required [id,object,cfg,runtime,plugin]`，`probes` 值为 `{ok,status,ms}`）。
  - `contracts/fixtures/`：16 golden；`v1_models.json` 顶层 `{data, object:"list"}`，54 条（含别名条目 `{"alias_of":"sensenova-6.9-flash", "id":"sensenova-6.8-flash", ...}`）；`ui_overview.json` 为 overview golden。
  - 校验器单源：`tools/export_contract.py:155 def validate(schema, value)`、`:162 def load_schemas()`；`tools/route_inventory.py --check`、`tools/export_contract.py --check` 是既有门禁。
- **conformance 运行器（P0.2，本计划只加 `--impl rust` 一处）**：
  - `tools/conformance.py:784` `target.add_argument("--impl", choices=["python"], ...)` → **当前只接受 `python`**；`:698-699` `if self.impl == "python": argv = [sys.executable, "gateway/gateway.py"]`；`:700-712` `--cmd` 分支做 `{python}/{registry}/{port}/{home}` 占位替换；`:827` `impl_name = "python" if args.impl else "cmd"`。
  - 沙盒 `Sandbox.start()`（`:640-730`）：临时 `HOME`、`GATEWAY_REGISTRY` 指向 `contracts/conformance/registry.json` 渲染结果、`GATEWAY_PORT`、`GATEWAY_OUTPUT_DIR`、`NEKO_NET_DISABLED=1` 等 12 个 env；`cwd=ROOT`；轮询 `/health` 最长 `HEALTH_WAIT_S`（60s）；`:732-771` SIGTERM→5s→SIGKILL 清理。
  - 沙盒 registry 模板 `contracts/conformance/registry.json`：最小 v2 —— `providers.conf-mock`（`base_url http://127.0.0.1:{{MOCK_PORT}}/f/auto`、`key_path {{KEY_FILE}}`）+ 6 个 `conf-*` 模型（`kind: text`、`ctx: 8192`、`max_output: 512`），顶层 `models: {}`、`default: "conf-ok"`。
  - `--base` 模式跳过 `sandbox_only`（`:817-825`）；`--only` 过滤（`:803-810`）；`--json-out` 报告 `{impl,base,started_at,elapsed_seconds,probes,summary}`（`:866-877`）。
  - 既有回归：`tests/test_conformance.py`（含 `--base` 桩、`--only`、`--json-out`；`grep -n "impl\|choices" tests/test_conformance.py` 仅命中报告字段 `report["impl"] == "base"`（`:264-266`），**没有**断言 `--impl` choices）。
- **Python 网关实现（对齐基准，Rust 逐字段照抄）**：
  - 启动与配置：`gateway/gateway.py:83-85` `REG_PATH = resolve_file("registry.json", "GATEWAY_REGISTRY", default=...)`；`:92` `HOST = os.environ.get("GATEWAY_HOST", "127.0.0.1")`；`:94` `PORT = int(os.environ.get("GATEWAY_PORT", "8100"))`；`:95` `GATEWAY_NAME = os.environ.get("GATEWAY_NAME", "NekoOLMR")`；`:278` `REG = _registry_load(REG_PATH)`；`:315` `MODELS = REG.models()`。
  - registry 模型：`gateway/registry.py:98 class Registry`，`:110-112` `self.version`（`data.get("version", 0)`），`:137-150 models()`（v2 时 `_rebuild_mirror()` 原地重建），`:185 resolve_model`（`policy_global < provider 基座 < 子覆盖` 深合并），`:376-416 save()`（每次写盘 `version + 1`、原子写、保留 10 份备份），`:675-700 load()`（v1/v2 自动识别，文件缺失/损坏 → 带上下文 `ValueError`），`:34 CURRENT_SCHEMA_VERSION = 1`。
  - `GET /`（`:3592-3607`）：`{service, ui:"/ui", models: list(MODELS), default: REG["default"], online_backends: [...], dialects: {openai:[...], anthropic:[...], ollama:[...], gemini:[...]}}`。
  - `GET /health`（`:3609-3623`）：`{status:"ok", backends:{<name>:{static,running,port,active,idle_seconds}}}`（Rust 骨架无本地后端进程 → `backends: {}`；**附加字段** `config_version` 与 `config_mtime`，见 §1 目标 2；`contracts/schemas/` 无 health schema、`probes.json` 的 `health` 只断言 `status==200`，属加法字段）。
  - `model_card(name)`（`:3574-3590`）：`id, name(cfg.display_name||cfg.name||name), object:"model", created:0, owned_by = "{GATEWAY_NAME}/local|online.provider", context_length = cfg.ctx || max(tiers[].ctx) || 32768, capabilities ["completion","chat"] (+ "vision" if mmproj or kind==vision), meta {parameters, quantization, backend, provider}`。
  - `GET /v1/models`（`:3626-3639`）：可见模型 `_visible_models()`（`:1123-1124`，过滤隐藏模型）→ 每模型 `model_card` + 每个 `_alias_entries(cfg)`（`:5378-5399`，兼容 `aliases:[{id,name}]` 与旧 `alias: str|list`）生成 `card = dict(card, id=a["id"], name=a["name"], alias_of=name)`；再追加 `_gp_scope.passthrough_alias_cards(REG, MODELS)`（`gateway/gp_scope.py:144-151`，仅 `passthrough=True` 的 gp 团队，默认空）；响应走 `_etag_json`。GP 作用域分支（`:3628-3630`，`_gp_scope.model_cards`）P1.1 不做（/GP 前缀是 P1.8 切流范围）。
  - 插件卡形态（NekoRouter，运行时联网拉取）：`gateway/gateway.py:6620-6658` 构造 `{id, object:"model", created:0, provider_label, plugin_name, owned_by:"{GATEWAY_NAME}/nekorouter", context_length, capabilities:["completion","chat"], meta:{backend:"online", provider:"nekorouter", plugin:"nekorouter", free}, cfg:{backend,provider,ctx,quant,params,kind,estimate,host,file,vision}, runtime:{online:true,available:true,plugin:"nekorouter"}, plugin:"nekorouter", free}`；启用位在 registry `plugins.<id>.enabled`（`gateway/plugins.py:46-49`）。P1.1 只固化**卡形态构造函数 + 单测夹具**，不联网、不注入任何插件模型。
  - `_etag_json`（`:6667-6684`）：紧凑 JSON（`separators=(",",":")`、`ensure_ascii=False`）→ `etag = W/"<sha1 hex>"`；`If-None-Match` 相等 → 304 空体（仍带 `ETag` 头）。
  - `GET /ui`（`:6544-6552`）→ `_ui_entry_html()`（`:6396-6411`）：读 `WEBUI_DIR/index.html`（`:6177` `os.path.join(_REPO,"webui")`），把 `/ui/assets/<asset>` 改写为 `/ui/assets/<asset>?v=<mtime>`；`index.html` 缺失 → 503 `{"error":"webui not built","expected":...}`；`/ui/` 显式路由同 handler（`:6556-6557`）。`/ui/assets/{asset:path}`（`:6583-6594`）：realpath 前缀校验（穿越 → 404 `{"error":"not found"}`）、`.js` 重写相对 import `?v=<mtime>`（`:6564-6581`）、`Cache-Control: no-cache, must-revalidate`、媒体类型 `.css/.html/octet-stream`。`/outputs` 静态挂载（`:6595-6598`，目录 `MODALITY_OUTPUT_DIR`，`:5277-5278` `GATEWAY_OUTPUT_DIR` 或 `<repo>/outputs`，`check_dir=False`）。
  - `GET /api/ui/overview`（`:6686-6752`，1.5s TTL 缓存 `_OVERVIEW_TTL_S`、`_etag_json` 输出）：schema required 12 键；`models` 条目 = model-card + `cfg{backend,provider,ctx,quant,params,kind,estimate,host,file,vision}` + `runtime{static,online,running,port,active,idle_seconds,cooldown_seconds,pid}`；`t1.decision` required 10 字段；`metrics24h` required `window_seconds,range,summary,cache,cost`。P1.1 只出**最小骨架**（真实 registry 模型 + 空数组/零值，不造假数据）。
  - `webui/` 现状：`webui/index.html`、`app.css`、`app.js`、`ui.js`、`ui/*.js`（含 `pages/`）；Rust 直接读磁盘同源目录（D11 的「嵌入」留到 P5 静态打包，届时再引 `include_dir`/`rust-embed`，P1.1 不引）。
- **不存在**：`rust/`、`crates/`、`Cargo.toml`、`Cargo.lock`、`rust/DEPS.md`、`tools/conformance.py --impl rust`、`.omo/evidence/rust-gateway-skeleton/`。

## 3. 非目标（Must-NOT-Have）

- **不做代理转发**：不实现 `/v1/chat/completions`、`/v1/completions`、`/v1/responses`、`/v1/messages`、`/v1beta/*`、`/api/chat|generate|tags|show|ps`、`/v1/images/*`、`/v1/videos*`、`/zen/*`；不连任何上游、不读 key 文件、不发网络请求。
- **不做方言、重试、限流、costing、metrics、结算、计费、模态工具、token 计数、sessions、网络层、插件运行时**；不实现 `/api/ui/*` 除 `overview` 最小骨架以外的任何端点（`/api/ui/metrics`、`/api/ui/registry`、`/api/ui/keys` 等全部留给 P1.5/P2）。
- **不改 Python 网关**：`gateway/gateway.py`、`gateway/registry.py`、`gateway/registry.json`、`gateway/model_costs.json` 一律不动（`M gateway/registry.json` 保持原样）。
- **不改冻结契约资产**：`contracts/routes.json`（89 条）、`contracts/schemas/*`、`contracts/fixtures/*`、`contracts/conformance/probes.json`、`contracts/conformance/registry.json`、`docs/CONTRACT.md` 不改（`--impl rust` 只改 `tools/conformance.py` + `contracts/conformance/README.md` 的用法说明段）。
- **不切流、不加双跑开关**：P1.1 无 `OLMR_EDGE` 环境变量、无路由开关、无 shadow replay（P1.8 才做）；Rust 与 Python 仅并存，生产 8100 仍是 Python。
- **不引入 OpenSSL/动态库/系统依赖**：不引 `openssl`/`openssl-sys`/`native-tls`/`libz-sys`；gzip 用纯 Rust `flate2`（`rust_backend`）；TLS 出站 P1.2 才用 `rustls`；不使用 `cargo` build script 调外部命令。
- **不做 Python 退出**：不删 `gateway/`、不删 Python 测试、不改 `tools/check.sh` 的 Python 步骤（D12 的 Python 退出在 P5）。
- **不把 webui 嵌入二进制**（P5 才嵌入）；不在 P1.1 做 `include_dir`/资源打包/单文件安装器。
- **不新增遥测/远程构建**；`rust/` 内不含任何密钥、真实 registry 值、本机路径。
- **不伪造指标**：`/api/ui/overview` 的 `sessions/blacklist/online/probes/metrics/metrics24h` 只出空/零值，`gpu` 只出 `{available:false,error:null}`；不得写死假调用数/假 uptime 之外的编造数据（`uptime_seconds` 取进程真实启动时长）。

## 4. Todos

### Wave 1 — 工作区骨架 + registry 快照与热读版本号 + 最小依赖清单

- [x] 1. `rust/` 工作区 + `olmr-registry` 库（v1/v2 加载、派生镜像、热读版本号）+ `rust/DEPS.md`
  - What to do:
    - 新建 `rust/Cargo.toml`（`[workspace]` members `crates/olmr-registry`、`crates/olmr-gateway`，`resolver = "2"`，`[workspace.package]` edition 2021、version 0.1.0、license "MIT"）；`rust/.gitignore` 忽略 `target/`；`rust/rust-toolchain.toml` 只写 `channel = "stable"`（不锁具体版本，避免本机 1.101 与 CI 冲突）。
    - 新建 `crates/olmr-registry/src/lib.rs`：
      - `pub struct Registry { path: PathBuf, data: serde_json::Value, version: u64 }`；`pub fn load(path: &Path) -> Result<Registry, RegistryError>`（文件缺失/JSON 损坏/顶层非对象 → 带路径的 `RegistryError`，对齐 `gateway/registry.py:675-700`）。
      - `pub fn models(&self) -> &Map<String, Value>`：v1（无 `providers`）直接取 `data["models"]`；v2（有 `providers`）按 `gateway/registry.py:237-345` 派生：provider 基座字段（`backend/base_url/key_path/proxy/retry/limits/notify/accounts/model_prefix` 等）+ 子覆盖 diff 深合并，`policy_global` 为最低层；`enabled:false` 的 provider 子模型不出现在 `models()`（`gateway/registry.py:44-47`）；派生结果缓存（`OnceCell`/`RefCell`）。
      - `pub fn default_model(&self) -> Option<&str>`、`pub fn version(&self) -> u64`（`data.get("version").and_then(as_u64).unwrap_or(0)`，对齐 `gateway/registry.py:110-112`）、`pub fn alias_entries(cfg: &Value) -> Vec<AliasEntry>`（`aliases:[{id,name}]` + 旧 `alias: str|list`，去重保序，对齐 `gateway/gateway.py:5378-5399`）。
      - `pub struct RegistryStore`（热读）：`new(path)` 加载首份快照；`current(&self) -> Arc<Registry>` 每次 `std::fs::metadata` 比较 `(mtime_ns, len)`（用 `modified()` + `duration_since(UNIX_EPOCH)`），变化则重读并替换；重读失败保留旧快照并 `eprintln!` 一条告警（不 panic）；`config_version(&self) -> u64` 与 `config_mtime_ns(&self) -> u128` 供 `/health` 暴露。
    - 新建 `crates/olmr-registry/tests/registry_test.rs`（`std::fs` 临时目录 + `std::process::id()` 唯一名，不引 `tempfile`）：① v1 文件加载 + `models()` 原样；② v2 文件（仿 `contracts/conformance/registry.json`：`providers.conf-mock.models` 6 个 `conf-*`）→ `models()` 派生 6 个且继承 `base_url/key_path/retry`，`default=="conf-ok"`；③ `enabled:false` provider 的子模型被排除；④ 改文件（改 `default` + `version:2`）后 `current()` 返回新快照、`config_version()==2`；⑤ 写坏 JSON 后 `current()` 仍返回旧快照且不 panic；⑥ `alias_entries` 覆盖 `aliases` 与旧 `alias` 两种写法。
    - 新建 `rust/DEPS.md`：表格列出每条直接依赖（crate、版本、许可证、用途、不可省理由、被否替代）；P1.1 直接依赖白名单 = `axum`（MIT，路由/JSON/304）、`tokio`（MIT，异步运行时 + 信号）、`serde` + `serde_json`（MIT/Apache-2.0，JSON 编解码，保序用 `preserve_order`? 不启用，字段顺序由结构体决定）、`sha1`（MIT/Apache-2.0，纯 Rust，弱 ETag 对齐 `gateway/gateway.py:6679`）、`flate2`（MIT/Apache-2.0，`default-features=false, features=["rust_backend"]`，gzip 对齐 gzip 探针，纯 Rust 无 zlib C）；T1 先落前 4 条，T2/T3 落 `sha1`/`flate2` 时补表。显式写「禁止 `openssl-sys`/`native-tls`/`libz-sys`；P1.2 出站 TLS 只允许 `rustls`+`webpki-roots`」。
  - Acceptance:
    - `cargo check --workspace --manifest-path rust/Cargo.toml` → exit 0
    - `cargo test -p olmr-registry --manifest-path rust/Cargo.toml` → 全绿（≥6 个用例）
    - `cargo tree --manifest-path rust/Cargo.toml -p olmr-registry --depth 1` → 直接依赖仅 `serde`/`serde_json`
    - `grep -cE '^\- \[ \] ' .omo/plans/rust-gateway-skeleton.md` 不减少；`test -f rust/DEPS.md && grep -qi "openssl" rust/DEPS.md`
  - QA: `cargo tree --manifest-path rust/Cargo.toml | grep -iE 'openssl|native-tls|libz-sys'` 无命中；`git status --short` 只新增 `rust/*`（不含 `target/`）；`rust/` 内 `grep -rniE 'sk-[a-z0-9]{8,}|api[_-]?key' rust/` 无真实密钥（只允许字段名）。
  - Commit: `feat(rust): 工作区骨架 + registry 快照/热读版本号（P1.1 T1）`
  - Recommended task executor category: deep-low

### Wave 2 — HTTP 服务 + `/health` `/` `/v1/models`（JSON/ETag/别名/插件卡形态）

- [x] 2. `olmr-gateway` 二进制：`/health`、`/`、`/v1/models` + 弱 ETag/304 + 别名/GP 透传/插件卡形态
  - What to do:
    - 新建 `crates/olmr-gateway/src/main.rs` + `src/lib.rs`（`build_router(state) -> axum::Router` 供单测）+ `src/cli.rs`：CLI `--config <path>` / `--port <u16>` / `--host <addr>`，缺省回落 env `GATEWAY_REGISTRY` / `GATEWAY_PORT`（默认 8100）/ `GATEWAY_HOST`（默认 `127.0.0.1`），`--config` 优先于 env（沙盒同时注 env 与占位符，两者都能起）；`GATEWAY_NAME` env 默认 `"NekoOLMR"`；启动时 `RegistryStore::new(path)` 失败 → stderr 打错误并 exit 2（对齐 `tools/conformance.py:725-726` 提前退出会打日志）。
    - `src/model_card.rs`：按 `gateway/gateway.py:3574-3590` 逐字段生成 `model_card(name, cfg)`（`context_length` 回落顺序 `ctx → tiers[].ctx 最大值 → 32768`；`capabilities` vision 判定 `mmproj` 或 `kind=="vision"`；`owned_by` 本地 `{GATEWAY_NAME}/local`、在线 `{GATEWAY_NAME}/{provider}`）。别名卡：`id/name/alias_of` 覆盖（`:3631-3636`）。GP 透传卡：读 `teams.<id>.kind=="gp"` 且 `passthrough==true` 时按 `gateway/gp_scope.py:101-151` 生成（默认 registry 无 → 空列表；单测用夹具覆盖）。插件卡：`pub fn plugin_card(row: &PluginRow) -> Value` 按 `gateway/gateway.py:6632-6657` 的字段集合构造，仅单测调用，运行时不联网、不产出任何插件模型。
    - `src/etag.rs`：`weak_etag(bytes) -> String`（`W/"<sha1 hex>"`）、`if_none_match` 精确串比较 → 304 空体 + 保留 `ETag` 头（对齐 `gateway/gateway.py:6667-6684`）。注意紧凑 JSON 序列化（`serde_json::to_vec` 无空格），`ensure_ascii=False` 语义（Rust 默认 UTF-8 不转义非 ASCII，等价）。
    - 路由（`axum`）：`GET /health` → `{status:"ok", backends:{}, config_version, config_mtime}`；`GET /` → `{service, ui:"/ui", models: Vec<模型名>, default, online_backends: Vec, dialects:{openai,anthropic,ollama,gemini}}`（dialects 文案照抄 `gateway/gateway.py:3601-3605`）；`GET /v1/models` → `{object:"list", data:[...]}`，顺序 = 可见模型（P1.1 不做隐藏模型，等价 `_visible_models` 全量）+ 各模型别名卡 + GP 透传卡，整体走 `weak_etag`。
    - 单测（`crates/olmr-gateway/tests/readonly_api.rs`，起 `TcpListener` 随机端口 + `tokio::spawn(axum::serve)`，用 `std::net::TcpStream` 手写 HTTP/1.1 请求，不引 `reqwest`）：
      1. `/health` 200 且 `status=="ok"`、`config_version` 为整数、`backends` 为对象；
      2. `/` 200 且含 `service/ui/models/dialects`，`ui=="/ui"`，`models` 含 registry 全部模型名；
      3. `/v1/models` 200，`object=="list"`，每条 `data[i]` 必含 `id/name/object` 且 `object=="model"`，字段集合与 `contracts/fixtures/v1_models.json` 的普通卡/别名卡一致（别名卡含 `alias_of`）；
      4. 弱 ETag：首个响应有 `etag` 头且形如 `W/"40位hex"`，带 `If-None-Match` 再请求 → 304 且 body 为空；
      5. 修改 registry 文件（加一个模型 + `version` 递增）后不重启进程，`/v1/models` 出现新模型、`/health.config_version` 递增。
    - 用 `~/.venvs/neko-test/bin/python` 跑契约校验（一次性，不落新脚本）：`python3 tools/conformance.py --cmd "rust/target/debug/olmr-gateway --config {registry} --port {port}" --only health,root,v1_models,etag_304 --json-out /tmp/rust-t2.json`。
  - Acceptance:
    - `cargo test -p olmr-gateway --manifest-path rust/Cargo.toml` → 全绿（≥5 个用例）
    - `cargo build --manifest-path rust/Cargo.toml -p olmr-gateway` 后 `python3 tools/conformance.py --cmd "rust/target/debug/olmr-gateway --config {registry} --port {port}" --only health,root,v1_models,etag_304` → `SUMMARY total=4 passed=4 failed=0`、exit 0
    - `~/.venvs/neko-test/bin/python - <<'PY'`（校验 schema）：起二进制于 8299 端口、请求 `/v1/models`，用 `tools/export_contract.py` 的 `validate(load_schemas()["model-card"], card)` 对每条 `data[]` 校验 → 打印 `[]`、exit 0
    - `cargo tree --manifest-path rust/Cargo.toml -p olmr-gateway --depth 1` → 直接依赖仅 `axum`/`tokio`/`serde`/`serde_json`/`sha1`/`olmr-registry`
  - QA: 响应字节对比 Python 基线：临时 `GATEWAY_REGISTRY=contracts/conformance/registry.json`（渲染 mock 端口无关，`/v1/models` 不依赖网络）起 Python 网关到 8298 与 Rust 到 8299，`curl -s` 两边 `/v1/models` 与 `/health` 做键集合 diff（值允许 `config_version` 额外字段、`backends` 为空）；`git status --short` 只新增 `rust/*`；`tools/export_contract.py --check` 与 `tools/route_inventory.py --check` 仍 exit 0（未改 Python）。
  - Commit: `feat(rust): /health /v1/models 只读面 + 弱 ETag（P1.1 T2）`
  - Recommended task executor category: deep-high

### Wave 3 — 静态 `/ui` + `/outputs` + `/api/ui/overview` 最小骨架（含 gzip）

- [x] 3. 静态资源 `/ui` `/ui/assets/*` `/outputs` 与 `/api/ui/overview` 最小骨架（gzip + ETag）
  - What to do:
    - `src/static_ui.rs`：`WEBUI_DIR` = env `OLMR_WEBUI_DIR` 或 `CARGO_MANIFEST_DIR/../../webui`（运行时用可执行文件相对定位：`<repo>/webui`，与 `gateway/gateway.py:6177` 同源；D11 嵌入留 P5）。`GET /ui` 与 `GET /ui/`：读 `index.html`，把 `/ui/assets/<asset>` 改写为 `?v=<mtime>`（对齐 `gateway/gateway.py:6396-6411`）；文件缺失 → 503 `{"error":"webui not built","expected":"<path>"}`。`GET /ui/assets/{*path}`：`canonicalize` 后必须位于 webui 根内（越界/不存在 → 404 `{"error":"not found"}`）；`.js` 相对 import 改写 `?v=<mtime>`（对齐 `gateway/gateway.py:6564-6581`）；`Cache-Control: no-cache, must-revalidate`；媒体类型 `.css/.html/.js/其他 octet-stream`。`GET /outputs/{*path}`：目录 = env `GATEWAY_OUTPUT_DIR` 或 `<repo>/outputs`（`gateway/gateway.py:5277-5278`），同样做根目录包含校验，目录不存在时 404（`check_dir=False` 语义）。
    - `src/overview.rs`：`GET /api/ui/overview` 最小骨架，12 个 required 键齐备且过 `contracts/schemas/overview.schema.json`：
      - `service`（`GATEWAY_NAME`）、`uptime_seconds`（进程真实启动秒数，整数）、`default`（registry `default`）；
      - `gpu: {"available": false, "error": null}`（P0.3 能力层在 Rust 侧尚未移植，明确降级）；
      - `t1: {"decision": {tier,ctx,need_mib,free_mib,budget_mib,want_ctx,running,vision,reasons,reserve_mib} 全零/false/[]，ladder: [], history: []}`；
      - `models`: 每个 registry 模型 = model_card + `cfg{backend,provider,ctx,quant,params,kind,estimate,host,file,vision}` + `runtime{static,online,running,port,active,idle_seconds,cooldown_seconds,pid}`（无后端进程 → `running:false, port:null, pid:null, active:0, idle_seconds:0.0, cooldown_seconds:0.0, static: 本地模型 true/在线 false, online: cfg.backend=="online"`）；
      - `sessions: []`、`blacklist: []`、`probes: {}`、`online: []`、`metrics: {entries: 0, max: 0}`、`metrics24h: {window_seconds: 86400, range:{since:null,until:null}, summary:{全零必填字段}, cache:{}, cost:{}}`（必填字段名从 `contracts/schemas/overview.schema.json` 的 `required` 取，不凭记忆）。
      - 响应头：`ETag` 弱 ETag（同 T2 的 `weak_etag`）；`Accept-Encoding` 含 `gzip` 且 body 长度 > 1024 字节时用 `flate2` gzip 压缩并加 `content-encoding: gzip`、`vary: accept-encoding`（对齐 `contracts/conformance/README.md` 的 gzip 探针与 `gateway/gateway.py:6686-6752` 输出口径）。
    - 单测（`crates/olmr-gateway/tests/static_and_overview.rs`）：① `/ui` 200 且 body 含 `/ui/assets/app.css?v=`；② `/ui/` 同 200；③ `/ui/assets/app.css` 200 + `text/css` + `Cache-Control`；④ `/ui/assets/../Cargo.toml`（编码与未编码两种）→ 404；⑤ `/outputs/x` 目录缺失 → 404；⑥ `/api/ui/overview` 200、12 键齐全、`models` 数 == registry 模型数；⑦ `Accept-Encoding: gzip` → `content-encoding: gzip` 且解压后与不压缩版 JSON 等值；⑧ `ETag`/`If-None-Match` → 304。
    - `rust/DEPS.md` 补 `sha1`（T2）与 `flate2`（T3）两行许可证/理由。
  - Acceptance:
    - `cargo test -p olmr-gateway --manifest-path rust/Cargo.toml` → 全绿（≥13 个用例）
    - `cargo build --manifest-path rust/Cargo.toml -p olmr-gateway` 后 `python3 tools/conformance.py --cmd "rust/target/debug/olmr-gateway --config {registry} --port {port}" --only health,root,v1_models,etag_304,ui_overview,gzip --json-out /tmp/rust-t3.json` → `SUMMARY total=6 passed=6 failed=0`、exit 0
    - `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8299/ui` = 200（临时起进程验证，结束后 kill）
    - `grep -n "flate2\|sha1" rust/DEPS.md` ≥ 2 行
  - QA: 与 Python 同源对比：`curl -s http://127.0.0.1:8298/ui`（Python）与 `:8299/ui`（Rust）的 asset 版本戳模式一致（`?v=<数字>`）；`/api/ui/overview` 用 `export_contract.validate` 校验打印 `[]`；`git status --short` 只新增 `rust/*`；`contracts/` 无改动（`git diff --stat contracts/` 空）。
  - Commit: `feat(rust): 静态 /ui /outputs + overview 最小骨架 + gzip（P1.1 T3）`
  - Recommended task executor category: deep-high

### Wave 4 — conformance 接入（`--impl rust`）与 P1.1 探针子集全绿

- [x] 4. `tools/conformance.py --impl rust` + `contracts/conformance/README.md` 用法 + P1.1 探针子集全绿证据
  - What to do:
    - `tools/conformance.py`：`:784` `choices=["python", "rust"]`；`Sandbox.start()` 增加 `elif self.impl == "rust":` 分支，argv = `[str(ROOT / "rust" / "target" / "release" / "olmr-gateway"), "--config", str(registry_path), "--port", str(self.port)]`；二进制不存在时 `raise RuntimeError("rust 实现未构建：先运行 cargo build --release --manifest-path rust/Cargo.toml -p olmr-gateway")`（`main()` 的 `except` 已打印并 exit 2，`:836-839`）；`:827` `impl_name = args.impl if args.impl else "cmd"`。不改变 `--cmd` 与 `--impl python` 行为。
    - `contracts/conformance/README.md`「`--impl python` / `--cmd TEMPLATE`」段与「实现入口约定」段补 `--impl rust` 一行（需先 `cargo build --release --manifest-path rust/Cargo.toml -p olmr-gateway`，默认跑全量 22 条，P1.1 只支持 `--only health,root,v1_models,etag_304,ui_overview,gzip`；其余 16 条预期 FAIL 归 P1.2–P2）。
    - `tests/test_conformance.py`：补 1 个离线用例（monkeypatch `Sandbox` 或直接 `build_parser().parse_args(["--impl","rust"])`）断言 `args.impl == "rust"` 且不启动进程；既有 22 条探针回归保持。
    - 跑证据并落盘：`.omo/evidence/rust-gateway-skeleton/T4-conformance-rust.json`（6 条子集报告）、`T4-conformance-python.json`（`--impl python --only health,root,v1_models,etag_304,ui_overview,gzip` 对照组）、`T4-conformance-rust-full.json`（全量 22 条，记录预期失败的 16 个 id 清单）。
  - Acceptance:
    - `cargo build --release --manifest-path rust/Cargo.toml -p olmr-gateway` → exit 0
    - `python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip --json-out .omo/evidence/rust-gateway-skeleton/T4-conformance-rust.json` → `SUMMARY total=6 passed=6 failed=0`、exit 0
    - `python3 tools/conformance.py --impl python --only health,root,v1_models,etag_304,ui_overview,gzip --json-out .omo/evidence/rust-gateway-skeleton/T4-conformance-python.json` → 6/6、exit 0（双跑并存未回归）
    - `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_conformance.py -q` → 全绿
    - `~/.venvs/neko-test/bin/python tools/route_inventory.py --check; echo $?` 与 `tools/export_contract.py --check; echo $?` → 均 `0`
    - 全量对照：`python3 tools/conformance.py --impl rust --json-out .omo/evidence/rust-gateway-skeleton/T4-conformance-rust-full.json`（exit 1 预期）→ 报告的 `failed` 集合 == 上述 16 个非 P1.1 探针 id（`v1beta_models,ui_metrics,ui_analysis,ui_billing,ui_settlement,net_status,ui_metrics_history,ui_storage,error_unknown_model,error_bad_json,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut`），无额外失败
  - QA: `ss -ltn | grep 8199` 无残留；`pgrep -fa olmr-gateway` 无残留；`git diff --stat` 只含 `tools/conformance.py`、`contracts/conformance/README.md`、`tests/test_conformance.py`（+ `rust/*` 既有新增）；`gateway/` 零改动；`bash tools/check.sh` 的 Python 部分不被破坏（若环境允许跑则记录结果）。
  - Commit: `feat(conformance): --impl rust 接入与 P1.1 只读子集全绿（P1.1 T4）`
  - Recommended task executor category: deep-low

### Wave 5 — 三平台构建矩阵 + 证据收尾

- [ ] 5. CI 三平台矩阵（Linux musl 静态 / macOS arm64+x86_64 / Windows best-effort）+ 本地验证与证据索引
  - What to do:
    - `.github/workflows/ci.yml` 新增 job `rust-skeleton`（不改既有 job）：
      - `matrix.include`：`{os: ubuntu-latest, target: x86_64-unknown-linux-musl, static: true}`、`{os: ubuntu-latest, target: aarch64-unknown-linux-musl, static: true, linker: aarch64-linux-gnu-gcc}`、`{os: macos-14, target: aarch64-apple-darwin}`、`{os: macos-13, target: x86_64-apple-darwin}`、`{os: windows-latest, target: x86_64-pc-windows-msvc, continue-on-error: true}`。
      - 步骤：`dtolnay/rust-toolchain@stable`（带 `targets:`）；`apt-get install -y gcc-aarch64-linux-gnu`（仅 aarch64 项，经 `CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER`）；`cargo test --workspace --manifest-path rust/Cargo.toml`（Linux/macOS/Windows 原生目标）；`cargo build --release --target <target> --manifest-path rust/Cargo.toml -p olmr-gateway`；musl 项额外 `file target/<target>/release/olmr-gateway | grep -q 'statically linked'` 与 `! ldd target/<target>/release/olmr-gateway 2>&1 | grep -q 'not a dynamic executable'` 反向断言（即 `ldd` 报 not a dynamic executable）。
      - `conformance` 步骤只在 `x86_64-unknown-linux-musl` 项跑：用该静态二进制跑 `python3 tools/conformance.py --cmd "rust/target/x86_64-unknown-linux-musl/release/olmr-gateway --config {registry} --port {port}" --only health,root,v1_models,etag_304,ui_overview,gzip`（`continue-on-error: false`）。
    - 本地脚本 `rust/scripts/check.sh`（POSIX sh）：`cargo check --workspace` → `cargo test --workspace` → `cargo build --release -p olmr-gateway` → `python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip` → 打印 `RUST CHECK OK`；缺 `cargo` 时打印 `cargo 未安装（工具链缺失，跳过 Rust 检查）` 并 exit 0（不阻断 Python 门禁；写进 `rust/README.md`）。
    - `rust/README.md`：工作区结构、构建/运行命令（`cargo run -p olmr-gateway -- --config gateway/registry.json --port 8100`）、本机工具链现状（`rustc 1.101.0`、无 `rustup` → 交叉目标仅 CI 验证）、P1.1 范围与非目标指引（§1.1 探针映射表）。
    - 证据落盘 `.omo/evidence/rust-gateway-skeleton/`：`T5-cargo-check.txt`、`T5-cargo-test.txt`、`T5-conformance-rust.json`、`T5-file-ldd.txt`（本机产物 `file`/`ldd` 输出；本机为动态 glibc 构建，如实记录）、`T5-ci-matrix.txt`（粘贴 workflow 的 matrix 段）、`README.md`（索引：命令 + 退出码 + 结论；注明 CI 未在本机执行、Windows 为 best-effort）。
  - Acceptance:
    - `cargo test --workspace --manifest-path rust/Cargo.toml` → 全绿
    - `sh rust/scripts/check.sh` → 末行 `RUST CHECK OK`
    - `ls .omo/evidence/rust-gateway-skeleton/` → 含 `README.md`、`T4-conformance-rust.json`、`T4-conformance-python.json`、`T4-conformance-rust-full.json`、`T5-cargo-check.txt`、`T5-cargo-test.txt`、`T5-conformance-rust.json`、`T5-file-ldd.txt`、`T5-ci-matrix.txt`（≥9 个文件）
    - `~/.venvs/neko-test/bin/python -c "import yaml,sys; d=yaml.safe_load(open('.github/workflows/ci.yml')); print([j for j in d['jobs']])"`（或 `grep -n "rust-skeleton" .github/workflows/ci.yml`）→ `rust-skeleton` job 存在且含 5 个 matrix 项
    - `grep -c "statically linked" .github/workflows/ci.yml` ≥ 1
  - QA: `git diff --stat .github/workflows/ci.yml` 只新增 job、不动既有 job；CI 不执行 `systemctl`/`launchctl`/`schtasks`；证据文件无密钥（`grep -riE 'sk-[a-z0-9]{8,}|secret|password' .omo/evidence/rust-gateway-skeleton/` 仅字段名）；`rust/target/` 不入库（`git status --short | grep target/` 空）；Windows job 标了 `continue-on-error: true`（对齐 A7）。
  - Commit: `ci(rust): 三平台构建矩阵 + 本地检查脚本 + 证据（P1.1 T5）`
  - Recommended task executor category: deep-low

## 5. Final verification wave

- [ ] F1. Plan compliance：5 个 todo 全 `[x]`；每 todo 有实现 commit + `.omo/evidence/rust-gateway-skeleton/` 证据文件；`git log --stat` 显示改动只落在 `rust/*`（不含 `rust/target/`）、`tools/conformance.py`、`contracts/conformance/README.md`、`tests/test_conformance.py`、`.github/workflows/ci.yml`、`.omo/evidence/rust-gateway-skeleton/*`、`.omo/plans/rust-gateway-skeleton.md`；**不含** `gateway/registry.json`（工作区原有 `M` 保持原样）、`gateway/gateway.py`、`contracts/schemas/*`、`contracts/fixtures/*`、`contracts/routes.json`、`contracts/conformance/probes.json`、`contracts/conformance/registry.json`。
- [ ] F2. 可复现全绿：`cargo test --workspace --manifest-path rust/Cargo.toml` 全绿；`cargo build --release --manifest-path rust/Cargo.toml -p olmr-gateway` exit 0；`python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip` 连跑两次 exit 0 且 `failed==0`；`python3 tools/conformance.py --impl python --only health,root,v1_models,etag_304,ui_overview,gzip` 6/6；`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_conformance.py -q` 全绿；`python3 tools/route_inventory.py --check` 与 `python3 tools/export_contract.py --check` 均 exit 0；结束后 `ss -ltn | grep 8199` 与 `pgrep -fa olmr-gateway` 无残留。
- [ ] F3. 安全/边界：直接依赖 ≤ 20 且 `cargo tree --manifest-path rust/Cargo.toml | grep -iE 'openssl|native-tls|libz-sys'` 无命中（`rust/DEPS.md` 每条有许可证与理由）；`rust/` 与证据文件无密钥（`grep -riE 'sk-[a-z0-9]{8,}|secret|password'` 仅字段名）；未改 Python 网关与冻结契约（`git diff --stat -- gateway/ contracts/` 为空，仅 `contracts/conformance/README.md` 文档段除外）；无 `OLMR_EDGE`/路由开关/切流代码（`grep -rn "OLMR_EDGE" rust/` 空）；`/api/ui/overview` 不伪造指标（`sessions/blacklist/online` 为空数组、`metrics.entries==0`、`gpu.available==false`）；静态路径穿越单测存在且 `/ui/assets/../` 返回 404；`/v1/models` 与 `/api/ui/overview` 响应通过 `contracts/schemas/` 校验（`[]`）。

## 6. 依赖矩阵

| Todo | Depends on | Blocks |
|---|---|---|
| 1（工作区 + registry 快照/热读 + DEPS） | — | 2, 3, 4, 5 |
| 2（`/health` `/` `/v1/models` + ETag） | 1 | 3, 4 |
| 3（静态 `/ui` `/outputs` + overview 骨架 + gzip） | 1, 2 | 4 |
| 4（conformance `--impl rust` + 子集全绿） | 2, 3 | 5 |
| 5（三平台 CI 矩阵 + 证据） | 1, 2, 3, 4 | F1–F3 |
| F1–F3 | 5 | — |

> 与其它子计划的依赖：P0.1 `contract-export`、P0.2 `conformance-harness` 已冻结（本计划只改 `tools/conformance.py` 的 `--impl` 分支与 README 用法段，不改 `probes.json`/`schemas`/`fixtures`/`routes.json`）。P1.2 `rust-proxy-streaming` 消费本计划的 `olmr-gateway` 路由骨架、`weak_etag`、`RegistryStore` 热读；P1.3 `rust-dialects` 补齐 `v1beta_models`；P1.5 `rust-costing-metrics` 把 `/api/ui/overview` 骨架换成真实数据并补 `ui_*` 探针；P1.8 `shadow-cutover` 才加 `OLMR_EDGE` 切流；P5 静态打包再把 `webui/` 嵌入二进制（D11）。

## 7. 风险与回滚

- **风险 1**：本机**无 `rustup`**（`which rustup` 空，只有系统 `cargo/rustc 1.101.0`），无法本地验证 musl/aarch64/macOS/Windows 目标；CI 是唯一交叉验证通道，本机只能 `cargo check/test` 原生目标。缓解：T5 的 `rust/scripts/check.sh` 缺 `cargo` 时明确跳过并 exit 0（不阻断 Python 门禁）；CI 用 `dtolnay/rust-toolchain@stable` 自带 rustup；证据如实记录本机为动态 glibc 构建，静态断言只在 CI 的 musl 项执行；§1 目标 5 写明 Windows best-effort（`continue-on-error`）。
- **风险 2**：`--impl rust` 启动用 `cargo run` 会在沙盒 60s 健康等待内冷编译超时。缓解：`--impl rust` 只用**预构建 release 二进制**（`rust/target/release/olmr-gateway`），缺失时明确报错并给 `cargo build --release` 命令；验收第一步先构建；`HEALTH_WAIT_S` 不改（避免动 P0.2 冻结行为）。
- **风险 3**：`/api/ui/overview` 最小骨架可能被误当真实数据面（空数组/零值），或被 P1.5 遗忘。缓解：§3 明确「不伪造指标」；`rust/README.md` 与 `contracts/conformance/README.md` 写明 P1.1 只支持 6 条探针子集、其余 10 条只读探针归 P1.2/P1.5/P2；T4 全量报告的 `failed` 集合白名单强制核对，防止「悄悄失败」或「悄悄伪造通过」。
- **风险 4**：v2 registry 派生（`providers` 基座 + 子覆盖 diff + `policy_global` 深合并 + `enabled:false`）实现与 Python 有偏差，导致 `/v1/models` 少/多模型。缓解：T1 单测用 `contracts/conformance/registry.json` 形态的最小 v2 夹具（6 个 `conf-*` + 继承字段）+ `enabled:false` 用例；T2 QA 用临时 `GATEWAY_REGISTRY=contracts/conformance/registry.json` 起 Python 与 Rust 做 `/v1/models` 键集合 diff；生产 registry（`gateway/registry.json` 有未提交改动）只读不写。
- **风险 5**：ETag/gzip 口径与 Python 不完全一致（弱 ETag 的 sha1 输入字节、gzip 触发阈值 1024 字节、`vary` 头）导致 `etag_304`/`gzip` 探针红。缓解：`etag_304` 只要求「有 `etag` 头 + 带 `If-None-Match` 回 304 空体」，不锁算法；gzip 阈值按 `contracts/conformance/README.md` 的 >1024 字节实现，且 T3 单测断言「压缩前后 JSON 等值」；T4 报告落盘可回看。
- **风险 6**：静态文件目录穿越与 Windows 路径分隔符（`canonicalize` 返回 `\\?\` 前缀）导致 404 误判或越界。缓解：先 `canonicalize` 根目录与目标再 `starts_with` 比较（两边都规范化）；单测覆盖 `../`、编码 `%2e%2e/`、绝对路径；CI 矩阵含 `windows-latest`（best-effort）。
- **风险 7**：行号漂移与并行会话改动——证据采集时 `gateway/gateway.py` 行号以当前工作区为准，`M gateway/registry.json` 可能继续被其它会话修改。缓解：§2 已声明行号口径；每个 todo 的 QA 要求实施前 `grep -n` 重新定位；Rust 只按**函数/字段语义**对齐，不依赖行号；F1 明确排除 `gateway/registry.json`。
- **风险 8**：新增依赖超出 A6 预算或带进 OpenSSL。缓解：`rust/DEPS.md` 白名单 + `cargo tree | grep -iE 'openssl|native-tls|libz-sys'` 门禁（T1/T2/F3）；`flate2` 显式 `default-features=false, features=["rust_backend"]`；直接依赖数 6（axum/tokio/serde/serde_json/sha1/flate2）≤ 20。
- **回滚**：全部改动为新增目录 `rust/`（`Cargo.toml`/`Cargo.lock`/`crates/`/`scripts/`/`README.md`/`DEPS.md`/`.gitignore`）+ 三个文件局部修改（`tools/conformance.py` 的 `--impl` 分支、`contracts/conformance/README.md` 用法段、`tests/test_conformance.py` 一个离线用例）+ `.github/workflows/ci.yml` 一个新增 job + `.omo/evidence/rust-gateway-skeleton/`；按 todo 单笔 `git revert` 即可，无数据迁移、无服务安装、不触碰 `gateway/registry.json` 与契约 golden；生产 8100 仍由 Python 提供（无切流，回滚零影响）。
