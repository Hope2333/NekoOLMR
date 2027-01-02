# go-process-supervisor — P2.2 Go 进程编排（mihomo/llama-server/oxr/pvl 跨平台子进程 + service 模板）（rust-go-migration 子计划）

- **slug**: `go-process-supervisor`
- **parent**: `.omo/drafts/rust-go-migration.md`（P2.2；GAP-2 / C3 / C11 / A1 / A6 / A7 / D4 / D5 / D8 / D11 / D12 / IS-3 / IS-4）
- **intent**: clear
- **review_required**: false
- **status**: plan-written
- **approved**: 2027-01-02（用户指示按计划推进 P2.2）
- **workspace_root**: `/home/miao/Projects/NekoOLMR`
- **baseline_commit**: `d176f28`（HEAD 以 `git rev-parse --short HEAD` 为准；证据采集时 `gateway/registry.json` 为已修改状态，**不得触碰**）
- **scope**: 只改 `go/` 目录（`internal/process` 泛化、新增 `internal/{service,backendmgr,svcgen,netlayer,platform}`、`cmd/olmr-netctl` 子命令、Go 侧测试/goldens）与 `.omo/evidence/go-process-supervisor/`；不改 Python `gateway/`、`net/`、`deploy/` 既有模板、`contracts/`

---

## 0. 用户需求（逐字，不可改写）

> 「后端分步骤分别迁移到rust和go并进行多平台预留。同时最大程度减少外部依赖，但不允许功能降级。
> 同时建造一个mihomo分支nekomo，分别迁移到rust和go并进行多平台预留，最大程度减少外部依赖，高效轻量但不允许功能降级，且尽可能减少内存占用。
> 超大型任务规划，先制作plan draft。」
>
> 「决策。中后期软件要做成可分发打包的静态软件，不可能要求其他机器都自备带库，且能即开即用。python逐步会退出」

draft 对本子计划的定义（`.omo/drafts/rust-go-migration.md:142`，非用户原话）：

> P2.2 `go-process-supervisor`：mihomo/llama-server/oxr 等子进程编排（跨平台进程启动/信号/停止抽象）；systemd 之外 launchd/windows 模板。

P2.1 `go-net-port` 已交付 `go/` 模块（`internal/process`/`supervisor`/`preflight`/`log`/`genconfig`/`store`/`ctlclient`/`constants` 等 12 包，`d176f28` 上 `go test ./...` 全绿）。本子计划把其中**仅限 mihomo 的进程句柄**泛化为跨平台多服务子进程编排（llama-server / oxr / pvl / mihomo），补上 launchd / Windows 任务计划程序模板生成与 `netctl`/`/api/net/*` 语义的 Go 控制面接口，作为 P2.3 Go 控制面、P4.2 跨平台发布、P5.2 安装器/服务模板的前置地基（draft D8 / A1：Go = 控制面/网络层/进程编排）。

## 1. 目标

在 `go/`（module `neko-olmr/go`，Go ≥ 1.22，**第三方依赖仍仅 `gopkg.in/yaml.v3`**，CGO_ENABLED=0）内满足：

1. **通用子进程抽象（零功能降级）**：`internal/process` 提供与具体服务无关的 `Start(Spec) (*Handle, error)`——可执行文件/参数/工作目录/环境变量/日志路径/日志轮转（5 MiB×3，`net/process.py:53-54`）/停止宽限（`STOP_GRACE=5.0`）/就绪探测回调；`Handle` 保留既有 mihomo API（`StartMihomo`/`RestartMihomo`/`StopMihomo`/`WaitReady`/`Restart`/`SubscribeLifecycle`/`Alive`/`Wait`）签名与语义，全部委托通用实现；现有 `go/internal/process/process_test.go` 与 `tests/test_net_process.py` 语义不变。
2. **跨平台进程原语**：POSIX（linux/darwin）`Setpgid` 独立进程组 + `kill(-pid, sig)`；Linux 额外 `Pdeathsig=SIGTERM`（等价 `gateway/gateway.py:338 _die_with_parent` 的 `prctl(1, 9)`）；darwin 无 PDEATHSIG → 明示降级「父死子不随退」（pid 文件 + 监督循环兜底）；Windows `CREATE_NEW_PROCESS_GROUP` + 无优雅信号 → `TerminateProcess` 降级（文档化，不 panic）；**pid 追踪**：`<StateDir>/run/<name>.pid` JSON（`{name,pid,started_at,exe}`）+ 存活检查（POSIX `kill(pid,0)`；Windows `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)`+`GetExitCodeProcess`，纯 `syscall`/`golang.org/x/sys` 免引入）→ 陈旧 pid 清理。
3. **多服务监督与自愈**：`internal/supervisor` 从「单 mihomo 全局计数器」扩展为**按服务键**的监督注册表（`Add(name, handle, policy)`），保留既有 `Supervisor`/`RecordCrash`/`Backoff`/`Watch`/`SelfhealLoop`/`GatewayOwned`/`RecordAction` API 与 `BackoffSchedule={3,6,12,30}`、`DefaultMaxRestarts=5`、`DefaultRestartWindow=600`、`DefaultLivenessInterval=30`、`DefaultMaxProbeFailures=3`、`MetricsMax=500` 常量值；`.gateway-owned` 哨兵语义不变（存在时 systemd mihomo unit 让位）。
4. **后端编排语义移植（llama-server / oxr / pvl）**：`internal/backendmgr` 提供 `Ensure(name, vision) / Stop(name) / Reap(now) / List()`，语义对齐 `gateway/gateway.py`：全局本地启动锁 `_LOCAL_LAUNCH_LOCK`（`gateway/gateway.py:1859`）、启动前终止其它本地后端（`:1895-1904`）、`GATEWAY_LLAMA_BIN`/PATH 解析（`:87`）、llama-server 参数构造（`:1905-1948`）、就绪轮询 `GET /health` 360×0.5s（`:1956-1966`）、idle reaper 10s 周期 / `IDLE`（默认 300s，`gateway/gateway.py:320,1972-1996`）、`ui_action` stop 语义（`:8196-8208`）；oxr/pvl 服务规格（`deploy/systemd/oxr-serve.service`、`oxr-model.service`、`pvl-serve.service` 的 ExecStart/env 为默认值）。
5. **service 模板生成 + 安装/卸载（不启停真实服务）**：`internal/svcgen` 为 5 个服务（gateway / mihomo / oxr-serve / oxr-model / pvl-serve）× 3 平台（systemd user unit / launchd plist / Windows 任务计划程序 XML）渲染模板；对 `deploy/` 中已存在的 5 个文件（`deploy/systemd/llm-gateway.service`、`nekorouter-mihomo.service`、`oxr-serve.service`、`oxr-model.service`、`pvl-serve.service`、`deploy/launchd/olmr-gateway.plist`、`olmr-mihomo.plist`、`deploy/windows/olmr-gateway.xml`）渲染结果与既有模板**关键字段等价**（parity 测试）；补齐缺失的 `oxr-model.socket`、launchd `oxr`/`pvl`、Windows `mihomo`/`oxr`/`pvl` 模板；`install/uninstall` 默认 **dry-run**（只打印命令/写文件到 `--out` 指定目录），不调用 `systemctl`/`launchctl`/`schtasks` 真实变更系统。
6. **Go 控制面接口（`netctl` / `/api/net/*` 对接）**：`internal/netlayer` 对齐 `gateway/netctl.py:81-516` 的 `NetLayer`（`disabled`/`available`/`status()`/`ensure_running()`/`shutdown()`/`action(start|stop|restart)`），`status()` 键集合与 `gateway/netctl.py:118-130` 一致（`available,disabled,restarts,reason,state_dir,pid`）；`StatusSnapshot()` 顶层 8 键与 `contracts/schemas/net-status.schema.json` 一致（`available,running,pid,mixed_port,ec_url,nodes,egress,updated_at`）；`cmd/olmr-netctl` 新增 `net status|start|stop|restart|ensure` 与 `svc render|install|uninstall` 子命令（stdout JSON）。**不实现 HTTP 路由**（P2.3 负责）。
7. **能力探测与降级关系**：`internal/platform` 提供最小 OS/工具探测（`runtime.GOOS` 归一 `linux|darwin|windows`、`Which(binary)`、`ServiceManager()` 返回 `systemd|launchd|schtasks|""`），与 `gateway/capabilities.py:69-71 _SERVICE_MANAGERS`、`:518-549 _probe_service_manager` 同口径；任何二进制/能力缺失 → 返回 `available:false` + 可读 `reason`/提示（含 `bin/get-mihomo.sh` 提示，`internal/preflight/preflight.go:201 MissingMihomoHint`），**绝不 panic / 绝不阻断模型转发**（对齐 `gateway/gateway.py:2314` 降级语义与 D4）。
8. **跨平台静态与可测**：`linux/darwin/windows × amd64/arm64` 六目标 `CGO_ENABLED=0` 交叉编译通过；测试用自执行 helper 子进程（`os.Args[0]` + 环境变量开关，跨平台）与假 `mihomo`/假 `llama-server` 脚本，不依赖真实模型二进制、不依赖 systemd/launchd/schtasks；证据落 `.omo/evidence/go-process-supervisor/T1.txt … T5.txt`。

