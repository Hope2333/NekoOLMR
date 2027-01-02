# go-platform-ci — P2.4 Go 三平台构建矩阵 + 能力探测降级 + CI darwin/windows（rust-go-migration 子计划）

- **slug**: `go-platform-ci`
- **parent**: `.omo/drafts/rust-go-migration.md`（P2.4；D4 / D5 / D11 / D12 / A7 / A9 / Q4 / Q5 / IS-3 / IS-4 / GAP-2 / C11）
- **intent**: clear
- **review_required**: false
- **status**: plan-written
- **approved**: 2027-01-02（用户指示按计划推进 P2.4；Q1–Q2 / Q4–Q8 按推荐默认 ⇒ Q1=A1：Rust=数据面、Go=控制面/网络层/进程编排；Q4 平台优先级 = Linux amd64/arm64 必选、macOS arm64 必选、Windows amd64 best-effort）
- **workspace_root**: `/home/miao/Projects/NekoOLMR`
- **baseline_commit**: `4845c05`（HEAD 以 `git rev-parse --short HEAD` 为准；工作区 `gateway/registry.json` 及其它会话未跟踪的 `.omo/` 目录为已修改状态，**不得触碰**）
- **scope**: 只新增 `go/internal/capabilities/*`、`go/internal/platform/arch.go`、`go/cmd/olmr-capctl/*`、`go/scripts/platform-check.sh`、`go/PLATFORM.md`、`tools/compare_capabilities.py`、`.omo/evidence/go-platform-ci/*`，改写草稿 `go/ci/go-platform-job.yml`（新）与 `go/ci/go-net-job.yml`（矩阵显式 include）；`.github/workflows/ci.yml` 只由主代理按 §4 T4 的合并说明改（替换 `go-net` 块 + 追加 `go-platform` job）。**不改** `gateway/`、`net/`、`ocr/`、`contracts/`、`deploy/`、`rust/`、`go/scripts/build.sh`、`go/README.md`、`go/cmd/olmr-netctl/main.go`。

---

## 0. 用户需求（逐字，不可改写）

> 「后端分步骤分别迁移到rust和go并进行多平台预留。同时最大程度减少外部依赖，但不允许功能降级。
> 同时建造一个mihomo分支nekomo，分别迁移到rust和go并进行多平台预留，最大程度减少外部依赖，高效轻量但不允许功能降级，且尽可能减少内存占用。
> 超大型任务规划，先制作plan draft。」
>
> 「决策。中后期软件要做成可分发打包的静态软件，不可能要求其他机器都自备带库，且能即开即用。python逐步会退出」

draft 对本子计划的定义（`.omo/drafts/rust-go-migration.md:144`，非用户原话）：

> P2.4 `go-platform-ci`：三平台构建矩阵（`go build` GOOS/GOARCH）、能力探测降级（nvidia-smi/compsize/zfs/ffmpeg/git/chromium）、CI 加 darwin/windows job。

draft 已定前提（本计划直接消费，不再重问）：D4 平台抽象+能力探测降级（`:95`）、D5 依赖预算（Go 第三方 ≤3、禁 CGO、静态/交叉编译，`:96`）、D11 静态可分发打包（`:102`）、D12 Python 逐步退出（`:103`）、A7 平台目标（`:73`：Linux amd64/arm64 必选、macOS arm64 必选、Windows amd64 best-effort）、A9 内存验收线（`:75`）、Q4/Q5 平台与内存默认（`:188`/`:189`）、IS-3/IS-4/IS-6（`:31`/`:32`/`:34`）、GAP-2 Linux-only 硬耦合（`:41`）、C11 跨平台发布与 CI 矩阵（`:61`）。验收口径（`:180-181`）：多平台 `go build` 交叉编译成功、CI 至少 linux+macos 跑通、windows 构建产物存在。

前置现状：P2.1 `go-net-port` 已交付（`go/` 模块 + 12 包 + 六目标 `build.sh` + `go-net` job）；P2.2 `go-process-supervisor` 计划已写、**仅 T1 已合入**（`go/internal/process/*`；`go/internal/platform` 尚未建立，由 P2.2 T4 建）；P2.3 `go-registry-api` 计划已写、未实施；P0.3 `platform-capabilities` 已交付 Python 侧能力层（`gateway/capabilities.py` 585 行 + `contracts/capabilities/` + `docs/CAPABILITIES.md`）。

## 1. 目标

在 `go/`（module `neko-olmr/go`，Go ≥ 1.22，**第三方依赖仍仅 `gopkg.in/yaml.v3`**，`CGO_ENABLED=0`）内满足：

1. **能力探测层与 Python 同形（D4 / D12）**：新增 `internal/capabilities`，`ProbeAll() Result` / `Probe(name) Probe` / `RunCmd(name, argv, timeout)` / `ClearCache()` 产出与 `gateway/capabilities.py:575-585 probe_all()` **同形快照**：顶层 `{schema_version:"1", platform:{os,arch}, capabilities:{<11 id>}}`，每能力 `{available, reason, tool_path, version, detail}`；能力 id 固定 11 个（`gateway/capabilities.py:31-43 CAPABILITIES`）；`reason` 固定 6 词（`gateway/capabilities.py:46-53 REASONS`）；**任何路径不 panic**（`exec` 错误/超时/非零/解析失败一律转降级结果）；TTL 缓存 5s（`gateway/capabilities.py:28 TTL_SECONDS`）；未知能力名 → `probe_failed`。
2. **平台分支规则与 Python 一致**：`fs_mounts` 仅 linux（`gateway/capabilities.py:188-217 _precheck` 规则）；`compsize` 仅 linux；`zfs` 非 win32；`paddle_worker` win32 → `not_supported_platform`；`chromium` 仅认 `CHROME_BIN` 与 linux 默认路径（`tools/ui-audit.mjs:21`）；`service_manager` 按 OS 取 `systemctl/launchctl/schtasks`（`gateway/capabilities.py:68-72`）。
3. **平台抽象最小扩展（供 P2.2 复用，不重造）**：`go/internal/platform`（P2.2 T4 产出：`OSName`/`Which`/`ServiceManager`/`ProbeServiceManager`）上**只新增** `arch.go`：`ArchName()`（按 OS 映射到 Python `platform.machine()` 口径：linux/darwin amd64→`x86_64`，darwin arm64→`arm64`，windows amd64→`AMD64`）与 `RepoRoot()`（`NEKO_REPO_ROOT` 环境变量 → 可执行文件上溯 → cwd 兜底）；**不改** `platform.go` 既有签名。
4. **CLI 可验收**：新增 `cmd/olmr-capctl`（`capabilities [--all|name] [--json] [--repo-root DIR]`），缺省 `--all --json` 输出单行 JSON 快照；**不碰** `cmd/olmr-netctl/main.go`（P2.2/P2.3 的写手）与 `go/scripts/build.sh`（P2.1/P2.3 的写手）。
5. **三平台构建矩阵**：`linux/darwin/windows × amd64/arm64` 六目标 `CGO_ENABLED=0 go build -trimpath -ldflags "-s -w" ./cmd/olmr-capctl` 与既有 `./cmd/olmr-netctl` 均通过；`go vet ./...`、`go test ./... -count=1` 全绿；无新增第三方依赖。
6. **CI 的 darwin/windows 覆盖补齐**：`ci.yml` 现有四个 job（`ci` `:19`、`platform-capabilities` `:42`、`rust-skeleton` `:66`、`go-net` `:129`）已有 darwin/windows **构建**覆盖，本计划补的是 **Go 侧能力探测在 darwin/windows 的测试与 CLI 冒烟**（新 job `go-platform`），并把 `go-net` 的矩阵从 `os × goarch` 改为显式 `include` 使测试跑在原生架构 cell（现状 `go-net` 的 `go test` 只在 `matrix.goarch == 'amd64'` 跑，`macos-latest` 实为 arm64 runner，标签与真实架构不符）。
7. **本地门禁脚本**：`go/scripts/platform-check.sh`（仿 `rust/scripts/check.sh` 风格）一键跑 gofmt/vet/test/六目标构建/stripped-PATH 降级/parity；CI 与本地同命令。
8. **证据与零回归**：`.omo/evidence/go-platform-ci/T1.txt…T4.txt` + F1–F3；Python 侧 4 个能力测试文件全绿；不改任何 Python 源码与契约资产；生产仍由 Python 提供服务（不切流）。

