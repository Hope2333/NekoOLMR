# platform-capabilities — P0.3 平台能力层（capabilities）（rust-go-migration 子计划 3）

- **slug**: `platform-capabilities`
- **parent**: `.omo/drafts/rust-go-migration.md`（P0.3；GAP-2 / C3 / D4 / D5 / D11 / A6 / A7 / IS-3 / IS-4）
- **intent**: clear
- **review_required**: false
- **status**: plan-written
- **approved**: 2026-12-29（用户指示按计划并行推进）
- **workspace_root**: `/home/miao/Projects/NekoOLMR`
- **baseline_commit**: `200e3af`（HEAD 以 `git rev-parse --short HEAD` 为准；证据采集时 `gateway/registry.json` 与 `gateway/gateway.py` 有未提交改动，**不得触碰**）

---

## 0. 用户需求（逐字，不可改写）

> 「后端分步骤分别迁移到rust和go并进行多平台预留。同时最大程度减少外部依赖，但不允许功能降级。
> 同时建造一个mihomo分支nekomo，分别迁移到rust和go并进行多平台预留，最大程度减少外部依赖，高效轻量但不允许功能降级，且尽可能减少内存占用。
> 超大型任务规划，先制作plan draft。」
>
> 「决策。中后期软件要做成可分发打包的静态软件，不可能要求其他机器都自备带库，且能即开即用。python逐步会退出」

P0.1 `contract-export` 已产出对外契约资产（89 路由、10 schema、16 golden）。P0.2 `conformance-harness` 让「功能不降级」可被黑盒命令证明。本子计划 P0.3 建**平台能力层（capabilities）**：把散落在网关/工具里的外部命令与 OS 读取（`nvidia-smi`、`compsize`/`zfs`、`ffmpeg`/`ffprobe`、`git`、`chromium`、`/proc/mounts`、磁盘统计、进程启动/信号、systemd 模板）统一为「探测 → 有则用 / 无则明确降级」的能力契约，并先在 Python 实现上用测试固化语义，供 Rust/Go 实现逐字对照（draft D4 / IS-3 / GAP-2）。

## 1. 目标

`docs/CAPABILITIES.md` + `contracts/capabilities/` + `gateway/capabilities.py` + `tests/test_capabilities*.py` + `tests/test_platform_*.py` + 平台 service 模板存在且满足：

1. **能力清单与契约（单源）**：`docs/CAPABILITIES.md` 列出每个能力的 id、探测命令、结果字段、缺失语义、平台（Linux/macOS/Windows × amd64/arm64）、消费点 `file:line`、测试锚点；`contracts/capabilities/capabilities.schema.json` 给出能力探测结果 JSON 契约，`contracts/capabilities/capabilities.snapshot.json` 给出本机实测快照；`README.md` 记录为何放在 `contracts/capabilities/` 而不是 `contracts/schemas/`（见 §7 风险 2）。
2. **统一探测模块 `gateway/capabilities.py`**（纯 stdlib、无第三方依赖、不 import `gateway/gateway.py`）：每个能力返回 `{available: bool, reason: str|null, tool_path: str|null, version: str|null, detail: {...}}`；`reason` 取值固定为 `missing_binary` / `not_supported_platform` / `timeout` / `nonzero_exit` / `parse_error` / `probe_failed`；**任何路径都不抛异常**（`OSError`/`SubprocessError`/`ValueError`/`TimeoutExpired` 一律转成降级结果）；带 TTL 缓存。
3. **网关调用点改走能力层**：`gateway/gateway.py` 的 GPU（`_tier_decision`、`_gpu_snapshot`）、`/proc/mounts`（`_fs_info`）、`compsize`/`zfs`（`_compression_probe`）、`git`（`_git_run`）四类直接 `subprocess.run`/`open("/proc/mounts")` 调用改为经能力层；对外响应字段与可用路径的取值**逐字节不变**（`/api/ui/overview`、`/api/ui/storage`、`/api/ui/about`），缺失路径保持现有降级语义（§1.1 表）。
4. **跨平台进程/信号/service 模板抽象**：`net/process.py` 的 `os.killpg`/`start_new_session`（`:293`、`:300`、`:230`）与 `gateway/gateway.py` 的 `_die_with_parent`（`:335`，`ctypes.CDLL("libc.so.6").prctl(1,9)`）、spawn 参数（`:1946`、`:1949`）收敛到带平台分支的抽象函数；新增 `deploy/launchd/*.plist` 与 `deploy/windows/` 模板（**只产出模板文件，不安装、不启用**）；平台矩阵测试 `3 平台 × 2 架构` 下 `probe_all()` 键集合一致、不抛。
5. **测试固化降级语义**：`tests/test_capabilities.py`（探测单元）、`tests/test_capabilities_integration.py`（网关端到端降级）、`tests/test_platform_capabilities.py`（平台矩阵）、`tests/test_platform_templates.py`（模板键校验）；既有 `tests/test_metrics_range_storage_about.py`、`tests/test_correctness_hardening.py`、`tests/test_net_process.py`、`tests/test_mihomo_restart_lock.py` 保持全绿。
6. **证据落盘**：`.omo/evidence/platform-capabilities/` 含能力快照、pytest 输出、`check.sh` 输出、平台矩阵输出、`export_contract --check` 输出与索引 `README.md`。

### 1.1 能力缺失时对外行为一诺（P0.3 固化表，实施必须保持）

