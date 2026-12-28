# go-net-port — P2.1 Go 网络层移植（`net/` 13 模块 → `go/`）（rust-go-migration 子计划）

- **slug**: `go-net-port`
- **parent**: `.omo/drafts/rust-go-migration.md`（P2.1；GAP-1 / GAP-2 / C5 / A1 / A6 / A7 / D5 / D8 / D11 / D12 / IS-1 / IS-4 / IS-7）
- **intent**: clear
- **review_required**: false
- **status**: plan-written
- **approved**: 2026-12-29（用户指示按计划并行推进）
- **workspace_root**: `/home/miao/Projects/NekoOLMR`
- **baseline_commit**: `fa9365e`（HEAD 以 `git rev-parse --short HEAD` 为准；证据采集时 `gateway/registry.json` 为已修改状态，**不得触碰**）
- **scope**: 只新增 `go/` 目录（Go 模块 `go.mod` + `internal/` 包 + `cmd/` CLI）与 Go 侧测试/goldens；不改 Python `net/` 任何文件

---

## 0. 用户需求（逐字，不可改写）

> 「后端分步骤分别迁移到rust和go并进行多平台预留。同时最大程度减少外部依赖，但不允许功能降级。
> 同时建造一个mihomo分支nekomo，分别迁移到rust和go并进行多平台预留，最大程度减少外部依赖，高效轻量但不允许功能降级，且尽可能减少内存占用。
> 超大型任务规划，先制作plan draft。」
>
> 「决策。中后期软件要做成可分发打包的静态软件，不可能要求其他机器都自备带库，且能即开即用。python逐步会退出」

P0 契约与一致性资产已冻结（`contracts/routes.json` 89 路由、`contracts/schemas/` 10 schema、`contracts/fixtures/`）。本子计划 P2.1 把 `net/` 网络层 13 个模块（4,339 行 Python）整体移植到 Go，作为 P2.3 Go 控制面消费 `/api/net/*` 14 路由与 P3 nekomo 的前置地基（draft D8 / A1：Go = 控制面/网络层/进程编排）。

## 1. 目标

`go/` Go 模块（`go.mod` module `neko-olmr/go`，Go ≥ 1.22，**第三方依赖仅 `gopkg.in/yaml.v3`**，CGO_ENABLED=0）存在且满足：

1. **13 模块全量迁移、零功能降级**：`store` / `linkparser` / `genconfig` / `process` / `ctlclient` / `ipcheck` / `nodeguard` / `subscriptions` / `supervisor` / `constants` / `preflight` / `log`（+ 包入口 `net` 聚合导出）在 Go 侧一一对应；每个模块保留 Python 侧的公开常量、函数/方法签名语义、错误类型与错误消息关键文案（中文可读消息、HTTP 状态语义）。
2. **数据兼容**：`config.yaml`（`~/.config/nekorouter/config.yaml`）、`state.json`（`~/.local/share/nekorouter/run/state.json`）读写与 Python 版**互操作**——Python 写的文件 Go 能读且字段等价、Go 写的文件 Python 能读且字段等价；`validate_config` 的全部错误类别与判定边界一致（保留名 `direct`/`muse`、回环限制、`muse_probe=="on-demand"`、`msg_seq` 非负、未知字段保留等）。
3. **`genconfig` 输出与 Python 逐字节一致**：同一 `(config, state, ports, enhanced_mode)` 下 `render_yaml` 产出与 `net/genconfig.py:239 render_yaml` **逐字节相同**（含 `_HEADER` 头部注释、14 个顶层键的顺序 `bind-address/mixed-port/external-controller/secret/geo-auto-update/mode/log-level/ipv6/dns/proxies/proxy-groups/proxy-providers/rules/listeners`、每 binding 一个 select 组与 mixed listener、`listen`+`bind-address: 127.0.0.1` 双写、`udp: true`、`proxy: <组名>`、`proxy-providers` 键 `provider-<index>`、`interval: 86400`、`rules: ["MATCH,GLOBAL"]`、`dns` 5 键、中文不转义）；`validate_config` 的 `mihomo -t` 验证门与 `fake-ip → redir-host` 回退逻辑等价。
4. **`linkparser` 等价**：7 协议（`vmess`/`vless`/`ss`/`ssr`/`trojan`/`hysteria2`/`tuic`）+ 订阅链接（`http`/`https`）解析为节点 dict，与 Python 逐字段一致（字段名、类型、`_apply_transport` 的 `network`/`ws-opts`/`grpc-opts`/`h2-opts`、`_ss_plugin`、`alpn` 拆分、`servername` 而非 `sni`、`alterId` 等）；`parse_lines` 的逐行错误收集（不中断）、重复跳过（key=`type:server:port`）、重名唯一化（`_unique_name`）、空行/`#` 注释跳过、行号 1-based 物理计数语义一致。
5. **控制/运维模块行为等价**：`ctlclient`（Bearer 认证、5s 超时、`/proxies` `/proxies/{name}` `/connections`、非 2xx/非 JSON/连接拒绝的错误文案结构）、`ipcheck`（`normalize_geoip` 字段归一、TTL 600/60、双端点回退、`_redact_ip`）、`nodeguard`（L1/L2 探针、池大小 5、`FREE_TIER_ROTATE_TTL=3600`、`DEFAULT_UNHEALTHY_TTL=60`、预算耗尽、binding 解析）、`subscriptions`（类型分类、`node_fingerprint`、`build_snapshot`/`diff_snapshots`、历史截断 30、刷新间隔 8h–24h 夹取、`merge_nodes` 优先级）、`supervisor`（重启窗口 600s/上限 5、`GATEWAY_OWNED_SENTINEL`、`METRICS_MAX=500`、退避）、`process`（`START_TIMEOUT=15`/`STOP_GRACE=5`/日志轮转 5 MiB×3、平台分支）、`preflight`（`NEKO_MIHOMO_BIN` → `NEKOROUTER_MIHOMO_BIN` → `constants.MIHOMO_BIN` → 数据目录 → `PATH` 候选顺序）、`log`（组件名白名单、禁键脱敏、6 条正则保守脱敏、extra 白名单）、`constants`（`MIXED_PORT=7890`/`EC_URL`/`LISTENER_BASE_PORT=7891`/`STATE_DIR`/`MIHOMO_BIN`）。
6. **跨平台与静态**：`linux/darwin/windows × amd64/arm64` 六目标 `CGO_ENABLED=0` 交叉编译通过；平台分支（进程会话/信号组、路径分隔符、临时目录、服务/哨兵路径）不依赖 POSIX-only 调用；`go list -m all` 第三方模块 ≤ 3（实际 1：`gopkg.in/yaml.v3`），附 ADR 说明理由与许可（MIT/BSD 类）。
7. **测试与验收可复现**：Go 侧 `go test ./...` 全绿；Python golden 导出脚本（新增，只读 Python 现实现）与 Go 对比脚本产出 0 差异；既有 Python 测试（`tests/test_net_*.py` 等 16 文件）保持全绿；`.github/workflows/ci.yml` 新增 Go 构建/测试矩阵 job（三平台 × 两架构至少 linux+macos 实跑测试、windows 构建产物存在）。
8. **过渡策略（不切流）**：Go 侧以库 + 独立 CLI（`go run ./cmd/olmr-netctl -- …` 或 `go build ./cmd/olmr-netctl`）交付，默认**不接管**生产 `net/`；与 Python 并存的「双跑」命令（同一输入分别跑 Python 与 Go，比对 `genconfig` 输出与 `store` 校验结果）作为验收工具；生产切流留待 P2.3/P4。

## 2. 现状（代码事实，带出处）

> **行号口径**：以下行号以证据采集时工作区 `fa9365e` 为准；实施前请用 `grep -n` 重新定位，勿把行号当稳定锚点。

