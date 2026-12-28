# 平台能力清单与探测契约（P0.3 `platform-capabilities`）

> 状态：T1 已落地（`docs/CAPABILITIES.md` + `contracts/capabilities/`）。源码行号于 commit `5acba1b` 实测（计划基线 `5713a06`；两提交间未改所引源码文件；2026-12-29，linux x86_64）。
> 实现模块 `gateway/capabilities.py` 属 Todo 2（后续任务），本文件不实现它，只定契约。
> **能力 id 与结果字段名是契约**：Rust/Go 实现必须产出同形快照（`schema_version` / `platform` / `capabilities`，每能力 `{available, reason, tool_path, version, detail}`），键集合与 `contracts/capabilities/capabilities.schema.json` 一致。

## 0. 文件与契约边界

| 文件 | 作用 |
|---|---|
| `contracts/capabilities/capabilities.schema.json` | 探测结果快照 schema（draft 2020-12 子集；`tools/export_contract.py` 的 `validate()` 可校验） |
| `contracts/capabilities/inventory.schema.json` | 能力清单 schema |
| `contracts/capabilities/inventory.json` | 能力清单：11 个能力 × 探测方式/结果字段/缺失语义/平台矩阵/消费点/测试锚点 |
| `contracts/capabilities/capabilities.snapshot.json` | T1 结构占位（非实测），T2 `probe_all()` 产出后回填；来源命令见文件 `_note` |
| `contracts/capabilities/README.md` | 目录说明与自检命令 |

**为什么放 `contracts/capabilities/` 而不是 `contracts/schemas/`**：`tools/export_contract.py:162` 的 `load_schemas()` 载入 `contracts/schemas/*.schema.json` 全部文件，`:212-214` 对未被任何 fixture 校验覆盖的 schema 报错，`:528` 的 `manifest["schema_count"]` 固定为 10（11 会破 golden）。能力契约独立成目录，不改 `contracts/routes.json`、不新增路由。

## 1. 能力表

共 **11** 个能力（`CAPABILITIES` 固定常量表，键集合固定）：

| id | 探测方式 | 结果 `detail` 字段 | 缺失语义（§2） | 平台 L/M/W | 主要消费点 |
|---|---|---|---|---|---|
| `gpu` | `nvidia-smi --query-gpu=memory.free ...` / 全量 CSV | `free_mib`；`name,total_mib,used_mib,free_mib,util_pct` | 200 + `gpu.available=false`，路由落最低档 | 必/必/尽力 | `gateway/gateway.py:690`、`:6151` |
| `fs_mounts` | 读 `/proc/mounts` + `shutil.disk_usage` | `path,fstype,mount,total_bytes,free_bytes,used_bytes` | 200 + `fs.fstype="unknown"` | 必/必/尽力 | `gateway/gateway.py:7008` |
| `compsize` | `which compsize` / `compsize -b <repo>` | `stdout,returncode,applicable` | 200 + `experimental.available=false` + 中文 note | 必/必/尽力 | `gateway/gateway.py:7036` |
| `zfs` | `which zfs` / `zfs get ... <repo>` | `stdout,returncode,applicable` | 200 + `experimental.available=false` + 中文 note | 必/必/尽力 | `gateway/gateway.py:7061` |
| `ffmpeg` | `which ffmpeg` / `ffmpeg -version` | `path` | 图片 PIL 回退；视频 `degraded=true`+note | 必/必/尽力 | `ocr/multi_tools.py:729`、`:356`、`:776` |
| `ffprobe` | `which ffprobe` / `format=duration` | `duration_s` | 返回 None，时长未知仍继续 | 必/必/尽力 | `ocr/multi_tools.py:737` |
| `git` | `which git` / `git -C <repo> ...` | `commit,short,branch,describe,date,subject,dirty,remote` | 200 + 默认字段 | 必/必/尽力 | `gateway/gateway.py:7243`、`:7251` |
| `chromium` | `CHROME_BIN` 或 `/usr/bin/chromium` | `source` | ui-audit 非 0 退出，不影响网关 | 必/必/尽力 | `tools/ui-audit.mjs:21` |
| `xz` | `which xz` / `xz --version` | `{}` | stdlib `lzma` 回退 | 必/必/尽力 | `gateway/telemetry.py:216`、`:222` |
| `paddle_worker` | 配置路径存在性（`paddle_python`/`paddle_worker`） | `paddle_python,paddle_worker` | `OcrConfigError`/`OcrEngineError` | 必/必/尽力 | `ocr/ocr.py:109`、`:126` |
| `service_manager` | `which systemctl/launchctl/schtasks` | `manager` | 非 systemd → 前台/launchd/windows 模板，不改运行时 | 必/必/尽力 | `deploy/systemd/llm-gateway.service:14`、`net/process.py:230` |

