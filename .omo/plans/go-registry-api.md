# go-registry-api — P2.3 Go 控制面（registry 读写 + `/api/ui/*` + settings 热更新 + webui 静态托管）（rust-go-migration 子计划）

- **slug**: `go-registry-api`
- **parent**: `.omo/drafts/rust-go-migration.md`（P2.3；GAP-1 / GAP-3 / GAP-5 / C5 / A1 / A7 / D1 / D2 / D5 / D8 / D9 / D11 / D12 / IS-1 / IS-4 / IS-6 / IS-8）
- **intent**: clear
- **review_required**: false
- **status**: plan-written
- **approved**: 2027-01-02（用户指示按计划推进 P2.3；Q1–Q2 / Q4–Q8 按推荐默认 ⇒ Q1=A1：Rust=数据面、Go=控制面/网络层/进程编排）
- **workspace_root**: `/home/miao/Projects/NekoOLMR`
- **baseline_commit**: `cc04d11`（HEAD 以 `git rev-parse --short HEAD` 为准；证据采集时工作区 `gateway/registry.json`、`docs/NET-LAYER.md`、`go/internal/process/*`、`rust/crates/olmr-gateway/src/lib.rs` 为其它会话已修改状态，**不得触碰**）
- **scope**: 只新增 `go/internal/{registry,settings,ctrlapi,teams,gp,policy,degenerate,plugins,proxymode,bluegraph,configapi,blueprints,catalog,about,webui}`、`go/cmd/olmr-gateway`、`go/scripts/{sync-webui.sh,build.sh}`（增量）、`tools/export_registry_goldens.py`、`tools/export_settings_goldens.py`、`go/**/testdata/*`、`.github/workflows/ci.yml` 六目标循环加 `olmr-gateway` 一行、证据 `.omo/evidence/go-registry-api/`；不改 `gateway/`、`webui/`、`contracts/`、`net/`、`deploy/`

---

## 0. 用户需求（逐字，不可改写）

> 「后端分步骤分别迁移到rust和go并进行多平台预留。同时最大程度减少外部依赖，但不允许功能降级。
> 同时建造一个mihomo分支nekomo，分别迁移到rust和go并进行多平台预留，最大程度减少外部依赖，高效轻量但不允许功能降级，且尽可能减少内存占用。
> 超大型任务规划，先制作plan draft。」
>
> 「决策。中后期软件要做成可分发打包的静态软件，不可能要求其他机器都自备带库，且能即开即用。python逐步会退出」

draft 对本子计划的定义（`.omo/drafts/rust-go-migration.md:143`，非用户原话）：

> P2.3 `go-registry-api`：registry 读写（同 schema）、`/api/ui/*` 45 路由（若 Q1=Go 控制面）、settings 热更新、静态托管 webui。

draft 已定前提（本计划直接消费，不再重问）：D8 语言分工（`.omo/drafts/rust-go-migration.md:99`，Q1 默认 A1）；D9 registry 单事实源 + 单写者（`:100`）；D11 静态可分发打包（`:102`）；D12 Python 逐步退出（`:103`）；IS-6 `OLMR_EDGE` 单开关回退（`:34`）；IS-8 同一套 conformance 证明等价（`:36`）。P2.1 `go-net-port`（`go/` 模块 + 12 包）与 P2.2 `go-process-supervisor`（`internal/{process,supervisor,svcgen,backendmgr,netlayer,platform}`，计划已写、工作区进行中）是本子计划前置；Rust P1.1 `rust-gateway-skeleton` 已交付 `/health`、`/v1/models`、`/ui` 静态（只读，不写 registry）。

## 1. 目标

在 `go/`（module `neko-olmr/go`，Go ≥ 1.22，**第三方依赖仍仅 `gopkg.in/yaml.v3`**，CGO_ENABLED=0）内满足：

1. **registry 读写同 schema（D9 / D1）**：`internal/registry` 提供 `Load(path) (*Registry, error)` / `(*Registry).Save() (backup string, err error)`，逐项等价于 `gateway/registry.py:98` 的 `Registry`：v1（无 `providers` 键，原样写回、绝不创建 `providers` 键）与 v2（`providers` 为在线模型真源，`models` 为派生镜像；`Save()` 先 `_resplit_v2` 再重算镜像）双模；`save()` 先备份旧内容到 `registry.json.bak-<stamp>`（同秒冲突加 `-<n>`），`version` 递增（`version > CURRENT_SCHEMA_VERSION(1)` 时保持不递增并记警告），`json.dumps(indent=2, ensure_ascii=False) + "\n"` 等价字节写盘（保序 JSON 对象 + `json.Number` + `SetEscapeHTML(false)`），原子 `tmp.replace`，失败回滚内存 `version/data`，备份轮转保留最近 10 份；`LIFT_CANDIDATES`（`backend/base_url/key_path/proxy/retry/limits/notify/accounts`，`model_prefix` 不自动提升）、`FROZEN_FIELDS`（`base_url/key_path/proxy/dialect` 模型级不可覆盖）语义一致；模型/提供者/团组等变更原语与冲突/缺失错误（`RegistryConflict`/`RegistryMissing`）一致。
2. **单写者保护（D9）**：进程持有 `<registry>.lock` 排他锁（POSIX `flock`、Windows `LockFileEx`，仅 stdlib `syscall`）；拿不到锁 → 启动为只读模式，所有写请求返回 409 `{"error": "registry 写者不是本进程（D9 单写者）"}`，读路由照常；P2.3 **不切流**，生产 `gateway/registry.json` 仍归 Python 写（切流在 P4 `OLMR_EDGE=go`）。
3. **控制面 HTTP 服务**：新增二进制 `go/cmd/olmr-gateway`（`--config <registry.json>` `--port <n>` `--bind <addr>` `--webui <dir>` `--data-plane-url <url>`；默认 `GATEWAY_PORT`/8100、`127.0.0.1`、`GATEWAY_REGISTRY`、`OLMR_DATA_PLANE_URL`），**端口上应答全部 45 条 `/api/ui/*` 路由**：29 条 Go 原生（状态在 registry.json / 文件系统 / Go 进程监督），16 条代理到数据面 `OLMR_DATA_PLANE_URL`（metrics/analysis/billing/settlement/logs/notifications/overview/model-health/storage 等运行态，归 Rust 数据面 P1.5/P1.6）；归属表见 §2.7。
4. **settings 热更新**：`internal/settings` 逐项移植 `gateway/gateway.py:9924-9978` 的 `_SETTINGS_SPEC`（**51 项**、8 组，类型 `bool|float|int|model|select`）、`_SETTINGS_GROUP_LABELS`（`:9980`）、`_SETTING_TARGETS`（`:9990`）；`POST /api/ui/settings` 全有或全无校验（中文报错文案一致）→ 持久化进 `registry.json`（`settings` 子对象 + `idle_seconds` 顶层，`idle_seconds` 不落 `settings` 副本）→ **热应用**到 Go 进程内运行时旋钮（`lan_access` 影响 Host 检查、`idle_seconds` 影响本地后端空闲回收）→ 返回 `{"ok": true, "applied": {...}, "values": {...}}`；数据面旋钮（metrics/telemetry/billing/mt_*）只落盘，由数据面按 registry `version` 热读；启动时 `ApplyPersisted()` 等价 `_apply_persisted_settings`（`:10115`，调用点 `:2302`），非法值记警告跳过。
5. **中间件与头语义等价**：Host 白名单/局域网开关（`_host_check` `:6514`）、写端点 JSON 校验（`_csrf_json_write` `:6537`，`_CSRF_JSON_PREFIXES` `:6533`）、请求体上限 32 MiB（`_body_size_cap` `:6547`，`_MAX_BODY_BYTES` `:6430`，`NEKO_MAX_BODY_BYTES` 可覆盖）、gzip（≥1024 字节且非 `text/event-stream`）、弱 ETag `W/"<sha1>"` + `If-None-Match`→304（`_etag_json` `:6682`）、坏 JSON 结构化 400（`_bad_json_handler` `:2346`）、`/ui*` `Cache-Control: no-cache, must-revalidate`（`_ui_no_cache` `:6434`）；状态码与 `{"error": ...}` 中文文案逐字一致。
6. **webui 静态托管（D11）**：`GET /ui`（入口 HTML 重写 `/ui/assets/<asset>?v=<mtime>`）、`GET /ui/`、`GET /ui/assets/{asset:path}`（realpath 包含性检查、`.js` 相对 import 追加 `?v=`、`.css/.html/.js/其他` media type、404 `{"error": "not found"}`）、`GET /ui/{frag:path}`→307 `/ui#{frag}`（必须注册在 `/ui/assets/` 之后）、缺 `index.html` → 503 `{"error": "webui not built", "expected": ...}`；资源 `go:embed` 进二进制（`all:assets`），磁盘目录 `--webui` 覆盖时用 mtime（与 Python 一致），嵌入模式用内容 sha1 短串作 `?v=`（embed FS 无 mtime，语义等价、值不同，记账为已知偏差）。
7. **跨平台静态与可测**：`linux/darwin/windows × amd64/arm64` 六目标 `CGO_ENABLED=0` 构建通过；`go vet ./... && go test ./... -count=1` 全绿；goldens 对拍脚本可重生成（`tools/export_registry_goldens.py --check`、`tools/export_settings_goldens.py --check`）；conformance 沙盒 `--cmd` 跑通 `health` 探针，未覆盖探针按预期 FAIL 列表记账；证据落 `.omo/evidence/go-registry-api/T1.txt … T5.txt`。
8. **零回归**：不改 `gateway/`、`webui/`、`contracts/`、`net/`、`deploy/`；Python 侧 pytest 全绿；新增依赖 0 个（`go list -m all` 仍仅 `neko-olmr/go` + `gopkg.in/yaml.v3`）。