- **13 模块规模与职责（`wc -l net/*.py` = 4,339 行）**：
  - `net/store.py`（720 行）：配置/状态持久化与校验。常量 `APP_NAME="nekorouter"` `:73`、`CONFIG_FILENAME="config.yaml"` `:74`、`STATE_FILENAME="state.json"` `:75`、`DIRECT_BINDING="direct"` `:78`、`MUSE_BINDING="muse"` `:80`、`POOL_AUTO="pool:auto"` `:82`、`MUSE_PROBE_ON_DEMAND="on-demand"` `:84`、`DIR_MODE=0o700`/`FILE_MODE=0o600` `:86-87`、`_LOG_LEVELS` `:89`、`_LOOPBACK_LISTEN=("127.0.0.1","::1","localhost")` `:90`、`RUNTIME_SUBDIRS=("mihomo","logs","run")` `:93`、`_USER_OWNED_SECTIONS=("models","bindings","nodes","subscriptions")` `:96`、`NEW_STATE_MSG_SEQ=0` `:99`；`DEFAULT_CONFIG` 12 段（`router`/`models`/`bindings`/`nodes`/`subscriptions`/`api_keys`/`attach`/`health`/`privacy`/`logging`/`cache`/`notify`）`:105`；路径函数 `_home` `:179`、`config_dir` `:184`（`~/.config/nekorouter`）、`config_path` `:189`、`data_dir` `:194`（`~/.local/share/nekorouter`）、`mihomo_dir` `:199`、`logs_dir` `:204`、`run_dir` `:209`、`state_path` `:214`；`_atomic_write` `:248`；`ensure_runtime_dirs` `:272`；`validate_config` `:340`（缺段、回环、保留名、`health.muse_probe` 等错误一次性列出）；`_merge_defaults` `:537`；`load_config` `:554`、`save_config` `:584`；`generate_secret` `:596`（`secrets.token_hex(32)`→64 hex）；`new_state` `:605`（`{msg_seq, secret, usage:{models,bindings}, sessions}`）；`load_state` `:621`（文件不存在→`new_state` 落盘；`secret` 缺失补生成；`msg_seq` 缺失补 0；`usage`/`sessions` 缺失补空）、`save_state` `:671`（`json.dumps(..., ensure_ascii=False, indent=2, sort_keys=True) + "\n"`，0600 原子写）；`next_msg_seq` `:685`；`default_model_entry` `:699`；`ensure_models` `:707`。
  - `net/linkparser.py`（673 行）：`SUPPORTED_SCHEMES=("vmess","vless","ss","ssr","trojan","hysteria2","tuic")` `:159`、`SUBSCRIPTION_SCHEMES=("http","https")` `:162`；异常 `LinkParseError` `:180`/`UnsupportedScheme` `:193`/`InvalidLink` `:197`；数据类型 `Link` `:205`/`DuplicateEvent` `:215`/`ParseResult` `:229`；辅助 `_b64_to_text` `:245`、`_userinfo` `:254`、`_query` `:262`、`_split_alpn` `:266`、`_apply_transport` `:271`、`_unique_name` `:284`；7 个解析器 `_parse_vmess` `:300`、`_parse_vless` `:342`、`_parse_ss` `:369`、`_ss_plugin` `:400`、`_parse_ssr` `:435`、`_parse_trojan` `:469`、`_parse_hysteria2` `:492`、`_parse_tuic` `:521`；`_PARSERS` `:548`；`parse_line` `:562`（按 `://` 判协议、7 协议→proxy、http/https→subscription、其它 scheme→`UnsupportedScheme`）；`_is_skippable` `:604`；`parse_lines` `:610`（逐行错误收集不中断、重复 key=`type:server:port` 记 `DuplicateEvent`、`_unique_name` 唯一化）；`parse_text` `:656`；`emit_yaml` `:661`（`yaml.safe_dump({"proxies": [...]}, allow_unicode=True, sort_keys=False, default_flow_style=False)`）。
  - `net/genconfig.py`（306 行）：常量 `MIXED_PORT=7890` `:60`、`CONTROLLER_ADDR="127.0.0.1:9090"` `:61`、`LISTENER_BASE_PORT=7891` `:62`、`DNS_NAMESERVERS=["223.5.5.5","119.29.29.29"]` `:63`、`PROVIDER_INTERVAL=86400` `:64`、`BIND_ADDRESS="127.0.0.1"` `:65`、`CONFIG_FILENAME="mihomo.yaml"` `:66`、`ENHANCED_MODES=("fake-ip","redir-host")` `:67`、`FILE_MODE=0o600` `:68`、`DIR_MODE=0o700` `:69`；`_HEADER` `:72`（中文头部注释，勿删）；`GenConfigError` `:83`；`ValidationResult(ok, output, fallback=False, enhanced_mode="fake-ip")` `:89`；`_atomic_write` `:102`；`_assign_listener_ports` `:126`（缺省 `7891+序号`，重复/与 mixed-port 冲突/越界 1-65535 抛 `ValueError`）；`generate_config` `:152`（入参 `config`/`state`/`ports`/`enhanced_mode`；`proxies=[dict(item.get("_mihomo", item)) for item in nodes]`；`proxy-groups` 每 binding 一个 `{name,type:"select",proxies:["DIRECT",*proxy_names]}`，binding 名与节点名冲突抛错；`listeners` 每 binding 一个 `{name,type:"mixed",port,listen:"127.0.0.1","bind-address":"127.0.0.1",udp:true,proxy:<name>}`；`proxy-providers` 键 `provider-<index>` `{type:"http",url,interval:86400}`；`return` 14 顶层键 `:216-237`）；`render_yaml` `:239`（`_HEADER + yaml.safe_dump(dict(cfg), allow_unicode=True, sort_keys=False, default_flow_style=False)`）；`write_config` `:244`；`_run_mihomo_test` `:260`（`mihomo -t -d <run> -f <config>`，`timeout=30`）；`validate_config` `:269`（fake-ip 先验；失败且输出含 `fake-ip` → 回退 `redir-host` 重生成复验，`fallback=True`）。
  - `net/ctlclient.py`（106 行）：`DEFAULT_BASE_URL=EC_URL` `:24`、`REQUEST_TIMEOUT=5.0` `:25`、`MihomoError` `:27`、`MihomoClient` `:30`（`__init__` `:33`、`_headers` `:39` Bearer、`_request` `:47` JSON body/2xx 判定、`_network_error` `:70` 连接拒绝文案「mihomo 可能未运行」、`_format_error` `:78` 截断 200 字节、`get` `:84`、`put` `:88`、`get_proxies` `:92` GET `/proxies`、`get_proxy` `:96` GET `/proxies/{quote(name)}`、`put_proxy` `:100` PUT `/proxies/{name}` `{"name": ...}`、`get_connections` `:104` GET `/connections`）。
  - `net/ipcheck.py`（342 行）：`IPSB_URL="https://api.ip.sb/geoip"` `:40`、`IPAPI_URL="https://ipapi.co/json/"` `:42`、`DEFAULT_IP_TTL=600.0` `:44`、`FAIL_TTL=60.0` `:46`、`REQUEST_TIMEOUT=10.0` `:48`、`LISTENER_PORT_BASE=7891` `:51`；`IpCheckError` `:54`；`_default_session` `:58`（httpx AsyncClient）、`_redact_ip` `:68`、`normalize_geoip` `:81`、`_fetch_geoip` `:101`、`_check_ip_fetch` `:119`、`check_ip` `:155`（主端点 4xx/5xx/超时/坏 JSON → 回退）、`IpChecker` `:212`（`__init__` `:226`、`_listener_port` `:249`、`snapshot` `:256`、`check_binding` `:265`、`check_all` `:334`、`close` `:340`）。
  - `net/nodeguard.py`（402 行）：`POOL_SIZE=5` `:57`、`FREE_TIER_ROTATE_TTL=3600` `:59`、`DEFAULT_UNHEALTHY_TTL=60.0` `:61`；`ProbeResult` `:67`、`NodeHealth` `:77`、`PoolUnavailable` `:87`；`_delay_path` `:91`、`L1Probe` `:98`、`_find_selector_group` `:110`、`L2Probe` `:124`、`NodeGuard` `:139`（`register_node` `:178`、`pool_nodes` `:183`、`maintain_pool` `:207`、`mark_unhealthy` `:213`、`mark_budget_exhausted` `:223`、`budget_exhausted_until` `:235`、`_record` `:246`、`probe_l1` `:268`、`probe_l2` `:275`、`pre_use_check` `:284`、`first_use_check` `:289`、`_binding_node` `:303`、`resolve_binding` `:307`、`_pool_head_singleflight` `:324`、`_resolve_chain` `:339`、`_resolve_pool` `:360`、`refresh` `:369`）。
  - `net/subscriptions.py`（610 行）：`AGGREGATION="aggregation"` `:58`、`AIRPORT="airport"` `:59`、`MANUAL="manual"` `:60`、`SUBSCRIPTION_TYPES` `:61`、`HISTORY_MAX_SNAPSHOTS=30` `:64`、`HISTORY_MAX_INTERVALS=30` `:65`、`DEFAULT_REFRESH_INTERVAL=12*3600.0` `:68`、`MIN_REFRESH_INTERVAL=8*3600.0` `:69`、`MAX_REFRESH_INTERVAL=24*3600.0` `:70`、`_SECRET_FIELDS=("password","uuid","psk","key","token")` `:73`；`classify_subscription` `:79`、`node_key` `:102`、`_secret_of` `:107`、`node_fingerprint` `:115`、`build_snapshot` `:122`、`diff_snapshots` `:127`、`record_history` `:143`、`record_refresh_history` `:181`、`recommended_interval_seconds` `:201`、`_node_entry` `:217`、`_priority_key` `:228`、`merge_nodes` `:236`、`append_refresh_history` `:310`、`refresh_interval_seconds` `:341`、`_extract_proxies` `:352`、`_read_file_source` `:367`、`_is_https_url` `:371`、`_validate_url_source` `:375`、`_fetch_url_source` `:392`、`_select_source` `:410`、`_default_validate` `:448`、`_default_reload` `:465`、`refresh_subscriptions` `:481`。
  - `net/supervisor.py`（268 行）：`DEFAULT_MAX_RESTARTS=5` `:52`、`DEFAULT_RESTART_WINDOW=600.0` `:53`、`DEFAULT_LIVENESS_INTERVAL=30.0` `:54`、`DEFAULT_MAX_PROBE_FAILURES=3` `:55`、`GATEWAY_OWNED_SENTINEL=~/.local/share/neko-olmr/net/.gateway-owned` `:61`、`METRICS_MAX=500` `:67`；`gateway_owned` `:72`、`_record_action` `:84`、`reset_counters` `:99`、`Supervisor` `:106`（`_prune` `:147`、`record_crash` `:152`、`watch` `:168`、`_backoff` `:182`、`selfheal_loop` `:189`）。
  - `net/process.py`（341 行）：`MIHOMO_LOG_FILENAME="mihomo.log"` `:50`、`START_TIMEOUT=15.0` `:51`、`STOP_GRACE=5.0` `:52`、`LOG_MAX_BYTES=5242880` `:53`、`LOG_BACKUPS=3` `:54`、`MIHOMO_RESTART_LOCK=threading.RLock()` `:59`、`ProcessError` `:62`、`_MihomoLogWriter` `:66`、`ProcessHandle` `:112`、`_run_dir` `:195`、`_logs_dir` `:200`、`_popen_session_kwargs` `:205`（POSIX `start_new_session=True`；Windows `CREATE_NEW_PROCESS_GROUP`）、`_SIGKILL` `:217`、`_signal_group` `:220`（POSIX `os.killpg`；Windows `terminate`/`kill`）、`_start_mihomo_unlocked` `:237`、`start_mihomo` `:287`、`restart_mihomo` `:300`、`stop_mihomo` `:318`（SIGTERM→5s→SIGKILL）。
  - `net/preflight.py`（221 行）：`MIHOMO_BINARY_NAME="mihomo"` `:60`、`MIHOMO_BIN_ENV="NEKO_MIHOMO_BIN"` `:62`、`LEGACY_MIHOMO_BIN_ENV="NEKOROUTER_MIHOMO_BIN"` `:64`、`GET_MIHOMO_SCRIPT="bin/get-mihomo.sh"` `:66`；`RequirementCheck` `:80`、`MihomoCheck` `:90`、`_venv_python` `:111`、`mihomo_candidate_paths` `:116`（explicit→env→legacy env→`constants.MIHOMO_BIN`→`data_dir()/bin/mihomo`→`data_dir()/mihomo/mihomo`，去重保序）、`find_mihomo_binary` `:152`（最后 `shutil.which`）、`check_mihomo` `:171`、`check_runtime_requirements` `:185`、`missing_requirement_hint` `:206`、`missing_mihomo_hint` `:215`。
  - `net/constants.py`（24 行）：`MIXED_PORT=7890` `:20`、`EC_URL="http://127.0.0.1:9090"` `:21`、`LISTENER_BASE_PORT=7891` `:22`、`STATE_DIR=Path.home()/".local/share/neko-olmr/net"` `:23`、`MIHOMO_BIN=os.environ.get("NEKO_MIHOMO_BIN","/usr/bin/mihomo")` `:24`。
  - `net/log.py`（284 行）：`LOG_FILENAME="nekorouter.log"` `:91`、`LOG_FORMAT="%(asctime)s %(levelname)s [%(name)s] %(message)s"` `:92`、`REDACTED="[REDACTED]"` `:93`、`COMPONENT_NAMES=("netd","gateway","forward","health","tui","store")` `:96`、`EXTRA_WHITELIST` 10 键 `:99`、`FORBIDDEN_KEYS` 11 键 `:113`、6 条脱敏正则 `_JSON_SECRET_RE` `:129`/`_BEARER_RE` `:135`/`_URL_RE` `:137`/`_QUERY_SECRET_RE` `:139`/`_KV_SECRET_RE` `:143`/`_BASE64_RE`（40+ 字符）/`_NODE_LINK_RE` `:151`、`sanitize_line` `:163`、`RedactionFilter` `:180`、`_RedactingFormatter` `:200`、`get_logger` `:213`、`_logging_section` `:224`、`init_logging` `:234`（日志路径 `constants.STATE_DIR / "logs" / LOG_FILENAME` `:262`）。
  - `net/__init__.py`（42 行）：只 re-export `linkparser` 公开 API（`parse_line`/`parse_lines`/`parse_text`/`emit_yaml`/类型/`SUPPORTED_SCHEMES`/`SUBSCRIPTION_SCHEMES`），import 期零副作用（不建目录、不写文件、不起进程）。