## 2. 现状（代码事实，带出处）

> **行号口径**：以下行号以证据采集时工作区 `d176f28` 为准；实施前请用 `grep -n` 重新定位，勿把行号当稳定锚点。

- **Go 既有（P2.1 T1–T4 已完成，`go test ./... -count=1` 全绿）**：
  - `go/go.mod`：`module neko-olmr/go`、`go 1.22`、`require gopkg.in/yaml.v3 v3.0.1`（唯一第三方）。
  - `go/internal/process/process.go`（420 行）：**仅 mihomo**——常量 `MihomoLogFilename="mihomo.log"` `:27`、`StartTimeout=15.0` `:29`、`StopGrace=5.0` `:31`、`LogMaxBytes=5242880` `:33`、`LogBackups=3` `:35`；`ErrProcess{Message,Err}` `:39`；`MihomoRestartLock` `:50`；`NewLogWriter(pipe, path, maxBytes, backups)` `:78`（逐行 `omllog.SanitizeLine` + 轮转）；`Handle{PID,ConfigPath,cmd,logWriter,done,waitErr,mu,stopped,lifecycleQueues}` `:172`、`Alive()` `:187`、`Wait(timeout)` `:200`、`Stop()` `:218`、`WaitReady(timeout,baseURL,secret)` `:221`（轮询 `GET /version`，读 `StateDir()/run/state.json` secret）、`Restart(path,mihomo,extraArgs...)` `:254`、`SubscribeLifecycle(chan string)` `:280`；`startMihomoUnlocked(path,mihomo,extraArgs...)` `:301`（`-d runDir -f path`，`os.Pipe` → `LogWriter`，`applyPopenSessionAttrs`，goroutine `cmd.Wait`）；`StartMihomo` `:359`、`RestartMihomo` `:367`、`StopMihomo` `:377`、`stopMihomoUnlocked` `:384`（SIGTERM→`StopGrace`→SIGKILL→`StopGrace`，关闭 logWriter，emit `stop`）。
  - `go/internal/process/platform_unix.go`（27 行，`//go:build !windows`）：`applyPopenSessionAttrs` 设 `Setpgid: true` `:17`；`signalGroup(handle, sig)` → `syscall.Kill(-handle.PID, sig)` `:22`。**无 PDEATHSIG**。
  - `go/internal/process/platform_windows.go`（34 行，`//go:build windows`）：`createNewProcessGroup=0x00000200` `:15`；`applyPopenSessionAttrs` 设 `CreationFlags` `:18`；`signalGroup` 对 SIGTERM/SIGKILL 都走 `Process.Kill()` `:23-33`（无优雅停止）。**无存活检查、无 pid 文件**。
  - `go/internal/supervisor/supervisor.go`（362 行）：**单实例全局**——常量 `DefaultMaxRestarts=5` `:22`、`DefaultRestartWindow=600.0` `:24`、`DefaultLivenessInterval=30.0` `:26`、`DefaultMaxProbeFailures=3` `:28`、`MetricsMax=500` `:30`；`BackoffSchedule={3.0,6.0,12.0,30.0}` `:34`；`GatewayOwnedSentinel()` `:37`、`GatewayOwned(sentinel)` `:42`；`Counters()` `:58`、`Metrics()` `:69`、`ResetCounters()` `:78`、`RecordAction(event, fields)` `:89`（事件 `restart`→`net_restarts`、`force_refresh`→`net_force_refresh`）；`Handle` 接口 `:119`；`Options` `:125`、`Supervisor` `:135`、`NewSupervisor(config, opts)` `:150`、`prune` `:194`、`RecordCrash(now)` `:207`、`Backoff(attempt)` `:224`、`sleepOrStop` `:238`、`Watch(handle)` `:259`、`SelfhealOptions` `:272`、`SelfhealLoop(handle, opts)` `:281`。
  - `go/internal/preflight/preflight.go`（207 行）：`MihomoBinaryName="mihomo"` `:20`、`MihomoBinEnv="NEKO_MIHOMO_BIN"` `:22`、`LegacyMihomoBinEnv="NEKOROUTER_MIHOMO_BIN"` `:24`、`GetMihomoScript="bin/get-mihomo.sh"` `:26`、`DefaultMihomoBin` `:31`、`RuntimeRequirements=[{yaml, gopkg.in/yaml.v3}]` `:41`、`MihomoCandidatePaths(explicit)` `:99`、`FindMihomoBinary(explicit)` `:131`、`CheckMihomo(explicit)` `:147`、`MissingMihomoHint(searched)` `:201`。
  - `go/internal/log/log.go`（534 行）：`ComponentNames=[netd,gateway,forward,health,tui,store]` `:38`、`SanitizeLine` `:97`、`GetLogger(name)` `:412`、`MustGetLogger(name)` `:429`、`InitLogging(config, verbose)` `:440`。
  - `go/cmd/olmr-netctl/main.go`：HEAD `d176f28` 上只有 `genconfig` 一个子命令（stdin JSON/YAML → mihomo YAML stdout）；**工作区已修改**（P2.1 T5 进行中：`git diff --stat` = +265/-11，新增 `validate-config`/`parse-links`/`state` 子命令与 `runGenconfigCmd`）；无 `net`/`svc`（P2.2 T3/T4 追加）。
  - **不存在**：`go/internal/{service,backendmgr,svcgen,netlayer,platform}`；pid 文件；通用 `Start(Spec)`；按服务监督；模板生成器；`.omo/evidence/go-process-supervisor/`；`go/scripts/`；`go/docs/`。