## 2. 现状（代码事实，带出处）

> **行号口径**：以下行号以证据采集时工作区 `cc04d11` 为准（`contracts/routes.json` 与 `docs/CONTRACT.md` 行号已由 `b80b807` 同步）；实施前请用 `grep -n` 重新定位，勿把行号当稳定锚点。

### 2.1 Go 既有
- `go/go.mod`：`module neko-olmr/go`、`go 1.22`、唯一第三方 `gopkg.in/yaml.v3 v3.0.1`；CGO_ENABLED=0。`go/internal/` 已有 12 包（constants/ctlclient/genconfig/ipcheck/linkparser/log/nodeguard/preflight/process/store/subscriptions/supervisor）+ `go/cmd/olmr-netctl`；**注意 `go/internal/store` 是 net 层 config.yaml/state.json 读写，不是网关 registry.json**。**不存在** `internal/{registry,settings,ctrlapi,...}`、`cmd/olmr-gateway`、`internal/webui`。
- `go/scripts/build.sh` 目前只构建 `./cmd/olmr-netctl`（六目标 → `go/dist/<os>_<arch>/`）；`.github/workflows/ci.yml` `go-net` job（`:128-170`）：矩阵 os×goarch、`go vet ./...`、`go test ./... -count=1`（仅 amd64）、`CGO_ENABLED=0 go build ./...`、六目标循环只 build `./cmd/olmr-netctl`、`go list -m all` ≤3 第三方；windows `continue-on-error`。
- `go/internal/backendmgr`（P2.2 T2）提供 `Ensure/Stop/Reap/List`；`go/internal/netlayer`（P2.2 T4）对齐 `gateway/netctl.py`。P2.2 计划 §6 依赖矩阵写明「P2.3 `go-registry-api`（`/api/net/*` HTTP 路由挂到 `netlayer`）」——**本计划范围不含 `/api/net/*`**（见 §3 登记）。

### 2.2 Python registry（`gateway/registry.py`，696 行，纯逻辑，不 import fastapi/httpx）
- 模块文档串：v1（无 `providers` 键）`models` 为真源、`save()` 原样写回绝不创建 `providers` 键；v2（有 `providers` 键）`providers` 为在线模型真源、`models` 为派生镜像、`save()` 先 re-split 再重算镜像并原子写盘；不变量：任何模式下派生 `models()` 与旧 `models` 逐字段相等。
- 常量：`LIFT_CANDIDATES = ("backend","base_url","key_path","proxy","retry","limits","notify","accounts")` `:30-31`（`model_prefix` 故意不自动提升）；`CURRENT_SCHEMA_VERSION = 1` `:36`；`FROZEN_FIELDS = frozenset({"base_url","key_path","proxy","dialect"})` `:41`；`_stamp()` `:49`；`RegistryConflict` `:90`、`RegistryMissing` `:94`；`class Registry` `:98`（`__init__(path, data)` 置 `last_backup=None`、`version` 取非负 int、`has_providers` 时 `_validate_overrides()`；dict 语义 `get/setdefault/__getitem__/__setitem__/__contains__`；`_resplit_v2` `:293`）；`_backup_path()` `:367`（`f"{name}.bak-{stamp}"`，同秒冲突加 `-{n}`）；`save()` `:376-418`（备份旧内容 → 若 `version > CURRENT_SCHEMA_VERSION` 记警告不递增，否则 `version+1` 并写 `data["version"]` → 写 `.{name}.tmp` 后 `tmp.replace(path)` → 失败回滚内存 `version`/`data` 并删 tmp → `_prune_backups(keep=10)` `:420`）；`load(path)` `:675`。
- `gateway/gateway.py`：`REG_PATH = resolve_file("registry.json", "GATEWAY_REGISTRY", default=os.path.join(_HERE, "registry.json"))` `:82`、`_ORIG_REG_PATH` `:85`、`_REGISTRY_WRITE_LOCK = _state.registry_write_lock` `:86`、`REG = _registry_load(REG_PATH)` `:278`。
- 活体 `gateway/registry.json`（**只读**）：顶层键 `[default, idle_seconds, port_pool, models, image_models, video_models, templates, tool_mode, providers, teams, blueprints, plugins, version, settings, provider_groups]`；`version=2`、`default="gemini-2.5-pro"`、`idle_seconds=180.0`；`models=50`、`providers=4`、`teams=30`、`image_models=10`；`settings` 现有 16 键。
- `contracts/schemas/registry.schema.json`（draft 2020-12）：顶层 `required` 15 键（同活体顶层键集合）；`models` 每项 required `[backend, kind]`，允许扩展字段（`additionalProperties: true`）。

### 2.3 Python registry 路由与写路径
- `GET /api/ui/registry` `:8244` `ui_registry` `:8245`：`runtime` 每后端来自 `_backend_runtime(n)` `:6390`（8 键 `static/online/running/port/active/idle_seconds/cooldown_seconds/pid`；MODELS 有而 BACKENDS 无时返回全降级默认值）；`data = REG.data`，teams 标签存在时附 `online_groups`；返回 `_etag_json(request, {"registry": data, "runtime": runtime})` `:8260`。
- `_registry_save()` `:8263-8287`：`with _REGISTRY_WRITE_LOCK: REG.save()`；`_invalidate_cfg_cache()` `:2511`；清 `ONLINE_PROBE`、`_OVERVIEW_CACHE`；返回 `REG.last_backup` 路径（无备份为空串）。
- `POST /api/ui/registry` `:8786` `ui_registry_edit` `:8787`：`op=set-tool-mode`（`MODALITY_TOOL_MODES = ("inject","passthrough","none")` `:5291`，否则 400 `mode 须为 inject|passthrough|none`，成功 `{ok, op, tool_mode, backup}`）；meta ops `add-online-group|remove-online-group|rename-group|clone-group|save-template|remove-template` → `_registry_meta_op` `:8317`；模型 ops `add|update|remove` × `-model`/`-image-model` 经 `_validate_model_op(core, name, cfg, *, is_image)` `:8667` 再走 `_registry_model_write`（`/api/ui/registry` 与 `/api/ui/providers` 共用，注释 `:8714`）；未知 op → 400 `unknown op '<op>'`。错误语义：image 已存在 409 `"{name} 已存在于 image_models"`、不存在 404 `"{name} 不在 image_models"`；删默认模型 409 `"不能删除默认模型（先 pin-default 换一个）"`；带 providers 时改 FROZEN 字段 400 `"FROZEN 字段 [...] 不可经模型级覆盖修改（须走父级 provider update：op=update，name=provider id）"`；写盘 OSError → 500 `"写盘失败: ..."`；成功 `{ok, op: "<core>-model"|"<core>-image-model", name, section, backup}`。
- `GET /api/ui/providers` `:9105` `ui_providers` `:9106`：`REG.providers_view()` 每 provider 附 `models`（resolved + `overrides` 排序）、`health = _provider_health(children)` `:8820`（无 METRICS 数据 → `None`）、`builtin`（`_BUILTIN_PROVIDERS` 4 个）、`enabled`、`provider_group`；顶层 `{providers, count, groups}`。`POST /api/ui/providers` `:10798`：`op=add|update|remove|add-group|...|add-model|update-model|remove-model|restore-inherit`。
- `GET /api/ui/keys` `:8916` → `_keys_view()`；`POST /api/ui/keys` `:8997`（`op=test|sync-models|...`，含 `_public_url_allowed` 私网/回环/元数据地址拦截 400 `base_url 不允许（私网/回环/元数据地址）`）；`GET /api/ui/check-key` `:8449`（仅 `~/.secrets/` 内路径、resolve 后校验、不返回 key 内容）；`POST /api/ui/policy` `:10589`（`get-global|set-global|reset-global`）；`GET/POST /api/ui/rules` `:9812/:9856`（`apply|set-provider|clear-provider`）；`GET/POST /api/ui/teams` `:9228/:10726`（`update|probe|manual`，`_TEAM_EDIT_FIELDS` 白名单）；`GET /api/ui/blueprints` `:9618` / `POST` `:9680`（`validate|save|delete|apply-provider|apply-team`；`BUILTIN_BLUEPRINTS` `:9436`、`_blueprint_store()` `:9472`、`_validate_blueprint_spec` `:9500`）；`GET/POST /api/ui/plugins` `:11459/:11465`（写 `registry.plugins.<id>.enabled`）；`GET /api/ui/gp/propose` `:9127`、`POST /api/ui/gp/apply` `:9138`、`POST /api/ui/gp/refresh` `:9156`（`gateway/gp.py` 204 行 + `gp_scope.py` 195 行）；`GET/POST /api/ui/config/{schema,handbook,lint,complete}` `:9641/:9647/:9665/:9653`（`gateway/config_api.py` 283 行 + `gateway/bluegraph.py` 373 行）；`GET /api/ui/opencode-catalog` `:8479`（`_load_opencode_catalog` `:8400`）；`GET /api/ui/model-cost-db` `:10444`（`_COST_DB_FILE` `:10332` = `gateway/model_costs.json`）；`GET /api/ui/about` `:7367`（`_about_info` `:7325`：`git` 7 键 + `patches`/`uncommitted`/`runtime{python,started_at,uptime_s}`，`_ABOUT_CACHE` 缓存）。
- `POST /api/ui/action` `:8187` `ui_action`：`start`（`ensure(name)`，未知 404 `unknown backend <name>`）、`stop`、`pin-default`（写 `REG["default"]` + `_registry_save()`，写盘失败 `{ok:false, warning:"in-memory only: ..."}`）、`clear-sessions`/`clear-blacklist`/`clear-metrics`（运行态计数）、`probe-online`（`_probe_online(target)`）；未知动作 400 `unknown action <action>`。
- 数据面运行态（本计划**代理**，不移植）：`GET /api/ui/overview` `:6701`、`metrics` `:7842`、`metrics/history` `:7855`、`analysis` `:7916`、`billing` `:10305`、`billing/fx/refresh` `:10321`、`settlement` `:10480`、`logs` `:7381/:7400`、`notifications` `:11034/:11044/:11050`、`model-health` `:9781/:9797`、`storage` `:7209/:7242`（`_storage_snapshot` `:7136`）。