### 1.1 `gpu` — NVIDIA 显存查询

- **探测**：`shutil.which("nvidia-smi")` + `nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits`（timeout 5，`gateway/gateway.py:697-698`）；快照全量 `--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu`（timeout 1.5，`gateway/gateway.py:6159-6161`）；`version` = `--query-gpu=driver_version`。
- **结果字段**：`available`(bool) / `reason` / `tool_path` / `version` / `detail`；detail = `name,total_mib,used_mib,free_mib,util_pct`（分档查询时仅 `free_mib`）。
- **平台**：Linux amd64/arm64 必选；macOS arm64 必选（Apple Silicon 无 NVIDIA 驱动 → 预期 `missing_binary`）；Windows amd64 best-effort（NVIDIA 驱动自带 `nvidia-smi.exe`）。
- **缺失降级**：解析异常 → `free=0`（`gateway/gateway.py:701-702`）→ `_tier_decision` 落最低档 `bonsai-2b`（阈值 7600/6200/4200 见 `gateway/gateway.py:707-714`）；`/api/ui/overview` 恒 200，`gpu.available=false`，可选 `gpu.error`=原因类名（`gateway/gateway.py:6169`）。
- **消费点**：`gateway/gateway.py:690`（`_tier_decision`）、`:697`、`:6151`（`_gpu_snapshot`）、`:6159`、`:6670`（`to_thread(_gpu_snapshot)`，`/api/ui/overview` 于 `:6656`）。
- **测试锚点**：`tests/test_correctness_hardening.py:55`、`:62`；计划 T2 `tests/test_capabilities.py`、T3 `tests/test_capabilities_integration.py`。

### 1.2 `fs_mounts` — 挂载表与容量

- **探测**：Linux 读 `/proc/mounts`（`gateway/gateway.py:7019`）按 `os.path.realpath(path)` 最长前缀匹配挂载点；容量走 `shutil.disk_usage(path)`（`gateway/gateway.py:7011`）。
- **结果字段**：detail = `path,fstype,mount,total_bytes,free_bytes,used_bytes`。
- **平台**：Linux 必选；macOS / Windows → `not_supported_platform`（无 `/proc/mounts`）。
- **缺失降级**：`/api/ui/storage` 恒 200：`fs.fstype="unknown"`、`fs.mount=<path>`、数值 0；永不抛。
- **消费点**：`gateway/gateway.py:7008`（`_fs_info`）、`:7011`、`:7019`、`:7090`（`_storage_snapshot`）、`:7164`（`/api/ui/storage`）。
- **测试锚点**：`tests/test_metrics_range_storage_about.py:79`；计划 T4 `tests/test_platform_capabilities.py`（非 Linux 断言）。

### 1.3 `compsize` — btrfs 透明压缩统计

- **探测**：`shutil.which("compsize")`（`gateway/gateway.py:7047`）+ 采样 `compsize -b <repo>`（timeout 5，`gateway/gateway.py:7054-7055`）；按 fstype 适用（支持列表 `gateway/gateway.py:7038`，`btrfs`）。
- **结果字段**：detail = `stdout,returncode,applicable`。
- **平台**：Linux 必选；macOS / Windows → `not_supported_platform`。
- **缺失降级**：200、`experimental.available=false`、`tool="compsize"`、`transparent_compression="unsupported"`、note「btrfs 透明压缩需 compsize 统计；当前未安装 compsize。」（`gateway/gateway.py:7051`）。
- **消费点**：`gateway/gateway.py:7036`（`_compression_probe`）、`:7047`、`:7054`、`:7154`（`_compression_probe(fs.get("fstype","unknown"))`）。
- **测试锚点**：`tests/test_metrics_range_storage_about.py:79`；计划 T2/T3。

### 1.4 `zfs` — ZFS 透明压缩统计