## 2. 现状（代码事实，带出处）

> 行号口径：`4845c05` 工作区实测（2027-01-02，linux x86_64）。注意 `gateway/gateway.py` 当前 **11,645 行**（`gateway/capabilities.py:1` 文档里的行号是 T1 时的旧值，以本表为准）。

| 事实 | 出处 |
|---|---|
| `ci.yml` 四 job：`ci` `:19`（ubuntu，`pytest tests/ -q` + `bun test tests/ui/`）、`platform-capabilities` `:42`（ubuntu/macos/windows-latest，windows `continue-on-error` `:48`，跑 `tests/test_capabilities.py tests/test_platform_capabilities.py tests/test_platform_templates.py`）、`rust-skeleton` `:66`（include：linux amd64/arm64 musl、macos-14 arm64、macos-13 amd64、windows amd64 `continue-on-error`）、`go-net` `:129`（`os × goarch`，测试仅 `goarch == 'amd64'` `:150-151`，六目标构建 `:154-167`，第三方 ≤3 `:168-174`） | `.github/workflows/ci.yml:19,42,66,129,150-151,154-167` |
| `go-net` job 草稿来源 | `go/ci/go-net-job.yml`（P2.1 草稿，已粘贴进 `ci.yml`） |
| `go/scripts/build.sh` 72 行：六目标构建 `./cmd/olmr-netctl` → `go/dist/<os>_<arch>/` + `SHA256SUMS`，回写 `go/BUILD.md` | `go/scripts/build.sh:15-22,39,50-53,57-70` |
| `go/go.mod`：`module neko-olmr/go`，`go 1.22`，仅 `gopkg.in/yaml.v3 v3.0.1` | `go/go.mod:1-5` |
| 本机工具链：`go1.27.5`、`cargo 1.101.0`、`python3 3.14.10`；测试 venv `~/.venvs/neko-test/bin/python` | `go/BUILD.md:6`、`docs/DEVELOPING.md:10-11` |
| `go/internal/platform` **在 HEAD `4845c05` 尚不存在**（P2.2 T4 将建 `platform.go`：`OSName`/`Which`/`ServiceManager`/`ProbeServiceManager`）；工作区已有并发会话未跟踪的 `go/internal/{backendmgr,registry,service,settings}`（P2.2/P2.3 进行中，**不得触碰**） | `ls go/internal/`（HEAD 12 包；工作区多 4 个未跟踪目录，无 `platform`）；`.omo/evidence/go-process-supervisor/` 仅 `T1.txt` |
| `go/` 既有包：constants/ctlclient/genconfig/ipcheck/linkparser/log/nodeguard/preflight/process/store/subscriptions/supervisor；`cmd/` 仅 `olmr-netctl` | `go/README.md:9-27` |
| `gateway/capabilities.py` 585 行：`CAPABILITIES` `:31-43`（11 id）、`REASONS` `:46-53`、`_BINARIES` `:58-66`、`_SERVICE_MANAGERS` `:68-72`、`TTL_SECONDS=5.0` `:28`、`_norm_os` `:85-94`、`_probe_obj` `:105-122`、`_which` `:157`、`_exec` `:171-185`、`_precheck` `:188-217`、`run_cmd` `:220-240`、`_probe_gpu` `:246-298`、`_probe_fs_mounts` `:305-341`、`_probe_compsize` `:344-360`、`_probe_zfs` `:363-392`、`_probe_versioned_binary` `:395-409`、`_probe_git` `:427-454`、`_probe_chromium` `:457-474`、`_probe_xz` `:477-486`、`_probe_paddle_worker` `:489-515`、`_probe_service_manager` `:518-532`、`probe` `:553-572`、`probe_all` `:575-585` | `gateway/capabilities.py` 对应行 |
| 契约：顶层 required `[schema_version, platform, capabilities]`；`os` enum `linux/darwin/win32`；`capabilities` required 11 id、`additionalProperties:false`；每 probe required `[available, reason, tool_path, version, detail]`；`reason` 6 词 enum 或 null | `contracts/capabilities/capabilities.schema.json`；校验器 `tools/export_contract.py:155 validate(schema, value)` |
| 能力契约文档与快照：11 能力表（探测方式/detail/缺失语义/平台 L·M·W/消费点） | `docs/CAPABILITIES.md` §1；`contracts/capabilities/capabilities.snapshot.json` |
| Python 能力测试：`tests/test_capabilities.py`（19 用例，含 schema 校验 `:257`、TTL `:278`、reason 不变式 `:330`）、`tests/test_capabilities_integration.py`（7 用例）、`tests/test_platform_capabilities.py`（平台矩阵 `:31`）、`tests/test_platform_templates.py`（3 用例） | `tests/test_capabilities*.py`、`tests/test_platform_*.py` |
| 消费点（Python）：`_tier_decision` `:696`（`run_cmd("gpu")` `:702`）、`_gpu_snapshot` `:6197`（`:6204`）、`_fs_info` `:7054`（`probe("fs_mounts")` `:7063`）、`_compression_probe` `:7076`（compsize `:7095`、zfs `:7113`）、`_git_run` `:7289`（`:7291`）、`_git_info` `:7297`；`ocr/multi_tools.py:732-733`（ffmpeg/ffprobe `shutil.which`）；`tools/ui-audit.mjs:21`（`CHROME_BIN`） | `gateway/gateway.py:696,702,6197,6204,7054,7063,7076,7095,7113,7289,7291,7297`、`ocr/multi_tools.py:732-733`、`tools/ui-audit.mjs:21` |
| `rust/scripts/check.sh` 22 行（无 cargo 时 exit 0）；`rust-skeleton` 覆盖 linux musl amd64/arm64、darwin amd64/arm64、windows amd64（无 windows arm64，属 A7 best-effort 范围外） | `rust/scripts/check.sh`、`.github/workflows/ci.yml:66-128` |
| 证据目录：`.omo/evidence/go-net-port/`（T1–T5）、`.omo/evidence/platform-capabilities/` | `ls .omo/evidence/` |