### 2.4 Python settings（`gateway/gateway.py`）
- `_SETTINGS_SPEC` `:9924-9978`（**51 项**，`ast.literal_eval` 可读；类型集合 `bool/float/int/model/select`；组：system/local/telemetry/billing/mt_img/mt_video/mt_gen/mt_net）；`_SETTINGS_GROUP_LABELS` `:9980`（8 组中文标签）；`_SETTING_TARGETS` `:9990`（8 项：`metrics_max/METRICS_MAX:int`、`metrics_flush_s/METRICS_FLUSH_MIN_S:float`、`session_ttl_s/SESSION_SEEN_TTL:float`、`team_probe_cooldown_s/TEAM_PROBE_COOLDOWN:float`、`model_hide_after/MODEL_HIDE_AFTER:int`、`model_hide_ttl_s/MODEL_HIDE_TTL_S:float`、`t1_reserve_mib/T1_RESERVE_MIB:int`、`lan_access/LAN_ACCESS:bool`）。
- `_settings_values()` `:10002`（targets 全局值 + `idle_seconds` 顶层 + `_telemetry_cfg()` `:1145` + 组名 `mt_*`/`billing` 取 `REG.settings` 或 spec 默认）；`_mt_image_model_ids()` `:10024`；`_coerce_setting(item, raw)` `:10045`（bool 接受 `1/true/on/yes/0/false/off/no/''`；select 须在 `options`；model 须 `inherit` 或图像模型 id；数值范围检查；中文 `ValueError`）；`_apply_settings(changes, *, persist=True)` `:10075`（`changes 不能为空`、`未知设置项: ...`、先全量 coerce 再应用、`idle_seconds` 写顶层不进 `settings`、telemetry 键走 `_telemetry_apply_cfg` `:1158`、`metrics_max` 触发 `_compact_metrics`、`persist` 时 `data.setdefault("settings", {}).update(patch)` 后 `_registry_save()`）；`_apply_persisted_settings()` `:10115`（启动 `:2302` 调用；读 `REG.settings` 排除 `idle_seconds`；非法值记 `[settings] 忽略无效持久设置: ...`）。
- `GET /api/ui/settings` `:10555` `ui_settings_view` `:10556`：`{"groups": [{"id","label","items": [{**item, "value", "default", (type=="model" → "options": ["inherit", *ids])}]}], "values": values, "hot": True}`；`POST /api/ui/settings` `:10574` `ui_settings_edit` `:10575`：坏 JSON 400 `无效 JSON`；`ValueError` 400 `{"error": str(exc)}`；`OSError` 500 `写盘失败: ...`；成功 `{"ok": True, "applied": applied, "values": _settings_values()}`。测试期望见 `tests/test_settings_api.py`（75 行，含 `idle_seconds` 单源、`settings` 副本忽略）。

### 2.5 Python webui 静态 + 中间件
- `WEBUI_DIR = os.path.join(_REPO, "webui")` `:6192`；`webui/index.html` 引用 `/ui/assets/app.css`（`:28`）、`/ui/assets/ui/bind.js`（`:1432`）。
- `_ui_entry_html()` `:6411`（正则 `/ui/assets/([A-Za-z0-9_./-]+)` → `/ui/assets/<asset>?v=<mtime int>`）；`_MAX_BODY_BYTES` `:6430`；`_ui_no_cache` `:6434`；`_DEFAULT_ALLOWED_HOSTS = ("127.0.0.1","localhost","[::1]","::1")` `:6445`、`_allowed_hosts()` `:6448`；`_host_check` `:6514`（403 文案：`缺少 Host 头` / `局域网访问未开启（设置 → 系统 → 开放到局域网）` / `Host 不允许：<h>` / `来源地址不允许：<h>`）；`_CSRF_JSON_PREFIXES = ("/api/ui/", "/api/plugins/", "/api/net/")` `:6533`、`_csrf_json_write` `:6537`（415 `写端点要求 Content-Type: application/json`）；`_body_size_cap` `:6547`（413 `请求体超过上限 <N> 字节`）；`_bad_json_handler` `:2346`；`_etag_json` `:6682`（`W/"<sha1>"`）。
- 路由：`@app.get("/ui")` `ui_index` `:6559/:6560`；`app.add_api_route("/ui/", ui_index, methods=["GET"])` `:6573`；`@app.get("/ui/assets/{asset:path}")` `:6598`（`_versioned_js` `:6582`、media type `.js→application/javascript`/`.css→text/css`/`.html→text/html`/其余 `application/octet-stream`、headers `Cache-Control: no-cache, must-revalidate`、越界/缺失 404 `{"error": "not found"}`）；`app.mount("/outputs", StaticFiles(...))` `:6610`（**非本计划**）；`@app.get("/ui/{frag:path}")` `:6616` → 307 `/ui#{frag}`。

### 2.6 契约资产
- `contracts/routes.json`：`count=89`、`meta.source="gateway/gateway.py"`；其中 `/api/ui/*` **45 条**（行号见 §2.7 表）；`/ui` GET `ui_index:6559`。
- `contracts/schemas/*.json` 10 个 + `README.md`；`contracts/fixtures/` 16 fixtures + `manifest.json`（`schema_count:10, route_count:89`）；`tools/route_inventory.py --check`、`tools/export_contract.py --check`、`bash tools/check.sh`。
- `contracts/conformance/probes.json` 22 探针：只读 16（含 `health` GET `/health`→200、`root`、`v1_models`、`v1beta_models`、`ui_overview`(schema overview)、`ui_metrics`(schema metrics)、`ui_analysis`(schema analysis)、`ui_billing`(schema billing)、`ui_settlement`(schema settlement)、`ui_metrics_history`、`ui_storage`、`etag_304`、`gzip`(GET `/api/ui/overview`)）+ 沙盒 6；`tools/conformance.py --impl` 仅 `python|rust`，Go 走 `--cmd "<bin> --config {registry} --port {port}"`（占位符 `{python}/{registry}/{port}/{home}`）；沙盒 `/health` 轮询 60s。
- `tests/`：`test_registry_v2.py`、`test_registry_schema.py`、`test_registry_version.py`、`test_settings_api.py`、`test_mt_settings_schema.py`、`test_multi_tools_settings.py`、`test_route_inventory.py`、`test_contract_schemas.py`、`test_contract_export.py`（156 个测试文件总量）。

### 2.7 `/api/ui/*` 45 条路由归属划分（P2.3 定案：29 原生 + 16 代理）