- **探测**：`shutil.which("zfs")`（`gateway/gateway.py:7062`）+ 采样 `zfs get -H -p -o value,property compressratio,used,logicalused <repo>`（timeout 5，`gateway/gateway.py:7070-7072`）。
- **结果字段**：detail = `stdout,returncode,applicable`。
- **平台**：Linux 必选；macOS 必选（OpenZFS 可选，未装 → `missing_binary`）；Windows best-effort（无 zfs CLI → `not_supported_platform`）。
- **缺失降级**：200、`experimental.available=false`、`tool="zfs"`、note「zfs 透明压缩需 zfs 工具；当前未安装 zfs。」（`gateway/gateway.py:7066`）。
- **消费点**：`gateway/gateway.py:7062`、`:7070`、`:7154`。
- **测试锚点**：`tests/test_metrics_range_storage_about.py:79`；计划 T2/T3。

### 1.5 `ffmpeg` — 图像编码 / 视频抽帧

- **探测**：`shutil.which("ffmpeg")`（`ocr/multi_tools.py:732`，缓存于 `:726`/`:729`）；`version` = `ffmpeg -version`。
- **结果字段**：detail = `path`。
- **平台**：Linux/macOS 必选；Windows best-effort（PATH）。
- **缺失降级**：图片 `_encode_ffmpeg` 返回 None（`ocr/multi_tools.py:363-365`）→ PIL 回退（`ocr/multi_tools.py:394-398`，`img_encoder=auto` 不失败）；视频 `_video_frames` 返回 `degraded=true` + note「未找到 ffmpeg：视频抽帧不可用（已降级）；请安装 ffmpeg 或改走图像路径」（`ocr/multi_tools.py:795-797`）；永不抛。
- **消费点**：`ocr/multi_tools.py:726`、`:729`、`:732`、`:356`、`:363`、`:394`、`:776`、`:804`。
- **测试锚点**：`tests/test_mt_ffmpeg_encode.py:20`、`:92`（无 ffmpeg 时 PIL 回退）。

### 1.6 `ffprobe` — 视频时长

- **探测**：`shutil.which("ffprobe")`（`ocr/multi_tools.py:733`）；`version` = `ffprobe -version`；`ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 <path>`（timeout 15，`ocr/multi_tools.py:743-744`）。
- **结果字段**：detail = `duration_s`。
- **平台**：Linux/macOS 必选；Windows best-effort。
- **缺失降级**：`_ffprobe_duration` 返回 None（`ocr/multi_tools.py:740-741`），抽帧继续，时长未知。
- **消费点**：`ocr/multi_tools.py:733`、`:737`、`:743`、`:798`。
- **测试锚点**：`tests/test_mt_ffmpeg_encode.py:20`；计划 T2。

### 1.7 `git` — 版本信息

- **探测**：`shutil.which("git")`；`git -C <repo> <args>`（timeout 3，`gateway/gateway.py:7245`）；`version` = `git --version`。
- **结果字段**：detail = `commit,short,branch,describe,date,subject,dirty,remote`（`/api/ui/about` 的 git 字段，`gateway/gateway.py:7279`、`:7322`）。
- **平台**：Linux/macOS 必选；Windows best-effort。
- **缺失降级**：`_git_run` 返回 None（`gateway/gateway.py:7243-7247`）；200、`git.commit`/`short="unknown"`、`branch/describe/date/subject/remote=""`、`dirty=false`（`gateway/gateway.py:7251-7253`）。
- **消费点**：`gateway/gateway.py:7243`、`:7245`、`:7251`、`:7279`、`:7322`；`tools/baseline.py:98`。
- **测试锚点**：`tests/test_metrics_range_storage_about.py:115`；计划 T2/T3。

### 1.8 `chromium` — 无头浏览器（开发工具）

- **探测**：`process.env.CHROME_BIN || "/usr/bin/chromium"`（`tools/ui-audit.mjs:21`）；非网关运行时能力。
- **结果字段**：detail = `source`（`env:CHROME_BIN` / `default_path`）。
- **平台**：Linux 必选（开发工具）；macOS/Windows best-effort（仅 `CHROME_BIN`，无默认路径）。
- **缺失降级**：ui-audit 非 0 退出并打印缺失原因，不静默；不影响网关启动/路由。
- **消费点**：`tools/ui-audit.mjs:21`、`:100`（`spawn(CHROME, ...)`）。
- **测试锚点**：计划 T2 仅清单断言（不启动 chromium）；`tests/ui/audit-contract.test.js:17`。