**现状对 P2.4 范围的含义**：draft 写的「CI 加 darwin/windows job」在 P1.1/P2.1 后**已部分成立**（`rust-skeleton`、`go-net`、`platform-capabilities` 都跑三平台）。P2.4 不是重复加 job，而是：① 新 job `go-platform` 在 darwin/windows **运行** Go 能力探测测试与 CLI 降级冒烟（现状 `go-net` 在 macos 只跑构建不跑测试）；② `go-net` 矩阵改为显式 `include`，让测试 cell 的标签与 runner 真实架构一致；③ `rust-skeleton` 不动（审计结论写入 F1）。

## 3. 非目标（Must-NOT-Have）

- **不做 HTTP 路由 / `/api/ui/*` / 网关控制面**（P2.3 `go-registry-api`）；本计划只加一个 CLI `olmr-capctl`。
- **不做服务模板生成 / `svc` 子命令 / `backendmgr` / `netlayer`**（P2.2 T2–T5）；本计划只**消费** P2.2 T4 的 `internal/platform`，不创建它、不改 `platform.go`。
- **不改 `go/scripts/build.sh`**（P2.1 资产、P2.3 将增量扩展 `olmr-gateway`）；本计划另建 `go/scripts/platform-check.sh`，六目标构建由 CI 循环直接执行。
- **不改 `cmd/olmr-netctl/main.go`**（P2.2/P2.3 写手）；新命令独立成 `cmd/olmr-capctl`。
- **不改 Python 源码**（`gateway/`、`ocr/`、`net/`、`tools/ui-audit.mjs`）；不改 `contracts/`、`docs/CAPABILITIES.md`、`docs/DEVELOPING.md`。
- **不做 Rust 侧能力探测**（Rust 数据面只消费结果；归 P1.x/P5）。
- **不做 Windows 原生服务/Job Object/信号语义**（P2.2 范围，A7 best-effort）。
- **不切流**：`OLMR_EDGE` 默认仍 Python；`NEKO_NET_DISABLED=1` 行为不变；不安装服务、不改 `~/.local/share/neko-olmr/`。
- **不引入任何第三方依赖**（含 JSON schema 校验库；Go 侧用 stdlib 手写结构断言）。

## 4. Todos

> 执行顺序：T1 → T2（CLI/脚本/文档，依赖 T1）→ T3（单测/对拍，依赖 T1、T2；对拍脚本可与 T1 并行起草）→ T4（CI 草稿，依赖 T2 的 CLI 与 T3 的测试）→ T5（证据/回归）。每 todo 一个 commit；只改 §0 scope 白名单路径。Go 测试统一 `go test ./internal/capabilities/... -count=1`（本地 `cd go && go test ./... -count=1`）。

### Wave 1 — 平台扩展 + 能力探测核心（依赖 P2.2 T4）