- **Python 参考实现（语义等价依据，本计划不改）**：
  - `net/process.py`（341 行）：`MIHOMO_LOG_FILENAME` `:50`、`START_TIMEOUT=15.0` `:51`、`STOP_GRACE=5.0` `:52`、`LOG_MAX_BYTES=5242880` `:53`、`LOG_BACKUPS=3` `:54`、`MIHOMO_RESTART_LOCK` `:59`、`ProcessError` `:62`、`_MihomoLogWriter` `:66`、`ProcessHandle` `:112`（`alive` `:123`、`wait_ready` `:135`、`subscribe_lifecycle` `:183`）、`_run_dir` `:195`、`_logs_dir` `:200`、`_popen_session_kwargs` `:205`（POSIX `start_new_session=True`；Windows `CREATE_NEW_PROCESS_GROUP`）、`_SIGKILL` `:217`、`_signal_group` `:220`（POSIX `killpg`；Windows `terminate`/`kill`）、`_start_mihomo_unlocked` `:237`、`start_mihomo` `:287`、`restart_mihomo` `:300`、`stop_mihomo` `:318`。
  - `net/supervisor.py`（268 行）：`DEFAULT_MAX_RESTARTS=5` `:52`、`DEFAULT_RESTART_WINDOW=600.0` `:53`、`DEFAULT_LIVENESS_INTERVAL=30.0` `:54`、`DEFAULT_MAX_PROBE_FAILURES=3` `:55`、`GATEWAY_OWNED_SENTINEL=~/.local/share/neko-olmr/net/.gateway-owned` `:61`、`METRICS_MAX=500` `:67`、`gateway_owned` `:72`、`_record_action` `:84`、`reset_counters` `:99`、`Supervisor` `:106`（`_prune` `:147`、`record_crash` `:152`、`watch` `:168`、`_backoff` `:182`、`selfheal_loop` `:189`）。
  - `net/preflight.py`（221 行）：`MIHOMO_BINARY_NAME` `:60`、`MIHOMO_BIN_ENV` `:62`、`LEGACY_MIHOMO_BIN_ENV` `:64`、`GET_MIHOMO_SCRIPT` `:66`、`mihomo_candidate_paths` `:116`、`find_mihomo_binary` `:152`、`check_mihomo` `:171`、`check_runtime_requirements` `:185`、`missing_mihomo_hint` `:215`。
  - `gateway/gateway.py`（11,645 行）：`LLAMA_BIN = resolve_bin("llama-server", "GATEWAY_LLAMA_BIN")` `:87`；`_die_with_parent()`（Linux `prctl(1, 9)`，非 Linux no-op）`:338-340`；`Backend.proc/port/last_used/active/lock` `:358-364`；`IDLE`（`GATEWAY_IDLE` 或 registry `idle_seconds`，默认 300）`:320`；`_LOCAL_LAUNCH_LOCK` `:647`；`async def ensure(name, vision)` `:1840`（全局锁 `:1859`；vision 重启 `:1862-1868`；`LLAMA_BIN` 可执行检查 `:1873-1877`；`_pick_port()` `:1881`；终止其它本地后端 `:1895-1904`；参数构造 `:1905-1948`；`Popen(args, stdout=open(log_path,"ab"), stderr=STDOUT, **_backend_spawn_kwargs())` `:1950`，`log_path = tempdir/llama-backend-<name>.log` `:1949`；就绪轮询 360×0.5s `GET /health` `:1956-1966`）；`async def _reaper()` `:1972-1996`（10s 周期、快照迭代、`active==0 and now-last_used > IDLE` → terminate / wait 10s / kill）；`ui_action` `stop` `:8196-8208`；`_stop_backend_process` `:8309`；`_backend_spawn_kwargs()` `:11635-11640`（win → `CREATE_NEW_PROCESS_GROUP`；else `start_new_session=True, preexec_fn=_die_with_parent`）；lifespan `:2306-2335`（`_reaper` 任务、`netlayer.ensure_running()` 降级吞异常、shutdown 取消任务 + `netlayer.shutdown()`）。
  - `gateway/netctl.py`（516 行）：`NET_DISABLED` `:52`、`NET_READY_TIMEOUT=8.0` `:56`、`_READY_POLL_DEADLINE=6.0` `:59`、`_READY_POLL_INTERVAL=0.2` `:60`；`class NetLayer` `:81`（`__init__` 零副作用 `:88-106`、`status()` `:118-130`、`_resolve_binary()` `:131`（`NEKO_MIHOMO_BIN` 或 `constants.MIHOMO_BIN`）、`_start_blocking()` `:135-174`、`ensure_running()` `:176-200`（8s 超时 + 失败降级 `available=false`）、`shutdown()` `:202-217`、`action(op)` `:501-514`）；模块级单例 `netlayer` `:516`。
  - `gateway/capabilities.py`（585 行）：`_SERVICE_MANAGERS={"linux":("systemctl","systemd"),"darwin":("launchctl","launchd"),"win32":("schtasks","schtasks")}` `:69-71`、`_norm_os()` `:85`、`_which(binary)` `:157`、`_exec(name, cmd, timeout)` `:171`、`_probe_service_manager()` `:518-549`（`which` → `--version` → `detail{manager}`）、`_PROBES` `:533`、`probe(name)` `:553`、`probe_all()` `:575`。
- **部署模板现状（`deploy/`，本计划不改）**：
  - `deploy/systemd/llm-gateway.service`（Type=simple、`EnvironmentFile=-%h/.config/neko-olmr/gateway.env`、`ExecStart=%h/.venvs/oxr/bin/python -u %h/Projects/NekoOLMR/gateway/gateway.py`、`Restart=on-failure RestartSec=3`、`KillMode=mixed KillSignal=SIGTERM`）；`nekorouter-mihomo.service`（`ConditionPathExists=!%h/.local/share/neko-olmr/net/.gateway-owned`、`ExecStart=/usr/bin/mihomo -d %h/.local/share/nekorouter/mihomo -f …/config.yaml`、`Restart=on-failure RestartSec=3`、`LimitNOFILE=65535`、`NoNewPrivileges=true`）；`oxr-model.service`（`Requires=oxr-model.socket`、`OXR_DEVICE=cuda OXR_DTYPE=bf16 OXR_CUDNN=0 OXR_IDLE_UNLOAD=60 OXR_IDLE_EXIT=600`、`Restart=always StartLimitIntervalSec=0 TimeoutStopSec=15`）；`oxr-serve.service`（`WorkingDirectory=%h/opt/OXR`、`ExecStart=%h/.venvs/oxr/bin/oxr serve --config %h/Projects/NekoOLMR/config/oxr-config.yaml`、`Restart=on-failure RestartSec=5`）；`pvl-serve.service`（`PVL_PORT=8094 PVL_DEVICE=cuda PVL_IDLE_UNLOAD=120 PVL_IDLE_EXIT=900 PVL_MAX_NEW_TOKENS=1024`、`ExecStart=%h/.venvs/oxr/bin/python %h/Projects/NekoOLMR/pvl/pvl_server.py`、`Restart=always RestartSec=5`）；drop-in：`deploy/systemd/llm-gateway.service.d/llama-bin.conf`、`deploy/systemd/oxr-model.service.d/int8.conf`；**`oxr-model.socket` 文件不存在**（仅被 `oxr-model.service` 引用）。
  - `deploy/launchd/olmr-gateway.plist`（`Label=com.neko-olmr.gateway`、`ProgramArguments=[/Users/USER/.venvs/oxr/bin/python, -u, /Users/USER/Projects/NekoOLMR/gateway/gateway.py]`、`RunAtLoad`、`KeepAlive`、`/tmp/neko-olmr-gateway.log`）；`olmr-mihomo.plist`（`Label=com.neko-olmr.mihomo`、`/opt/homebrew/bin/mihomo -d /Users/USER/.local/share/neko-olmr/net/run -f …/run/mihomo.yaml`、`KeepAlive`）。
  - `deploy/windows/olmr-gateway.xml`（Task Scheduler v1.2、`LogonTrigger UserId=USER`、`LogonType InteractiveToken`、`MultipleInstancesPolicy IgnoreNew`、`ExecutionTimeLimit PT0S`、`RestartOnFailure PT1M×3`、`Exec Command=C:\Users\USER\Projects\NekoOLMR\.venv\Scripts\python.exe Arguments="-u …\gateway.py"`）+ `deploy/windows/README.md`（占位符 `USER`；降级说明：`capabilities.py` 探测 `schtasks`、`net/process.py` Windows `CREATE_NEW_PROCESS_GROUP` + terminate/kill、父崩溃子进程可能残留由 reaper/人工兜底）。
- **契约与测试**：
  - `contracts/schemas/net-status.schema.json` 顶层 8 键 `available,running,pid,mixed_port,ec_url,nodes,egress,updated_at`（`gateway.py:11142 net_status` 活体响应；降级 `available=false` 仍 200）。
  - 既有测试：`tests/test_net_process.py`（165）、`tests/test_net_supervisor.py`（258）、`tests/test_net_preflight.py`（253）、`tests/test_netctl.py`（202）、`tests/test_netctl_tail.py`（28）、`tests/test_capabilities.py`（`service_manager` 断言 `:91,201,250`）、`tests/test_platform_templates.py`（`plistlib` 解析 `deploy/launchd/*.plist`、`deploy/systemd/llm-gateway.service` 含 `ExecStart=` 与 `KillMode=mixed`）。
  - `.github/workflows/ci.yml`：`ci`（ubuntu + pytest + bun test）与 `platform-capabilities`（三平台 pytest 子集）；**无 Go job**（属 P2.1 T5 / P2.4 `go-platform-ci`）。**工作区已修改**（`git diff --stat .github/workflows/ci.yml` = +64 行，P2.1 T5 的 Go job 进行中，未提交）。
- **兄弟计划现状**：P2.1 `go-net-port` T1–T4 已完成（`[x]`），T5（六目标构建/CI/证据）在工作区进行中（`.omo/evidence/go-net-port/T5*.txt`、`go/scripts/build.sh`、`go/ci/go-net-job.yml` 已出现但未提交，`go/cmd/olmr-netctl/main.go` 与 `.github/workflows/ci.yml` 为已修改状态）；Rust P1.1 `rust-gateway-skeleton` 已存在 `rust/`（`crates/olmr-gateway`、`olmr-registry`），只做静态/只读 API，**不派生任何子进程**。

## 3. 非目标（Must-NOT-Have）