- **配置与状态文件路径**：`~/.config/nekorouter/config.yaml`（`net/store.py:189`）、`~/.local/share/nekorouter/run/state.json`（`net/store.py:214`）；`config/net.json`（877 字节，gateway 侧网层开关配置）字段：`enabled`、`mihomo_bin`、`mixed_port: 7890`、`socks_port: null`、`ec_url`、`state_dir`、`subscription_sources`（2 源：`flclash` file priority 1、`nekorouter` url priority 2，后者 `insecure: true`）、`probe{threads:16, timeout_ms:1600}`、`health{budget_ttl_s:3600}`、`refresh{interval_s:3600}`、`privacy{full_ip:false}`。
- **契约资产**：
  - `contracts/routes.json` 含 `/api/net/*` **14** 条路由（`POST /api/net/action`、`GET/POST /api/net/bindings`、`GET /api/net/contract-drift`、`GET /api/net/groups`、`POST /api/net/ip`、`GET /api/net/logs`、`GET /api/net/nodes`、`POST /api/net/probe`、`POST /api/net/refresh`、`GET /api/net/status`、`GET /api/net/subscriptions`、`POST /api/net/subscriptions/refresh`、`POST /api/net/switch`）。
  - `contracts/schemas/net-status.schema.json` 顶层 8 键：`available`、`running`、`pid`、`mixed_port`、`ec_url`、`nodes`、`egress`、`updated_at`（全部 required）。
  - `docs/NET-LAYER.md`：端口表（7890 mixed、7891+ 每 binding listener、9090 EC）、订阅源与优先级、14 端点语义表、`NEKO_NET_DISABLED` 关系。
  - 消费方 `gateway/netctl.py`（516 行，`from net import constants, genconfig, process, store` `:44`、`ipcheck, preflight` `:45`、`from net.ctlclient import MihomoClient, MihomoError` `:46`、`from net.log import get_logger` `:47`、`subscriptions` 延迟导入 `:428`）——本计划**不改**它；Go 移植保持同等 API 语义供 P2.3 消费。