### 1.9 `xz` — 遥测归档压制

- **探测**：`shutil.which("xz")`（`gateway/telemetry.py:216`）；`version` = `xz --version`；压制 `xz -9 -f <path>`（timeout 120，`gateway/telemetry.py:222`）。
- **结果字段**：detail = `{}`。
- **平台**：Linux/macOS 必选；Windows best-effort。
- **缺失降级**：stdlib `lzma.open(target, "wb", preset=9)` 回退（`gateway/telemetry.py:227-230`）。
- **消费点**：`gateway/telemetry.py:216`、`:222`、`:227`。
- **测试锚点**：`tests/test_telemetry_archive.py:41`。

### 1.10 `paddle_worker` — PaddleOCR 子进程

- **探测**：配置键 `paddle_python`/`paddle_worker`（`ocr/ocr.py:73`）所指路径的 `Path.is_file()`（`ocr/ocr.py:116-120`）。
- **结果字段**：detail = `paddle_python,paddle_worker`（仅路径，不含凭据）。
- **平台**：Linux/macOS 必选；Windows best-effort（worker 未在 Windows 验证）。
- **缺失降级**：缺失 → `OcrConfigError`（`ocr/ocr.py:118-120`）；超时 → `OcrEngineError`（`ocr/ocr.py:127-128`）；非零/无 JSON → `OcrEngineError`（`ocr/ocr.py:130-132`）。
- **消费点**：`ocr/ocr.py:73`、`:109`、`:116`、`:126`。
- **测试锚点**：`tests/test_ocr_layer.py:57`；计划 T2。

### 1.11 `service_manager` — 服务管理器与进程/信号抽象

- **探测**：Linux `which systemctl`（systemd）；macOS `which launchctl`（launchd）；Windows `which schtasks`（任务计划程序）。detail.manager = `systemd|launchd|schtasks`。
- **结果字段**：detail = `manager`。
- **平台**：Linux 必选（systemd，模板权威）；macOS 必选（launchd，模板 T4 产出）；Windows amd64 best-effort（任务计划程序模板 T4 产出）。
- **缺失降级**：非 systemd 平台无 systemd 模板 → 前台启动说明 + `deploy/launchd/` / `deploy/windows/` 模板（T4）；不改变运行时、不安装不启用。
- **消费点**：`deploy/systemd/llm-gateway.service:14`（ExecStart）、`:17`（KillMode=mixed）、`:18`（KillSignal=SIGTERM）；`deploy/systemd/nekorouter-mihomo.service:11`；`net/process.py:230`（start_new_session）、`:293`（killpg SIGTERM）、`:300`（killpg SIGKILL）；`gateway/gateway.py:333`（`_die_with_parent`）、`:334`（prctl）、`:1944`（log_path）、`:1945`（Popen）、`:1947`（start_new_session + preexec_fn）；`net/genconfig.py:262`（`mihomo -t`）。
- **测试锚点**：`tests/test_net_process.py:92`；计划 T4 `tests/test_platform_templates.py`。

## 2. 缺失时对外行为一诺表（计划 §1.1，须保持）