- [x] 1. `internal/platform/arch.go` + `internal/capabilities` 核心包（11 能力、TTL 缓存、`RunCmd`、`ProbeAll`）
  - What to do:
    - 前置门禁：`test -f go/internal/platform/platform.go`（P2.2 T4 必须已合入）。若不存在 → **停等，不创建 `platform.go`**，在 evidence `T1.txt` 记录 `BLOCKED: P2.2 T4 pending`，并仅推进 §6「不依赖未完成 todo 的部分」。
    - 新增 `go/internal/platform/arch.go`（**只新增，不改 `platform.go`**）：`func ArchName() string`（按 `OSName()` 映射：linux/darwin 的 amd64→`x86_64`、arm64 在 darwin→`arm64` 在 linux→`aarch64`；windows amd64→`AMD64`；其余原样 `runtime.GOARCH`，注释写明对齐 Python `platform.machine()` 口径）；`func RepoRoot() string`（`NEKO_REPO_ROOT` → 可执行文件上溯含 `go.mod` 的目录 → `os.Getwd()` 上溯；找不到回退 cwd）。
    - 新增 `go/internal/capabilities/capabilities.go`：常量 `SchemaVersion = "1"`、`TTL = 5 * time.Second`、`CapabilityIDs`（11 个，顺序与 `gateway/capabilities.py:31-43` 一致：gpu, fs_mounts, compsize, zfs, ffmpeg, ffprobe, git, chromium, xz, paddle_worker, service_manager）、`Reasons` 6 词（`gateway/capabilities.py:46-53`）；类型 `Probe struct { Available bool; Reason *string; ToolPath *string; Version *string; Detail map[string]any }`（JSON tag `available/reason/tool_path/version/detail`，nil 字段序列化为 `null`，`Detail` 永不 nil）、`Result struct { SchemaVersion string; Platform Platform; Capabilities map[string]Probe }`（`platform:{os,arch}`）。
    - 核心原语：`lookPath`/`runCommand`/`now` 包级变量作 test seam（默认 `exec.LookPath`/`exec.CommandContext`/`time.Now`）；`which(binary)` TTL 缓存；`exec(name, argv, timeout)` 错误映射：`exec.ErrNotFound`/`*exec.Error`/`os.IsNotExist`→`missing_binary`，`context.DeadlineExceeded`→`timeout`，其它→`probe_failed`；`RunCmd(name string, args []string, timeout time.Duration) (stdout string, rc int, reason *string, ok bool)`：未知能力→`probe_failed`；先 `precheck`；`rc != 0` 记录 `nonzero_exit` 并返回 stdout（截断 2000 字符）；**永不 panic**（defer recover → `probe_failed`）；记录最近 reason（供 `Probe` 取）。
    - `precheck(name)` 逐条移植 `gateway/capabilities.py:188-217`：`fs_mounts`/`compsize` 仅 linux；`zfs` 非 win32；`chromium`：`CHROME_BIN` 非空放行，linux 且 `which("chromium")` 命中放行，否则 `missing_binary`；`paddle_worker` win32→`not_supported_platform`；`service_manager` 非三平台→`not_supported_platform`、缺 `which(binary)`→`missing_binary`；其余缺 binary→`missing_binary`。
    - 11 个探测函数（与 Python 同名同参同 detail 字段）：`probeGPU`（`nvidia-smi --query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu --format=csv,noheader,nounits`，timeout 1.5s，`splitN(5)` 解析失败→`parse_error`；detail `name/total_mib/used_mib/free_mib/util_pct`（整值用 int）；`version` = `--query-gpu=driver_version` 首行）；`probeFSMounts`（仅 linux 文件 `fs_mounts_linux.go` `//go:build linux` 读 `/proc/mounts` + `syscall.Statfs`，`fs_mounts_other.go` `//go:build !linux` 直接 `not_supported_platform`；最长前缀匹配 `realpath(RepoRoot())`；detail `path/fstype/mount/total_bytes/free_bytes/used_bytes`，`total=Blocks*Bsize`、`free=Bavail*Bsize`、`used=(Blocks-Bfree)*Bsize` 对齐 `shutil.disk_usage`；`tool_path="/proc/mounts"`）；`probeCompsize`（`compsize -b <repo>` 5s；detail `stdout[:2000], returncode, applicable=rc==0`）；`probeZFS`（`zfs get -H -p -o value,property compressratio,used,logicalused <repo>` 5s；同形 detail）；`probeFFmpeg`/`probeFFprobe`（`-version` 5s；detail `{path}` / `{duration_s:null}`）；`probeGit`（`--version` 3s；逐项 `rev-parse HEAD`/`--short`/`--abbrev-ref HEAD`、`describe --tags --always`、`log -1 --format=%cI`、`%s`、`status --porcelain`（dirty bool）、`remote get-url origin`，各自 3s 且失败即回落默认：`commit/short="unknown"`，其余 `""`）；`probeChromium`（`CHROME_BIN` 存在（`which` 或 `os.Stat` 是文件）→ ok `tool_path`、`detail{source:"env:CHROME_BIN"}`；否则 `missing_binary` 且 `detail{source:"env:CHROME_BIN"}`；linux 再试 `which("chromium")` → ok `detail{source:"default_path"}`；否则 `missing_binary` `detail{source:null}`）；`probeXZ`（`xz --version` 5s）；`probePaddleWorker`（读 `RepoRoot()/ocr/config.json` 的 `paddle_python`/`paddle_worker` 两键，均为非空字符串且 `isFile` → ok；读不到文件→`missing_binary`；detail 两字段）；`probeServiceManager`（调 `platform.ServiceManager()` 取 `binary, manager`，`--version` 3s，detail `{manager}`；**复用 P2.2 T4 的 `ProbeServiceManager` 判定，不复制 OS 表**）。
    - `Probe(name string) Probe`：未知名→`probeFailed`；TTL 缓存（`now()` 可注入）；返回**深拷贝**；`available=true` ⇒ `Reason=nil`；`available=false` ⇒ `Reason` 必为 6 词之一（非法→`probe_failed`）；`defer recover`。
    - `ProbeAll() Result`：`{schema_version:"1", platform:{os: platform.OSName()（`linux|darwin|windows`→schema 的 `linux|darwin|win32` 映射）, arch: platform.ArchName()}, capabilities:{每个 id: Probe(id)}}`；键集合固定（探测失败也在）。
    - `ClearCache()`。
  - Acceptance:
    - `cd go && gofmt -l internal/capabilities internal/platform/arch.go` → 空
    - `cd go && go vet ./...` → exit 0
    - `cd go && CGO_ENABLED=0 go build ./...` → exit 0
    - `cd go && go test ./internal/capabilities/... -count=1` → 全绿（本 todo 至少含 1 个冒烟测试：`ProbeAll()` 键集合 == 11 且每个 probe 满足 reason 不变式）
    - `cd go && go list -m all | tail -n +2 | wc -l` → ≤ 3
    - `test -f go/internal/platform/platform.go && git diff --stat -- go/internal/platform/platform.go` → 空（未改既有文件）
  - QA: 全包无 `os.Exit`/`log.Fatal`/裸 `panic`（`grep -rnE 'os\.Exit|log\.Fatal|panic\(' go/internal/capabilities/` 仅测试或 recover 注释）；无 `net/http`；无 CGO（`grep -rn 'import "C"' go/` 为空）；`git diff -- gateway/ ocr/ contracts/ deploy/ rust/` 为空。
  - Commit: `feat(go): platform 能力探测层（11 能力 / TTL / RunCmd / ProbeAll）与 ArchName/RepoRoot（P2.4 T1）`
  - Recommended task executor category: `deep-high`（跨包契约：必须对齐 `gateway/capabilities.py` 与 `contracts/capabilities/capabilities.schema.json` 的细节语义）

### Wave 2 — CLI + 本地门禁脚本 + 平台文档（依赖 T1）

- [x] 2. `cmd/olmr-capctl` + `go/scripts/platform-check.sh` + `go/PLATFORM.md`
  - What to do:
    - 新增 `go/cmd/olmr-capctl/main.go`：`olmr-capctl capabilities [name] [--all] [--json] [--repo-root DIR]`；`--repo-root` 写 `NEKO_REPO_ROOT`（或直接传 `RepoRoot` 选项）；缺省 `--all --json` 打印 `ProbeAll()` 单行 JSON（`json.Marshal`，`SetEscapeHTML(false)`）；非 json 模式打印 `id<TAB>available<TAB>reason<TAB>version` 表格；未知能力名 → stderr + exit 2（**不 panic**）；`--version` 打印 `olmr-capctl <ver>`（读 `net.go` 的版本常量）。**不改** `cmd/olmr-netctl/main.go`。
    - 新增 `go/scripts/platform-check.sh`（`set -euo pipefail`；仿 `rust/scripts/check.sh:1-22`）：① `gofmt -l .` 非空则失败；② `go vet ./...`；③ `go test ./... -count=1`；④ 六目标循环（与 `ci.yml:154-167` 同命令）构建 `./cmd/olmr-netctl` 与 `./cmd/olmr-capctl` 到 `go/dist/<os>_<arch>/`（`dist/` 已被 `go/.gitignore` 忽略）；⑤ stripped-PATH 降级冒烟：`PATH=$EMPTY go run ./cmd/olmr-capctl capabilities --all --json` 必须 exit 0 且 `python3 -c` 断言 JSON 可解析、11 键、每 probe `available==false` 或（linux 且 id==fs_mounts）；⑥ `~/.venvs/neko-test/bin/python tools/compare_capabilities.py --check`（T3 未合入前以 `if [ -f tools/compare_capabilities.py ]` 守卫，T3 合入后必跑）；⑦ `echo "PLATFORM CHECK OK"`。脚本不安装服务、不碰 `~/.local/share/`。
    - 新增 `go/PLATFORM.md`（**不改 `go/README.md`**）：能力表 11 行（id / Go 探测函数 / 平台规则 / 缺失降级 / 消费点对照 Python 行号）、`ArchName` 映射表、`RepoRoot` 解析顺序、TTL/缓存语义、已知偏差（仅记 arch 字符串映射与 fs_mounts 公式对齐）、CI 合并说明（指向 §4 T4）、回滚。
  - Acceptance:
    - `cd go && go build -o /tmp/olmr-capctl ./cmd/olmr-capctl && /tmp/olmr-capctl capabilities --all --json | python3 -c 'import json,sys; d=json.load(sys.stdin); assert set(d)=={"schema_version","platform","capabilities"} and len(d["capabilities"])==11; print("capctl OK")'` → `capctl OK`
    - `cd go && mkdir -p /tmp/empty-path && PATH=/tmp/empty-path /tmp/olmr-capctl capabilities --all --json` → exit 0（linux 下仅 `fs_mounts.available==true`，其余 `available==false`）
    - `sh go/scripts/platform-check.sh` → 末尾 `PLATFORM CHECK OK`（本机 linux；脚本任意 cwd 可跑）
    - `ls go/dist/{linux,darwin,windows}_{amd64,arm64}/olmr-capctl*` → 6 个产物存在（`.exe` 仅在 windows 目录）
    - `git diff --stat -- go/scripts/build.sh go/README.md go/cmd/olmr-netctl/` → 空
  - QA: 脚本不写入仓库内文件（除 `go/dist/` 被忽略）；`grep -nE 'curl|wget|sudo|systemctl' go/scripts/platform-check.sh` 为空；`git status --short` 只多白名单文件。
  - Commit: `feat(go): omlr-capctl CLI + platform-check 门禁脚本 + PLATFORM.md（P2.4 T2）`
  - Recommended task executor category: `quick`（改动点明确：main.go + 脚本 + 文档）