- **Python 测试清单（等价性验收依据）**：16 个文件共 5,630 行——`tests/test_net_store.py`（469）、`tests/test_net_linkparser.py`（879）、`tests/test_linkparser_values.py`（126）、`tests/test_net_genconfig.py`（318）、`tests/test_net_ctlclient.py`（125）、`tests/test_net_ipcheck.py`（496）、`tests/test_net_nodeguard.py`（398）、`tests/test_net_subscriptions.py`（590）、`tests/test_net_supervisor.py`（258）、`tests/test_net_process.py`（165）、`tests/test_net_preflight.py`（253）、`tests/test_net_log.py`（792）、`tests/test_net_deep.py`（156）、`tests/test_api_net.py`（375）、`tests/test_netctl.py`（202）、`tests/test_netctl_tail.py`（28）。
- **Go 工具链与仓库现状**：`/usr/bin/go`，`go version go1.27.5-X:nodwarf5 linux/amd64`；仓库**无 `go/` 目录**（`ls go/` 不存在）；`.github/workflows/ci.yml` 只有 `ubuntu-latest` + Python 3.12（`pytest`）+ bun test；无 Go job。
- **平台分支现状**：`net/process.py:205 _popen_session_kwargs`、`:220 _signal_group` 已有 `sys.platform.startswith("win")` 分支（P0.3 T4 产出）；其余 `net/` 无平台分支；`net/supervisor.py:61`、`net/constants.py:23` 写死 POSIX 风格 `Path.home()` 路径。
- **不存在**：`go/`、`go.mod`、`go.sum`、Go 测试、`tools/export_net_goldens.py`（golden 导出脚本）、`.omo/evidence/go-net-port/`。

## 3. 非目标（Must-NOT-Have）

- **不改 `gateway/gateway.py` 的 `/api/net/*` 路由**（14 条）、不改 `gateway/netctl.py`、不改 `contracts/routes.json`、`contracts/schemas/*`、`contracts/fixtures/*`、`contracts/conformance/*`。
- **不切流、不接管生产**：不修改 `systemd` unit、不启停 mihomo、不改 `~/.config/nekorouter/*`、不改 `config/net.json`；不把 Python 网关指向 Go 实现。
- **不做 Go 控制面其余 45 条 `/api/ui/*` 路由**（属 P2.3 `go-registry-api`）；不做进程编排的跨平台 service 模板（属 P2.2 `go-process-supervisor`）；不做 nekomo（属 P3）。
- **不迁移 mihomo 本体**；不重写 `mihomo -t` 校验逻辑（`genconfig.validate_config` 仍调用外部 `mihomo` 二进制，缺失时按 Python 语义返回 `GenConfigError`/提示）。
- **不新增第三方依赖除 `gopkg.in/yaml.v3`**（`go.mod` 直接 `require` 至多 1 个模块；不用 cobra/viper/zap/httpx 等；HTTP 客户端用 stdlib `net/http`，JSON 用 `encoding/json`，正则用 `regexp`）。
- **不引入 CGO**（全部构建 `CGO_ENABLED=0`）；不引入遥测/远程构建。
- **不改 Python `net/` 任何文件**（`git diff -- net/` 为空）；Python 侧仅在 T1 新增只读 golden 导出脚本（若放 `tools/` 则不改既有脚本）。
- **不改变对外语义**：`net` 模块的公开常量值、文件路径、错误消息关键中文文案、`state.json` 的 JSON 键与排序（`sort_keys=True` + `indent=2` + 末尾 `\n`）、`config.yaml` 默认模板 12 段结构。
- **不把 Go 代码放进 `gateway/` 或根目录**（仅 `go/` 子目录）；不在仓库根放 `go.work`。
- **不跑 `git add/commit` 以外的破坏性 git 操作**（不 rebase/force push）；不碰 `gateway/registry.json`（当前工作区已修改状态）。

## 4. Todos

### Wave 1 — Go 模块骨架 + 数据模型与 store（状态/配置读写与 Python 兼容）

- [x] 1. Go 模块骨架 + `internal/constants` + `internal/store`（配置/状态读写与校验，与 Python 互操作）+ 测试
  - What to do:
    - 新建 `go/go.mod`（`module neko-olmr/go`，`go 1.22`）与 `go/internal/constants/constants.go`（`MixedPort=7890`、`ECURL="http://127.0.0.1:9090"`、`ListenerBasePort=7891`、`StateDir` 默认 `~/.local/share/neko-olmr/net`、`MihomoBin` 默认 `NEKO_MIHOMO_BIN` 或 `/usr/bin/mihomo`）；`go/doc.go` 或 `go/net.go` 顶层包 `net` 聚合导出（与 `net/__init__.py` 对齐：只导出 linkparser 公开 API 的 Go 等价物，import 零副作用）。
    - 新建 `go/internal/store/store.go`：常量（`AppName="nekorouter"`、`ConfigFilename="config.yaml"`、`StateFilename="state.json"`、`DirectBinding="direct"`、`MuseBinding="muse"`、`PoolAuto="pool:auto"`、`MuseProbeOnDemand="on-demand"`、`DirMode=0o700`、`FileMode=0o600`、`LoopbackListen`、`RuntimeSubdirs`、`UserOwnedSections`、`NewStateMsgSeq=0`）；`DefaultConfig()` 返回 12 段默认模板（与 `net/store.py:105` 逐键一致：`router{listen,port,retry,translate_responses,passthrough_session_header}`、`models{}`、`bindings{muse{node:""}}`、`nodes[]`、`subscriptions[]`、`api_keys[]`、`attach{port,path}`、`health{probe_interval,pool_size,muse_probe,ip_ttl,free_tier_rotate_ttl}`、`privacy{https_only,body_variation,per_ip_sessions,redact_logs}`、`logging{level,file,console,max_bytes,backups}`、`cache{enabled,ttl_seconds,max_entries}`、`notify{enabled,cooldown,available_floor,heartbeat_max_age,morgue_ratio,morgue_min_group,gate3_failures}`——**默认值须逐项与 Python `DEFAULT_CONFIG` 字面量对齐**，实施时用 `python -c` 打印核对）；路径函数 `ConfigDir/ConfigPath/DataDir/MihomoDir/LogsDir/RunDir/StatePath`（`os.UserHomeDir()` + `filepath.Join`，跨平台）；`AtomicWrite(path, text, mode)`（同目录临时文件 + `os.Rename` + `Chmod`）；`ValidateConfig`（错误一次性收集，中文消息与 Python 对齐：缺段、`router.listen` 回环白名单、保留名 `direct`/`muse`、`health.muse_probe` 仅 `on-demand`、`bindings[*].node` 存在性、`nodes[]` 每项必须是映射、`subscriptions[]`、`logging.level` 白名单等）；`MergeDefaults`；`LoadConfig/SaveConfig`（YAML 读写，用 `gopkg.in/yaml.v3`，未知段保留）；`GenerateSecret`（`crypto/rand` 32 字节→64 位小写 hex）；`NewState`（`{msg_seq, secret, usage:{models,bindings}, sessions}`）；`LoadState/SaveState`（`json.MarshalIndent` 等价 `indent=2` + `sort_keys=True`——Go 侧用 `map[string]any` 经 `encoding/json` 键排序天然有序；末尾加 `\n`；0600 原子写；`secret` 缺失补生成、`msg_seq` 缺失补 0、`usage`/`sessions` 缺失补空；`msg_seq` 必须非负整数）；`NextMsgSeq`；`DefaultModelEntry`；`EnsureModels`。
    - 新建 `go/internal/store/store_test.go`：覆盖（1）`DefaultConfig()` 与 Python `DEFAULT_CONFIG` 逐键/逐值相等（用测试内嵌 JSON 快照，快照由 T1 导出命令生成后入库）；（2）`ValidateConfig` 对缺段/非法 listen/保留名/非 on-demand/缺 node 的错误类别与数量与 Python 用例一致；（3）`LoadState` 对缺失文件→创建、空文件→报错、坏 JSON→报错、缺 `secret`/`msg_seq` 补全；（4）`SaveState` 输出文本与 Python `json.dumps(..., ensure_ascii=False, indent=2, sort_keys=True)+"\n"` 逐字节相等（含中文与非 ASCII 字段）；（5）`AtomicWrite` 权限 0600 且目录 0700。
    - 新增只读 golden 导出脚本 `tools/export_net_goldens.py`（纯 Python 读 `net/` 现实现，产出 `go/internal/store/testdata/*.json` 与 `go/internal/linkparser/testdata/*.json`、`go/internal/genconfig/testdata/*.yaml`；**不修改任何既有文件**；脚本带 `--check` 模式验证 golden 与现实现一致）。
  - Acceptance:
    - `cd go && go vet ./... && go test ./internal/store/... -count=1` → 全绿（exit 0）
    - `cd go && go list -m all` → 仅 `neko-olmr/go` 与 `gopkg.in/yaml.v3`（第三方 ≤ 3）
    - `~/.venvs/neko-test/bin/python tools/export_net_goldens.py --check; echo $?` → `0`
    - `~/.venvs/neko-test/bin/python -c "from net import store; import json,pathlib; d=store.DEFAULT_CONFIG; print(json.dumps(d, ensure_ascii=False, sort_keys=True))"` 与 `go run ./cmd/…`（或测试内打印）比对 → 键值一致（T1 脚本落 golden）
    - `cd go && CGO_ENABLED=0 go build ./...` → exit 0
  - QA: `git diff -- net/` 为空；`go.mod` 只 require `gopkg.in/yaml.v3`；golden 文件 `grep -iE 'secret|token|password'` 只命中字段名/占位（无真实凭证）；`state.json` 由 Go 写出后能被 Python `store.load_state()` 读回且字段等价（反向同理）。
  - Commit: `feat(go/net): 模块骨架 + constants + store（配置/状态读写与 Python 互操作）（P2.1 T1）`
  - Recommended task executor category: deep-low

