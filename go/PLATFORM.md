# PLATFORM — Go 侧平台/能力探测对照（P2.4 T2）

本文件是 `go/internal/capabilities`（`gateway/capabilities.py` 的 Go 移植）与
`go/internal/platform` 的权威对照说明，并作为 `go/scripts/platform-check.sh`
门禁与 CI 合并（T4）的回滚参考。能力语义与缺失降级语义见
`docs/CAPABILITIES.md` §1–§2（11 个能力、`CAPABILITIES` 固定常量表、`{id, L, M, W}`
平台矩阵）。

## 1. 11 能力表

| id | Go probe 函数（`go/internal/capabilities/probes.go`） | 平台规则 | 缺失时的降级（Python 侧不变） | Python 消费点（行号见计划 §2） |
|---|---|---|---|---|
| `gpu` | `probeGPU`（`gpu_linux.go` / `gpu_other.go`） | 全平台；`nvidia-smi` 在 PATH | `available=false` + reason（`missing_binary`/`timeout`/`nonzero_exit`/`parse_error`）；网关路由落最低档 | `gateway/gateway.py:696`（`_tier_decision`）、`:702`（`run_cmd("gpu")`）、`:6197`/`:6204`（`_gpu_snapshot`） |
| `fs_mounts` | `probeFSMounts`（`fs_mounts_linux.go` / `fs_mounts_other.go`） | 仅 linux；非 linux → `not_supported_platform` | linux：读 `/proc/mounts` + `syscall.Statfs`（纯 syscall，无 PATH 依赖） | `gateway/gateway.py:7054`（`_fs_info`）、`:7063` |
| `compsize` | `probeCompsize` | 仅 linux；非 linux → `not_supported_platform` | `compsize -b <repo>` 不可用 → `experimental.available=false` + 中文 note | `gateway/gateway.py:7076`、`:7095` |
| `zfs` | `probeZFS` | win32 除外；其他 OS 尽力 | `zfs get … <repo>` 不可用 → 同 compsize 降级 | `gateway/gateway.py:7076`、`:7113` |
| `ffmpeg` | `probeFFmpeg` | 全平台，PATH | `ffmpeg -version` 缺失 → 图片 PIL 回退；视频 `degraded=true` + note | `ocr/multi_tools.py:732-733`（`shutil.which`） |
| `ffprobe` | `probeFFprobe` | 全平台，PATH | `ffprobe -version` 缺失 → `detail{duration_s:null}`，时长未知仍继续 | `ocr/multi_tools.py:732-733` |
| `git` | `probeGit` | 全平台，PATH | `git --version` + `-C <repo>` 各项，失败回退默认值 | `gateway/gateway.py:7289`（`_git_run`）、`:7291`、`:7297`（`_git_info`） |
| `chromium` | `probeChromium` | `CHROME_BIN` 或 linux `which("chromium")` | `missing_binary` + `detail.source`；ui-audit 非 0 退出，不影响网关 | `tools/ui-audit.mjs:21` |
| `xz` | `probeXZ` | 全平台，PATH | `xz --version` 缺失 → stdlib `lzma` 回退 | `gateway/telemetry.py:216`、`:222` |
| `paddle_worker` | `probePaddleWorker` | win32 除外；查 `RepoRoot()/ocr/config.json` 的 `paddle_python`/`paddle_worker` 键对应文件是否存在 | 文件不存在 → `OcrConfigError`/`OcrEngineError`；与 PATH 无关 | `ocr/ocr.py:109`、`:126` |
| `service_manager` | `probeServiceManager` | 按 OS 选 `systemctl`/`launchctl`/`schtasks`；三平台之外 → `not_supported_platform` | 非 systemd → 前台/launchd/windows 模板，不改运行时 | `deploy/systemd/llm-gateway.service:14`、`net/process.py:230` |

## 2. ArchName 映射（`go/internal/platform/arch.go`）

| OS | GOARCH | `ArchName()` | Python `platform.machine()` |
|---|---|---|---|
| linux | amd64 | `x86_64` | `x86_64` |
| linux | arm64 | `aarch64` | `aarch64` |
| darwin | amd64 | `x86_64` | `x86_64` |
| darwin | arm64 | `arm64` | `arm64` |
| windows | amd64 | `AMD64` | `AMD64` |
| 其他 | 任意 | `runtime.GOARCH`（原样） | — |