### Wave 3 — 能力探测测试 + Python 对拍 + schema 形状（依赖 T1、T2）

- [x] 3. 能力探测单测、契约形状测试、`tools/compare_capabilities.py` Python↔Go 对拍
  - What to do:
    - 新增 `go/internal/capabilities/capabilities_test.go`（表驱动，seam 注入，**不写 shell 假二进制**——Windows 无 sh）：
      1. 键集合 == `contracts/capabilities/capabilities.schema.json` 的 `capabilities.required`（11）；
      2. schema 形状断言：测试读 `../../contracts/capabilities/capabilities.schema.json`（stdlib `encoding/json` 解析），断言顶层 required 三键存在、`os` 值 ∈ schema `platform.os.enum`、每 probe 的 required 五键存在、`capabilities` 键集 == required 且无额外键（`additionalProperties:false`）、`reason` ∈ 6 词或 null、`available=true ⇒ reason==null`；
      3. reason 不变式（仿 `tests/test_capabilities.py:330`）：每个 probe 都满足；
      4. `Probe("nope")` → `probe_failed`；
      5. `runCommand` seam 返回 `exec.ErrNotFound` → `missing_binary`；返回 `context.DeadlineExceeded` → `timeout`；返回非零 rc → `nonzero_exit` 且 stdout 截断 ≤2000；返回无法解析的 nvidia-smi 输出 → `parse_error`；`RunCmd` 对 `os/exec` panic 被 recover → `probe_failed`（仿 `test_run_cmd_oserror_is_probe_failed`）；
      6. `fs_mounts` 在 `OSName()=="darwin"`/`"win32"`（用 `platform` 包可注入的 OS 变量或 seam）→ `not_supported_platform`（仿 `test_fs_mounts_darwin_not_supported_platform`）；win32 矩阵：`zfs`/`paddle_worker` → `not_supported_platform`（仿 `test_win32_platform_matrix_reasons`）；
      7. TTL：`now` 注入固定时钟 → 第二次 `Probe` 不重复调用 `runCommand`；`ClearCache()` 后重新调用（仿 `:278`/`:303`）；
      8. `CHROME_BIN`：`t.Setenv("CHROME_BIN", tmpfile)` → `available=true`、`detail.source=="env:CHROME_BIN"`；unset + 非 linux → `missing_binary`（仿 `:316`）；
      9. `ProbeAll()` 在所有 `runCommand` 都失败时仍返回 11 键、不 panic、全部 `available=false`（仿 `:223`）；
      10. `paddle_worker`：`t.TempDir()` 造 `ocr/config.json` + 两个文件 → ok；缺键 → `missing_binary`；`RepoRoot` 通过 `NEKO_REPO_ROOT` 注入。
    - 新增 `tools/compare_capabilities.py`：读 Python `gateway.capabilities.probe_all()` 与 Go `olmr-capctl capabilities --all --json` 两份快照（Go 侧路径由 `--go-bin` 指定，缺省 `go/dist/<os>_<arch>/olmr-capctl`；Python 侧用当前解释器 `import gateway.capabilities`），在**剥离 PATH**（`PATH=<空临时目录>`）下各跑一次，断言：顶层三键一致、`capabilities` 键集一致、每 probe 五键类型一致、`reason` 相等（`available=false` 的用例：缺失二进制→`missing_binary`，非 linux 规则→`not_supported_platform`）、`arch` 经归一化表（x86_64/amd64/AMD64→`amd64`；aarch64/arm64→`arm64`）后相等、`os` 映射一致（Go `windows`↔Python `win32`）；**只比形状与 reason，不比 `available` 的数值**（机器装没装 ffmpeg 不同）；`--check` 语义：不一致 exit 1；输出一行 `compare_capabilities OK`。
  - Acceptance:
    - `cd go && go test ./internal/capabilities/... -count=1 -v` → 全绿（`--- PASS` ≥ 10）
    - `cd go && CGO_ENABLED=0 go build -trimpath -ldflags "-s -w" -o dist/linux_amd64/olmr-capctl ./cmd/olmr-capctl` → exit 0
    - `~/.venvs/neko-test/bin/python tools/compare_capabilities.py --check` → exit 0，输出含 `compare_capabilities OK`
    - `sh go/scripts/platform-check.sh` → 含 `compare_capabilities OK` 与 `PLATFORM CHECK OK`（⑥ 守卫不再跳过）
    - `~/.venvs/neko-test/bin/python -m pytest tests/test_capabilities.py tests/test_capabilities_integration.py tests/test_platform_capabilities.py tests/test_platform_templates.py -q` → 全绿（零回归）
  - QA: `tools/compare_capabilities.py` 不含网络、不含密钥、不写仓库内文件（只用 `tempfile`）；Go 测试无 `runtime.GOOS == "windows"` 下的 shell 调用；`git status --short` 只多白名单文件。
  - Commit: `test(go): capabilities 单测 + schema 形状 + Python↔Go 对拍（P2.4 T3）`
  - Recommended task executor category: `deep-low`（目标与用例表已给定，按表落地）

### Wave 4 — CI 草稿（新 `go-platform` job + 扩展 `go-net` 矩阵）（依赖 T2、T3）