### Wave 2 — linkparser 移植（7 协议 + 订阅链接 → 节点 dict，逐字段等价）

- [ ] 2. `internal/linkparser` 移植 + 等价性测试（Python golden 逐字段对比）
  - What to do:
    - 新建 `go/internal/linkparser/`：类型 `Link{Kind,Proxy,URL,Scheme}`、`DuplicateEvent{Key,Name,FirstLine,Line}`、`ParseResult{Proxies,Subscriptions,Errors,Duplicates}`；错误类型 `LinkParseError`（含 `UnsupportedScheme`、`InvalidLink`，错误消息含协议名与行号）；常量 `SupportedSchemes`/`SubscriptionSchemes`；辅助 `b64ToText`（std base64，兼容无 padding 与 URL-safe）、`userinfo`、`query`（`url.ParseQuery` 语义与 Python `parse_qs` 对齐）、`splitAlpn`、`applyTransport`（`network` → `ws-opts{path,headers{Host}}` / `grpc-opts{grpc-service-name}` / `h2-opts{host,path}` 等，逐分支对齐 `net/linkparser.py:271`）、`uniqueName`（重名追加 `-2`/`-3` 规则对齐 `:284`）；7 个解析器 `parseVmess`（base64 JSON，`add/port/id/aid/scy/ps/tls/sni/alpn/net/host/path`→`name/type/server/port/uuid/alterId/cipher/tls/servername/alpn/...`，`sni` 必须写 `servername`）、`parseVless`（`uuid@host:port` + query 参数）、`parseSS`（`method:password@host:port` base64/明文 + `plugin` 经 `ssPlugin` 映射 `obfs`/`v2ray-plugin` 等）、`parseSSR`（`_SSR_BODY_RE` 6 段 + base64）、`parseTrojan`、`parseHysteria2`（`hy2://`/`hysteria2://`、`sni`/`insecure`/`obfs`）、`parseTuic`；`ParseLine`（`://` 判据、scheme 小写、`http/https`→subscription、未知 scheme→`UnsupportedScheme`、空/无 scheme→`InvalidLink`）、`isSkippable`、`ParseLines`（错误逐行收集不中断、重复 key=`type:server:port` 记 `DuplicateEvent`、`uniqueName` 唯一化、1-based 物理行号）、`ParseText`（`splitlines` 语义，CRLF 与 LF 等价）、`EmitYAML`（`yaml.v3` 输出 `proxies:` 段，`SetIndent(2)`，中文不转义，键序与 Python `sort_keys=False` 的插入序一致——注意 Go map 无序，须用有序结构 `yaml.Node` 或 `yaml.MapSlice` 等价物保持字段顺序）。
    - 新建 `go/internal/linkparser/linkparser_test.go`：读 `testdata/` golden（由 `tools/export_net_goldens.py` 从 Python 现实现导出：每协议样例链接 → Python `parse_line` 的 `proxy` dict JSON；批量文本 → `parse_lines` 的 proxies/subscriptions/errors/duplicates）逐字段深比较（字段集合、类型、值）；覆盖：7 协议最小样例 + 各可选参数样例、订阅链接、非法链接/未知 scheme、重复节点、重名唯一化、空行/注释跳过、CRLF；`EmitYAML` 往返（`yaml.Unmarshal` 回 map 与输入逐字段等价）与确定性（同输入两次字节相同）。
  - Acceptance:
    - `cd go && go test ./internal/linkparser/... -count=1` → 全绿
    - `cd go && go test ./internal/linkparser -run TestGolden -v` → 所有 golden 用例 0 差异（若与 Python 有差异，输出字段级 diff）
    - `~/.venvs/neko-test/bin/python tools/export_net_goldens.py --check; echo $?` → `0`
    - `cd go && CGO_ENABLED=0 go build ./...` → exit 0
  - QA: golden 语料不含真实订阅凭证（用占位 uuid/password，测试样例由 `tests/test_net_linkparser.py` 的合成样例摘取）；`ParseLines` 对畸形行不 panic（fuzz 或表驱动 20 例）；`git diff -- net/` 为空。
  - Commit: `feat(go/net): linkparser 7 协议 + 订阅链接解析移植 + golden 等价测试（P2.1 T2）`
  - Recommended task executor category: deep-high

### Wave 3 — genconfig 移植（输入 → mihomo yaml 与 Python 逐字节一致）