- **不改 Python 任何文件**：`gateway/gateway.py`、`gateway/netctl.py`、`gateway/capabilities.py`、`net/*.py`、`deploy/**` 一律不动（`git diff -- gateway/ net/ deploy/` 为空）。
- **不改契约资产**：`contracts/routes.json`、`contracts/schemas/*`、`contracts/fixtures/*`、`contracts/conformance/*`；**不实现 HTTP 路由**（`/api/net/*` 14 条与 `/api/ui/*` 路由属 P2.3 `go-registry-api`）。
- **不切流、不接管生产**：不修改/安装/启停任何真实 systemd unit、launchd agent、Windows 任务；不写 `~/.config/nekorouter/*`、`~/.local/share/neko-olmr/net/*`（测试一律 `t.TempDir()` + 显式路径注入）；`svc install/uninstall` 默认 dry-run，不执行 `systemctl`/`launchctl`/`schtasks`。
- **不迁移 mihomo 本体**；不启动真实 llama-server/oxr/pvl 做集成测试（CI 无模型二进制；测试用自执行 helper 子进程与假脚本；真实二进制冒烟仅本地手动、带环境变量门控）。
- **不做完整能力探测矩阵**（nvidia-smi/compsize/zfs/ffmpeg/git/chromium 等属 P2.4 `go-platform-ci`）；本计划只提供进程/服务管理器所需最小探测（OS 归一、`Which`、`ServiceManager`）。
- **不做安装器/升级/回滚命令**（属 P5.2 `installer-service`）；本计划只产出模板渲染与 dry-run 安装计划。
- **不新增第三方依赖**（`go list -m all` 仍只有 `neko-olmr/go` + `gopkg.in/yaml.v3`；plist/XML 用 stdlib `encoding/xml` 模板字符串，Windows 存活检查用 stdlib `syscall` 动态调用 kernel32，不引 `golang.org/x/sys`）；**不引入 CGO**。
- **不改 `go/internal/genconfig`、`linkparser`、`subscriptions`、`ipcheck`、`nodeguard`、`ctlclient`、`store` 的行为**（仅在 `netlayer`/`backendmgr` 中调用）；不改 `go/cmd/olmr-netctl` 既有 `genconfig` 子命令输出。
- **不改 `.github/workflows/ci.yml`**（Go job 归 P2.1 T5 / P2.4）；不改 `.omo/plans/` 其它计划、`.omo/drafts/`。
- **不碰 `gateway/registry.json`**（工作区已修改状态）；不跑 `git add/commit` 以外的破坏性 git 操作。

## 4. Todos

### Wave 1 — 通用子进程抽象 + 跨平台进程原语 + pid 追踪（`internal/process` 泛化）

- [x] 1. `internal/process` 通用 `Start(Spec)` + 平台存活/信号/PDEATHSIG + pid 文件 + 既有 mihomo API 零回归
  - What to do:
    - 修改 `go/internal/process/process.go`：新增 `type Spec struct { Name string; Binary string; Args []string; Dir string; Env []string; LogPath string; LogMaxBytes int64; LogBackups int; StopGrace float64; Ready func(ctx context.Context, h *Handle) error; StartTimeout float64 }` 与 `func Start(spec Spec) (*Handle, error)`：建 `logsDir`（`Spec.LogPath` 为空则 `logsDir/<Name>.log`）、`os.Pipe` 接 `NewLogWriter`、`applyPopenSessionAttrs(cmd)`、`setParentDeathSignal(cmd)`、goroutine `cmd.Wait`、emit `start`、写 pid 文件 `run/<Name>.pid`；`Handle` 增 `Name string`（保留 `PID/ConfigPath` 字段与既有方法签名）；`Stop()` 走通用 `stopUnlocked`（`StopGrace` 默认 `StopGrace`）；`startMihomoUnlocked`/`StartMihomo`/`RestartMihomo`/`StopMihomo`/`WaitReady` 改为调用通用实现（mihomo 的 `Ready` = 现有 `/version` 轮询逻辑，抽出 `waitReadyVersion` 保持 `newMihomoClient`/`stopGraceSeconds` 测试 seam 不变）。
    - 新增 `go/internal/process/pidfile.go`：`PidInfo{Name,PID,StartedAt,Exe}` JSON；`WritePidFile(name string, info PidInfo) error`（0600 原子写 `run/<name>.pid`）、`ReadPidFile(name string) (*PidInfo, error)`、`RemovePidFile(name string)`、`IsAlive(pid int) bool`（平台实现）、`CleanupStalePid(name string) (*PidInfo, bool)`（文件存在但 `!IsAlive` → 删除并返回旧信息）。
    - 平台文件拆分：`platform_unix.go`（`//go:build unix` 或 `!windows`）：`applyPopenSessionAttrs` 设 `Setpgid: true`、`signalGroup` `kill(-pid, sig)`、`isAlive(pid)` = `syscall.Kill(pid, 0)`（`EPERM` 视为存活）；新增 `platform_linux.go`（`//go:build linux`）：`setParentDeathSignal(cmd)` 设 `cmd.SysProcAttr.Pdeathsig = syscall.SIGTERM`；新增 `platform_darwin.go`（`//go:build darwin`）：`setParentDeathSignal` no-op（注释说明 macOS 无 PDEATHSIG，降级依赖 pid 文件 + 监督循环）；修改 `platform_windows.go`：`isAlive(pid)` 用 `syscall.NewLazyDLL("kernel32.dll")` `OpenProcess(0x1000)` + `GetExitCodeProcess`（`STILL_ACTIVE=259`），`signalGroup` 保持 `TerminateProcess`（注释标注无优雅停止降级），`setParentDeathSignal` no-op。
    - 新增 `go/internal/process/generic_test.go`：用 `TestHelperProcess` 自执行模式（`os.Args[0] -test.run=TestHelperProcess -- <mode>` + 环境变量 `GO_WANT_HELPER_PROCESS=1`）起长睡子进程/立即退出子进程/忽略 SIGTERM 子进程，验证：`Start` 后 `Alive()==true` 且 pid 文件存在；`Stop()` 在宽限内退出（忽略 SIGTERM 时宽限后 SIGKILL 生效，测试用短 `StopGrace` 如 0.3s）；`CleanupStalePid` 清理假 pid（写一个不存在的 pid 如 `999999`）；日志文件写入且轮转（`LogMaxBytes` 设小值触发 `.1`）；既有 `process_test.go` 全绿不改语义。
  - Acceptance:
    - `cd go && go vet ./internal/process/... && go test ./internal/process/... -count=1` → 全绿（exit 0）
    - `cd go && go test ./internal/process/ -run TestGenericStartStop -v` → PASS（覆盖正常退出、SIGTERM 忽略后 SIGKILL、日志轮转、pid 文件）
    - `cd go && CGO_ENABLED=0 go build ./... && GOOS=linux GOARCH=arm64 CGO_ENABLED=0 go build ./internal/process/ && GOOS=darwin GOARCH=arm64 CGO_ENABLED=0 go build ./internal/process/ && GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build ./internal/process/` → 全 exit 0
    - `cd go && GOOS=windows GOARCH=amd64 go vet ./internal/process/` → exit 0
    - `~/.venvs/neko-test/bin/python -m pytest tests/test_net_process.py -q` → 全绿（Python 参考未受影响）
  - QA: `git diff -- net/ gateway/ deploy/ contracts/` 为空；`grep -n "pdeathsig\|Pdeathsig" go/internal/process/*.go` 只命中 `platform_linux.go`（`//go:build linux`）；既有 `StartMihomo/RestartMihomo/StopMihomo/WaitReady` 签名不变（`git diff go/internal/process/process.go` 只新增不删改公开符号）；`go list -m all` 第三方仍仅 `gopkg.in/yaml.v3`。
  - Commit: `feat(go/process): 通用子进程 Start(Spec) + 跨平台原语/PDEATHSIG/pid 文件（P2.2 T1）`
  - Recommended task executor category: deep-high

### Wave 2 — 多服务监督（退避/自愈/pid）与后端编排语义（llama-server / oxr / pvl / mihomo）