| # | Method Path | 归属 | 依据（handler:行） |
|---|---|---|---|
| 1 | GET `/api/ui/registry` | Go 原生 | `ui_registry:8244`（runtime 本地后端取自 P2.2 `backendmgr`；在线后端静态降级，不依赖数据面） |
| 2 | POST `/api/ui/registry` | Go 原生 | `ui_registry_edit:8786`（`_registry_model_write` 语义） |
| 3 | GET `/api/ui/settings` | Go 原生 | `ui_settings_view:10555` |
| 4 | POST `/api/ui/settings` | Go 原生 | `ui_settings_edit:10574` |
| 5 | POST `/api/ui/action` | Go 原生 + 分流 | `ui_action:8186`：`start/stop/pin-default` 原生；`clear-sessions/clear-blacklist/clear-metrics/probe-online` 转数据面（无数据面 → 503） |
| 6 | GET `/api/ui/providers` | Go 原生 | `ui_providers:9105`（`health` 无数据面时为 `null`，与 Python「无 METRICS → None」同形） |
| 7 | POST `/api/ui/providers` | Go 原生 | `ui_providers_edit:10798` |
| 8 | GET `/api/ui/keys` | Go 原生 | `ui_keys:8916` |
| 9 | POST `/api/ui/keys` | Go 原生 | `ui_keys_op:8997` |
| 10 | GET `/api/ui/check-key` | Go 原生 | `ui_check_key:8449` |
| 11 | GET `/api/ui/teams` | Go 原生 | `ui_teams_view:9228` |
| 12 | POST `/api/ui/teams` | Go 原生 | `ui_teams_edit:10726` |
| 13 | GET `/api/ui/rules` | Go 原生 | `ui_rules_view:9812` |
| 14 | POST `/api/ui/rules` | Go 原生 | `ui_rules_edit:9856` |
| 15 | POST `/api/ui/policy` | Go 原生 | `ui_policy_edit:10589` |
| 16 | GET `/api/ui/plugins` | Go 原生 | `ui_plugins_list:11459` |
| 17 | POST `/api/ui/plugins` | Go 原生 | `ui_plugins_edit:11465` |
| 18 | GET `/api/ui/gp/propose` | Go 原生 | `ui_gp_propose:9127` |
| 19 | POST `/api/ui/gp/apply` | Go 原生 | `ui_gp_apply:9138` |
| 20 | POST `/api/ui/gp/refresh` | Go 原生 | `ui_gp_refresh:9156` |
| 21 | GET `/api/ui/blueprints` | Go 原生 | `ui_blueprints_view:9618` |
| 22 | POST `/api/ui/blueprints` | Go 原生 | `ui_blueprints_edit:9680` |
| 23 | GET `/api/ui/config/schema` | Go 原生 | `ui_config_schema:9641` |
| 24 | GET `/api/ui/config/handbook` | Go 原生 | `ui_config_handbook:9647` |
| 25 | POST `/api/ui/config/lint` | Go 原生 | `ui_config_lint:9665` |
| 26 | POST `/api/ui/config/complete` | Go 原生 | `ui_config_complete:9653` |
| 27 | GET `/api/ui/opencode-catalog` | Go 原生 | `ui_opencode_catalog:8479` |
| 28 | GET `/api/ui/model-cost-db` | Go 原生 | `ui_model_cost_db:10444` |
| 29 | GET `/api/ui/about` | Go 原生 | `ui_about:7367` |
| 30 | GET `/api/ui/overview` | 代理 | `ui_overview:6701`（schema overview） |
| 31 | GET `/api/ui/metrics` | 代理 | `ui_metrics:7842`（schema metrics） |
| 32 | GET `/api/ui/metrics/history` | 代理 | `ui_metrics_history:7855` |
| 33 | GET `/api/ui/analysis` | 代理 | `ui_analysis:7916`（schema analysis） |
| 34 | GET `/api/ui/billing` | 代理 | `ui_billing:10305`（schema billing） |
| 35 | POST `/api/ui/billing/fx/refresh` | 代理 | `ui_billing_fx_refresh:10321` |
| 36 | GET `/api/ui/settlement` | 代理 | `ui_settlement:10480`（schema settlement） |
| 37 | GET `/api/ui/logs` | 代理 | `ui_logs:7381` |
| 38 | POST `/api/ui/logs` | 代理 | `ui_logs_op:7400` |
| 39 | GET `/api/ui/notifications` | 代理 | `ui_notifications:11034` |
| 40 | POST `/api/ui/notifications/read-all` | 代理 | `ui_notifications_read_all:11050` |
| 41 | POST `/api/ui/notifications/{ntf_id}/read` | 代理 | `ui_notification_read:11044` |
| 42 | GET `/api/ui/model-health` | 代理 | `ui_model_health:9781` |
| 43 | POST `/api/ui/model-health` | 代理 | `ui_model_health_edit:9797` |
| 44 | GET `/api/ui/storage` | 代理 | `ui_storage:7209` |
| 45 | POST `/api/ui/storage` | 代理 | `ui_storage_op:7242` |

代理规则（`internal/ctrlapi/bridge.go`）：仅转发这 16 条 + `action` 的 4 个数据面动作到 `OLMR_DATA_PLANE_URL`；保留 method/path/query/body、`Content-Type`、`X-Session-ID`；`Host` 改写为目标 host；响应原样回传（状态码、头、gzip 体不二次压缩）；`OLMR_DATA_PLANE_URL` 未配置 → 503 `{"error": "数据面未配置（OLMR_DATA_PLANE_URL）"}`（写/读一致，读路由不伪装 200）；上游不可达 → 503 `{"error": "数据面不可达: ..."}`。

## 3. 非目标（Must-NOT-Have）

- **不实现 `/v1/*`、`/v1beta/*`、`/GP/*`、`/api/ollama*`、`/zen/*`、`/`（root）**：边缘/数据面路由归 Rust P1.2–P1.7；Go 控制面只额外提供 `GET /health`（conformance 沙盒就绪探针 `probes.json` `health`）。
- **不实现 `/api/net/*` 14 条、`/api/plugins/nekorouter/*` 4 条**：P2.2 依赖矩阵把 `/api/net/*` HTTP 路由记在 P2.3 名下，但本计划范围按 draft `:143` 限定为 `/api/ui/*` 45 + `/ui` 4；`/api/net/*` 挂 `internal/netlayer` 留给 P2.3 增补 todo（登记于 §6，**不在本计划 T1–T5 内**）。
- **不移植数据面运行态逻辑**：metrics 环形缓冲/rollup、costing、billing/settlement、telemetry 块存储、NOTIFY_STORE、MODEL_HEALTH、overview 快照、storage 剪枝（`gateway/costing.py` 523 行、`telemetry.py` 265 行、`notify.py` 267 行、`capabilities.py` 585 行）→ Rust P1.5/P1.6 / P2.4；Go 只代理。
- **不做 `/outputs` 静态挂载**（`gateway.py:6610`，归 P1.6 `rust-modalities-tools`）、不做 tokenizer/schema 内嵌（D11 的 Go 侧只内嵌 webui + `model_costs.json`）。
- **不切流、不改 `OLMR_EDGE`**（P4 `rust-shadow-cutover`）；不启动/不改任何 systemd/launchd/schtasks 服务；不写 `gateway/registry.json`（只读引用/复制到 tmp）、不写 `~/.secrets`。
- **不改 `gateway/`、`webui/`、`contracts/`、`net/`、`deploy/`、`tools/{route_inventory,export_contract,conformance,check_contract}.py`**；不新增路由、不改 45 条路由契约语义（`contracts/routes.json` 不动）；不新增第三方 Go 依赖（`go list -m all` 仍 2 行）；不启用 CGO。
- **不做 `git add/commit` 之外的仓库治理**（提交按各 T 的 Commit 行，一次一个 commit）；不改其它 `.omo/plans/*.md`。

## 4. Todos

> 新增文件/测试清单（规划）：`go/internal/registry/{ordered.go,registry.go,v2.go,lock_unix.go,lock_windows.go,registry_test.go,save_test.go,v2_test.go,lock_test.go,testdata/*}`、`go/internal/settings/{spec.go,settings.go,settings_test.go,testdata/settings_spec.json}`、`go/internal/ctrlapi/{server.go,middleware.go,router.go,bridge.go,bridge_test.go,middleware_test.go,registry_routes.go,settings_routes.go,action.go,providers.go,teams.go,rules.go,policy.go,keys.go,checkkey.go,plugins.go,gp.go,blueprints.go,config_routes.go,catalog.go,about.go,*_test.go}`、`go/internal/{teams,gp,policy,degenerate,plugins,proxymode,bluegraph,configapi,blueprints,catalog,about,webui}`（各含 `*_test.go`）、`go/cmd/olmr-gateway/{main.go,main_test.go}`、`go/scripts/{sync-webui.sh,build.sh}`、`tools/export_registry_goldens.py`、`tools/export_settings_goldens.py`。

### Wave 1 — registry / settings 纯逻辑 + goldens