- [x] 4. `go/ci/go-platform-job.yml` + 改写 `go/ci/go-net-job.yml` + 主代理合并说明
  - What to do:
    - 新增 `go/ci/go-platform-job.yml`（DRAFT 注释头，同 `go/ci/go-net-job.yml` 风格）：job 名 `go-platform`；`strategy.fail-fast: false`；**显式 include** 矩阵（6 cell）：
      | cell | os | goarch | 构建目标 | 运行测试 |
      |---|---|---|---|---|
      | linux-amd64 | `ubuntu-latest` | amd64 | linux/amd64 | ✅ 原生 |
      | linux-arm64 | `ubuntu-latest` | arm64 | linux/arm64 | ❌ 仅交叉编译 |
      | darwin-amd64 | `macos-13` | amd64 | darwin/amd64 | ✅ 原生 |
      | darwin-arm64 | `macos-14` | arm64 | darwin/arm64 | ✅ 原生 |
      | windows-amd64 | `windows-latest` | amd64 | windows/amd64 | ✅ 原生（`continue-on-error: ${{ matrix.os == 'windows-latest' }}`，A7 best-effort） |
      | windows-arm64 | `windows-latest` | arm64 | windows/arm64 | ❌ 仅交叉编译 |
      steps：`actions/checkout@v4` → `actions/setup-go@v5`（`go-version: "1.22"`，`cache-dependency-path: go/go.sum`）→ `go vet ./...`（`working-directory: go`）→ `go test ./internal/capabilities/... -count=1`（`if: matrix.run_tests == true`，shell bash）→ 六目标交叉构建循环（与 `ci.yml:154-167` 同命令，构建 `./cmd/olmr-netctl` 与 `./cmd/olmr-capctl`，断言产物存在并 echo `6 targets x 2 binaries ok`）→ stripped-PATH 降级冒烟（linux/macos 用 `bash`，`PATH="$RUNNER_TEMP/empty"` 下跑原生 `dist/<os>_<arch>/olmr-capctl capabilities --all --json` 断言 exit 0 且 11 键）→ `python3 tools/compare_capabilities.py --check --go-bin dist/<os>_<arch>/olmr-capctl`（仅 linux-amd64 cell，`if: matrix.compare == true`）。
    - 改写 `go/ci/go-net-job.yml`：矩阵改为显式 `include`（同 `rust-skeleton` 风格）：`ubuntu-latest/amd64`（run_tests true）、`ubuntu-latest/arm64`（false）、`macos-13/amd64`（true）、`macos-14/arm64`（true）、`windows-latest/amd64`（true，continue-on-error）、`windows-latest/arm64`（false）；删除 `matrix.goarch == 'amd64'` 的误导条件（测试跑在 `run_tests == true` 的原生 cell）；保留 `go vet ./...`、`CGO_ENABLED=0 go build ./...`、六目标构建循环、`go list -m all` ≤3。DRAFT 头注释写清「替换 `ci.yml` 现有 `go-net:` 整段」。
    - 合并说明（写进两个草稿的注释头 + `T4.txt` 证据，**主代理唯一执行**，本计划不直接改 `ci.yml`）：
      1. 确认 `git rev-parse --short HEAD` 与 P2.3 是否已改 `ci.yml`（`go-registry-api` 会在六目标循环加 `olmr-gateway` 一行）——**串行合并**：若 P2.3 已合入，则保留其 `olmr-gateway` 构建行，只替换 `go-net` 矩阵块；
      2. `git show HEAD:.github/workflows/ci.yml` 备份到 `/tmp/ci.yml.bak-$(date +%s)`；
      3. 用脚本按行替换 `ci.yml:129-174`（`go-net:` 至文件尾）为新草稿内容；在文件尾追加 `go-platform:` job 段（草稿去掉注释头）；
      4. 校验：`python3 -c 'import yaml,sys; d=yaml.safe_load(open(".github/workflows/ci.yml")); assert set(d["jobs"])=={"ci","platform-capabilities","rust-skeleton","go-net","go-platform"}; print("ci.yml jobs OK")'`（yaml 用测试 venv 或系统 python；无 yaml 时用 `grep -c '^  [a-z].*:$'` 辅助）；`git diff -- .github/workflows/ci.yml` 只含两 job 变更、无 `ci`/`platform-capabilities`/`rust-skeleton` 改动；
      5. 提交（主代理）：`ci: go-platform job + go-net 显式 include 矩阵（P2.4 T4）`。
    - `rust-skeleton` 审计结论（写入 `T4.txt` 与 `go/PLATFORM.md`）：现状已覆盖 linux musl amd64/arm64、darwin amd64/arm64、windows amd64；windows arm64 缺位属 A7 best-effort 范围外，**本计划不改**，如需补另开子计划。
  - Acceptance:
    - `ls go/ci/go-platform-job.yml go/ci/go-net-job.yml` → 两文件存在；`grep -n 'runs-on\|matrix.run_tests\|olmr-capctl\|compare_capabilities' go/ci/go-platform-job.yml go/ci/go-net-job.yml` 命中预期行（草稿带 DRAFT 注释头，yaml 解析在合并进 `ci.yml` 后由步骤 4 校验）
    - `git diff -- .github/workflows/ci.yml` → 空（本 todo 不直接改）
    - `grep -n 'go-platform:' go/ci/go-platform-job.yml` → 1 处；`grep -c 'include:' go/ci/go-platform-job.yml go/ci/go-net-job.yml` → 各 1
    - 草稿内无 `${{ secrets.* }}`、无 `shell: cmd`、windows cell 全部 `continue-on-error: ${{ matrix.os == 'windows-latest' }}`
  - QA: 草稿内构建循环命令与 `go/scripts/platform-check.sh` 逐字一致（`diff <(grep 'go build' ...) ...` 人工核对）；`ci.yml` 未被本 todo 修改；`git status --short` 只多两个 `go/ci/*.yml`（go-net-job.yml 为 M）。
  - Commit: `ci(draft): go-platform job + go-net 显式 include 矩阵草稿（P2.4 T4；ci.yml 由主代理合并）`
  - Recommended task executor category: `deep-low`

### Wave 5 — 证据落盘与全量回归（依赖 T1–T4）