- [x] 2. `internal/supervisor` 按服务注册 + `internal/service` 规格 + `internal/backendmgr` 编排（Ensure/Stop/Reap）
  - What to do:
    - 修改 `go/internal/supervisor/supervisor.go`：保留既有 `Supervisor`/`RecordCrash`/`Backoff`/`Watch`/`SelfhealLoop`/`GatewayOwned`/`RecordAction`/`Counters`/`Metrics`/`ResetCounters` 全部公开 API 与常量值；新增 `type Registry struct{...}` + `NewRegistry() *Registry`、`Register(name string, handle Handle, opts Options)`、`Get(name string) (Handle, bool)`、`Unregister(name string)`、`RecordCrashFor(name string, now *float64) bool`（按服务名独立窗口计数；`restart`/`force_refresh` 计数器仍累加全局 `Counters()` 并追加 `Metrics()`，`fields["service"]=name`）、`WatchFor(name string) string`、`SelfhealFor(name string, opts SelfhealOptions) string`；`SelfhealLoop` 内部在重启前调用 `process.CleanupStalePid(name)`，重启后 `process.WritePidFile`；`policy` 默认取 `DefaultMaxRestarts/DefaultRestartWindow/DefaultLivenessInterval/DefaultMaxProbeFailures/BackoffSchedule`。
    - 新增 `go/internal/service/service.go`：`type Spec struct { Name, Kind string; Binary string; Args []string; Env map[string]string; Dir string; Port int; Readiness Readiness; RestartPolicy string }`；`type Readiness int`（`ReadyHTTPHealth`、`ReadyMihomoVersion`、`ReadyTCP`）；默认规格工厂：`MihomoSpec(stateDir, mihomoBin string) Spec`（`-d <stateDir>/run -f <stateDir>/run/mihomo.yaml`，`NEKO_MIHOMO_BIN` 解析复用 `preflight.FindMihomoBinary`）、`LlamaSpec(cfg map[string]any) (Spec, []string)`（**参数构造对齐 `gateway/gateway.py:1905-1948`**：`--model/--ctx-size/--parallel/--flash-attn on/--jinja/--reasoning/--host/--port/--alias/--threads/--temp/--top-p/--min-p/--presence-penalty/--repeat-penalty 1.0/--repeat-last-n 64/--n-gpu-layers/--device` + `extra_args`/`top_k`/`override`/`mmproj`/`cache_type`/`mtp`/`spec_type` 条件分支；二进制解析 `GATEWAY_LLAMA_BIN` → PATH，对齐 `:87 resolve_bin`）、`OxrSpec`/`OxrModelSpec`/`PvlSpec`（默认值取 `deploy/systemd/{oxr-serve,oxr-model,pvl-serve}.service` 的 ExecStart/Environment：`oxr serve --config config/oxr-config.yaml`、`oxr_openai_server.py`、`pvl_server.py`；环境变量可覆盖 `OXR_BIN`/`PVL_BIN`/`OXR_PYTHON`）；`ResolveBinary(spec Spec) (string, error)`（缺失返回 `*process.ErrProcess`，消息含 `bin/get-mihomo.sh` 提示或 `GATEWAY_LLAMA_BIN` 提示）。
    - 新增 `go/internal/backendmgr/backendmgr.go`：`type Manager struct{ mu sync.Mutex; launchLock chan struct{}; backends map[string]*Backend; idle time.Duration; now func() time.Time }`；`NewManager(cfg map[string]any) *Manager`（`idle` 取 `GATEWAY_IDLE` 或 `idle_seconds`，默认 300s，对齐 `gateway.py:320`）；`Ensure(name string, vision bool) (*Backend, error)`（全局启动锁串行；已存活返回；vision 切换时 terminate+wait 15s+kill；`LLAMA_BIN` 不可执行报错；`_pick_port()` 分配临时端口；终止其它本地后端；`process.Start` 后 360×0.5s 轮询 `GET http://127.0.0.1:<port>/health`，进程退出即失败，超时 `startup timeout`）；`Stop(name string) error`（terminate → wait 10s → kill，对齐 `gateway.py:8196-8208`）；`Reap(now time.Time) []string`（对 `active==0 && now-lastUsed > idle` 的后端执行 Stop，对齐 `:1972-1996`；单后端异常不中断）；`List() []BackendState`（`{name,pid,port,alive,last_used,active}`）。`Backend` 持有 `*process.Handle`、`lastUsed`、`active`、`vision`、`port`。
    - 新增测试：`go/internal/supervisor/registry_test.go`（多服务独立窗口/独立退避、全局计数器累加、`.gateway-owned` 哨兵门控不变、既有 `supervisor_test.go` 不改）；`go/internal/service/service_test.go`（`LlamaSpec` 参数表驱动覆盖 6 组配置：最小配置、vision+mmproj、mtp、cache_type、override 字符串与数组、extra_args；断言参数切片逐项等于 Python 现实现规则——用 Go 侧内嵌表 + 从 `gateway/gateway.py:1905-1948` 摘取的期望参数）；`go/internal/backendmgr/backendmgr_test.go`（helper 子进程冒充 llama-server：监听随机端口并响应 `/health` 200；验证 `Ensure` 成功、二次 `Ensure` 复用同 pid、`Reap` 在 `lastUsed` 超 `idle` 后停止进程、并发 `Ensure` 被启动锁串行化、进程启动即退出时返回错误）。
  - Acceptance:
    - `cd go && go vet ./internal/supervisor/... ./internal/service/... ./internal/backendmgr/... && go test ./internal/supervisor/... ./internal/service/... ./internal/backendmgr/... -count=1` → 全绿
    - `cd go && go test ./internal/supervisor/... ./internal/backendmgr/... -count=1 -race` → 全绿（`-race` 需 CGO 可用时；不可用则跳过并记录）
    - `cd go && CGO_ENABLED=0 go build ./... && GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build ./internal/backendmgr/ ./internal/service/ && GOOS=darwin GOARCH=arm64 CGO_ENABLED=0 go build ./internal/backendmgr/ ./internal/service/` → exit 0
    - `~/.venvs/neko-test/bin/python -m pytest tests/test_net_supervisor.py tests/test_net_process.py tests/test_net_preflight.py -q` → 全绿
  - QA: 测试不依赖真实 `llama-server`/`mihomo`（`grep -n "llama-server\|mihomo" go/internal/backendmgr/*_test.go` 只命中参数构造测试的字符串常量，不 `exec` 真实二进制）；`grep -n "TODO\|FIXME" go/internal/backendmgr/` 无残留；`git diff -- gateway/ net/` 为空；`BackoffSchedule` 值未变（`{3,6,12,30}`）。
  - Commit: `feat(go/supervisor): 按服务监督注册表 + service 规格 + backendmgr 编排（P2.2 T2）`
  - Recommended task executor category: deep-high

### Wave 3 — service 模板生成器（systemd / launchd / Windows 任务计划程序）+ dry-run 安装/卸载