| 能力 | 探测 | 缺失时对外行为（HTTP 200 + 降级，动作型才 503） |
|---|---|---|
| `gpu` | `nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits`（`gateway/gateway.py:697-698`） | `/api/ui/overview` 200、`gpu.available=false`（可选 `gpu.error`，`:6169`）；`_tier_decision` `free=0`（`:702`）→ 最低档 `bonsai-2b`（`:707-714`），不抛 |
| `fs_mounts` | 读 `/proc/mounts`（`:7019`）+ `shutil.disk_usage`（`:7011`） | `/api/ui/storage` 200、`fs.fstype="unknown"`、`fs.mount=<path>`、total/free/used=0，永不抛 |
| `compsize` | `which compsize`（`:7047`）+ `compsize -b <repo>`（`:7054-7055`） | 200、`experimental.available=false`、`tool="compsize"`、`transparent_compression="unsupported"`、note「btrfs 透明压缩需 compsize 统计；当前未安装 compsize。」（`:7051`） |
| `zfs` | `which zfs`（`:7062`）+ `zfs get ... <repo>`（`:7070-7072`） | 200、`experimental.available=false`、`tool="zfs"`、note「zfs 透明压缩需 zfs 工具；当前未安装 zfs。」（`:7066`） |
| `ffmpeg` | `which ffmpeg`（`ocr/multi_tools.py:732`） | 图片 PIL 回退（`:394-398`）；视频 `degraded=true`+note「未找到 ffmpeg：视频抽帧不可用（已降级）；请安装 ffmpeg 或改走图像路径」（`:795-797`）；永不抛 |
| `ffprobe` | `which ffprobe`（`ocr/multi_tools.py:733`） | `_ffprobe_duration` 返回 None（`:740-741`），抽帧继续 |
| `git` | `git -C <repo>`（`gateway/gateway.py:7245`） | `/api/ui/about` 200、`commit/short="unknown"`、`branch/describe/date/subject/remote=""`、`dirty=false`（`:7251-7253`） |
| `chromium` | `CHROME_BIN` 或 `/usr/bin/chromium`（`tools/ui-audit.mjs:21`） | ui-audit 非 0 退出并打印原因；不影响网关 |
| `xz` | `which xz`（`gateway/telemetry.py:216`）+ `xz -9 -f`（`:222`） | stdlib `lzma.open(..., preset=9)` 回退（`:227-230`） |
| `paddle_worker` | 配置路径存在性（`ocr/ocr.py:116-120`） | `OcrConfigError`（`:118-120`）/`OcrEngineError`（`:127-128`），不裸 500 |
| `service_manager` | `which systemctl/launchctl/schtasks` | 非 systemd 平台 → 前台启动 / `deploy/launchd/` / `deploy/windows/` 模板（T4），不改运行时 |

**通用 HTTP 一诺**：只读端点 `/api/ui/overview`（`gateway/gateway.py:6656`）、`/api/ui/storage`（`:7164`）、`/api/ui/about`（`:7322`）在能力缺失时**恒 200 + 降级**；动作型请求才 503（先例：`webui not built` `gateway/gateway.py:6518`；上游穷尽 `_authored_upstream_error` `gateway/gateway.py:2153-2157`）。本计划不新增路由、不动 `contracts/routes.json`。

## 3. 平台矩阵

| 平台 | 支持级别 | 说明 |
|---|---|---|
| Linux amd64 | 必选 | 全 11 能力按上表；`/proc/mounts`、systemd 模板、`nvidia-smi`、btrfs/ZFS 工具 |
| Linux arm64 | 必选 | 同 amd64（工具链按 PATH 探测） |
| macOS arm64 | 必选 | 无 `/proc/mounts`（`fs_mounts`→`not_supported_platform`）、无 btrfs（`compsize`→`not_supported_platform`）、`gpu` 预期 `missing_binary`、服务走 launchd（T4 模板）；其余按 PATH 探测 |
| Windows amd64 | best-effort | `fs_mounts`/`compsize`/`zfs`/`paddle_worker`→`not_supported_platform`；`gpu`/`ffmpeg`/`ffprobe`/`git`/`xz`/`chromium` 按 PATH 或 `CHROME_BIN`；服务走 `schtasks`（T4 模板） |
| Windows arm64 | 不在范围 | 不做承诺 |

## 4. `reason` 词表与 probe 对象规则

probe 对象固定字段：`available`(boolean) / `reason`(string|null) / `tool_path`(string|null) / `version`(string|null) / `detail`(object)。

- `available=true` ⇒ `reason` 必须为 `null`；`available=false` ⇒ `reason` 必须是下列六词之一。
- `missing_binary`：PATH 查找（`which`）找不到二进制。
- `not_supported_platform`：当前平台无此机制（如非 Linux 的 `/proc/mounts`）。
- `timeout`：子进程超时。
- `nonzero_exit`：命令可执行但返回码非 0。
- `parse_error`：输出无法解析（如 `nvidia-smi` CSV 异常、`/proc/mounts` 格式异常、ffprobe 时长非数值）。
- `probe_failed`：兜底（其它异常，含占位快照）。

## 5. 验证命令（只读）