- [x] 1. `internal/registry`（保序 JSON + v1/v2 + save 语义 + 锁）与 `internal/settings`（51 项 spec + 热应用/持久化）
  - What to do:
    - 新建 `go/internal/registry/ordered.go`：`OrderedObject`（`keys []string` + `map[string]Value`，`Set/Get/Delete/Keys` 保序）、自定义 `DecodeOrdered(r io.Reader)`（`json.Decoder` + `UseNumber()` 保留 `180.0` 字面量）与 `EncodeOrdered(w, obj)`（`json.Encoder` + `SetEscapeHTML(false)` + `SetIndent("", "  ")` + 结尾 `"\n"`，对齐 `json.dumps(..., ensure_ascii=False, indent=2) + "\n"`）。
    - 新建 `go/internal/registry/registry.go`：`type Registry struct { Path string; Data *OrderedObject; Version int; LastBackup string; mu sync.Mutex; readOnly bool }`；`Load(path string) (*Registry, error)`（读文件、解析、`Version` 取非负 int、`has_providers` 时 `ValidateOverrides()`）；`HasProviders() bool`；`Save() (string, error)`（v2 先 `resplitV2()`；若文件存在则写 `bak-<stamp>[-n]` 备份旧文本并记 `LastBackup`；`version > CURRENT_SCHEMA_VERSION(1)` → 记警告不递增，否则 `version+1` 写回；写 `.{name}.tmp` → `os.Rename`；失败回滚内存 `Version`/`Data` 并删 tmp；`pruneBackups(keep=10)` 按 mtime 保留最新 10 份；返回备份路径或 `""`）；变更原语 `AddModel/UpdateModel/RemoveModel/SetDefault/SetToolMode/MetaOp` + 错误类型 `ConflictError`/`MissingError`/`FrozenError`（文案对齐 §2.3）。
    - 新建 `go/internal/registry/v2.go`：`LiftCandidates`、`FrozenFields`、`resplitV2()`、`validateOverrides()`、`ResolveModel(name)`、`ProvidersView()`、`Overrides(name)`（`gateway/registry.py:30-41,:293` 逐项对照）。
    - 新建 `go/internal/registry/lock_unix.go`（`//go:build !windows`：`syscall.Flock(fd, LOCK_EX|LOCK_NB)`）与 `lock_windows.go`（`LockFileEx` via `syscall.NewLazyDLL`）；`AcquireLock(path string) (*FileLock, error)`；拿不到 → `readOnly=true`（`Registry.ReadOnly()`）。
    - 新建 `go/internal/settings/spec.go`：51 项 `SpecItem{Key,Label,Group,Type,Min,Max,Step,Unit,Default,Desc,Options}`（逐项抄自 `gateway/gateway.py:9924-9978`）+ 8 组标签 `GroupLabels`（`:9980`）+ 8 项 `SettingTargets`（`:9990`）；新建 `go/internal/settings/settings.go`：`Values(reg)`（键集合与 Python `_settings_values()` `:10002` 一致）、`ImageModelIDs(reg)`（`:10024`）、`Coerce(item, raw)`（`:10045`，中文报错逐字）、`Apply(reg, changes, persist bool, hooks)`（`:10075`：全量 coerce → `idle_seconds` 顶层不进 `settings` → telemetry 键/`metrics_max` 记账 → `persist` 时写 `settings` 子对象并调 `reg.Save()`）、`ApplyPersisted(reg)`（`:10115`，非法值记警告跳过）、`Hooks{LanAccess func(bool), IdleSeconds func(float64)}`（Go 进程内热应用回调）。
    - 新建 `tools/export_registry_goldens.py`（纯 stdlib + `import gateway.registry`）：`--write` 读 `gateway/registry.json`（只读）→ 复制到 `go/internal/registry/testdata/registry.input.json`；在临时副本上按脚本执行 op 序列（`add-model`/`update-model`/`remove-model`/`set-tool-mode`/`set-default`）并经 `Registry.save()` 产出 `registry.saved.expected.json` 与 `meta.json`（`version_before/version_after/ops/backup_pattern`）；`--check` 重算并 diff（漂移 exit 1）且用 `tools/export_contract.py` 的 `validate()` 校验 `registry.saved.expected.json` 对 `contracts/schemas/registry.schema.json`。新建 `tools/export_settings_goldens.py`：`ast.literal_eval` 提取 `_SETTINGS_SPEC`/`_SETTINGS_GROUP_LABELS`（`_SETTING_TARGETS` 用 ast 取键与类型名）→ `go/internal/settings/testdata/settings_spec.json`；`--check` 漂移 exit 1。
    - 测试：`registry_test.go`（Load/键序/数字字面量保留/v1 不创建 providers 键/v2 派生镜像不变量）、`save_test.go`（备份命名与内容、同秒 `-1` 后缀、version 规则（2→3；>1 保持）、tmp 清理、失败回滚、prune keep=10、Go 保存字节 == Python golden）、`v2_test.go`（FROZEN 拒绝、LIFT 字段）、`lock_test.go`（第二实例只读；`t.TempDir()`）、`settings_test.go`（51 项/8 组与 golden 一致、coerce 边界与中文报错、`idle_seconds` 单源、未知键/空 changes/越界 400 语义、持久化后 `ApplyPersisted` 恢复、非法持久值跳过、`metrics_max`/`lan_access` hooks 被调用）。
  - Acceptance:
    - `cd go && go vet ./internal/registry/... ./internal/settings/... && go test ./internal/registry/... ./internal/settings/... -count=1` → 全绿
    - `python3 tools/export_registry_goldens.py --check` → exit 0（`registry.saved.expected.json` 对 `contracts/schemas/registry.schema.json` 校验通过）
    - `python3 tools/export_settings_goldens.py --check` → exit 0（`settings_spec.json` 51 项 / 8 组）
    - `~/.venvs/neko-test/bin/python -m pytest tests/test_registry_v2.py tests/test_registry_schema.py tests/test_registry_version.py tests/test_settings_api.py tests/test_mt_settings_schema.py tests/test_multi_tools_settings.py -q` → 全绿（Python 零改动）
    - `git diff --stat -- gateway/ webui/ contracts/` → 空
  - QA: golden 文件由脚本生成而非手写（`git log --stat` 中 `go/internal/*/testdata/*` 与脚本同 commit）；`go test -run TestSaveParity` 断言字节相等；`grep -c "exit=" .omo/evidence/go-registry-api/T1.txt` ≥ 5；证据不含 key（`grep -iE "api[_-]?key|sk-" .omo/evidence/go-registry-api/` 仅命中字段名）。
  - Commit: `feat(go/registry): registry 读写（保序 JSON+v1/v2+备份/版本/锁）与 settings 热更新纯逻辑（P2.3 T1）`
  - Recommended task executor category: deep-high

### Wave 2 — 控制面 HTTP 骨架 + 中间件 + registry/settings/action + 数据面桥