- [ ] 3. `internal/genconfig` 移植 + 逐字节等价测试（含 select per binding、listeners、providers、dns 回退）
  - What to do:
    - 新建 `go/internal/genconfig/`：常量 `MixedPort=7890`、`ControllerAddr="127.0.0.1:9090"`、`ListenerBasePort=7891`、`DNSNameservers=["223.5.5.5","119.29.29.29"]`、`ProviderInterval=86400`、`BindAddress="127.0.0.1"`、`ConfigFilename="mihomo.yaml"`、`EnhancedModes=("fake-ip","redir-host")`、`FileMode=0o600`、`DirMode=0o700`；`header` 头部注释（**逐字节复制** `net/genconfig.py:72` `_HEADER`，含中文）；`GenConfigError`；`ValidationResult{OK,Output,Fallback,EnhancedMode}`；`atomicWrite`；`assignListenerPorts`（缺省 `7891+index`，重复/与 mixed-port 冲突/越界 1-65535 报错，错误消息含 binding 名与端口）；`GenerateConfig(config,state,ports,enhancedMode)`（纯函数；`proxies=[item["_mihomo"] or item for item in nodes]`；每 binding 一个 `select` 组 `{name,type:"select",proxies:["DIRECT",...proxyNames]}`；binding 名与节点名冲突报错；每 binding 一个 `mixed` listener `{name,type,port,listen,bind-address,udp:true,proxy}`；`proxy-providers` 键 `provider-<i>`；返回 14 顶层键**按固定插入顺序** `bind-address,mixed-port,external-controller,secret,geo-auto-update,mode,log-level,ipv6,dns,proxies,proxy-groups,proxy-providers,rules,listeners`；`dns{enable,nameserver,ipv6,enhanced-mode}`）；`RenderYAML(cfg)`（`header + yaml.v3 序列化`；必须用有序节点/有序 map 保证键序 = Python `sort_keys=False` 的插入序；2 空格缩进、块风格、中文不转义、字符串引号风格与 PyYAML `safe_dump` 一致——逐字节验收）；`WriteConfig`（原子写 0600/目录 0700）；`runMihomoTest(binary,runDir,configPath)`（`mihomo -t -d <run> -f <config>`，30s 超时）；`ValidateConfig(config,state,path,mihomo)`（fake-ip 先验；失败且输出含 `fake-ip` → `redir-host` 重生成复验，`fallback=true, enhanced_mode="redir-host"`；mihomo 缺失→`GenConfigError(missing_mihomo_hint())`）。
    - 新建 `go/internal/genconfig/genconfig_test.go`：读 `testdata/*.yaml` golden（由 `tools/export_net_goldens.py` 从 Python `render_yaml(generate_config(...))` 导出，覆盖：0 节点/1 节点/多节点、0 binding/1 binding/多 binding、binding 名含中文与特殊字符、`ports` 覆盖、`enhanced_mode` 两值、`subscriptions` 0/1/多、binding 名与节点名冲突报错、端口冲突报错、越界端口报错）；断言 Go `RenderYAML(GenerateConfig(...))` 与 golden **逐字节相等**（`bytes.Equal`）；断言 `GenerateConfig` 返回的顶层键序列与 14 键一致；`ValidateConfig` 的 fake-ip→redir-host 回退用假 mihomo 脚本（`mihomo -t` 输出含 `fake-ip` 且 exit 1）验证，`ValidateConfig` 的 `ok/fallback/enhanced_mode` 与 Python 用例对齐；`ValidateConfig` 在 mihomo 缺失时返回 `GenConfigError` 且消息含 `bin/get-mihomo.sh` 提示。
  - Acceptance:
    - `cd go && go test ./internal/genconfig/... -count=1` → 全绿
    - `cd go && go test ./internal/genconfig -run TestGoldenByteEqual -v` → 逐字节 0 差异
    - `~/.venvs/neko-test/bin/python tools/export_net_goldens.py --check; echo $?` → `0`
    - `cd go && CGO_ENABLED=0 go build ./...` → exit 0
    - 对照 Python：`~/.venvs/neko-test/bin/python -c "from net import genconfig, store; print(genconfig.render_yaml(genconfig.generate_config({'bindings':{'muse':{'node':''}},'nodes':[],'subscriptions':[]}, {'secret':'00'*32})))"` 与 `go run ./cmd/olmr-netctl genconfig` 输出 `cmp -` → 无差异
  - QA: `_HEADER` 逐字节与 `net/genconfig.py:72-80` 一致（`diff <(go run … | head -n N) <(python … | head -n N)`）；`proxy-groups` 每组 `proxies` 首项为 `DIRECT`；每个 listener 同时含 `listen` 与 `bind-address: 127.0.0.1`；`rules` 为 `["MATCH,GLOBAL"]`；`git diff -- net/` 为空。
  - Commit: `feat(go/net): genconfig 移植 + mihomo yaml 逐字节等价测试（P2.1 T3）`
  - Recommended task executor category: deep-high

### Wave 4 — 控制/运维模块移植（ctlclient/ipcheck/nodeguard/subscriptions/supervisor/process/preflight/log/constants）

- [ ] 4. `internal/{ctlclient,ipcheck,nodeguard,subscriptions,supervisor,process,preflight,log}` 移植 + 单元测试
  - What to do:
    - `internal/ctlclient`：`Client{BaseURL,Secret,HTTPClient}`、`ErrMihomo`（结构化错误：方法/路径/状态/截断 200 字节 body；连接拒绝文案含「mihomo 可能未运行」）、`Get/Put`、`GetProxies`（GET `/proxies`）、`GetProxy`（GET `/proxies/{url.PathEscape(name)}`）、`PutProxy`（PUT `/proxies/{name}` body `{"name":...}`）、`GetConnections`（GET `/connections`）；Bearer 认证、5s 超时、非 2xx/非 JSON 报错、204 空 body → `{}`。
    - `internal/ipcheck`：常量 `IPSBURL/IPAPIURL/DefaultIPTTL=600/FAILTTL=60/RequestTimeout=10/ListenerPortBase=7891`；`NormalizeGeoIP`（字段归一，与 `net/ipcheck.py:81` 逐键对齐）、`RedactIP`、`CheckIP`（主端点失败→回退端点、TTL 缓存、`ip` 结果结构）、`Checker`（`CheckBinding`/`CheckAll`/`Snapshot`/`Close`，按 binding listener 端口探测）；HTTP 用 stdlib `net/http`（无第三方）。
    - `internal/nodeguard`：`ProbeResult`/`NodeHealth`/`PoolUnavailable`、`PoolSize=5`/`FreeTierRotateTTL=3600`/`DefaultUnhealthyTTL=60`、`DelayPath`（`/proxies/{name}/delay` 语义）、`L1Probe`/`L2Probe`、`Guard`（`RegisterNode`/`PoolNodes`/`MaintainPool`/`MarkUnhealthy`/`MarkBudgetExhausted`/`BudgetExhaustedUntil`/`ProbeL1`/`ProbeL2`/`PreUseCheck`/`FirstUseCheck`/`ResolveBinding`（`pool:auto`→池首、`direct`→直连、链式解析）、`Refresh`）；并发安全用 `sync.Mutex`。
    - `internal/subscriptions`：类型常量与区间常量、`ClassifySubscription`、`NodeKey`、`NodeFingerprint`（secret 字段不参与/按 Python 规则）、`BuildSnapshot`/`DiffSnapshots`、`RecordHistory`/`RecordRefreshHistory`（截断 30/30）、`RecommendedIntervalSeconds`（中位数夹取 8h–24h）、`MergeNodes`（按 `_priority_key` 排序）、`AppendRefreshHistory`、`RefreshIntervalSeconds`、`ExtractProxies`（从 YAML 文本取 `proxies` 段）、`ReadFileSource`/`ValidateURLSource`/`FetchURLSource`（`insecure` 透传 TLS 配置）、`SelectSource`（按 priority 排序）、`RefreshSubscriptions`（异步/回调注入 `validate`/`reload`，对齐 Python 签名语义）。
    - `internal/supervisor`：`DefaultMaxRestarts=5`/`DefaultRestartWindow=600`/`DefaultLivenessInterval=30`/`DefaultMaxProbeFailures=3`/`MetricsMax=500`、`GatewayOwnedSentinel`（`~/.local/share/neko-olmr/net/.gateway-owned`）、`GatewayOwned`、`RecordAction`、`ResetCounters`、`Supervisor`（`RecordCrash`（窗口内计数）、`Watch`、`Backoff`（指数退避对齐 `:182`）、`SelfhealLoop`（注入 restart 回调））。
    - `internal/process`：`MihomoLogFilename`/`StartTimeout=15`/`StopGrace=5`/`LogMaxBytes=5242880`/`LogBackups=3`、`ErrProcess`、`LogWriter`（轮转）、`Handle`、`PopenSessionAttrs()`（POSIX `Setpgid:true`；Windows `CreationFlags: CREATE_NEW_PROCESS_GROUP`）、`SignalGroup(proc, sig)`（POSIX `syscall.Kill(-pgid, sig)`；Windows `Process.Terminate/Kill`）、`StartMihomo`（`exec.Command` + 轮询 `GET /version` 至 EC 就绪，超时 `StartTimeout`）、`RestartMihomo`（全局锁）、`StopMihomo`（SIGTERM→`StopGrace`→SIGKILL）。
    - `internal/preflight`：常量 `MihomoBinaryName="mihomo"`/`MihomoBinEnv="NEKO_MIHOMO_BIN"`/`LegacyMihomoBinEnv="NEKOROUTER_MIHOMO_BIN"`/`GetMihomoScript="bin/get-mihomo.sh"`、`RequirementCheck`/`MihomoCheck`、`MihomoCandidatePaths`（explicit→env→legacy→`constants.MihomoBin`→`data_dir()/bin/mihomo`→`data_dir()/mihomo/mihomo`，去重保序）、`FindMihomoBinary`（最后 `exec.LookPath`）、`CheckMihomo`、`CheckRuntimeRequirements`、`MissingRequirementHint`、`MissingMihomoHint`。
    - `internal/log`：`LogFilename`/`LogFormat`/`Redacted="[REDACTED]"`、`ComponentNames`、`ExtraWhitelist` 10 键、`ForbiddenKeys` 11 键、6 条脱敏正则（`jsonSecret`/`bearer`/`url`/`querySecret`/`kvSecret`/`base64`(40+)/`nodeLink`）、`SanitizeLine`（与 `net/log.py:163` 逐规则对齐）、`RedactionFilter`/`RedactingFormatter`（`slog.Handler` 或 `log.Logger` 包装）、`GetLogger`（非法组件名报错）、`InitLogging`（console/file、路径 `constants.StateDir/logs/nekorouter.log`、轮转）。
    - 新建各包 `*_test.go`：表驱动覆盖上述关键行为；`ctlclient` 用 `httptest.Server` 测 200/204/404/非 JSON/超时；`ipcheck` 用 `httptest.Server` 测主端点失败回退/TTL/`NormalizeGeoIP` 字段；`nodeguard`/`subscriptions`/`supervisor`/`preflight`/`log` 用与 Python `tests/test_net_*.py` 对应用例的等价断言（错误消息关键文案、常量值、边界值）；`process` 用假脚本（如 `sh -c 'sleep 30'` / Windows 分支用 `go:build windows` 单独编译断言，不实际启动 mihomo）。
  - Acceptance:
    - `cd go && go test ./internal/... -count=1` → 全绿
    - `cd go && go vet ./... && CGO_ENABLED=0 go build ./...` → exit 0
    - `cd go && go list -m all` → 第三方 ≤ 3（仅 yaml.v3）
    - `grep -rn "golang.org/x\|github.com/" go/go.mod` → 无除 `gopkg.in/yaml.v3` 外的第三方
    - `~/.venvs/neko-test/bin/python -m pytest tests/test_net_store.py tests/test_net_linkparser.py tests/test_net_genconfig.py tests/test_net_ctlclient.py tests/test_net_ipcheck.py tests/test_net_nodeguard.py tests/test_net_subscriptions.py tests/test_net_supervisor.py tests/test_net_process.py tests/test_net_preflight.py tests/test_net_log.py -q` → 全绿（Python 基线未破坏）
  - QA: 错误文案关键子串与 Python 对齐（如 `连接被拒绝`、`超时`、`未知日志组件名`、`mihomo 可能未运行`）；脱敏测试用含 `Bearer x`/`vmess://...`/`password=...`/长 base64 的样例断言输出 `[REDACTED]` 且无泄漏；`process` 测试不启动真实 mihomo（用假二进制/假脚本，超时用例用 0.1s）；`git diff -- net/` 为空。
  - Commit: `feat(go/net): 控制/运维模块（ctlclient/ipcheck/nodeguard/subscriptions/supervisor/process/preflight/log）移植 + 单测（P2.1 T4）`
  - Recommended task executor category: deep-low