- [x] 5. 证据 `.omo/evidence/go-platform-ci/` + 全量回归 + 两次一致
  - What to do:
    - 生成 `.omo/evidence/go-platform-ci/`：`T1.txt`（`gofmt -l`、`go vet`、`go build`、`go test ./internal/capabilities/... -v`、`go list -m all` 输出 + 退出码；若 P2.2 T4 未合入则含 `BLOCKED` 记录）、`T2.txt`（`olmr-capctl` 两次 JSON 输出、stripped-PATH 降级输出、`platform-check.sh` 输出、6 产物 `ls`）、`T3.txt`（capabilities 测试输出、`compare_capabilities.py --check` 输出、4 个 Python 能力测试文件输出）、`T4.txt`（两草稿 `grep` 断言、`ci.yml` 合并说明与校验命令、`rust-skeleton` 审计）、`T5-matrix.txt`（3 OS × 2 arch 能力探测矩阵：本机 linux 实测 + 由 `GOOS` 编译期标签推导的 darwin/windows 规则表）、`README.md`（索引：每条命令 + 退出码 + 结论）。
    - 全量回归：`cd go && go test ./... -count=1`；`~/.venvs/neko-test/bin/python -m pytest tests/test_capabilities.py tests/test_capabilities_integration.py tests/test_platform_capabilities.py tests/test_platform_templates.py -q`；`sh go/scripts/platform-check.sh`；`git diff -- gateway/ net/ ocr/ contracts/ deploy/ rust/` 为空。
    - 两次一致：同一组命令跑两遍（间隔 ≥1s），`diff <(cmd) <(cmd)` 无差异（只对确定性输出：`go test` 摘要、`compare_capabilities --check`、`olmr-capctl --all --json` 的 `available/reason` 字段——`detail` 里时间相关字段若存在则在 README 说明排除）。
  - Acceptance:
    - `ls .omo/evidence/go-platform-ci/` → 含 `README.md`、`T1.txt`、`T2.txt`、`T3.txt`、`T4.txt`、`T5-matrix.txt`
    - `grep -c "exit=0" .omo/evidence/go-platform-ci/README.md` ≥ 6
    - `cd go && go test ./... -count=1` → 全绿；`go vet ./...` → exit 0
    - `sh go/scripts/platform-check.sh` → `PLATFORM CHECK OK`
    - 两次 `~/.venvs/neko-test/bin/python tools/compare_capabilities.py --check` 输出逐字节一致
  - QA: 证据文件内无密钥/令牌（`grep -riE 'api[_-]?key|token|secret' .omo/evidence/go-platform-ci/` 无敏感值）；`git status --short` 只新增白名单路径；不提交 `go/dist/`。
  - Commit: `docs(evidence): P2.4 平台矩阵与能力降级证据（P2.4 T5）`
  - Recommended task executor category: `quick`

## 5. Final verification wave

- [x] F1. Plan compliance：5 个 todo 全 `[x]`；每 todo 有实现 commit + `.omo/evidence/go-platform-ci/T*.txt`；`git log --stat` 显示改动只落在 `go/internal/capabilities/*`、`go/internal/platform/arch.go`、`go/cmd/olmr-capctl/*`、`go/scripts/platform-check.sh`、`go/PLATFORM.md`、`go/ci/go-platform-job.yml`、`go/ci/go-net-job.yml`、`tools/compare_capabilities.py`、`.omo/evidence/go-platform-ci/*`、`.omo/plans/go-platform-ci.md`；`ci.yml` 改动仅主代理合并 commit（`git show --stat` 只含两 job）；**不含** `gateway/`、`net/`、`ocr/`、`contracts/`、`deploy/`、`rust/`、`go/scripts/build.sh`、`go/README.md`、`go/cmd/olmr-netctl/`。
  - Acceptance: `git diff --name-only <T1前>..HEAD` 全部 ⊆ 白名单；`git diff --name-only <T1前>..HEAD -- gateway/ net/ ocr/ contracts/ deploy/ rust/ go/scripts/build.sh go/README.md go/cmd/olmr-netctl/` 为空；`grep -c '^- \[ \]' .omo/plans/go-platform-ci.md` == 0（F1–F3 自身除外）。
- [x] F2. 可复现全绿：在干净工作区（`git stash -u` 或新 clone）重跑：`cd go && gofmt -l . && go vet ./... && go test ./... -count=1 && CGO_ENABLED=0 go build ./...`；六目标 `olmr-capctl` 构建；`sh go/scripts/platform-check.sh`；`~/.venvs/neko-test/bin/python tools/compare_capabilities.py --check`；4 个 Python 能力测试文件 `-q`；`python3 -c 'import gateway.capabilities'`。全部 exit 0；同一命令两次输出一致（确定性字段）。
  - Acceptance: `go list -m all | tail -n +2 | wc -l` ≤ 3；`grep -rn 'import "C"' go/` 为空；`ls go/dist/{linux,darwin,windows}_{amd64,arm64}/olmr-capctl*` 6 产物；`go test ./internal/capabilities/... -count=1 -v | grep -c '^--- PASS'` ≥ 10。
- [x] F3. 安全与边界审计：无真实服务调用（`grep -rnE 'systemctl|launchctl|schtasks' go/internal/capabilities/` 仅出现在 `platform.ServiceManager()` 返回值消费处，不执行）；测试不写仓库内文件（只用 `t.TempDir()`）；不触碰 `~/.local/share/neko-olmr/`；不修改生产 registry；`compare_capabilities.py` 无网络；草稿 `go/ci/*.yml` 无 `secrets`、windows cell 均 `continue-on-error`；`git diff -- .github/workflows/ci.yml` 仅两 job 变更且 yaml 可解析为 5 job（若主代理已合并）；回滚演练：`git revert` 全部 commit 后 `bash tools/check.sh` 不回归（Python 侧零改动）。
  - Acceptance: 上述 grep 全部符合；`python3 -c 'import yaml; yaml.safe_load(open(".github/workflows/ci.yml"))'` 在合并后通过；`ls .omo/evidence/go-platform-ci/README.md` 存在且含回滚说明。

## 6. 依赖矩阵

| Todo | 依赖 | 阻塞谁 | 说明 |
|---|---|---|---|
| T1 | **P2.2 T4**（`go/internal/platform/platform.go`：`OSName`/`Which`/`ServiceManager`/`ProbeServiceManager`） | T2、T3、T4、T5 | P2.2 当前仅 T1 合入（`.omo/evidence/go-process-supervisor/T1.txt`）；T4 未合入则 T1 停等，**不**创建竞争性 `platform.go`。P2.2 的 T2/T3/T5 **不**是本计划依赖。 |
| T2 | T1 | T3、T4、T5 | CLI 包装 `ProbeAll`/`Probe`/`RunCmd`；`platform-check.sh` 的 ⑥ 步对 `tools/compare_capabilities.py` 有 `-f` 守卫（T3 合入后必跑）。 |
| T3 | T1、T2；`gateway/capabilities.py`（已存在）+ `contracts/capabilities/capabilities.schema.json`（已存在）+ `~/.venvs/neko-test/bin/python` | T4、T5 | Go 单测需 T1 包存在；对拍脚本 `tools/compare_capabilities.py` 只依赖既有 Python 能力层（可提前起草），但 `--check` 验收需 T2 的 `olmr-capctl` 二进制。 |
| T4 | T2、T3（草稿引用 `cmd/olmr-capctl` 与 `internal/capabilities` 测试）；**主代理**执行 `ci.yml` 合并 | T5、F3 | 草稿本身不依赖 P2.2；`go-net` 矩阵改写草稿与 `rust-skeleton` 审计**不依赖任何未完成 todo**。P2.3 `go-registry-api` 也会改 `ci.yml` 六目标循环（加 `olmr-gateway`）与 `go/scripts/build.sh`——本计划**不碰** `build.sh`，`ci.yml` 由主代理串行合并（P2.3 先合则保留其构建行）。 |
| T5 | T1–T4 | F1–F3 | 证据与两次一致。 |
| F1–F3 | T1–T5（F3 的 `ci.yml` yaml 校验需主代理合并后） | — | — |