- [x] 2. `cmd/olmr-gateway` + `internal/ctrlapi`（server/middleware/router/bridge）+ `/api/ui/registry`、`/api/ui/settings`、`/api/ui/action` 原生 + 16 条数据面代理
  - What to do:
    - 新建 `go/cmd/olmr-gateway/main.go`：flag `--config`（默认 `GATEWAY_REGISTRY` 或 `./gateway/registry.json`）、`--port`（默认 `GATEWAY_PORT`/8100）、`--bind`（默认 `GATEWAY_BIND_HOST`/`127.0.0.1`）、`--webui`（可选，T5 消费）、`--data-plane-url`（默认 `OLMR_DATA_PLANE_URL`）；`Load` registry → `settings.ApplyPersisted` → `AcquireLock`（失败则只读模式，日志警告）→ 监听；`/health` → 200 `{"ok": true, "service": "olmr-gateway", "impl": "go", "version": "..."}`。
    - 新建 `go/internal/ctrlapi/server.go`（`type Server struct { Reg *registry.Registry; Cfg Config; Hooks settings.Hooks; DataPlane *url.URL; ... }`、`Handler() http.Handler`、`Run(ctx) error`）与 `router.go`（显式路由表，Go 1.22 `ServeMux` 模式：`GET /api/ui/registry` 等；45 条逐一注册，未实现 handler 的路由表外 → 404 `{"error": "not found"}`）。
    - 新建 `middleware.go`：顺序等价 Python（`_ui_no_cache` 加响应头 → `_host_check` → `_csrf_json_write` → `_body_size_cap` → 坏 JSON 处理）；文案与状态码逐字对齐 §2.5；gzip 响应（`compress/gzip`，≥1024 字节且 `Content-Type` 非 `text/event-stream`，`Vary: Accept-Encoding`）；`etagJSON`（`W/"<sha1(编码后 JSON)>"` + `If-None-Match` → 304 空体）。
    - 新建 `registry_routes.go`：`GET /api/ui/registry` → `{"registry": data(附 online_groups), "runtime": {...}}`，`runtime` 由 Go `backendmgr.List()` 生成 8 键（无对应后端时返回 `_backend_runtime` 的降级默认值 `gateway.py:6392-6395`）；`POST /api/ui/registry` 全部 op（`set-tool-mode`、6 个 meta op、`add|update|remove` × `model|image-model`），错误/成功体对齐 §2.3（含 `backup`）；写请求在只读模式 409。
    - 新建 `settings_routes.go`：`GET /api/ui/settings`（groups/items/value/default/options + values + hot:true）；`POST`（`changes` 校验 → `settings.Apply` → 响应/错误码对齐 §2.4）；hooks 接线：`lan_access` → `Cfg.LanAccess`（Host 检查读它）、`idle_seconds` → `backendmgr` 空闲阈值。
    - 新建 `action.go`：`start/stop/pin-default` 原生（`start/stop` 调 `backendmgr.Ensure/Stop`，未知 backend 404 `unknown backend <name>`；`pin-default` 写 `default` + `Save()`，写盘失败 `{ok:false, action, warning:"in-memory only: ..."}`）；其余 4 动作走 bridge；未知动作 400 `unknown action <action>`。
    - 新建 `bridge.go`：16 条代理 + 4 个 action 转发（§2.7 代理规则）；`http.Client` 超时 30s、不跟随重定向、透传 `X-Session-ID`/`Content-Type`、剥离 hop-by-hop 头、响应 `Content-Encoding` 原样回传；未配置/不可达 503 文案见 §2.7。
    - 测试：`middleware_test.go`（Host 缺失 403、非回环且 `lan_access=false` 403、非法 Host 403、CSRF 415、>32 MiB 413、坏 JSON 400、gzip 触发/不触发、ETag 304、`/ui*` no-cache）；`registry_routes_test.go`（各 op 成功/409/404/400、`backup` 路径、只读模式 409、ETag）；`settings_routes_test.go`（view 形状、热应用后 GET 反映、持久化落 tmp registry、非法 400 不改 version）；`action_test.go`；`bridge_test.go`（`httptest.NewServer` 假数据面：16 条转发保 method/path/query/body/头、状态/体/`Content-Encoding` 回传；未配置 503；假数据面 500 原样回传；4 个 action 转发）。
  - Acceptance:
    - `cd go && go vet ./internal/ctrlapi/... ./cmd/olmr-gateway/... && go test ./internal/ctrlapi/... ./cmd/olmr-gateway/... -count=1` → 全绿
    - `cd go && go build -o /tmp/olmr-gateway ./cmd/olmr-gateway && cd .. && python3 tools/conformance.py --cmd "/tmp/olmr-gateway --config {registry} --port {port}" --only health --json-out .omo/evidence/go-registry-api/T2-conformance.json` → exit 0（`health` PASS）
    - 全量探针记账：`python3 tools/conformance.py --cmd "/tmp/olmr-gateway --config {registry} --port {port}" --json-out .omo/evidence/go-registry-api/T2-conformance-full.json` → 预期 `PASS=1`（仅 `health`），其余 21 条按 §3 属非目标（`root`/`v1_*`/`etag_304` 归边缘；7 条 UI 运行态探针 + `gzip` 归数据面代理，无数据面时 503）；把预期 FAIL 清单写入 `T2-conformance-full.json` 旁注（`--json-out` 已有 `impl/cmd` 字段）
    - `git diff --stat -- gateway/ webui/ contracts/` → 空
  - QA: `go test -race` 若本机有 gcc 则补跑并记 `SKIP race (no gcc)`；中间件测试逐条断言状态码与中文文案；`bridge_test.go` 断言 `Host` 改写；证据 `T2.txt` 每条命令带 `exit=`。
  - Commit: `feat(go/ctrlapi): 控制面 HTTP 骨架（中间件等价+registry/settings/action+数据面桥）（P2.3 T2）`
  - Recommended task executor category: deep-high

### Wave 3 — 控制面 CRUD 路由（providers/teams/rules/policy/keys/check-key/plugins/gp）

- [x] 3. 移植 `teams`/`gp`/`policy`/`degenerate`/`plugins`/`proxymode` 并挂 15 条路由
  - What to do:
    - 新建 `go/internal/{teams,gp,policy,degenerate,plugins,proxymode}`：逐函数对照 `gateway/teams.py`（386 行：`list_teams`/`get_team`/`_TEAM_EDIT_FIELDS`/探活冷却 `TEAM_HEALTH` 语义）、`gateway/gp.py`（204 行：`propose`/`apply_teams`/`refresh`/`is_protected`）、`gateway/gp_scope.py`（195 行）、`gateway/policy.py`（265 行：`DEFAULT_POLICY`/全局<provider<model 优先级）、`gateway/degenerate.py`（235 行：`DEFAULTS`）、`gateway/plugins.py`（74 行：`PLUGIN_IDS`/`view`）、`gateway/proxy_mode.py`（118 行：`validate_proxy_url`）。
    - 新建 `go/internal/ctrlapi/{providers.go,teams.go,rules.go,policy.go,keys.go,checkkey.go,plugins.go,gp.go}`：
      - `providers.go`：`GET /api/ui/providers`（`providers_view` + `models` resolved/`overrides` + `builtin`/`enabled`/`provider_group` + `health`（无数据面 `null`）+ `{providers,count,groups}`）；`POST /api/ui/providers`（`add|update|remove|add-group|...|add-model|update-model|remove-model|restore-inherit`，provider remove 有子模型非 `cascade` → 409；模型 op 复用 T1 `_registry_model_write` 等价路径与错误体）。
      - `keys.go`：`GET /api/ui/keys` → `_keys_view()` 等价（只露 `key_path`/`exists`，不回显 key）；`POST /api/ui/keys`（`op=test`（上游 `GET {base_url}/models` 探活，`_public_url_allowed` 私网/回环/元数据拦截 400）、`sync-models`（拉上游 `/models` 并入未注册模型，幂等不覆盖，模板取该 provider 首个已注册模型，context_length 以上游为准）、其余 op 对照 `ui_keys_op:8997`）；写盘走 `reg.Save()`。
      - `checkkey.go`：`GET /api/ui/check-key`（`~/.secrets` 内路径、resolve 后前缀校验、不返回内容、`path 为空` 文案）。
      - `teams.go`：`GET /api/ui/teams`（过滤 `kind=tag`；`cooling` 来自 Go `TEAM_HEALTH`）、`POST /api/ui/teams`（`update` 白名单 `_TEAM_EDIT_FIELDS`、`probe`（对团组成员做上游探活回写健康）、`manual`）。
      - `rules.go`：`GET /api/ui/rules`（全局策略 + 每 provider `retry/limits/notify` + 预设识别 `_preset_of`）、`POST`（`apply|set-provider|clear-provider`，未知 provider 404 `未知提供者: <pid>`）。
      - `policy.go`：`POST /api/ui/policy`（`get-global|set-global|reset-global`，写 `registry.policy_global`，含 `defaults`/`degeneracy_defaults` 回显）。
      - `plugins.go`：`GET /api/ui/plugins`（`plugins.view` 等价）、`POST`（`registry.plugins.<id>.enabled`，未知插件 404 `未知插件：<pid>`，坏 JSON 400 `invalid json`）。
      - `gp.go`：`GET /api/ui/gp/propose`（`{groups,count,registry:"v1"|"v2"}`）、`POST /api/ui/gp/apply`（幂等写 `teams.<canonical>`，`skipped` 保护 manual/非 gp）、`POST /api/ui/gp/refresh`（写失败 500 `写盘失败: ...`）。
    - 测试：每包 `*_test.go` 用 `t.TempDir()` registry 副本；路由级测试断言状态码/键集合/错误文案；`providers_test.go` 断言 `health:null`（无数据面）；`gp_test.go` 断言 apply 幂等（第二次 `applied` 为空）；`keys_test.go` 断言 key 内容不出现于响应（`grep` 式断言）。
  - Acceptance:
    - `cd go && go vet ./... && go test ./internal/teams/... ./internal/gp/... ./internal/policy/... ./internal/degenerate/... ./internal/plugins/... ./internal/proxymode/... ./internal/ctrlapi/... -count=1` → 全绿
    - `grep -c '"/api/ui/\(providers\|keys\|check-key\|teams\|rules\|policy\|plugins\|gp/\)' go/internal/ctrlapi/router.go` → ≥ 15（45 条路由表完整性由 `router_test.go` 断言：45 条 path/method 与 `contracts/routes.json` 中 `/api/ui/*` 集合相等）
    - `~/.venvs/neko-test/bin/python -m pytest tests/test_registry_v2.py tests/test_settings_api.py -q` → 全绿
    - `git diff --stat -- gateway/ webui/ contracts/` → 空
  - QA: 路由表测试读取 `contracts/routes.json`（只读）比对 45 条集合，防止漏挂/多挂；证据 `T3.txt` 含 `exit=`。
  - Commit: `feat(go/ctrlapi): providers/keys/teams/rules/policy/plugins/gp 控制面路由（P2.3 T3）`
  - Recommended task executor category: deep-high