- [x] 3. `internal/svcgen` 模板渲染（5 服务 × 3 平台，parity `deploy/`）+ `omlr-netctl svc render|install|uninstall`
  - What to do:
    - 新增 `go/internal/svcgen/svcgen.go`：`type Service struct { Name, Label, Description, ExecStart []string, WorkingDir string, Env map[string]string, EnvFiles []string, Restart, RestartSec string, ConditionPathNotExists string, Requires string, KillMode, KillSignal, TimeoutStopSec string, LogPath string }`；`type Target string`（`systemd`/`launchd`/`windows`）；`Render(svc Service, target Target, home string) (string, error)`；`DefaultServices(home, repo, venvPython, mihomoBin, llamaBin string) []Service` 返回 5 服务默认定义（字段取值对齐 `deploy/systemd/*.service` 与 `deploy/launchd/*.plist`、`deploy/windows/olmr-gateway.xml`）；`RenderSystemd`（`[Unit]`/`[Service]`/`[Install]`，`%h` 占位，`EnvironmentFile=-` 规则、`Restart`/`RestartSec`、`ConditionPathExists=!…/.gateway-owned`（mihomo）、`KillMode=mixed`/`KillSignal=SIGTERM`（gateway）、`LimitNOFILE=65535`/`NoNewPrivileges=true`（mihomo）、`TimeoutStopSec=15`/`StartLimitIntervalSec=0`（oxr-model）、`Restart=always`（oxr-model/pvl））；`RenderLaunchd`（plist XML：`Label`/`ProgramArguments`/`WorkingDirectory`/`EnvironmentVariables`/`RunAtLoad`/`KeepAlive`/`StandardOutPath`/`StandardErrorPath`，`home` 替换 `/Users/USER` 占位）；`RenderWindows`（Task Scheduler v1.2 XML：`LogonTrigger`/`InteractiveToken`/`LeastPrivilege`/`IgnoreNew`/`PT0S`/`RestartOnFailure PT1M×3`/`Exec Command+Arguments+WorkingDirectory`，`USER` 占位替换为 `user` 参数）；`RenderSystemdSocket(name string) string`（补齐 `oxr-model.socket`：`ListenStream` 占位，字段对齐 `oxr-model.service` 的 `Requires=oxr-model.socket`）；`InstallPlan(svc Service, target Target, home string) []string`（返回命令列表：`systemctl --user daemon-reload`、`systemctl --user enable --now <unit>`；`launchctl bootstrap gui/<uid> <plist>`；`schtasks /Create /XML <file> /TN \NekoOLMR\<name>`；**只返回命令，不执行**）；`WriteFile(dir string, name string, content string) (string, error)`（写模板到指定目录，0600/0644）。
    - 修改 `go/cmd/olmr-netctl/main.go`：新增子命令（保持 `genconfig` 不变）：
      - `omlr-netctl svc render --target systemd|launchd|windows --service gateway|mihomo|oxr-serve|oxr-model|pvl-serve [--home DIR] [--user USER] [--out FILE]` → 渲染到 stdout 或写文件；
      - `omlr-netctl svc install --target … --service … --dir DIR [--dry-run]` → 默认 `--dry-run`：只打印目标路径与 `InstallPlan` 命令；`--dir` 给定时写文件（**不执行任何系统命令**）；
      - `omlr-netctl svc uninstall --target … --service … --dir DIR [--dry-run]` → 打印 `systemctl --user disable --now` / `launchctl bootout` / `schtasks /Delete /TN …` 命令，不执行。
    - 新增 `go/internal/svcgen/svcgen_test.go`：
      - **parity**：`Render(DefaultServices(...), systemd|launchd|windows, …)` 与仓库既有模板逐行比对（归一化占位符 `%h`/`/Users/USER`/`USER` 与 `home`/`repo` 后 `==`）：`deploy/systemd/llm-gateway.service`、`nekorouter-mihomo.service`、`oxr-model.service`、`oxr-serve.service`、`pvl-serve.service`、`deploy/launchd/olmr-gateway.plist`、`olmr-mihomo.plist`、`deploy/windows/olmr-gateway.xml`（若既有模板有注释行差异，允许白名单：`#` 注释行与空行，测试打印 diff 并只接受白名单内差异）；
      - **key 断言**：新模板（launchd `oxr-serve`/`oxr-model`/`pvl-serve`；Windows `mihomo`/`oxr-*`/`pvl`；systemd `oxr-model.socket`）含必需键/字段；`encoding/xml` 解析 XML 模板无错误；launchd plist 输出经 `~/.venvs/neko-test/bin/python -c "import plistlib,sys; plistlib.loads(sys.stdin.buffer.read())"` 可解析（测试用 `exec.Command` 调用，缺失 python 则 `t.Skip` 并打印 SKIP）；
      - **安装计划**：`InstallPlan` 对三平台返回命令包含正确动词（`enable --now`/`bootstrap`/`/Create`）；测试中断言 `go/internal/svcgen` 源码中不出现 `exec.Command`（用 `go vet` + grep 验收）。
  - Acceptance:
    - `cd go && go vet ./internal/svcgen/... ./cmd/olmr-netctl/ && go test ./internal/svcgen/... -count=1` → 全绿
    - `cd go && go run ./cmd/olmr-netctl svc render --target launchd --service gateway --home /Users/USER --out /tmp/olmr-gateway.plist && ~/.venvs/neko-test/bin/python -c "import plistlib; d=plistlib.load(open('/tmp/olmr-gateway.plist','rb')); assert d['Label']=='com.neko-olmr.gateway'; print('plist ok')"` → `plist ok`
    - `cd go && go run ./cmd/olmr-netctl svc render --target windows --service gateway --user USER | grep -c "LogonTrigger\|IgnoreNew\|RestartOnFailure"` → `3`
    - `cd go && go run ./cmd/olmr-netctl svc install --target systemd --service mihomo --home /home/miao --dry-run | grep -c "systemctl --user"` → ≥ 1 且未执行（dry-run 输出到 stdout）
    - `cd go && go run ./cmd/olmr-netctl genconfig < /dev/null | head -3` → 与 T3 前输出一致（既有子命令零回归）
  - QA: `git diff -- deploy/` 为空（不改既有模板）；`grep -n "exec.Command\|systemctl\|schtasks\|launchctl" go/internal/svcgen/svcgen.go` 只命中模板字符串/`InstallPlan` 字符串，无 `os/exec` 导入；`go list -m all` 无新增模块；模板渲染对含空格/中文的 `home` 不破坏 XML（`encoding/xml` 转义或单测验证）。
  - Commit: `feat(go/svcgen): systemd/launchd/windows 服务模板渲染 + dry-run 安装计划（P2.2 T3）`
  - Recommended task executor category: deep-low

### Wave 4 — Go 控制面接口（`netlayer` + `platform` + `omlr-netctl net`），对接 `netctl`/`/api/net/*` 语义与降级

- [x] 4. `internal/netlayer`（对齐 `gateway/netctl.py`）+ `internal/platform` 最小探测 + CLI `net status|start|stop|restart|ensure` + schema 形状
  - What to do:
    - 新增 `go/internal/platform/platform.go`：`OSName() string`（`runtime.GOOS` 归一 `linux|darwin|windows`）；`Which(binary string) string`（`exec.LookPath`）；`ServiceManager() (binary, manager string)`（`linux→systemctl/systemd`、`darwin→launchctl/launchd`、`windows→schtasks/schtasks`，对齐 `gateway/capabilities.py:69-71`；`Which` 缺失返回 `"", manager`）；`ProbeServiceManager() map[string]any`（`{"ok":bool,"tool_path":string,"version":string,"detail":{"manager":string},"reason":string}`，对齐 `capabilities.py:518-549` 与 `_probe_obj` 形状：`ok/tool_path/version/reason/detail`）。
    - 新增 `go/internal/netlayer/netlayer.go`：`type NetLayer struct { disabled bool; available bool; reason string; restarts int; handle *process.Handle; mu sync.Mutex; stateDir string; runDir string; configPath string; statePath string; mihomoYaml string; binaryEnv func() string }`；`NewNetLayer() *NetLayer`（`disabled` 取 `NEKO_NET_DISABLED in {"1","true","yes"}`，对齐 `gateway/netctl.py:52`；**构造零副作用**）；`Disabled() bool`、`Available() bool`、`Status() map[string]any`（键集合 `available,disabled,restarts,reason,state_dir,pid`，对齐 `netctl.py:118-130`；`pid` 仅当 handle 存活）；`EnsureRunning() map[string]any`（幂等；内部 8s 超时；失败不抛 → `available=false` + `reason="<Type>: <msg>"`，对齐 `:176-200`）；`Shutdown()`（`process.StopMihomo`，对齐 `:202-217`）；`Action(op string) map[string]any`（`start|stop|restart`；未知 op → `{"ok":false,"error":"unknown action: <op>"}`；`disabled` 时 `{"ok":false,"error":"network layer disabled"}`，对齐 `:501-514`）；`_start_blocking` 等价 `startBlocking()`：`process.MihomoRestartLock` 内停旧启新（`genconfig.WriteConfig` 显式传本仓 `stateDir` 路径）、`ctlclient.NewClient(ECURL, secret)` 轮询 `GET /version`（deadline 6s、间隔 200ms，`netctl.py:59-60`）、进程退出即失败；`StatusSnapshot() map[string]any`（顶层键 `available,running,pid,mixed_port,ec_url,nodes,egress,updated_at`，对齐 `contracts/schemas/net-status.schema.json` 与 `gateway.py:11188-11240`；`available=false` 时仍返回完整键、`nodes`/`egress` 为零值对象；`mixed_port`/`ec_url` 取 `constants`）。
    - 修改 `go/cmd/olmr-netctl/main.go`：新增子命令 `net status|start|stop|restart|ensure`（输出 `Status()` JSON 到 stdout；`ensure` 走 `EnsureRunning`；`net status` 永不 exit 1——降级 `available=false` 仍 exit 0，对齐 `/api/net/status` 降级 200）；`--state-dir` 参数可覆盖 `constants.StateDir` 以便测试（不碰真实 `~/.local/share/neko-olmr/net`）。
    - 新增测试：`go/internal/platform/platform_test.go`（三平台 OS 归一用 `runtime.GOOS` 断言；`ServiceManager` 返回 manager 名不依赖本机是否安装；`ProbeServiceManager` 在无 `systemctl` 的假 PATH（`t.Setenv("PATH", t.TempDir())`）下返回 `ok:false, reason:"missing_binary"`）；`go/internal/netlayer/netlayer_test.go`（`NEKO_NET_DISABLED=1` → `Status().disabled==true`、`EnsureRunning` 返回 `available=false` 且不 spawn；`Action("bogus")` 错误文案；`Action("stop")` 幂等不 panic；`StatusSnapshot()` 键集合 `==` schema 8 键且 `json.Marshal` 可序列化；`EnsureRunning` 在 `NEKO_MIHOMO_BIN=/nonexistent` 时降级 `available=false` 且 `reason` 非空、不 panic；用假 mihomo 脚本（helper 子进程监听端口或直接退出）验证启动失败/超时降级；**不碰真实 state dir**：测试把 `stateDir` 注入 `t.TempDir()`）。
  - Acceptance:
    - `cd go && go vet ./internal/platform/... ./internal/netlayer/... ./cmd/olmr-netctl/ && go test ./internal/platform/... ./internal/netlayer/... -count=1` → 全绿
    - `cd go && NEKO_NET_DISABLED=1 go run ./cmd/olmr-netctl net status --state-dir /tmp/neko-olmr-test-state` → 输出含 `"disabled":true` 且 `"available":false`，exit 0
    - `cd go && go run ./cmd/olmr-netctl net status --state-dir /tmp/neko-olmr-test-state | ~/.venvs/neko-test/bin/python -c "import json,sys; d=json.load(sys.stdin); assert {'available','disabled','restarts','reason','state_dir','pid'} <= set(d); print('status keys ok')"` → `status keys ok`
    - `cd go && go test ./internal/netlayer/ -run TestStatusSnapshotSchema -v` → PASS（8 键与 `contracts/schemas/net-status.schema.json` 一致）
    - `cd go && CGO_ENABLED=0 go build ./... && GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build ./cmd/olmr-netctl/ && GOOS=darwin GOARCH=arm64 CGO_ENABLED=0 go build ./cmd/olmr-netctl/` → exit 0
    - `~/.venvs/neko-test/bin/python -m pytest tests/test_netctl.py tests/test_netctl_tail.py tests/test_capabilities.py -q` → 全绿
  - QA: `git diff -- gateway/ net/ contracts/` 为空；`grep -n "net/http\|HandleFunc\|http.Server" go/internal/netlayer/*.go go/cmd/olmr-netctl/main.go` 无命中（不实现 HTTP 路由，P2.3 负责）；测试跑完后 `ls ~/.local/share/neko-olmr/net/run/*.pid 2>/dev/null` 无新增（不碰真实状态目录）；`go list -m all` 无新增模块。
  - Commit: `feat(go/netlayer): Go 网络层编排（netctl 语义）+ platform 最小探测 + omlr-netctl net 子命令（P2.2 T4）`
  - Recommended task executor category: deep-high