| 能力 | 探测命令 / 来源 | 消费点（核对行） | 缺失时对外行为（现有语义，必须保持） | 固化测试 |
|---|---|---|---|---|
| `gpu` | `nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits`（`gateway/gateway.py:699`，`timeout=5` 在 `:700`）；全量 `nvidia-smi --query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu ...`（`:6163`，`timeout=1.5` 在 `:6165`） | `_tier_decision`（`:692`）、`_gpu_snapshot`（`:6155`）→ `/api/ui/overview`（`:6659`） | 200；`gpu.available=false`（可选 `gpu.error`=原因类名，`:6173`）；`_tier_decision` 按 `free=0`（`:704`）落最低档（`bonsai-2b`，阈值 `:709` 起），不抛 | `tests/test_capabilities_integration.py`、`tests/test_correctness_hardening.py:62` |
| `fs_mounts` | `open("/proc/mounts")`（`:7023`）+ `shutil.disk_usage`（`:7015`） | `_fs_info`（`:7012`）→ `/api/ui/storage`（`:7167`） | 200；`fs.fstype="unknown"`、`fs.mount=<path>`、`total_bytes/free_bytes/used_bytes` 为 0；永不抛 | 同上 + `tests/test_metrics_range_storage_about.py:79` |
| `compsize` | `shutil.which("compsize")`（`:7051`）；`compsize -b <repo>`（`:7058`） | `_compression_probe`（`:7040`）→ `/api/ui/storage` 的 `experimental` | 200；`experimental.available=false`、`tool="compsize"`、`transparent_compression="unsupported"`（`:7052`）、中文 `note`（`:7055`「btrfs 透明压缩需 compsize 统计；当前未安装 compsize。」） | 同上 |
| `zfs` | `shutil.which("zfs")`（`:7066`）；`zfs get -H -p -o value,property compressratio,used,logicalused <repo>`（`:7074`） | 同上 | 200；`available=false`、`tool="zfs"`、`transparent_compression="unsupported"`（`:7067`）、中文 `note`（`:7070`「zfs 透明压缩需 zfs 工具；当前未安装 zfs。」） | 同上 |
| `ffmpeg` / `ffprobe` | `shutil.which("ffmpeg")`（`ocr/multi_tools.py:732`）、`shutil.which("ffprobe")`（`:733`）；`ffmpeg -y -loglevel error ...`（`:804`）、`ffprobe ...`（`:743`） | `_ffmpeg_tools`（`:729`）、`_encode_ffmpeg`（`:356`）、`_video_frames`（`:776`） | 图片：`_encode_ffmpeg` 返回 `None`（`:363`）→ PIL 回退（`:388-397`），`img_encoder=auto` 不失败；视频：`_video_frames` 返回 `degraded: true` + 中文 `note`（`:776`「未找到 ffmpeg：视频抽帧不可用（已降级）；请安装 ffmpeg 或改走图像路径」）；永不抛 | `tests/test_mt_ffmpeg_encode.py` + `tests/test_capabilities.py` |
| `git` | `git -C <repo> ...`（`gateway/gateway.py:7249`） | `_git_run`（`:7247`）、`_git_info`（`:7255`）→ `/api/ui/about`（`:7325`） | 200；`git` 字段回落默认 `commit/short="unknown"`、`branch/describe/date/subject/remote=""`、`dirty=false`；`_git_run` 返回 `None` | `tests/test_capabilities_integration.py` + `tests/test_metrics_range_storage_about.py:115` |
| `chromium` | `process.env.CHROME_BIN` 或 `/usr/bin/chromium`（`tools/ui-audit.mjs:21`） | 开发工具 `tools/ui-audit.mjs`（非运行时） | 缺失：ui-audit 以非 0 退出并打印明确缺失原因（不静默）；**不影响**网关启动/路由 | `tests/test_capabilities.py`（仅清单断言，不启动 chromium） |
| `xz` | `shutil.which("xz")`（`gateway/telemetry.py:216`） | 遥测归档 `gateway/telemetry.py:222` | 缺失 → stdlib `lzma.open(target,"wb",preset=9)` 回退（现有语义） | 既有遥测测试 |
| `paddle_worker` | `ocr/ocr.py:126`（`paddle_python`/`paddle_worker` 路径） | `ocr/ocr.py` | 缺失/超时 → `OcrConfigError`/`OcrEngineError`（已有语义，不外抛裸 500） | 既有 OCR 测试 |
| `service_manager` | systemd 存在性（`deploy/systemd/*.service` 为 Linux 权威模板） | 部署文档 | 非 systemd 平台：无 systemd 模板 → 文档说明前台启动 / `deploy/launchd/` / `deploy/windows/` 模板（T4 产出），不改变运行时 | `tests/test_platform_templates.py` |

**HTTP 语义一诺**：只读端点（`/api/ui/overview`、`/api/ui/storage`、`/api/ui/about`）在能力缺失时**恒 200 + 降级字段**，绝不 500/503；依赖能力缺失的**动作型**操作才用 503 语义并带中文提示（既有先例：`/ui` 在 WebUI 缺失时 503 `{"error":"webui not built",...}`，`gateway/gateway.py:6518-6524`；上游穷尽 503 `gateway/gateway.py:2155`）。P0.3 不新增对外端点、不改路由数量（`contracts/routes.json` 不动）。

## 2. 现状（代码事实，带出处）

> **行号口径**：以下行号以证据采集时工作区为准（`200e3af` + 并行 P0.2 会话对 `gateway/gateway.py` 的未提交改动 `NEKO_UPSTREAM_TIMEOUT` seam，`git diff --stat gateway/gateway.py` = 6 插入 / 2 删除，导致 `gateway.py` 行号相对 `200e3af` 整体 +2～+4）。实施前请用 `grep -n` 重新定位，勿把行号当稳定锚点。