### Wave 4 — 配置编辑器 + 蓝图 + 目录/成本库 + about

- [x] 4. 移植 `bluegraph`/`configapi`/`blueprints`/`catalog`/`about` 并挂 9 条路由
  - What to do:
    - 新建 `go/internal/bluegraph`（373 行 `gateway/bluegraph.py` 移植：图编译/校验/lint/补全所需符号表与 `compile_graph` 输出字段对齐 `docs/REWRITE-STUDY.md` §4 冻结面）与 `go/internal/configapi`（283 行：`schema_view`/`handbook`/`lint`/`complete`；`lint` 递归深度超限 → 400 `配置嵌套过深（超过递归上限）...`）。
    - 新建 `go/internal/blueprints`：`BUILTIN_BLUEPRINTS`（`gateway/gateway.py:9436` 的 5 个内置蓝图：general/code/fast/deep-thinking/image）+ `_blueprint_store`（`registry.blueprints`）+ `_validate_blueprint_spec`（`:9500`）；路由 `GET /api/ui/blueprints`（内置 + 用户，`{items, ...}` 对齐 `ui_blueprints_view`）与 `POST`（`validate|save|delete|apply-provider|apply-team`，内置不可删）。
    - 新建 `go/internal/catalog`：`GET /api/ui/opencode-catalog`（`_load_opencode_catalog` `:8400` 读 `~/.cache/opencode/models.json`，环境变量覆盖路径；缺失 → 空目录不崩；`q` 相关度排序（精确 provider/model > 原生 > 聚合站 > 其余，同档 ctx 降序）+ 按 model 去重（`dedupe=false` 关闭）+ `limit` 钳制 ≤200）与 `GET /api/ui/model-cost-db`（`gateway/model_costs.json` 经 `//go:embed` 内嵌，`NEKO_MODEL_COSTS_PATH` 覆盖；模糊查询多币种 + CNY 换算，`limit` 1..50）。
    - 新建 `go/internal/about`：`GET /api/ui/about` → `_about_info` 等价（`git` 7 键经 `os/exec` 调 `git -C <repo>` 3s 超时，失败回落默认 `commit/short="unknown"`；`patches`/`uncommitted`；`runtime` 含 `python: null` + `go: runtime.Version()` + `started_at` + `uptime_s`（**已知偏差**：Python 版 `runtime.python` 为版本串；schema 无 about 定义、webui 不读该字段，记账于 `T4.txt`））。
    - 测试：`bluegraph`/`configapi` 表驱动（用 `contracts/fixtures/` 或 Python 侧现测用例的输入输出抄成 golden，经 `tools/export_settings_goldens.py` 同类脚本生成 `go/internal/configapi/testdata/`）；`blueprints_test.go`；`catalog_test.go`（缺文件空目录、去重、limit 钳制）；`about_test.go`（git 不可用回落默认值）。
  - Acceptance:
    - `cd go && go vet ./... && go test ./internal/bluegraph/... ./internal/configapi/... ./internal/blueprints/... ./internal/catalog/... ./internal/about/... ./internal/ctrlapi/... -count=1` → 全绿
    - `cd go && go test ./internal/ctrlapi/... -run TestRouteTableMatchesContracts -count=1` → 45 条 `/api/ui/*` 全部已挂（29 原生 handler 非 nil + 16 代理）
    - `python3 tools/export_contract.py --check` 与 `python3 tools/route_inventory.py --check` → 均 exit 0（契约资产未漂移）
    - `git diff --stat -- gateway/ webui/ contracts/` → 空
  - QA: `go test` 中不调用真实上游（keys/teams 探活用 `httptest`）；`about` 测试在无 git 的临时目录回落默认；证据 `T4.txt`。
  - Commit: `feat(go/ctrlapi): config 编辑器/blueprints/catalog/about 路由（P2.3 T4）`
  - Recommended task executor category: deep-high

### Wave 5 — webui 静态托管 + 内嵌 + 构建/CI + 证据