### Wave 5 — 跨平台构建矩阵、回归门与证据落盘

- [x] 5. 六目标构建 + 全量回归 + 证据 `.omo/evidence/go-process-supervisor/T1–T5.txt`
  - What to do:
    - 运行并落盘证据（每步记录命令、exit code、关键输出）：
      - `T1.txt`：`go vet ./internal/process/...`、`go test ./internal/process/... -count=1`、三目标 `GOOS` 构建；
      - `T2.txt`：`go test ./internal/supervisor/... ./internal/service/... ./internal/backendmgr/... -count=1`；
      - `T3.txt`：`go test ./internal/svcgen/... -count=1` + plist 解析输出 + dry-run 输出；
      - `T4.txt`：`go test ./internal/platform/... ./internal/netlayer/... -count=1` + `net status` 降级输出 + schema 键断言；
      - `T5.txt`：六目标循环构建（`for os in linux darwin windows; do for arch in amd64 arm64; do CGO_ENABLED=0 GOOS=$os GOARCH=$arch go build ./... || exit 1; done; done; echo "6 targets ok"`）、`go list -m all`、`git diff --stat -- gateway/ net/ deploy/ contracts/`（空）、`~/.venvs/neko-test/bin/python -m pytest tests/test_net_process.py tests/test_net_supervisor.py tests/test_net_preflight.py tests/test_netctl.py tests/test_capabilities.py tests/test_platform_templates.py -q`。
    - 若 `-race` 在本机可用（`go env CGO_ENABLED` 非 0 或 `gcc` 存在），补跑 `go test -race ./internal/process/... ./internal/supervisor/... ./internal/backendmgr/... ./internal/netlayer/... -count=1` 并把输出并入 `T5.txt`；不可用则在 `T5.txt` 记录 `SKIP race (no gcc)`（不伪造）。
  - Acceptance:
    - `ls .omo/evidence/go-process-supervisor/T{1,2,3,4,5}.txt | wc -l` → `5`
    - `cd go && go vet ./... && go test ./... -count=1` → 全绿（全仓 12+5 包）
    - `cd go && for os in linux darwin windows; do for arch in amd64 arm64; do CGO_ENABLED=0 GOOS=$os GOARCH=$arch go build ./... || exit 1; done; done; echo "6 targets ok"` → `6 targets ok`
    - `cd go && go list -m all` → 仅 `neko-olmr/go`、`gopkg.in/yaml.v3`
    - `git diff --stat -- gateway/ net/ deploy/ contracts/ .github/` → 空输出
    - `~/.venvs/neko-test/bin/python -m pytest tests/test_net_process.py tests/test_net_supervisor.py tests/test_net_preflight.py tests/test_netctl.py tests/test_netctl_tail.py tests/test_capabilities.py tests/test_platform_templates.py -q` → 全绿
  - QA: `T1–T5.txt` 每条命令都附 exit code（`grep -c "exit=" .omo/evidence/go-process-supervisor/*.txt` 均 ≥1）；无 `SKIP` 未记录原因；证据不含密钥（`grep -iE "api[_-]?key|secret|token|password" .omo/evidence/go-process-supervisor/` 只命中字段名/占位）；`git status --short` 只含 `go/` 与 `.omo/evidence/go-process-supervisor/` 的变更。
  - Commit: `test(go/process): P2.2 跨平台构建矩阵 + 全量回归 + 证据（P2.2 T5）`
  - Recommended task executor category: quick

## 5. Final verification wave（收尾门禁，全部 `[ ]` → 实施完成后勾选）

- [x] F1. **计划合规与范围审计**：`git log --stat -n 5` 核对每个 commit 只动 `go/**` 与 `.omo/evidence/go-process-supervisor/**`；`git diff --stat -- gateway/ net/ deploy/ contracts/ .github/` 为空；`git status --short` 无计划外文件；新增/修改文件清单与 §4 各 T 的 What to do 一一对应（无「顺手改」）。
  - Acceptance: `git diff --name-only -- gateway/ net/ deploy/ contracts/ .github/` 输出为空；`git status --short | grep -vE '^\?\? (go/|\.omo/evidence/go-process-supervisor/)|^ M go/|^A  go/'` 输出为空；`git log --oneline -6` 含 5 个 `(P2.2 T*)` commit。
- [x] F2. **全量可复现验证（两次）**：在干净环境（`t.TempDir()` 注入状态目录）连续跑两遍完整门禁，两遍 exit code 均为 0 且输出一致：`go vet ./...`、`go test ./... -count=1`、六目标构建、`pytest` 相关 7 文件、`net status` 降级 JSON 断言。
  - Acceptance: 第一遍与第二遍命令列表与 exit code 记入 `.omo/evidence/go-process-supervisor/F2.txt`（`grep -c "exit=0" .omo/evidence/go-process-supervisor/F2.txt` ≥ 10）；`~/.venvs/neko-test/bin/python -m pytest tests/test_net_process.py tests/test_net_supervisor.py tests/test_net_preflight.py tests/test_netctl.py tests/test_netctl_tail.py tests/test_capabilities.py tests/test_platform_templates.py -q` 两次全绿。
- [x] F3. **边界、降级与安全审计**：确认（a）零新增第三方依赖、`CGO_ENABLED=0` 全部构建通过、`ldd`/`go version -m` 无 cgo 依赖；（b）无真实系统变更：测试不执行 `systemctl`/`launchctl`/`schtasks`/`mihomo`/`llama-server` 真实二进制，不写 `~/.config/nekorouter`、`~/.local/share/neko-olmr`；（c）降级路径：`NEKO_NET_DISABLED=1`、`NEKO_MIHOMO_BIN=/nonexistent`、缺 `GATEWAY_LLAMA_BIN` 三种情形均返回 `available=false`/可读错误且不 panic（有测试断言）；（d）`svcgen` 不 import `os/exec`；`netlayer` 不 import `net/http`；（e）回滚路径存在：`git revert <T1–T5 commits>` 后 `go test ./...` 仍绿（基于 `d176f28` 基线验证）。
  - Acceptance: `cd go && go list -m all` 仅 2 行；`cd go && CGO_ENABLED=0 go test -c -o /dev/null ./internal/process/ && echo "no-cgo ok"`；`grep -rn "os/exec" go/internal/svcgen/ | grep -v _test.go` 为空；`grep -rn "net/http" go/internal/netlayer/` 为空；F3 审计结论写入 `.omo/evidence/go-process-supervisor/F3.txt` 并含 `exit=` 行。