- **外部命令/OS 读取全部散落在调用点**（非测试代码，逐条 grep 核对）：
  - `gateway/gateway.py:698-701` `subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5)`，异常 → `:703-704` `free = 0`，分档阈值 `7600/6200/4200`（`:709` 起）→ `bonsai-27b/9b/4b/2b`；`gateway/gateway.py:692` `def _tier_decision(ctx_hint: int = 0, quiet: bool = False) -> dict[str, Any]`；`gateway/gateway.py:637` `asyncio.to_thread(_tier_decision, ctx_hint, True)`。
  - `gateway/gateway.py:6151` `GPU_CACHE: dict[str, Any] = _state.gpu_cache`；`gateway/gateway.py:6155` `def _gpu_snapshot() -> dict[str, Any]:`（缓存 TTL 2.0s 在 `:6158`；`:6163-6165` nvidia-smi 全量查询 `timeout=1.5`；默认 `snap = {"available": False}`；成功 `{available,name,total_mib,used_mib,free_mib,util_pct}`；异常 `snap["error"] = type(exc).__name__`（`:6173`））。
  - `gateway/gateway.py:7012` `def _fs_info(path: str) -> dict[str, Any]:`（`:7015` `shutil.disk_usage(path)`；`:7023` `open("/proc/mounts", "r", encoding="utf-8")`；返回 `{path,fstype,mount,total_bytes,free_bytes,used_bytes}`，best-effort 永不抛）。
  - `gateway/gateway.py:7040` `def _compression_probe(fstype: str) -> dict[str, Any]:`；`gateway/gateway.py:7042` `supported = ["btrfs", "zfs", "ntfs", "ntfs3"]`；`gateway/gateway.py:7051` `shutil.which("compsize")`；`gateway/gateway.py:7052` `transparent_compression = "available" if available else "unsupported"`；`gateway/gateway.py:7058` `subprocess.run(["compsize", "-b", _REPO], capture_output=True, text=True, timeout=5)`；`gateway/gateway.py:7066` `shutil.which("zfs")`；`gateway/gateway.py:7074` `subprocess.run(["zfs", "get", "-H", "-p", "-o", "value,property", "compressratio,used,logicalused", _REPO], capture_output=True, text=True, timeout=5)`；中文 `note` 在 `:7053-7055` / `:7068-7070`。
  - `gateway/gateway.py:7094` `def _storage_snapshot() -> dict[str, Any]:`（`:7158` `experimental = _compression_probe(fs.get("fstype", "unknown"))`，异常兜底 `{"fstype","transparent_compression":"unknown","tool":None,"available":False,"note":"探测失败","detail":{},"supported_fstypes":[...]}`）；`gateway/gateway.py:7167` `@app.get("/api/ui/storage")` → 异常兜底返回 `fs.fstype="unknown"`、`targets: []`、`experimental` 同上；`gateway/gateway.py:7199` `@app.post("/api/ui/storage")`。
  - `gateway/gateway.py:7247` `def _git_run(args: list[str]) -> subprocess.CompletedProcess | None:`（`gateway/gateway.py:7249` `subprocess.run(["git", "-C", _REPO, *args], capture_output=True, text=True, timeout=3)`，异常 → `None`）；`gateway/gateway.py:7255` `def _git_info() -> dict[str, Any]:` 默认 `{"commit":"unknown","short":"unknown","branch":"","describe":"","date":"","subject":"","dirty":False,"remote":""}`；`gateway/gateway.py:7283` `def _about_info() -> dict[str, Any]:`；`gateway/gateway.py:7325` `@app.get("/api/ui/about")`。
  - `ocr/multi_tools.py:726` `_FFMPEG_CACHE: dict = {}`；`ocr/multi_tools.py:729` `def _ffmpeg_tools() -> dict:`（`:732` `shutil.which("ffmpeg")`、`:733` `shutil.which("ffprobe")`）；`ocr/multi_tools.py:737` `def _ffprobe_duration(path: str, timeout: float = 15.0) -> float | None`（`:743` `subprocess.run([...], timeout=timeout)`）；`ocr/multi_tools.py:356` `def _encode_ffmpeg(path: str, s: dict) -> bytes | None`（`:363` `ffmpeg = _ffmpeg_tools().get("ffmpeg")`，`if not ffmpeg: return None`，`:349` `subprocess.run(args, capture_output=True, timeout=timeout)`）；`ocr/multi_tools.py:776` `def _video_frames(...)`（无 ffmpeg → `degraded: True` + `note`；`:804` `subprocess.run([tools["ffmpeg"], "-y", "-loglevel", "error", *args], ...)`）。
  - `gateway/telemetry.py:216` `xz_bin = shutil.which("xz")`；`gateway/telemetry.py:222` `subprocess.run([xz_bin, "-9", "-f", path], check=False, …, timeout=120)`；`ocr/ocr.py:126` paddle worker `subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)`；`tools/ui-audit.mjs:21` `const CHROME = process.env.CHROME_BIN || "/usr/bin/chromium";`；`tools/baseline.py:98` `subprocess.run(["git", "rev-parse", "HEAD"], …)`。
- **进程启动/信号/服务全是 POSIX-only**：
  - `net/process.py:230` `subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, cwd=str(run_dir))`；`net/process.py:51` `STOP_GRACE = 5.0`；`net/process.py:204` `def _start_mihomo_unlocked(...)`；`net/process.py:254` `def start_mihomo(...)`；`net/process.py:285` `def stop_mihomo(handle: ProcessHandle) -> None:`；`net/process.py:293` `os.killpg(os.getpgid(proc.pid), signal.SIGTERM)`；`net/process.py:300` `os.killpg(os.getpgid(proc.pid), signal.SIGKILL)`。
  - `gateway/gateway.py:335` `def _die_with_parent() -> None:` → `:336` `ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, 9)`（Linux-only libc 路径）；`gateway/gateway.py:1946` `log_path = f"/tmp/llama-backend-{name}.log"`（硬编码 `/tmp`，全仓唯一消费点）；`gateway/gateway.py:1949` `start_new_session=True, preexec_fn=_die_with_parent`。
  - `net/genconfig.py:262` `subprocess.run([str(binary), "-t", "-d", str(run_dir), "-f", str(config_path)], capture_output=True, text=True, timeout=30)`；`net/preflight.py:155` `def find_mihomo_binary(...)`（`:165` `shutil.which`）；`neko_config.py:77` `def resolve_bin(name: str, env_var: str | None = None) -> str`（env > `shutil.which` > 固定目录 → 找不到返回原名）。