**不依赖未完成 todo 即可推进的部分**：① T4 的 `go-net` 矩阵改写草稿与 `rust-skeleton` 审计（只读 `ci.yml`）；② T3 的 `tools/compare_capabilities.py`（依赖已交付的 `gateway/capabilities.py`）；③ T2 的 `go/PLATFORM.md` 文档骨架；④ F3 中针对草稿的静态审计。**强依赖 P2.2 T4 的部分**：T1 的 `internal/capabilities` 编译（引用 `platform.OSName/Which/ServiceManager/ProbeServiceManager`）及 T3 的 Go 单测、T2 的 CLI。

**与兄弟计划的关系**：
- P2.1 `go-net-port`（已交付）：本计划复用其六目标构建命令（`ci.yml:154-167`）、`go/go.mod` 依赖预算（≤3）、`cmd/olmr-netctl` 产物断言；**不改** `go/scripts/build.sh`、`go/README.md`。
- P2.2 `go-process-supervisor`（T1 已合入，T2–T5 未）：本计划**只新增** `go/internal/platform/arch.go` 并消费 `platform.go` 四个函数；不实现 `svc`/`backendmgr`/`netlayer`；`service_manager` 能力复用 `ProbeServiceManager` 不复制 OS 表。
- P2.3 `go-registry-api`（计划已写，未实施）：本计划不实现任何 `/api/ui/*` 路由或 `cmd/olmr-gateway`；`ci.yml` 合并顺序由主代理决定（P2.3 若先合，其 `olmr-gateway` 构建行保留在六目标循环中）。
- P0.3 `platform-capabilities`（已交付）：本计划 Go 侧产出与 `contracts/capabilities/capabilities.schema.json` 同形；**不改**该契约、`docs/CAPABILITIES.md`、`gateway/capabilities.py`。

## 7. 风险与回滚

- **风险 1：P2.2 T4 未合入导致 T1 阻塞**——`go/internal/platform` 目前不存在（实测 `ls go/internal/` 仅 12 包）。缓解：T1 首步 `test -f go/internal/platform/platform.go` 门禁；未合入则停等并只推进 §6「不依赖未完成 todo 的部分」；**不**自建 `platform.go`（避免与 P2.2 T4 双写手冲突）。
- **风险 2：Windows 不可运行 shell 假二进制**——Go 测试若用 `.sh` 假命令在 windows-latest 必挂。缓解：探测测试全部走包级 seam（`lookPath`/`runCommand`/`now`）注入假结果，不写 shell 脚本；平台规则用 OS 变量/seam 覆盖三值（linux/darwin/win32）；windows cell 仅跑 `go test ./internal/capabilities/...` 与构建，且 `continue-on-error`（A7 best-effort）。
- **风险 3：`arch` 字符串与 Python `platform.machine()` 不一致**——schema 只要求 string（`contracts/capabilities/capabilities.schema.json`），但 parity 对拍会暴露差异。缓解：`ArchName()` 显式映射表（linux/darwin amd64→`x86_64`、linux arm64→`aarch64`、darwin arm64→`arm64`、windows amd64→`AMD64`），`compare_capabilities.py` 归一化后比较；差异写入 `go/PLATFORM.md`「已知偏差」。
- **风险 4：`fs_mounts` 容量口径漂移**——Python `shutil.disk_usage` 的 `used = total - free`（`free` 为普通用户可用 `Bavail`）。Go `syscall.Statfs`：`total = Blocks*Bsize`、`free = Bavail*Bsize`、`used = (Blocks - Bfree)*Bsize`；若与 Python 有 ≤1 block 差异，记入 `go/PLATFORM.md` 并让 parity 只比 `reason`/键集/类型（不比数值），避免 CI 机器容量不同导致红。
- **风险 5：exec 超时/缺失错误映射不一致**——Go `exec.CommandContext` 超时返回 `signal: killed` 且 `ctx.Err()==DeadlineExceeded`，`exec.ErrNotFound` 仅在 `LookPath` 失败；Python 是 `TimeoutExpired`/`FileNotFoundError`。缓解：`exec` 包装先看 `ctx.Err()` 再判 `errors.Is(err, exec.ErrNotFound)`/`os.IsNotExist`/`*exec.Error`，其余 `probe_failed`；用 seam 单测覆盖 5 类（missing_binary/timeout/nonzero_exit/parse_error/probe_failed），仿 `tests/test_capabilities.py:104-165`。
- **风险 6：TTL 缓存导致测试不确定**——`now` 注入固定时钟；`Probe` 返回深拷贝（改 `Detail` 不污染缓存）；`ClearCache()` 在 `TestMain` 或每用例 `t.Cleanup` 调用。
- **风险 7：`ci.yml` 并发写冲突（P2.3）**——P2.3 也会改 `ci.yml` 六目标循环。缓解：P2.4 只写 `go/ci/*.yml` 草稿，`ci.yml` 由主代理唯一执行（§4 T4 步骤 1–5，含备份与 yaml 校验）；合并前 `git rev-parse --short HEAD` 确认 P2.3 状态，保留其 `olmr-gateway` 行。
- **风险 8：范围膨胀**——HTTP 路由（P2.3）、svc/backendmgr/netlayer（P2.2）、Rust 能力探测（P1/P5）、`go/scripts/build.sh` 与 `go/README.md` 改动都被 §3 点名排除；F1 白名单 + `git diff` 空检查兜底。
- **风险 9：`go vet` 跨平台 build tag 报错**——`fs_mounts` 拆 `fs_mounts_linux.go`（`//go:build linux`，`syscall.Statfs`/`/proc/mounts`）与 `fs_mounts_other.go`（`//go:build !linux`，恒 `not_supported_platform`），避免 windows 编译 `syscall.Statfs`；CI 六目标交叉编译即验证。
- **风险 10：stripped-PATH 冒烟在 Windows 失败**——windows cell 跳过 python 对拍（仅 linux-amd64 跑 `compare_capabilities.py`），stripped-PATH 冒烟在 windows 用 `bash`（Git Bash）或跳过并记 best-effort；避免 CI 在 windows 红。
- **回滚**：全部改动为**纯新增文件**（`go/internal/capabilities/*`、`go/internal/platform/arch.go`、`go/cmd/olmr-capctl/*`、`go/scripts/platform-check.sh`、`go/PLATFORM.md`、`go/ci/go-platform-job.yml`、`tools/compare_capabilities.py`、`.omo/evidence/go-platform-ci/*`）+ 草稿改写（`go/ci/go-net-job.yml`）+ 主代理对 `ci.yml` 的两 job 变更——`git revert <T1–T5 commits>`（或删除上述路径 + `git checkout 4845c05 -- .github/workflows/ci.yml go/ci/go-net-job.yml`）即可回到 `4845c05` 行为；无数据迁移、无服务安装、无依赖变更、不改任何 Python 源码/契约资产/部署模板；生产仍由 Python `gateway/` + `net/` 提供服务（不切流），`NEKO_NET_DISABLED=1` 与 `OLMR_EDGE` 默认行为不变。