### Wave 5 — 跨平台构建矩阵 + CLI 并存过渡 + 证据

- [ ] 5. 六目标交叉编译、CI 矩阵、`cmd/olmr-netctl` 双跑工具与证据落盘（`.omo/evidence/go-net-port/`）
  - What to do:
    - 新建 `go/cmd/olmr-netctl/main.go`：最小 CLI（`genconfig --config <path> --state <path> [--ports k=v] [--enhanced-mode fake-ip|redir-host]`、`validate-config <path>`、`parse-links <file>`、`state show <path>`），输出与 Python 等价（供双跑对比）；**不**接入生产、不写 `~/.config/nekorouter`（除非显式传参）。
    - 新建 `go/scripts/build.sh`（或 `go/Makefile`）：`CGO_ENABLED=0 -trimpath -ldflags "-s -w"` 循环 `GOOS ∈ {linux,darwin,windows} × GOARCH ∈ {amd64,arm64}` 构建 `olmr-netctl`，产物落 `go/dist/<os>_<arch>/`，生成 `SHA256SUMS`；记录 `go version` 与命令到 `go/BUILD.md`。
    - 新建 `go/docs/ADR-0001-yaml-dependency.md`：说明唯一第三方依赖 `gopkg.in/yaml.v3` 的引入理由（PyYAML `safe_dump` 逐字节兼容所需：块风格、`allow_unicode`、键序、引号策略；stdlib 无 YAML）、版本（`v3.0.1`）、许可（MIT/Apache-2.0 双许可，按 LICENSE 文件记录）、退出条件（若 P3 nekomo 自带 yaml 或手写最小 emitter 可替换）；并在 `go/README.md` 记录模块结构、构建命令、与 Python `net/` 的对应表（13 模块 → Go 包）。
    - 新建 `.github/workflows/ci.yml` 的 `go-net` job（**只新增 job，不改既有 `ci` job**）：`matrix.os: [ubuntu-latest, macos-latest, windows-latest]`、`matrix.goarch: [amd64, arm64]`（arm64 在 x86 runner 上做 `GOOS/GOARCH` 交叉编译产物存在性断言，测试只在原生架构跑）、步骤：`setup-go`（1.22+）→ `go vet ./...` → `go test ./... -count=1`（Windows 标 `continue-on-error: true`，对齐 A7 best-effort）→ 交叉编译 6 目标产物存在 → `go list -m all` 第三方 ≤ 3。
    - 新建 `tools/compare_net_goldens.sh`（或 `.py`）：双跑对比脚本——对 `go/internal/*/testdata` 全部 golden 跑 Go 测试并断言 0 差异；另对 3 组现场输入（`tests/test_net_genconfig.py` 的合成配置）分别跑 Python `genconfig.render_yaml` 与 `go run ./cmd/olmr-netctl genconfig` 并 `cmp`。
    - 生成 `.omo/evidence/go-net-port/`：`go-test.txt`（`go test ./... -count=1` 输出）、`build-matrix.txt`（6 目标 `CGO_ENABLED=0` 构建产物与 `file`/`go version -m` 输出）、`golden-diff.txt`（`tools/export_net_goldens.py --check` + `compare_net_goldens.sh` 输出）、`pytest-net.txt`（Python `tests/test_net_*.py` 回归）、`ci-job.txt`（CI yaml 摘要）、`README.md`（索引：命令 + 退出码 + 结论）。
    - 过渡策略文档：在 `go/README.md` 写「并存期约定」——Python `net/` 仍为生产权威（`gateway/netctl.py` 不变）；Go 以库 + CLI 形态存在；切换开关留给 P2.3/P4；回滚 = 删除 `go/` 目录与 CI job。
  - Acceptance:
    - `cd go && go test ./... -count=1 && go vet ./...` → 全绿
    - `cd go && for os in linux darwin windows; do for arch in amd64 arm64; do CGO_ENABLED=0 GOOS=$os GOARCH=$arch go build ./... || exit 1; done; done; echo "6 targets ok"` → 输出 `6 targets ok`
    - `cd go && bash scripts/build.sh && ls dist/*/olmr-netctl* | wc -l` → ≥ 6 个产物
    - `bash tools/compare_net_goldens.sh; echo $?` → `0`
    - `~/.venvs/neko-test/bin/python -m pytest tests/test_net_store.py tests/test_net_linkparser.py tests/test_net_genconfig.py tests/test_net_ctlclient.py tests/test_net_ipcheck.py tests/test_net_nodeguard.py tests/test_net_subscriptions.py tests/test_net_supervisor.py tests/test_net_process.py tests/test_net_preflight.py tests/test_net_log.py tests/test_net_deep.py tests/test_api_net.py tests/test_netctl.py tests/test_netctl_tail.py tests/test_linkparser_values.py -q` → 全绿
    - `grep -n "go-net\|setup-go\|GOOS" .github/workflows/ci.yml` → 命中新增 job
    - `ls .omo/evidence/go-net-port/ | wc -l` → ≥ 6 个文件
  - QA: 未执行 `systemctl`/`launchctl`/`schtasks`；未启动真实 mihomo（`go test` 用假二进制）；未改 `gateway/registry.json`、`net/`、`contracts/`；`go/dist/` 入 `.gitignore`（或提交前删除）；证据文件无密钥。
  - Commit: `feat(go/net): 六目标交叉编译 + CI 矩阵 + 双跑 CLI + 证据（P2.1 T5）`
  - Recommended task executor category: quick