- **平台分支为 0**：`grep -rnE 'sys\.platform|os\.name|platform\.system|process\.platform' gateway/ net/ ocr/ tools/ tests/ webui/` 命中 **0**（GAP-2 实证）。
- **service 模板现状**：`deploy/systemd/` 5 个 unit（`llm-gateway.service` `:14` `ExecStart=%h/.venvs/oxr/bin/python -u %h/Projects/NekoOLMR/gateway/gateway.py`、`:17` `KillMode=mixed`、`:18` `KillSignal=SIGTERM`；`nekorouter-mihomo.service`、`oxr-model.service`、`oxr-serve.service`、`pvl-serve.service`）+ 2 个 drop-in（`deploy/systemd/llm-gateway.service.d/llama-bin.conf`、`deploy/systemd/oxr-model.service.d/int8.conf`）。**无** launchd plist / Windows service 模板（只在 draft/plan 文档里提到）。
- **CI 与脚本**：`.github/workflows/ci.yml` 仅 `ubuntu-latest` + Python 3.12（`python -m pytest tests/ -q` + bun test）；`tools/check.sh`、`scripts/smoke.sh` 为 bash。
- **契约资产约束**：`tools/export_contract.py:162` `load_schemas()` 载入 `contracts/schemas/*.schema.json` 全部文件；`tools/export_contract.py:212-214` 对「未被任何 fixture 校验覆盖」的 schema 报错；`tools/export_contract.py:528` `manifest["schema_count"] = len(schemas)`。→ 若把能力契约塞进 `contracts/schemas/` 会同时改 `schema_count`（10→11）与 golden manifest，破坏 P0.1/P0.2 冻结的 golden；因此能力契约放 `contracts/capabilities/`（T1 落 README 说明）。
- **既有测试锚点（不可破坏）**：`tests/test_correctness_hardening.py:59` `assert "to_thread(_gpu_snapshot)" in src`（`ui_overview` 源码级断言）、`tests/test_correctness_hardening.py:62` `test_gpu_snapshot_still_works`（`"available" in snap`）；`tests/test_metrics_range_storage_about.py:79` `test_storage_get_shape`（`fs.fstype` 非空、targets 含 5 个 id、`experimental.note` 为 str、`experimental.available` 为 bool）、`:115` `test_about_shape`（`git.commit` 非空 str）；`tests/test_seams.py:23` monkeypatch seam 名含 `_gpu_snapshot`；`tests/test_net_process.py`、`tests/test_mihomo_restart_lock.py`、`tests/test_mt_ffmpeg_encode.py`（`needs_ffmpeg` skipif）。`grep -n "_fs_info\|_compression_probe\|_git_run\|_git_info" tests/*.py` = 0 命中（这四个函数当前无直接测试，由 T3 新增覆盖）。
- **不存在**：`gateway/capabilities.py`、`docs/CAPABILITIES.md`、`contracts/capabilities/`、`deploy/launchd/`、`deploy/windows/`、`tests/test_capabilities*.py`、`tests/test_platform_*.py`。
- **证据目录**：`.omo/evidence/` 已有 70+ 子目录（含 `conformance-harness/`），无 `platform-capabilities/`。

## 3. 非目标（Must-NOT-Have）

- **不实现 Rust/Go 代码**；本计划只产出 Python 侧能力层、契约与测试，作为 Rust/Go 的对照基准（P2/P3 再消费）。
- **不改对外契约**：不新增/删除路由（`contracts/routes.json` 89 条不变）、不改 `contracts/schemas/*.schema.json` 与 `contracts/fixtures/*`、不改可用路径上任何响应字段名/类型/取值。
- **不新增第三方依赖**（`gateway/capabilities.py` 仅 stdlib；`git diff --stat` 不出现 requirements/pyproject/uv.lock 变更）。
- **不安装、不启用、不重启任何 systemd/launchd/Windows 服务**；模板只是文件；不碰 `gateway/registry.json`、`gateway/model_costs.json`、不碰 `gateway/gateway.py` 里并行会话正在改的 `NEKO_UPSTREAM_TIMEOUT` 段（`:96-97`、`:2767-2786`）。
- **不引入遥测/远程构建**；能力快照不含环境变量值、主机名以外的隐私信息（主机名可省略）。
- **不把能力层做成插件框架**（无注册装饰器、无动态加载）；能力集合是固定常量表。
- **不重写 `ocr/multi_tools.py` 的 ffmpeg 逻辑**（只把 `which`/超时/降级语义登记进能力清单，并在 T2/T3 中复用同一 `reason` 词表；如需改动限于最小接入，不改抽帧算法）。
- **不改 `deploy/systemd/` 既有 5 个 unit 的内容**（只读引用；新模板另起目录）。

## 4. Todos

### Wave 1 — 能力清单与契约（单源文档 + JSON 契约）

- [x] 1. 能力清单与探测结果契约（`docs/CAPABILITIES.md` + `contracts/capabilities/`）
  - 完成（2026-12-29）：`docs/CAPABILITIES.md`（11 能力）+ `contracts/capabilities/`（4 JSON + README）+ `docs/ARCHITECTURE.md` 尾注；snapshot/inventory schema 校验 `[]`；证据 `T1-list.txt`。
  - What to do:
    - 写 `docs/CAPABILITIES.md`：§1 能力表（id / 探测命令 / 结果字段 / 缺失语义 / 平台 / 消费点 `file:line` / 测试锚点），覆盖 `gpu`、`fs_mounts`、`compsize`、`zfs`、`ffmpeg`、`ffprobe`、`git`、`chromium`、`xz`、`paddle_worker`、`service_manager`；§2 §1.1 的「缺失时对外行为一诺」表；§3 平台矩阵（Linux amd64/arm64 必选、macOS arm64 必选、Windows amd64 best-effort，对齐 A7）；§4 降级 `reason` 词表；§5 验证命令。
    - 写 `contracts/capabilities/capabilities.schema.json`（沿用 `contracts/schemas/README.md` 的 draft 2020-12 子集：`type/required/properties/additionalProperties/items/enum/anyOf/description`）：顶层 `{schema_version, platform:{os,arch}, capabilities:{<id>:{available:bool, reason:string|null, tool_path:string|null, version:string|null, detail:object}}}`，`reason` 用 `enum` 列出固定词表。
    - 写 `contracts/capabilities/capabilities.snapshot.json`：本机实测快照（由 T2 模块产出后回填；T1 先写结构占位并注明来源命令）。
    - 写 `contracts/capabilities/README.md`：说明为何不放 `contracts/schemas/`（引 `tools/export_contract.py:212-214`、`:528`），以及 Rust/Go 实现必须产出的等价快照命令。
    - 在 `docs/ARCHITECTURE.md` 末尾加一行指向 `docs/CAPABILITIES.md`（不重排既有章节）。
  - Acceptance:
    - `test -f docs/CAPABILITIES.md && test -f contracts/capabilities/capabilities.schema.json && test -f contracts/capabilities/README.md && echo OK`
    - `~/.venvs/neko-test/bin/python -c "import json,pathlib,sys; sys.path.insert(0,'tools'); import export_contract as e; s=json.loads(pathlib.Path('contracts/capabilities/capabilities.schema.json').read_text()); v=json.loads(pathlib.Path('contracts/capabilities/capabilities.snapshot.json').read_text()); errs=e.validate(s,v); print(errs); sys.exit(1 if errs else 0)"` → 打印 `[]`、exit 0
    - `~/.venvs/neko-test/bin/python tools/export_contract.py --check; echo $?` → `0`
    - `grep -c 'file:line\|gateway/gateway.py:' docs/CAPABILITIES.md` ≥ 10（每条消费点带出处）
  - QA: 逐条把文档里的 `file:line` 用 `grep -n` 回核一遍（对照 §2，注意行号会随并行会话漂移）；`capabilities.snapshot.json` 内 `grep -iE 'key|token|secret|password'` 无命中；`contracts/schemas/`、`contracts/fixtures/`、`contracts/routes.json` `git status --short` 无改动。
  - Commit: `docs(capabilities): 能力清单与探测结果契约（P0.3 T1）`
  - Recommended task executor category: deep-low