## 6. 依赖矩阵

| Todo | Depends on | Blocks |
| --- | --- | --- |
| T1 通用进程抽象 + 平台原语 + pid 文件 | P2.1 T1–T4（`internal/{process,constants,preflight,log,store}` 已存在且绿）；无其它 | T2、T4 |
| T2 多服务监督 + service 规格 + backendmgr | T1；P2.1 T4（`supervisor`/`preflight`） | T4（netlayer 复用 supervisor 按服务注册与进程句柄） |
| T3 svcgen 模板 + CLI `svc` | P2.1 T1（`internal/constants`/`log`）；`deploy/` 既有模板只读 | P5.2 `installer-service`（消费模板渲染与安装计划） |
| T4 netlayer + platform + CLI `net` | T1、T2；P2.1 T1–T4（`genconfig`/`store`/`ctlclient`/`constants`） | P2.3 `go-registry-api`（`/api/net/*` HTTP 路由挂到 `netlayer`）、P4.2 `release-crossplatform` |
| T5 构建矩阵 + 回归 + 证据 | T1–T4 | P2.4 `go-platform-ci`（可把本证据命令并入 CI） |
| F1–F3 | T1–T5 | P2.3/P2.4 开工前门禁 |

- **与 P2.1 `go-net-port` 的关系**：T1–T4 已交付并被本计划直接消费（`internal/process`/`supervisor`/`preflight`/`genconfig`/`store`/`ctlclient`/`constants`/`log`）；P2.1 T5（六目标构建/CI/证据）在工作区进行中（`go/scripts/build.sh`、`go/ci/go-net-job.yml`、T5 证据已存在但未提交），**不阻塞** P2.2（P2.2 T5 自带六目标构建），但 P2.2 不改 `.github/workflows/ci.yml`、不替 T5 勾选其 todos；实施前先 `git status --short go/ .github/` 确认 T5 是否已提交，若 `go/cmd/olmr-netctl/main.go` 已被 T5 修改（新增双跑子命令），P2.2 T3/T4 的 CLI 改动须基于该版本追加、不得覆盖。
- **与 Rust P1.1 `rust-gateway-skeleton` 的关系**：**无代码共享、无文件冲突**。Rust 侧（`rust/crates/{olmr-gateway,olmr-registry}`）只做静态/只读 API，不派生任何子进程；进程编排按 draft D8/A1 归 Go 控制面。两侧仅共同遵循 `contracts/`（本计划不改契约）；`/api/net/status` 形状以 `contracts/schemas/net-status.schema.json` 为准，Rust 侧若未来消费同一 schema 不受影响。
- **与其它计划**：P2.3 `go-registry-api` 消费 `internal/netlayer`（不实现 HTTP 路由）；P2.4 `go-platform-ci` 扩展 `internal/platform` 的完整能力探测矩阵（本计划只留最小 OS/Which/ServiceManager）；P4.2 `release-crossplatform` 消费六目标构建；P5.2 `installer-service` 消费 `internal/svcgen` 模板与安装计划（本计划只做 dry-run）。

## 7. 风险与回滚

- **风险 1：Windows 无优雅停止（进程组信号语义缺失）**——`platform_windows.go` 现有 `signalGroup` 对 SIGTERM 也走 `Process.Kill()`；本计划保持该降级（不引入 Job Object / `GenerateConsoleCtrlEvent` 复杂度），并在 `platform_windows.go` 注释与 `deploy/windows/README.md` 口径一致（「父进程崩溃时 llama-server 子进程可能残留，由 reaper 或人工任务结束兜底」）。缓解：pid 文件 + `CleanupStalePid` + 监督循环；Windows 相关测试只做编译/vet（`GOOS=windows go build`），运行期行为标为 best-effort（对齐 draft A7：Windows amd64 best-effort、`ci.yml` 中 windows 为 `continue-on-error`）。
- **风险 2：darwin 无 PDEATHSIG**——macOS 无 `prctl(PDEATHSIG)`；`platform_darwin.go` 明示 no-op。缓解：进程句柄保留在监督注册表、`shutdown` 显式 `Stop`、pid 文件清理陈旧进程；文档化「父死子不随退」降级。
- **风险 3：泛化 `internal/process` 回归 mihomo 既有行为**——`StartMihomo`/`WaitReady`/`Restart`/`StopMihomo` 是 P2.1 已验收语义（`go/internal/process/process_test.go` 318 行 + `tests/test_net_process.py` 165 行）。缓解：只做「新增 `Spec`/`Start` + 既有函数委托」，不删改公开符号与测试 seam（`findMihomoBinary`/`newMihomoClient`/`stopGraceSeconds`）；T1 验收同时跑 Go 与 Python 两份 process 测试；`git diff` 检查无既有测试被删除。
- **风险 4：llama-server 参数构造无 Python 独立函数可对拍**——`gateway/gateway.py:1905-1948` 的参数拼接内联在 `ensure()` 中，无法直接 import 导出 golden。缓解：T2 用表驱动测试逐项断言（从源码摘取的期望参数表）；并加一条**只读源码断言测试**：测试读取 `gateway/gateway.py` 中 `ensure()` 参数构造段（按行号区间 `:1905-1948` 或锚点字符串定位），提取 `--xxx` 标志名集合，断言与 Go `LlamaSpec` 生成的标志名集合相等（`git diff gateway/` 为空，源码稳定）；若后续 `gateway.py` 改动导致该测试失败，属预期信号（计划升级），不静默跳过。
- **风险 5：svcgen parity 与 `deploy/` 模板漂移**——parity 测试读取仓库既有模板；若其它会话并发修改 `deploy/`，测试会红。缓解：parity 只对 8 个既有文件（5 systemd + 2 launchd + 1 windows）做归一化逐行比对，允许白名单仅注释/空行差异；本计划明确不改 `deploy/`；失败时按「只报告不改模板」处理（写入 F1 审计）。
- **风险 6：范围膨胀（侵入 P2.3/P2.4/P5.2）**——HTTP 路由（P2.3）、完整能力矩阵（P2.4）、真实安装器（P5.2）都可能被顺手做。缓解：§3 非目标逐条点名；T4 验收 `grep -rn "net/http" go/internal/netlayer/` 为空；T3 验收 `grep -rn "os/exec" go/internal/svcgen/`（非测试）为空；F3 审计确认。
- **风险 7：测试污染真实状态目录 / 真实服务**——`constants.StateDir` 默认 `~/.local/share/neko-olmr/net`。缓解：所有新测试通过 `t.TempDir()` 注入 `stateDir`（`netlayer` 提供 `NewNetLayerWithStateDir(dir)` 或字段注入），`omlr-netctl net` 带 `--state-dir`；T3 `svc install` 默认 dry-run 且 `InstallPlan` 只返回命令不执行；QA 检查 `~/.local/share/neko-olmr/net/run/*.pid` 无新增；F3 检查无真实 `systemctl/launchctl/schtasks` 调用。
- **风险 8：`-race` 在 CI/本机不可用**——`-race` 需要 CGO/gcc，与「禁 CGO」发布构建不冲突（仅测试用）。缓解：T2/T5 把 `-race` 设为**可选**（可用则跑、不可用记录 `SKIP race (no gcc)`），不以 `-race` 缺失判失败；发布构建恒 `CGO_ENABLED=0`。
- **回滚**：全部改动为 `go/` 内新增包/文件 + `internal/process`/`supervisor`/`cmd/olmr-netctl` 增量修改 + `.omo/evidence/go-process-supervisor/` 证据——`git revert <T1–T5 commits>`（或 `git checkout d176f28 -- go/`）即可回到 `d176f28` 行为；无数据迁移、无服务安装、不改任何既有 Python 文件/部署模板/契约资产/CI 配置；生产仍由 Python `gateway/` + `net/` 提供服务（不切流），`NEKO_NET_DISABLED=1` 降级行为不变。