## 5. Final verification wave

- [ ] F1. Plan compliance：5 个 todo 全 `[x]`；每 todo 有实现 commit + `.omo/evidence/go-net-port/` 证据文件；`git log --stat` 显示改动只落在 `go/`（`go.mod`、`go.sum`、`internal/*`、`cmd/olmr-netctl/*`、`scripts/*`、`docs/*`、`README.md`、`testdata/*`）、`tools/export_net_goldens.py`、`tools/compare_net_goldens.sh`、`.github/workflows/ci.yml`、`.omo/evidence/go-net-port/*`、`.omo/plans/go-net-port.md`；**不含 `net/`**、`gateway/`、`contracts/`、`config/`、`gateway/registry.json`。
- [ ] F2. 可复现全绿：`cd go && go vet ./... && go test ./... -count=1` 全绿；6 目标 `CGO_ENABLED=0 GOOS=… GOARCH=… go build ./...` 全过；`~/.venvs/neko-test/bin/python tools/export_net_goldens.py --check` 与 `bash tools/compare_net_goldens.sh` exit 0；Python 16 个 `tests/test_net*`/`tests/test_api_net.py`/`tests/test_linkparser_values.py` 全绿；`~/.venvs/neko-test/bin/python tools/route_inventory.py --check` 与 `tools/export_contract.py --check` exit 0；连续跑两次结果一致。
- [ ] F3. 安全/边界：`git diff --stat -- net/ gateway/ contracts/ config/ gateway/registry.json` 为空；`cd go && go list -m all` 第三方仅 `gopkg.in/yaml.v3`；`CGO_ENABLED=0` 产物 `ldd` 无动态库（linux 产物）；无遥测/远程构建；未启停任何服务；golden 与证据文件无真实凭证（`grep -riE 'password|token|secret' go/internal/*/testdata .omo/evidence/go-net-port/` 仅字段名/占位）。

## 6. 依赖矩阵

| Todo | Depends on | Blocks |
|---|---|---|
| 1（骨架+constants+store+golden 脚本） | — | 2, 3, 4, 5 |
| 2（linkparser） | 1 | 3（golden 语料）, 5 |
| 3（genconfig） | 1, 2 | 5 |
| 4（控制/运维模块） | 1, 2, 3 | 5 |
| 5（跨平台+CI+证据） | 1, 2, 3, 4 | F1–F3 |
| F1–F3 | 5 | — |

> 与其它子计划的依赖：P0.1 `contract-export`（已冻结 `contracts/routes.json` 14 条 `/api/net/*`、`contracts/schemas/net-status.schema.json`、`contracts/fixtures/`）为本计划提供契约锚点；P0.3 `platform-capabilities` 的进程平台分支（`net/process.py:205/220`）与 `deploy/` 模板语义被 T4 对齐；P2.3 `go-registry-api` 消费本计划的 `internal/{store,genconfig,ctlclient,nodeguard,subscriptions,supervisor,log}` 与 `cmd/olmr-netctl`；P2.2 `go-process-supervisor` 消费 `internal/process` 的平台抽象；P3 `nekomo` 消费 `genconfig` 生成的 mihomo yaml 契约。

## 7. 风险与回滚

- **风险 1：YAML 输出格式差异**（PyYAML `safe_dump` vs `gopkg.in/yaml.v3`）——缩进宽度、列表项 `- ` 风格、字符串引号策略（`yaml.v3` 会对 `"7890"`/含 `:` 的字符串加引号、对 `MATCH,GLOBAL` 等可能不加）、多行字符串、中文转义、布尔/`null` 写法都可能造成逐字节不等。缓解：T3 以「逐字节相等」为硬验收（`bytes.Equal` 对 `testdata/*.yaml`）；用有序结构（`yaml.Node`）固定 14 顶层键顺序；若 `yaml.v3` 无法精确复刻，允许在 `internal/genconfig` 内实现最小 YAML emitter（仅覆盖本配置面的 5 种节点形态）并记 ADR——这是**唯一**允许偏离「仅 yaml.v3」的出口，且须先实测记录差异样例。
- **风险 2：map 遍历顺序**（Go map 无序，Python dict 保插入序）——`proxies` 节点字段、`proxy-groups`、`proxy-providers`、`dns`、`listeners` 键序、`linkparser` 节点 dict 字段序、`state.json` 键序（Python `sort_keys=True` 恰好有序，Go `encoding/json` 对 map 也按键排序，但结构体字段序不同）。缓解：Go 侧配置面统一用**有序结构**（`yaml.Node` 或 slice-of-kv 包装）而非裸 map；`state.json` 用 `map[string]any` + `MarshalIndent`（键自动字典序，与 Python `sort_keys=True` 一致）；T2/T3 golden 覆盖键序敏感场景（多节点/多 binding/含中文键名）。
- **风险 3：IP 探测/HTTP 行为差异**（httpx vs stdlib `net/http`）——超时（10s）、重定向、TLS `insecure`、代理环境变量、错误文案（`连接被拒绝`/`超时`）、IPv4/IPv6 选择、`normalize_geoip` 字段缺失处理。缓解：`internal/ipcheck` 用 `http.Client{Timeout}` 显式配置并禁用环境代理（除非 Python 侧启用）；T4 用 `httptest.Server` 覆盖主/备端点、超时、坏 JSON、4xx/5xx；错误文案关键子串纳入断言。
- **风险 4：端口/平台差异**——`~/.config`、`~/.local/share` 在 macOS/Windows 路径不同（`os.UserHomeDir()` + `filepath.Join` 与 Python `Path.home()` 在 Linux 一致；Windows 下 `%USERPROFILE%`）；`signal`/进程组（Windows 无 `SIGTERM` 语义，`Process.Kill` 强制终止）；`/tmp` 路径；换行（`\n` 显式写入）。缓解：T4 的 `process` 平台分支用构建标签 `//go:build unix` / `//go:build windows` 拆文件并分别编译；T5 六目标交叉编译 + `go vet`；路径相关测试用 `t.TempDir()` 不写死绝对路径；Windows job `continue-on-error: true`（best-effort，对齐 A7）。
- **风险 5：`mihomo -t` 验证门不可用**——CI 无 mihomo 二进制，`validate_config` 的集成路径无法跑。缓解：T3 用假 `mihomo` 脚本（`#!/bin/sh` 按参数返回 0 / 输出含 `fake-ip` 并 exit 1）覆盖 fake-ip 成功/回退/失败三分支；真实 `mihomo -t` 仅在本机手动/证据脚本中跑（`which mihomo` 存在时），不存在则跳过并记录。
- **风险 6：Python 参考实现漂移**——迁移期间 `net/` 可能被并行会话修改，导致 golden 过期。缓解：`tools/export_net_goldens.py --check` 作为每次验收的硬门（golden 与现实现不一致即红）；T1 脚本 `--check` 纳入 CI 前先在本地跑通；本计划不改 `net/`，`git diff -- net/` 必须为空。
- **风险 7：范围膨胀**——`net/` 13 模块中 `subscriptions`/`nodeguard`/`supervisor`/`ipcheck` 含异步（asyncio/httpx）与外部调用（订阅 HTTP、geoip HTTP、mihomo REST）。缓解：Go 侧统一用同步 + `context.Context`（并发用 goroutine），把「异步编排」留给 P2.3 控制面；T4 只保证单模块语义等价与可测，不引入后台守护循环（`supervisor.SelfhealLoop` 以回调注入形式提供，不在测试中起长期 goroutine）。
- **回滚**：全部改动为**纯新增**（`go/` 整个目录、`tools/export_net_goldens.py`、`tools/compare_net_goldens.sh`、`.github/workflows/ci.yml` 新增 job、`.omo/evidence/go-net-port/*`）——`rm -rf go/` + `git revert` 对应 commit 即可回到 `fa9365e` 行为；无数据迁移、无服务安装、不改任何既有 Python 文件与契约资产、不触碰 `gateway/registry.json`；生产仍由 Python `net/` + `gateway/netctl.py` 提供服务（不切流）。