### Wave 2 — 统一能力探测模块 + 单元测试

- [x] 2. `gateway/capabilities.py` 统一探测与降级模块 + `tests/test_capabilities.py`
  - 完成（2026-12-29）：`gateway/capabilities.py`（585 行，纯 stdlib，11 能力固定表 + probe/probe_all/run_cmd/_which/TTL 缓存/clear_cache）+ `tests/test_capabilities.py`（338 行，19 用例覆盖 T2 六类用例）；`pytest tests/test_capabilities.py -q` 19 passed，全量 `pytest tests/ -q` 1456 passed/4 skipped；实测快照与说明见 `.omo/evidence/platform-capabilities/T2-capabilities.txt`。与 `contracts/capabilities/capabilities.snapshot.json`（T1 占位）有差异，仅报告未改契约文件（回填归 T5）。
  - What to do:
    - 新建 `gateway/capabilities.py`（纯 stdlib；不 import `gateway/gateway.py`、不 import fastapi）：
      - `CAPABILITIES: tuple[str, ...]` 固定常量表（与 `docs/CAPABILITIES.md` 一一对应）。
      - `def probe(name: str) -> dict[str, Any]` 返回 `{available, reason, tool_path, version, detail}`；`reason` 只用 §1.1 词表。
      - `def probe_all() -> dict[str, Any]` 返回 `{schema_version: "1", platform: {"os": sys.platform, "arch": platform.machine()}, capabilities: {...}}`（键集合固定，即使探测失败也在）。
      - `def run_cmd(name: str, args: Sequence[str], timeout: float) -> subprocess.CompletedProcess | None`：先查能力（`which` 缓存），未找到 → `None`；`OSError`/`SubprocessError`/`TimeoutExpired` → 记录 `reason` 并返回 `None`，**永不抛**。
      - `def _which(binary: str) -> str | None` 内部 seam（唯一调用 `shutil.which` 的地方，供测试 monkeypatch）。
      - 进程内 TTL 缓存（默认 5s，`_CACHE` 模块字典 + `time.monotonic`），并提供 `clear_cache()`。
    - 新建 `tests/test_capabilities.py`（pytest，风格仿 `tests/test_mt_ffmpeg_encode.py` 的 `importlib` 加载方式 + `monkeypatch`）：
      1. 二进制缺失（`monkeypatch.setattr(capabilities, "_which", lambda b: None)`）→ `available False` + `reason == "missing_binary"`，`probe_all()` 仍返回全部键；
      2. `which` 命中但执行抛 `FileNotFoundError`/`TimeoutExpired` → `run_cmd` 返回 `None`、`reason` 为 `missing_binary`/`timeout`；
      3. 非 Linux（`monkeypatch.setattr(sys, "platform", "darwin")` 且 `open` 抛 `FileNotFoundError`）→ `fs_mounts.reason == "not_supported_platform"`；
      4. 所有 `subprocess.run` 抛异常时 `probe_all()` 不抛且每个能力 `available is False`；
      5. `probe_all()` 快照通过 `contracts/capabilities/capabilities.schema.json` 校验（复用 `tools/export_contract.py:155` 的 `validate()`）；
      6. TTL 缓存生效（两次 `probe_all()` 只调用一次底层探测）。
  - Acceptance:
    - `~/.venvs/neko-test/bin/python -m pytest tests/test_capabilities.py -q` → 全绿（0 failed）
    - `~/.venvs/neko-test/bin/python -c "from gateway import capabilities as c; import json; s=c.probe_all(); print(sorted(s['capabilities'])); print({k: (v['available'], v['reason']) for k,v in s['capabilities'].items()})"` → 键集合与 `CAPABILITIES` 一致、无异常
    - `~/.venvs/neko-test/bin/python -c "import ast,pathlib; t=ast.parse(pathlib.Path('gateway/capabilities.py').read_text()); mods={n.module for n in ast.walk(t) if isinstance(n,ast.ImportFrom)}|{a.name for n in ast.walk(t) if isinstance(n,ast.Import) for a in n.names}; print(sorted(m for m in mods if m))"` → 只出现 stdlib 模块名（无 fastapi/httpx/requests）
  - QA: `python -c "import gateway.capabilities"` 在 `sys.platform` 被 monkeypatch 成 `win32` 时也不炸（模块顶层无 POSIX-only import/常量求值）；`git status --short` 只多出 `gateway/capabilities.py`、`tests/test_capabilities.py`（+ T1 文件）。
  - Commit: `feat(capabilities): 统一能力探测与降级模块 + pytest（P0.3 T2）`
  - Recommended task executor category: deep-low

### Wave 3 — 网关调用点接入能力层（gpu / compsize / zfs / mounts / git）