```bash
cd ~/Projects/NekoOLMR
wc -l docs/CAPABILITIES.md
grep -c '^### 1\.' docs/CAPABILITIES.md                       # 能力条目数（应为 11）
~/.venvs/neko-test/bin/python - <<'PY'
import json, pathlib, sys
sys.path.insert(0, "tools"); import export_contract as e
d = pathlib.Path("contracts/capabilities")
snap = json.loads((d / "capabilities.snapshot.json").read_text())
sch = json.loads((d / "capabilities.schema.json").read_text())
inv = json.loads((d / "inventory.json").read_text())
isch = json.loads((d / "inventory.schema.json").read_text())
errs = e.validate(sch, snap) + e.validate(isch, inv)
print("errors:", errs); sys.exit(1 if errs else 0)
PY
~/.venvs/neko-test/bin/python tools/export_contract.py --check  # 既有契约不被破坏
```

### 5.1 T5 实测记录（2026-12-29，HEAD `80173b2`，证据 `.omo/evidence/platform-capabilities/`）

以下命令全部真实执行；索引与逐条退出码见 `.omo/evidence/platform-capabilities/README.md`。

1. **能力快照**（`capabilities.snapshot.json`）：
   `~/.venvs/neko-test/bin/python -c "import json; from gateway import capabilities as c; print(json.dumps(c.probe_all(), ensure_ascii=False, indent=2))"` → exit 0。
   结果：11 能力键集合完整；`gpu available=false reason=nonzero_exit`（本机 nvidia-smi rc=6「No devices were found」）、`compsize available=false reason=missing_binary`，其余 9 项 available（`fs_mounts`/`zfs`/`ffmpeg`/`ffprobe`/`git`/`chromium`/`xz`/`paddle_worker`/`service_manager`）。
   **与契约 snapshot 差异说明**：`contracts/capabilities/capabilities.snapshot.json` 原为 T1 结构占位（全 `probe_failed` + `detail:{placeholder:true}`，其 `_note` 自述「由 T2 probe_all() 产出后回填」），与本次实测不一致；T5 已将 `capabilities`/`platform`/`schema_version` 段回填为与实测一致（`_note` 更新为回填说明），回填后 schema 校验输出 `[]`（exit 0）。
2. **pytest**（`pytest-capabilities.txt`）：`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_capabilities.py tests/test_capabilities_integration.py tests/test_platform_capabilities.py tests/test_platform_templates.py tests/test_metrics_range_storage_about.py tests/test_correctness_hardening.py tests/test_net_process.py tests/test_mihomo_restart_lock.py -q` → exit 0，`76 passed, 1 warning in 2.63s`（warning 为 StarletteDeprecationWarning，非本计划引入）。
3. **check.sh**（`check-sh.txt`）：`bash tools/check.sh` → exit 0，末尾 `CHECK OK`（py_compile / 全量 pytest / bun test / webui JS / ui-audit 全 PASS）。
4. **平台矩阵**（`platform-matrix.txt`）：monkeypatch `sys.platform` + `platform.machine` 后对 3 平台(linux/darwin/win32) × 2 架构(x86_64/aarch64 或 arm64) 逐组合 `capabilities.clear_cache()` + `probe_all()`（临时脚本，不入仓库）→ exit 0。6 组合键集合一致（11 键）、全程不抛；`fs_mounts`/`compsize`/`zfs` 在 darwin/win32 按 `not_supported_platform` 降级。
5. **契约检查**（`contract-check.txt`）：`~/.venvs/neko-test/bin/python tools/export_contract.py --check` → exit 0（`[check] OK`，fixtures 逐字节一致）；`~/.venvs/neko-test/bin/python tools/route_inventory.py --check` → exit 0（`routes.json 一致（count=89）`，89 路由不变）。

## 6. Rust / Go 对齐（Todo 2+）

- 快照顶层：`{"schema_version": "1", "platform": {"os": "linux|darwin|win32", "arch": "<platform.machine() 原值>"}, "capabilities": {<11 id>: probe}}`。
- 每能力 probe：`available` / `reason` / `tool_path` / `version` / `detail`；`detail` 字段名见 §1 与 `contracts/capabilities/inventory.json` 的 `detail_fields`。
- 能力 id 与字段名不可改名（Rust/Go 实现直接按此序列化）。
- 等价快照命令（Python，T2 产出后）：
  `~/.venvs/neko-test/bin/python -c "import json; from gateway import capabilities as c; print(json.dumps(c.probe_all(), ensure_ascii=False, indent=2))"`
- 来源命令说明同时写在 `contracts/capabilities/capabilities.snapshot.json` 的 `_note`。