CI 产物路径用 GOARCH 字面（`dist/<os>_<arch>/`）；能力快照的
`platform.arch` 用 `ArchName()`（`capabilities.go:107`，`Result.Platform.Arch`）。
两侧字符串体系不同，`tools/compare_capabilities.py`（T3）归一化后再比。

## 3. RepoRoot 解析顺序（`go/internal/platform/arch.go` `RepoRoot()`）

1. 环境变量 `NEKO_REPO_ROOT` 非空 → 原样返回（`olmr-capctl --repo-root DIR`
   即写这个变量，见 `go/cmd/olmr-capctl/main.go`）；
2. 从可执行文件所在目录上溯找 `go.mod`（目录名为 `go` 的再上一层）；
3. 当前工作目录上溯找 `go.mod`；
4. 兜底 `cwd/` + `"."`。

消费方：`compsize`/`zfs`/`git` probe（`probes.go:302-304` 与 `:353-354`）、
`paddle_worker`（`probes.go:268`）。

## 4. TTL / 缓存语义（`capabilities.go`）

- `TTL = 5 * time.Second`（对齐 Python `PROBE_CACHE_TTL = 5`）：`probeCache`
  按能力 id 缓存，命中返回**深拷贝**（`cloneResult`，`probes.go:29-40`）；
- `whichCache`：`LookPath` 命中/未命中都缓存（5s 内 PATH 变化不影响结果）；
- `lastReasons`：`RunCmd` 记录每个二进制最近一次 reason，`LastReason` 供
  probe 失败时填进 `ProbeResult.Reason`；
- `ClearCache()` 重置三者（测试 seam）；`now()` 可注入（测试时间）；
- `RunCmd` stdout 截断 2000 字符；reason 词表封闭（6 个，`Reasons`）。

## 5. 已知偏差（与 Python 行为的差异，均为计划 §7 风险 3/4 已登记项）

1. **arch 字符串体系**：`runtime.GOARCH`（amd64/arm64）与
   `platform.machine()`（x86_64/aarch64/AMD64）不同，映射见 §2；对拍脚本负责归一。
2. **fs_mounts 字节数公式**：Go `Statfs` 侧 `total=Blocks*Bsize`、
   `free=Bavail*Bsize`、`used=(Blocks-Bfree)*Bsize`；Python `shutil.disk_usage`
   的 `used = total - free`（`total=Bsize*Blocks`、`free=Bsize*Bavail` 但
   `used=total-free` 的公式基准不同）。两者可能差 1 个 block（reserved blocks
   口径）。`compare_capabilities.py` 对 fs_mounts 只比 reason/键名/类型，不比数值。
3. **宿主态说明（非代码偏差）**：配置了 paddle 的宿主上，stripped-PATH 冒烟
   下 `paddle_worker.available` 可能为 `true`（文件存在性检查，与 PATH 无关；
   Python `probe_all()` 行为完全一致，parity 无破坏）。
   `go/scripts/platform-check.sh` ⑤ 因此把 `NEKO_REPO_ROOT` 也钉到空目录，
   使「11 键全降级（linux 下仅 fs_mounts 例外）」的断言在任意宿主上确定性成立；
   CI 机器无 paddle 配置，行为天然一致。

## 6. CI 合并说明（T4 指针）

T4 负责 `.github/workflows/ci.yml` 的合并（主代理提交）：新增 `go-platform`
job，`include` 6 格矩阵（`goarch: [amd64, arm64]` × `runs-on:
[ubuntu-latest, macos-latest, windows-latest]`），darwin/windows 跑能力测试
+ CLI 冒烟，仅 `linux + amd64` 跑 `compare_capabilities.py`。`go-net` 的
`test-gate` 由 `if: goarch == 'amd64'` 改为按 include 矩阵显式声明（test 格跑
原生架构）。**本脚本（`platform-check.sh`）与 `olmr-capctl` 在 T2 已自包含**：
六目标交叉构建命令与 ci.yml go-net 循环同形（`CGO_ENABLED=0 … -trimpath
-ldflags "-s -w"`），T4 合并 ci.yml 时不依赖本 T2 的任何产物存在。
`rust-skeleton` 的 windows arm64 缺格（`ci.yml:62-68`）不在 A7 尽力范围，
不动。

## 7. 回滚

全部为纯新增（`go/cmd/olmr-capctl/`、`go/scripts/platform-check.sh`、
`go/PLATFORM.md`），`git rm` 即完全回滚：无服务安装、无依赖变更、
`gateway/` 未动 → 生产 Python 网关行为不变。