- [x] 3. `gateway/gateway.py` 四类外部探测改走能力层，对外响应逐字节不变
  - 完成（2026-12-29）：`gateway/gateway.py` 的 `_tier_decision`/`_gpu_snapshot`（gpu→`run_cmd`，timeout 5/1.5）、`_fs_info`（`probe("fs_mounts")`，非 Linux/失败→`fstype="unknown",mount=path`）、`_compression_probe`（`_which` 检查 + `run_cmd("compsize"/"zfs")`，中文 note 逐字不变）、`_git_run`（`run_cmd("git", ..., timeout=3)`，失败 None）全部改走 `gateway/capabilities.py`，命令字面量仅留在 capabilities.py；新建 `tests/test_capabilities_integration.py`（6 用例，能力全缺失下 overview/storage/about 均 200 降级）。改动保持 `gateway.py` 行数净零（route_inventory --check exit 0），未触碰 `NEKO_UPSTREAM_TIMEOUT`/`_relay_sse*`/`_with_proxy_fallback` 段。验收：4 文件 pytest 26 passed；export_contract --check rc=0；route_inventory --check rc=0；全量 pytest（`--ignore=tests/test_conformance.py`）1478 passed/4 skipped/0 failed；`bash tools/check.sh` 仅因并发会话遗留的半成品未跟踪文件 `tests/test_conformance.py`（IndentationError，非本任务范围、未改动）在 collection 失败，其余 py_compile/bun/JS/ui-audit 全 PASS。证据见 `.omo/evidence/platform-capabilities/T3-integration.txt`。
  - What to do:
    - `_gpu_snapshot`（`:6155`）与 `_tier_decision`（`:692`）：nvidia-smi 调用改经 `capabilities.run_cmd("gpu", [...], timeout=1.5 / 5)`；保留函数名、`GPU_CACHE`（`:6151`）、2.0s TTL（`:6158`）、`to_thread(_gpu_snapshot)`（`:6674`，`tests/test_correctness_hardening.py:59` 源码断言）与 `available`/`error` 字段；缺失时 `free=0`（`:704`）分档行为不变。
    - `_fs_info`（`:7012`）：`/proc/mounts` 读取（`:7023`）改经 `capabilities` 的 `fs_mounts` 探测（Linux 走原解析；非 Linux/读取失败 → `fstype="unknown"`、`mount=path`，数值照旧 best-effort），函数签名与返回键不变。
    - `_compression_probe`（`:7040`）：`shutil.which("compsize")`/`shutil.which("zfs")` 与 `compsize -b`/`zfs get`（`:7051`、`:7058`、`:7066`、`:7074`）改经 `capabilities`；缺失时 `available=false` + `transparent_compression="unsupported"` + 原中文 `note` 文案**逐字不变**（`:7052`、`:7053-7055`、`:7067`、`:7068-7070`）。
    - `_git_run`（`:7247`）：`git -C` 调用（`:7249`）改经 `capabilities.run_cmd("git", [...], timeout=3)`，失败仍返回 `None`；`_git_info`（`:7255`）默认值不变。
    - 新建 `tests/test_capabilities_integration.py`：用 `fastapi.testclient.TestClient`（仿 `tests/test_metrics_range_storage_about.py`）在 `monkeypatch` 掉 `capabilities._which` → `None` 后断言：`/api/ui/overview` 200 且 `gpu["available"] is False`；`/api/ui/storage` 200 且 `fs["fstype"] == "unknown"`、`experimental["available"] is False`；`/api/ui/about` 200 且 `git["commit"] == "unknown"`；三者均不抛、无 5xx。
  - Acceptance:
    - `~/.venvs/neko-test/bin/python -m pytest tests/test_capabilities_integration.py tests/test_metrics_range_storage_about.py tests/test_correctness_hardening.py tests/test_seams.py -q` → 全绿
    - `~/.venvs/neko-test/bin/python tools/export_contract.py --check; echo $?` → `0`（overview/storage/about 的 golden 逐字节未漂移）
    - `~/.venvs/neko-test/bin/python tools/route_inventory.py --check; echo $?` → `0`（89 路由不变）
    - `grep -n "nvidia-smi\|compsize\|zfs get\|/proc/mounts\|\"git\", \"-C\"" gateway/gateway.py` → 无直接调用（仅注释/文案可留）；命令字面量只出现在 `gateway/capabilities.py`
    - `bash tools/check.sh` → `CHECK OK`
  - QA: 可用路径（本机有 nvidia-smi/git/compsize 时）`/api/ui/overview`、`/api/ui/storage`、`/api/ui/about` 与基线 commit 的 JSON 键集合一致（diff 键名，值允许时间戳变化）；`_tier_decision` 签名与返回键不变；`tests/test_correctness_hardening.py:59` 仍通过；`git diff gateway/gateway.py` 不触碰 `NEKO_UPSTREAM_TIMEOUT` 段（`:96-97`、`:2767-2786`）。
  - Commit: `refactor(gateway): gpu/compsize/zfs/mounts/git 走能力层（P0.3 T3）`
  - Recommended task executor category: deep-high

### Wave 4 — 跨平台进程/信号/service 模板抽象 + 平台矩阵测试