- [ ] 5. `internal/webui`（embed + 磁盘双模式）+ `/ui` 四条路由 + 构建脚本/CI + 全量证据
  - What to do:
    - 新建 `go/internal/webui/{webui.go,embed.go,version.go,webui_test.go}`：`//go:embed all:assets`（`assets/` 由脚本同步，含占位 `.keep`）；`FS()` 返回 `embed.FS`；`Handler(root string, mode)`；实现 `GET /ui`（入口 HTML 重写：磁盘模式 `?v=<mtime>`、嵌入模式 `?v=<sha1 前 8 位>`；缺 `index.html` → 503 `{"error": "webui not built", "expected": ...}`）、`GET /ui/`、`GET /ui/assets/{asset...}`（realpath 包含性检查；`.js` 相对 import 正则重写 `_versioned_js` 等价；media type 映射；`Cache-Control: no-cache, must-revalidate`；404 `{"error": "not found"}`）、`GET /ui/{frag...}` → 307 `/ui#{frag}`（注册顺序在 `/ui/assets/` 之后）。
    - 新建 `go/scripts/sync-webui.sh`：`rsync -a --delete --exclude .keep webui/ go/internal/webui/assets/`（幂等；`go/internal/webui/assets/*` 除 `.keep` 外 gitignore，避免双份入库）；`go/scripts/build.sh` 增加 `olmr-gateway` 目标（同步 webui → 六目标 `CGO_ENABLED=0 go build -trimpath -ldflags "-s -w" -o dist/<os>_<arch>/olmr-gateway[.exe] ./cmd/olmr-gateway`）；`.github/workflows/ci.yml` `go-net` job 六目标循环追加一行构建 `./cmd/olmr-gateway`（先跑 `bash scripts/sync-webui.sh`）。
    - 测试：`webui_test.go`（嵌入与磁盘两模式：入口 `?v=` 重写、JS import 版本化、越界 `../` 404、media type、no-cache 头、503 缺入口、307 deep link；`/ui` 与 `/ui/` 同体）。
    - 证据：`.omo/evidence/go-registry-api/T5.txt`：`go vet ./...`、`go test ./... -count=1`、六目标循环、`go list -m all`、`bash tools/check.sh`（或 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest -q`）、`git diff --stat -- gateway/ webui/ contracts/`、conformance `--only health` 复跑；每条命令附 `exit=`。
  - Acceptance:
    - `cd go && go vet ./... && go test ./... -count=1` → 全绿（含 P2.1/P2.2 既有包）
    - `cd go && for os in linux darwin windows; do for arch in amd64 arm64; do CGO_ENABLED=0 GOOS=$os GOARCH=$arch go build ./... || exit 1; done; done; echo "6 targets ok"` → `6 targets ok`
    - `cd go && go list -m all` → 仅 `neko-olmr/go`、`gopkg.in/yaml.v3`
    - `bash go/scripts/sync-webui.sh && cd go && go test ./internal/webui/... -count=1` → 全绿
    - `~/.venvs/neko-test/bin/python -m pytest tests/test_route_inventory.py tests/test_contract_schemas.py tests/test_contract_export.py tests/test_settings_api.py tests/test_registry_v2.py tests/test_registry_schema.py tests/test_registry_version.py -q` → 全绿
    - `git diff --stat -- gateway/ webui/ contracts/ net/ deploy/` → 空
  - QA: `ls .omo/evidence/go-registry-api/T{1,2,3,4,5}.txt | wc -l` → 5；`grep -c "exit=" .omo/evidence/go-registry-api/*.txt` 均 ≥ 1；`git status --short` 只含 `go/`、`tools/export_*_goldens.py`、`.github/workflows/ci.yml`、`.omo/evidence/go-registry-api/`。
  - Commit: `feat(go/webui): /ui 静态托管（embed+磁盘）+ 构建/CI + 全量证据（P2.3 T5）`
  - Recommended task executor category: deep-low

## 5. Final verification wave（收尾门禁，全部 `[ ]` → 实施完成后勾选）

- [ ] F1. **计划合规与范围审计**：`git log --stat -n 6` 核对每个 commit 只动 `go/**`、`tools/export_registry_goldens.py`、`tools/export_settings_goldens.py`、`.github/workflows/ci.yml`、`.omo/evidence/go-registry-api/**`；`git diff --stat -- gateway/ webui/ contracts/ net/ deploy/` 为空；新增/修改文件清单与 §4 各 T 的 What to do 一一对应（无「顺手改」）；45 条 `/api/ui/*` 全部在 `go/internal/ctrlapi/router.go` 注册且 `TestRouteTableMatchesContracts` 绿。
  - Acceptance: `git diff --name-only -- gateway/ webui/ contracts/ net/ deploy/` 输出为空；`git status --short | grep -vE '^\?\? (go/|tools/export_(registry|settings)_goldens\.py|\.omo/evidence/go-registry-api/)|^ M (go/|\.github/workflows/ci\.yml)'` 输出为空；`git log --oneline -7` 含 5 个 `(P2.3 T*)` commit。
- [ ] F2. **全量可复现验证（两次）**：连续跑两遍完整门禁，两遍 exit code 均为 0 且输出一致：`go vet ./...`、`go test ./... -count=1`、六目标构建、`tools/export_registry_goldens.py --check`、`tools/export_settings_goldens.py --check`、`tools/route_inventory.py --check`、`tools/export_contract.py --check`、conformance `--only health`、pytest 相关 7 文件。
  - Acceptance: 两遍命令与 exit code 记入 `.omo/evidence/go-registry-api/F2.txt`（`grep -c "exit=0" .omo/evidence/go-registry-api/F2.txt` ≥ 16）；两遍 `go test ./... -count=1` 全绿。
- [ ] F3. **边界、降级与安全审计**：（a）零新增第三方依赖（`go list -m all` 仅 2 行）、`CGO_ENABLED=0` 全部构建、`go version -m /tmp/olmr-gateway` 无 cgo；（b）不写真实 `gateway/registry.json`（`git diff -- gateway/registry.json` 与基线一致或仅含其它会话既有改动——审计只看本计划 commit 未触它）、不写 `~/.secrets`、不启动服务、无 `systemctl/launchctl/schtasks` 调用；（c）降级路径：无数据面时 16 条代理 + 4 个 action 返回 503 且不 panic；`lan_access=false` 非回环请求 403；只读模式（锁被占）写请求 409；`/ui` 缺入口 503；`providers.health=null`；（d）单写者：`lock_test.go` 证明第二实例只读；（e）回滚路径存在：`git revert <T1–T5 commits>` 后 `go test ./...` 仍绿（基线 `cc04d11`）。
  - Acceptance: `cd go && go list -m all` 仅 2 行；`grep -rn "os/exec" go/internal/webui/ go/internal/registry/ go/internal/settings/ | grep -v _test.go` 为空（`about` 的 git 调用只在 `internal/about`）；F3 审计结论写入 `.omo/evidence/go-registry-api/F3.txt` 并含 `exit=` 行。

## 6. 依赖矩阵

| Todo | Depends on | Blocks |
| --- | --- | --- |
| T1 registry/settings 纯逻辑 + goldens | P2.1（`go/` 模块已存在）；`gateway/registry.py` 只读；无 | T2、T3、T4 |
| T2 HTTP 骨架 + 中间件 + registry/settings/action + 桥 | T1；P2.2 `internal/backendmgr`（`Ensure/Stop/List`；若 P2.2 未落地则先以接口桩 + 假实现测试，落地后接线） | T3、T4、T5 |
| T3 providers/teams/rules/policy/keys/plugins/gp | T1、T2 | T5（路由表完整性） |
| T4 config/blueprints/catalog/about | T1、T2 | T5 |
| T5 webui 静态 + 构建/CI + 证据 | T1–T4；`webui/`（只读） | F1–F3；P4 `rust-shadow-cutover`（`OLMR_EDGE=go` 时由 Go 提供控制面） |
| F1–F3 | T1–T5 | P2.4 开工前门禁 |

- **与 P2.2 `go-process-supervisor` 的关系**：消费 `internal/backendmgr`（`/api/ui/action` 的 `start/stop`、`idle_seconds` 钩子）与 `internal/netlayer`（本计划**不**挂 `/api/net/*`）；P2.2 计划 §6 把 `/api/net/*` 14 条 HTTP 路由记在 P2.3 名下——**本计划不实现**，需在 P2.3 增补 todo（或 P2.4）补挂，实施 T2 时若发现 `internal/netlayer` 已稳定可顺手登记到 `.omo/evidence/go-registry-api/` 的「未覆盖清单」，**不写代码**。
- **与 Rust P1.1/P1.5 的关系**：**无代码共享、无文件冲突**。Rust P1.1 已有 `/health`、`/v1/models`、`/ui` 静态（只读），本计划 T5 的 Go `/ui` 是独立实现（控制面自托管），切流后由 `OLMR_EDGE` 决定谁对外；Rust P1.5 拥有 16 条运行态 `/api/ui/*`（metrics/analysis/billing/settlement/...）→ Go 通过 `OLMR_DATA_PLANE_URL` 代理到它；两侧共同遵循 `contracts/`（本计划不改契约）。
- **与 P4 `rust-shadow-cutover` 的关系**：切流前 Go 只跑在独立端口/沙盒（D9 单写者 + D3 strangler）；切流后 Go 成为控制面写者（`OLMR_EDGE=go`），`OLMR_DATA_PLANE_URL` 指向 Rust 数据面。
- **与 P2.4 `go-platform-ci` 的关系**：本计划 T5 只加 `olmr-gateway` 一行构建目标；能力探测降级（nvidia-smi/compsize/zfs/ffmpeg/git/chromium）归 P2.4（本计划 `about` 仅 `git` 且失败回落）。

## 7. 风险与回滚

- **风险 1：registry 写盘字节不等价（Go JSON 编码差异）**——`json.Marshal` 默认转义 `<>&`、不保键序、`float64(180.0)` 输出 `180`；Python `json.dumps(ensure_ascii=False, indent=2)` 保插入序、保留 `180.0` 字面量、输出 `": "`。缓解：T1 用 `OrderedObject` + `json.Number` + `SetEscapeHTML(false)` + `SetIndent("", "  ")` + 结尾换行；`TestSaveParity` 断言 Go 保存字节 == Python golden；`--check` 脚本重算漂移即红。若仍有不可消除差异（如 Unicode 转义规则），降级为「语义等价 + 结构等价（键序不强制）」，并在 `T1.txt` 记账为已知偏差，不得静默。
- **风险 2：单写者被破坏（Python 与 Go 同时写）**——Python 不认 Go 的 `.lock`；若误把 Go 指向生产 `gateway/registry.json` 且同时有 POST，可能双写漂移。缓解：P2.3 不切流（T2 验收用 conformance 沙盒的临时 registry）；`lock_test.go` 证明第二 Go 实例只读；T2/F3 检查 `git diff -- gateway/registry.json` 未触；文档化「P4 切流前 Go 不得指向生产 registry」。
- **风险 3：`/api/ui/*` 语义漂移（45 条路由）**——Python 版有大量细节（错误文案、键集合、`backup` 路径、`health:null`、ETag、`online_groups`）。缓解：路由表测试比对 `contracts/routes.json` 45 条集合；每个 handler 以 Python 源码行号对照实现并写断言；conformance 覆盖的 7 条 UI 探针由数据面代理保证（有数据面时）；`contracts/fixtures/` 仅用于形状参考（不重生成）。
- **风险 4：数据面桥接语义（gzip/SSE/头）**——代理二次压缩或剥离 `Content-Encoding` 会破坏契约。缓解：`bridge.go` 原样回传状态/头/体（不二次压缩）、剥离 hop-by-hop 头、`Host` 改写；`bridge_test.go` 断言 gzip 体字节一致；未配置/不可达 503 文案明确。
- **风险 5：`about` 的 `runtime.python` 字段**——Go 进程无 Python 运行时；契约无 about schema，webui 不读该字段。缓解：保留全部顶层键、`runtime.python` 置 `null` 并附 `go` 版本串，记账为已知偏差（`T4.txt`）；若下游发现依赖，可在切流后回退为读数据面 `/api/ui/about`。
- **风险 6：`/ui` 双实现漂移（Go vs Rust P1.1）**——Rust 已实现 `/ui` 静态；Go T5 再实现一份。缓解：两侧共享同一 `webui/` 源（只读）；Go 嵌入模式 `?v=` 用 sha1 短串（embed FS 无 mtime）与磁盘模式 mtime 分叉，记账；切流由 `OLMR_EDGE` 决定单一对外实现，不并存。
- **风险 7：范围膨胀**——`/api/net/*`、`/outputs`、`/v1/*`、数据面运行态都可能被顺手做。缓解：§3 非目标逐条点名；T5 验收 `grep` 断言；F1/F3 审计；`router.go` 只注册 45 条 `/api/ui/*` + `/health` + `/ui*`。
- **风险 8：并发会话改动冲突**——工作区 `go/internal/process/*`、`gateway/registry.json`、`rust/...` 已被其它会话修改。缓解：本计划只新增包与 `cmd/olmr-gateway`，不改 `go/internal/process/*`；T1 只读 `gateway/registry.json`（复制到 tmp）；`git status --short` 验收只含本计划文件。
- **回滚**：全部改动为 `go/` 内新增包/命令、2 个新 tools 脚本、`ci.yml` 一行、`.omo/evidence/go-registry-api/` 证据——`git revert <T1–T5 commits>`（或 `git checkout cc04d11 -- go/ .github/workflows/ci.yml` 并删除 `tools/export_*_goldens.py`）即可回到 `cc04d11` 行为；无数据迁移、不切流、不改 Python/契约/webui；生产仍由 Python `gateway/` 提供服务，`OLMR_EDGE` 未启用 Go。