- [x] 4. `net/process.py` 与 gateway spawn 平台分支 + `deploy/launchd/`、`deploy/windows/` 模板 + 平台矩阵测试
  - What to do:
    - `net/process.py`：新增内部抽象 `_popen_session_kwargs() -> dict`（POSIX：`start_new_session=True`；Windows：`creationflags=subprocess.CREATE_NEW_PROCESS_GROUP`）与 `_signal_group(proc, sig)`（POSIX：`os.killpg(os.getpgid(proc.pid), sig)`；Windows：`proc.terminate()`/`proc.kill()` 或可选 `taskkill /PID <pid> /T /F`，缺失则 `proc.kill()`）；`stop_mihomo`（`:285-300`）改走 `_signal_group`，保留 `STOP_GRACE=5.0`（`:51`）SIGTERM→5s→SIGKILL 语义；`_start_mihomo_unlocked`（`:230`）改走 `_popen_session_kwargs()`；`ProcessError` 文案不变。
    - `gateway/gateway.py`：`_die_with_parent`（`:335`）加 `sys.platform.startswith("linux")` 守卫（非 Linux no-op，并写注释说明「父死子不随退」的降级）；`log_path`（`:1946`）改 `os.path.join(tempfile.gettempdir(), f"llama-backend-{name}.log")`（文件名不变）；spawn（`:1949`）改走平台分支（POSIX 保留 `start_new_session=True, preexec_fn=_die_with_parent`；Windows 去掉 `preexec_fn` 用 `CREATE_NEW_PROCESS_GROUP`）。
    - 新模板：`deploy/launchd/olmr-gateway.plist`、`deploy/launchd/olmr-mihomo.plist`（`plistlib` 可解析、含 `Label`/`ProgramArguments`/`RunAtLoad`/`KeepAlive`）；`deploy/windows/README.md` + `deploy/windows/olmr-gateway.xml`（任务计划程序模板）——**只落文件，不安装**。
    - 新测试：`tests/test_platform_capabilities.py`（`@pytest.mark.parametrize("plat", ["linux","darwin","win32"]) × ("x86_64","aarch64","arm64")`，monkeypatch `sys.platform`/`platform.machine` → `probe_all()` 键集合一致、不抛、`platform.os/arch` 回显正确、`fs_mounts` 在 darwin/win32 为 `available False`）；`tests/test_platform_templates.py`（`plistlib.loads` 解析两个 plist 并断言键；断言 `deploy/systemd/llm-gateway.service` 含 `ExecStart=`/`KillMode=mixed`；断言 `deploy/windows/olmr-gateway.xml` 为合法 XML 且含 `Command`/`Arguments`）。
    - `.github/workflows/ci.yml`：新增 `platform-capabilities` job，`matrix.os: [ubuntu-latest, macos-latest, windows-latest]`，只跑 `pytest tests/test_capabilities.py tests/test_platform_capabilities.py tests/test_platform_templates.py -q`（不启动网关、不跑全量 pytest；Windows 为 best-effort，对齐 A7）。
  - Acceptance:
    - `~/.venvs/neko-test/bin/python -m pytest tests/test_platform_capabilities.py tests/test_platform_templates.py tests/test_net_process.py tests/test_mihomo_restart_lock.py -q` → 全绿
    - `~/.venvs/neko-test/bin/python -c "import plistlib,pathlib; [plistlib.loads(p.read_bytes()) for p in pathlib.Path('deploy/launchd').glob('*.plist')]; print('plists ok')"` → `plists ok`
    - `~/.venvs/neko-test/bin/python -c "import xml.etree.ElementTree as E; E.parse('deploy/windows/olmr-gateway.xml'); print('xml ok')"` → `xml ok`
    - `grep -n "killpg\|start_new_session\|preexec_fn\|prctl" gateway/gateway.py net/process.py` → 仅出现在平台分支函数体内（并含 `sys.platform` 判断）
    - `bash tools/check.sh` → `CHECK OK`
  - QA: Linux 行为不变（`tests/test_net_process.py` 真 mihomo `-t` 用例仍绿）；未执行 `systemctl`/`launchctl`/`schtasks`（`git diff` 中无这些命令）；无第三方依赖新增。
  - Commit: `feat(platform): 进程/信号/service 模板抽象 + 平台矩阵测试（P0.3 T4）`
  - Recommended task executor category: deep-high

### Wave 5 — 文档/证据收尾

- [ ] 5. 证据落盘与文档收尾（`.omo/evidence/platform-capabilities/`）
  - What to do:
    - 生成 `.omo/evidence/platform-capabilities/`：`capabilities.snapshot.json`（`capabilities.probe_all()` 实测输出，与 `contracts/capabilities/capabilities.snapshot.json` 一致）、`pytest-capabilities.txt`（4 个新测试文件 + 3 个既有锚点文件 `-q` 输出）、`check-sh.txt`（`bash tools/check.sh` 输出）、`platform-matrix.txt`（3 平台 × 2 架构的探测结果表）、`contract-check.txt`（`export_contract.py --check` + `route_inventory.py --check` 输出）、`README.md`（索引：每条命令 + 退出码 + 结论）。
    - 回填 `docs/CAPABILITIES.md` §5「验证」：贴入实际命令与结果摘要；更新 `contracts/capabilities/capabilities.snapshot.json`（若与实测有差异，说明原因）。
    - 不改其它 `.omo` 文件（只新增 `.omo/evidence/platform-capabilities/`）。
  - Acceptance:
    - `ls .omo/evidence/platform-capabilities/` → 含 `README.md`、`capabilities.snapshot.json`、`pytest-capabilities.txt`、`check-sh.txt`、`platform-matrix.txt`、`contract-check.txt` 共 6 个文件
    - `grep -c "exit=0" .omo/evidence/platform-capabilities/README.md` ≥ 5
    - `~/.venvs/neko-test/bin/python -m pytest tests/test_capabilities.py tests/test_capabilities_integration.py tests/test_platform_capabilities.py tests/test_platform_templates.py -q` → 全绿
    - `bash tools/check.sh` → `CHECK OK`
  - QA: 证据文件内无密钥/令牌（`grep -riE 'api[_-]?key|token|secret' .omo/evidence/platform-capabilities/` 无敏感值）；`git status --short` 只新增白名单路径。
  - Commit: `docs(capabilities): 证据与验证记录（P0.3 T5）`
  - Recommended task executor category: quick

## 5. Final verification wave

- [ ] F1. Plan compliance：5 个 todo 全 `[x]`；每 todo 有实现 commit + `.omo/evidence/platform-capabilities/` 证据文件；`git log --stat` 显示改动只落在 `docs/CAPABILITIES.md`、`docs/ARCHITECTURE.md`、`contracts/capabilities/*`、`gateway/capabilities.py`、`gateway/gateway.py`、`net/process.py`、`deploy/launchd/*`、`deploy/windows/*`、`tests/test_capabilities*.py`、`tests/test_platform_*.py`、`.github/workflows/ci.yml`、`.omo/evidence/platform-capabilities/*`、`.omo/plans/platform-capabilities.md`；**不含 `gateway/registry.json`**、`contracts/schemas/*`、`contracts/fixtures/*`、`contracts/routes.json`。
- [ ] F2. 可复现全绿：`~/.venvs/neko-test/bin/python -m pytest tests/test_capabilities.py tests/test_capabilities_integration.py tests/test_platform_capabilities.py tests/test_platform_templates.py tests/test_metrics_range_storage_about.py tests/test_correctness_hardening.py tests/test_net_process.py tests/test_mihomo_restart_lock.py -q` 全绿；`bash tools/check.sh` CHECK OK；`python tools/route_inventory.py --check` 与 `python tools/export_contract.py --check` exit 0；`~/.venvs/neko-test/bin/python -c "from gateway import capabilities as c; s=c.probe_all(); assert set(s['capabilities'])>=set(c.CAPABILITIES); print('probe ok')"`；活体 `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8100/health` = 200；连续跑两次结果一致。
- [ ] F3. 安全/边界：无第三方依赖新增（`git diff --stat` 无 requirements/pyproject/uv.lock）；能力快照与证据文件无密钥（`grep -riE 'api[_-]?key|secret|password'` 仅命中字段名/说明）；未安装或启用任何 service（`git diff` 无 `systemctl enable`/`launchctl load`/`schtasks /create` 执行痕迹）；未改 `gateway/registry.json`（`git diff -- gateway/registry.json` 空）；`/api/ui/overview`、`/api/ui/storage`、`/api/ui/about` 在能力全缺失时仍 200 且字段降级（T3 测试断言）；`contracts/schemas`、`contracts/fixtures`、`contracts/routes.json` 未被修改（`git diff --stat` 空）。

## 6. 依赖矩阵

| Todo | Depends on | Blocks |
|---|---|---|
| 1（清单+契约） | — | 2, 3, 4, 5 |
| 2（`gateway/capabilities.py`+单测） | 1 | 3, 4, 5 |
| 3（gateway 接入） | 1, 2 | 5 |
| 4（进程/信号/service 模板+平台矩阵） | 1, 2 | 5 |
| 5（证据/文档收尾） | 1, 2, 3, 4 | F1–F3 |
| F1–F3 | 5 | — |

> 与其它子计划的依赖：P0.1 `contract-export` 已冻结（本计划不改 `contracts/schemas`、`contracts/fixtures`、`contracts/routes.json`）；P0.2 `conformance-harness` 的 F3 同样要求不碰 `contracts/schemas`/`contracts/fixtures`（本计划把能力契约放 `contracts/capabilities/` 以兼容）。P2.4 `go-platform-ci` 与 P5.2 `installer-service` 消费本计划的 `docs/CAPABILITIES.md`、`contracts/capabilities/` 与 `deploy/launchd/`、`deploy/windows/` 模板。

## 7. 风险与回滚

- **风险 1**：把 nvidia-smi/compsize/zfs/mounts/git 包进能力层后改变 `_gpu_snapshot` 缓存/超时语义，或破坏 `tests/test_correctness_hardening.py:59` 的源码断言（`to_thread(_gpu_snapshot)`）。缓解：保留 `_gpu_snapshot` 函数名、`GPU_CACHE`（`:6151`）、2.0s TTL（`:6158`）、1.5s/5s 超时与 `to_thread(_gpu_snapshot)` 调用（`:6674`）；T3 验收包含该测试文件；`export_contract.py --check` 逐字节比对 golden 兜底。
- **风险 2**：把能力 schema 放进 `contracts/schemas/` 会触发 `tools/export_contract.py:212-214`「schema 未被任何 fixture 校验覆盖」报错并改 `manifest.schema_count`（`:528`），破坏 P0.1/P0.2 冻结资产。缓解：能力契约放 `contracts/capabilities/`（`README.md` 写明原因）；T1 验收跑 `export_contract.py --check` 确认 exit 0。
- **风险 3**：Windows 无 `os.killpg`/`preexec_fn`/`libc.so.6`/`/proc/mounts`，平台分支写错会让 Linux 行为回退或 Windows import 失败。缓解：平台分支集中在 `net/process.py` 与 `gateway/gateway.py` 的 3 个小函数，用 `sys.platform` 单点判断；`tests/test_platform_capabilities.py` 以 monkeypatch 覆盖 3 平台 × 3 架构；CI 矩阵只跑单测不启动网关；Linux 既有 `test_net_process.py`/`test_mihomo_restart_lock.py` 回归。
- **风险 4**：改 `log_path`（`:1946`）从 `/tmp/llama-backend-{name}.log` 到 `tempfile.gettempdir()` 可能影响依赖固定路径的日志查看/测试。缓解：文件名保持 `llama-backend-{name}.log`；Linux 下 `tempfile.gettempdir()` 默认 `/tmp`（路径不变）；`grep -rn "llama-backend"` 确认无其它硬编码消费点（当前仅 `gateway/gateway.py:1946` 一处）。
- **风险 5**：能力探测在热路径（`/api/ui/overview` 4s 轮询）引入额外子进程。缓解：`capabilities` 带 5s TTL 缓存 + 复用 `GPU_CACHE` 2.0s TTL；`run_cmd` 超时上限 1.5s/3s/5s；探测失败即缓存 `available:false` 直到 TTL 过期。
- **风险 6**：CI 新增 macOS/Windows job 可能在 Windows 上因路径分隔符/换行差异红。缓解：Windows job 标 `continue-on-error: true`（best-effort，对齐 A7 的 Windows amd64 best-effort 定位）；测试只用 `pathlib`/`tempfile`，不写死 `/`。
- **风险 7**：行号漂移——证据采集期间观察到并行 P0.2 会话正在改 `gateway/gateway.py`（`NEKO_UPSTREAM_TIMEOUT` seam），本计划 §2 的 `gateway.py` 行号相对 `200e3af` 已整体 +2～+4。缓解：§2 已声明行号口径；每个 todo 的 QA 都要求实施前 `grep -n` 重新定位；能力层只依赖函数名不依赖行号。
- **回滚**：全部改动为新增文件（`gateway/capabilities.py`、`docs/CAPABILITIES.md`、`contracts/capabilities/*`、`deploy/launchd/*`、`deploy/windows/*`、`tests/test_capabilities*.py`、`tests/test_platform_*.py`、`.omo/evidence/platform-capabilities/*`）加 `gateway/gateway.py`、`net/process.py`、`.github/workflows/ci.yml` 三处局部修改；按 todo 单笔 `git revert` 即可，无数据迁移、无服务安装、不触碰 `gateway/registry.json` 与契约 golden。
