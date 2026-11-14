# nekorouter-merge - Work Plan

## TL;DR (For humans)

**Who this is for and what changes for them:** 你每天通过一个本机地址调所有模型。合并后这个地址不仅能调模型，还能看到代理节点活着多少、你现在从哪个国家/哪条线路出去，并且节点挂了会自动换、mihomo 崩了会自动重建——不需要再记第二个端口或手改 YAML。

**What you'll get:** 一套由本仓代码完整表达的「模型路由 + 网络层」：节点列表与存活计数、出口 IP、一键换节点、订阅热刷、自愈守护，以及把 opencode 的模型目录固化成我们自己的元数据（上下文长度等不再靠猜）。

**Why this approach:** 只吸收网络层、不搬第二个网关——因为能力重叠会让配置双份漂移；模型元数据以本机 opencode 目录为事实源——因为它已有 9128 条真实记录且带跨提供商同模型标识，比手工维护可靠。

**What it will NOT do:** 不会保留 NekoRouter 的 8317 网关与三套 TUI；不会改现在能用的模型调用行为；不会实现多帐号/模型编组/裸提供商暴露（这些已登记为后续计划，本计划只预留 schema）。

**Effort:** XL
**Risk:** Medium - 涉及生产网关进程与代理端口的生命周期移交，须保证网络层失效时模型调用仍可用
**Decisions to sanity-check:** 取消 `socks-port`（解决 7891 端口冲突）· 网关托管 mihomo 后停用现有 unit（保留回滚）· modelsync 只增改不删

Your next move: 审阅本计划后，用 `$ulw-execute` 在独立 worker 会话启动；本会话不实现。完整执行细节如下。

---

> TL;DR (machine): XL / Medium — 20 todos across 7 waves (0–6): absorb NekoRouter net layer into NekoOLMR/net, gateway-owned mihomo lifecycle, /api/net/*, WebUI net page, modelsync from opencode catalog, then drift/usage/translate and full zero-regression proof.

## Scope
### Affected user and ideal state

**Affected user:** 用户本人（每日经 8100 调模型）、opencode（`provider.neko-olmr` 程序消费方）、本机 systemd（运维面）、未来接手的 agent/程序员（需从仓内代码复现整条网络链路）。

| Row | Statement | Reason |
| --- | --- | --- |
| IS-1 | 只有 8100 一个入口，同时承载全部方言与网络运维 API | 用户不必记第二个端口，也不会有两套配置 |
| IS-2 | mihomo 配置生成/启停/自愈/订阅刷新全部由仓内代码与 `deploy/systemd/` 表达 | 仓外脚本换机即失传 |
| IS-3 | 每节点延迟/存活/预算/出口 IP 可查，UI 显示真实计数 | 「代理开着但全死」是当前最大盲区 |
| IS-4 | mihomo 崩溃或节点全失效时自动重建并重启，网关不返回 HTTP 000 挂死 | 现失败模式是客户端静默等待 |
| IS-5 | 默认全局 mixed-port，可按后端指定独立出口节点 | 不同上游最优出口不同 |
| IS-6 | 订阅热刷不打断在途请求 | 手改 YAML 重启会断流 |
| IS-7 | 现有 18 端点、24 模型、T1、404 黑名单、session 亲和、四页零回归 | opencode 是每日依赖 |
| IS-8 | net 层携带 pytest 迁入并跑绿 | 无测试的移植等于重写风险 |
| IS-9 | 模型上下文/能力元数据以 opencode 模型库为事实源固化进 registry | 现有 `ctx` 值与实际不符 |
| IS-10 | README/AGENTS 标明能力溯源与 NekoRouter 私有仓地址 | 已发生「以为迁移丢了能力」的误判 |
| GAP-1 | net 层代码完全不在本仓 | IS-2 |
| GAP-2 | mihomo unit 与刷新脚本在 `~/.local/share/nekorouter/`（仓外） | IS-2 |
| GAP-3 | 无持续节点健康探测（仅一次性 TCP 探测） | IS-3 |
| GAP-4 | 无出口 IP 视图 | IS-3 |
| GAP-5 | 无 supervisor 自愈（仅 systemd Restart） | IS-4 |
| GAP-6 | 只有全局 `proxy`，无法按后端选节点 | IS-5 |
| GAP-7 | 无订阅热刷 API | IS-6 |
| GAP-8 | WebUI 无网络页 | IS-3, IS-6 |
| GAP-9 | 无 net 层测试基线 | IS-8 |
| GAP-10 | registry 的 `ctx` 与真实不符 | IS-9 |
| GAP-11 | 文档/记忆未标能力溯源 | IS-10 |

### Must have
- `NekoOLMR/net/` 含：`linkparser`、`log`、`constants`、`ctlclient`、`genconfig`、`process`、`ipcheck`、`nodeguard`、`subscriptions`、`supervisor`。
- 网关托管 mihomo：启动、停止、热载、崩溃重建；网络层不可用时模型调用链路不受影响。
- `/api/net/{status,nodes,switch,refresh,ip}` 五个端点。
- WebUI 第五页「网络」，含存活计数、节点表、出口 IP、切换、刷新。
- `tools/modelsync.py` 以 `~/.cache/opencode/models.json` 为源 enrich `gateway/registry.json`。
- net 层 pytest 迁入并全绿；新增端点测试。
- 生产回归证明：改造前后 18 端点行为一致。

### Must NOT have (guardrails, anti-slop, scope boundaries)
- 不得迁入 `~/Projects/nekorouter/src/nekorouter/gateway/*`（app/forward/attach/translate 等），不得保留 8317 监听。
- 不得迁入 TUI 三套（`tui/go`、`tui/rust`、`src/nekorouter/tui/`）。
- 不得迁入 `etc/service/{launchd,initd,termux,windows}`。
- 不得迁入 `bin/get-mihomo.sh`、`bin/mihomo.lock` 或任何 mihomo 二进制。
- 不得改变现有 18 个端点的响应契约、T1 选档、404 黑名单、session 亲和、WebUI 四页的既有行为。
- 不得引入 npm / 打包链；WebUI 仍为 `webui/{index.html,app.css,app.js}` 三文件。
- 不得实现多帐号、模型编组、裸提供商暴露（仅预留 schema）。
- 不得在仓内写入订阅 URL 的 token、节点头、API key。
- 不得让网络层成为 LLM 转发的硬依赖（mihomo 不可用 ≠ 网关不可用）。
- 不得删除或重命名 `gateway/registry.json` 中现有任何模型。

## Verification strategy
> Zero human intervention - all verification is agent-executed.
- Test decision: tests-after for ported modules (tests travel with code, assertions unchanged except import paths/temp dirs); TDD for new gateway endpoints (failing test first).
- Framework: `pytest` in `~/.venvs/oxr/bin/python`; JS syntax via `bun -e 'new Function(...)'`; HTTP via `curl`; visual via headless `chromium --headless=new` + `magick` crop + `look_at`.
- Evidence: `.omo/evidence/nekorouter-merge/task-<N>-nekorouter-merge.<ext>` (outside ulw-loop).

## Execution strategy
### Parallel execution waves
- **Wave 0** (1 todo): baseline capture before any change.
- **Wave 1** (5 todos): net foundations — 2,3,4,5,6.
- **Wave 2** (4 todos，intra-wave 顺序 7→8→9→10): nodeguard + orchestration + endpoints + config/unit.
- **Wave 3** (1 todo): WebUI net page.
- **Wave 4** (4 todos): P2 — subscriptions, supervisor, modelsync, schema reservation.
- **Wave 5** (3 todos): P3 — drift, usage, translate.
- **Wave 6** (2 todos): docs + regression compare.
- **Final wave**: F1–F5 in parallel.

### Dependency matrix
> 调度唯一事实源 = 各 todo 的 `Parallelization:` 行；下表为其生成视图（若不一致，以 per-todo 行为准并须更正本表）。intra-wave 执行顺序：被阻者在阻塞者之后（Wave 1：2,3 → 4,5,6；Wave 2：7 → 8 → 9 → 10；Wave 4：12,13 → 14,15）。

| Todo | Depends on | Blocks |
| --- | --- | --- |
| 1 | — | 20 |
| 2 | — | 7,8,12 |
| 3 | — | 4,7,8 |
| 4 | 3 | 8,13 |
| 5 | 3 | 8 |
| 6 | 3 | 8 |
| 7 | 2,3,5,6 | 8 |
| 8 | 7 | 9,11 |
| 9 | 8 | 11,16,17 |
| 10 | 7,9 | 11 |
| 11 | 8 | 20 |
| 12 | 2,4 | 20 |
| 13 | 2,4 | 20 |
| 14 | 4,13 | 20 |
| 15 | 4,13 | 20 |
| 16 | 8 | 20 |
| 17 | 8 | 20 |
| 18 | 8 | 20 |
| 19 | 2–18 | 20 |
| 20 | 1,11–18 | — |

## Todos
> Implementation + Test = ONE todo. Never separate.
<!-- APPEND TASK BATCHES BELOW THIS LINE WITH edit/apply_patch - never rewrite the headers above. -->

- [x] 1. 基线快照：在任何改动前固化生产 8100 的 18 端点响应与 UI 四页截图
  Recommended task executor category: unspecified-low
  What to do / Must NOT do: 新建 `tools/baseline.py`（stdlib only），对 `http://127.0.0.1:8100` 依次请求并记录 `{path, method, status, elapsed_ms, body_sha256, body_head_200}`：`/`、`/health`、`/v1/models`、`/v1beta/models`、`/api/ps`、`/api/tags`、`/api/show`、`/api/ui/overview`、`/api/ui/metrics`、`/ui`、`/ui/assets/app.css`、`/ui/assets/app.js`；另用 `chromium --headless=new` 抓 `/ui`（1440x1000 dark）、`/ui?theme=light`、`390x844` 三张图存 `.omo/evidence/nekorouter-merge/baseline/`。输出 `.omo/evidence/nekorouter-merge/baseline.json`，其中另记三个键：`baseline_commit`（`git rev-parse HEAD`）；`state_probes`：从 `GET /api/ui/overview` 响应的 `sessions`/`blacklist` 数组提取并归一化为集合 `sorted[(sid,backend)]` / `sorted[(model,backend)]`；`routing_fingerprints`：对 `gateway/gateway.py` 中 `record_model_404`、`_model_404_blacklisted`、`pick_online_backend`、`session_affinity_get`、`session_affinity_set` 五个函数用 `ast.get_source_segment` 提取源码并各记 `sha256`（404 黑名单与会话亲和逻辑的指纹）。**只读**：不得调用任何 `POST` 动作端点，不得重启服务。
  Closes: IS-7（提供比较基准）
  Parallelization: Wave 0 | Blocked by: — | Blocks: 20
  References: `gateway/gateway.py` 端点清单（`/`、`/ui`、`/api/ui/{overview,metrics,action}`、`/health`、`/v1/*`、`/v1beta/models*`、`/api/{chat,generate,ps,show,tags}`）；现有截图流程见 `/tmp/uishot/` 用法：`chromium --headless=new --disable-gpu --no-sandbox --hide-scrollbars --user-data-dir=<tmp> --window-size=W,H --screenshot=<out> --virtual-time-budget=7000 <url>`
  Acceptance criteria: `~/.venvs/oxr/bin/python tools/baseline.py --out .omo/evidence/nekorouter-merge/baseline.json` 退出码 0；JSON 中 12 条记录均成功捕获 status：除 `/api/show`、`/api/ps` 外 10 条必须 200，`/api/show`、`/api/ps` 允许 405/400（如实记录）；`state_probes` 两集合与 `routing_fingerprints` 5 个键均非空；3 张 PNG 均 > 20KB。
  QA scenarios: happy = 上述命令 + `python -c "import json;d=json.load(open('.omo/evidence/nekorouter-merge/baseline.json'));print(len(d))"` 输出 ≥12；failure = 临时把 `--base http://127.0.0.1:8199`（无服务）跑一次，断言脚本以非 0 退出且 JSON 不写入半成品。Evidence `.omo/evidence/nekorouter-merge/task-1-nekorouter-merge.json`
  Commit: Y | chore(tools): 基线快照脚本与生产 18 端点/四页基准

- [x] 2. `net/` 包骨架 + `linkparser.py` + `log.py` 迁入并跑通原测试
  Recommended task executor category: deep-low
  What to do / Must NOT do: 新建 `/home/miao/Projects/NekoOLMR/net/__init__.py`（导出 `parse_subscription` 等公开名）、`net/linkparser.py`、`net/log.py`、`net/store.py`；把 `~/Projects/nekorouter/src/nekorouter/linkparser.py`、`log.py`、`store.py` 原样迁入，**只**改包内相对导入（`from .log` / `from . import store` / `from net.log`）与 `__all__`；新增 `pytest.ini`（`[pytest]` / `testpaths = tests` / `pythonpath = .`）。测试迁入 `tests/test_net_linkparser.py`、`tests/test_net_log.py`、`tests/test_net_store.py`，仅允许改 import 路径与临时目录 fixture，**不得削弱任何断言**。不得改解析逻辑、不得删协议支持、不得引入新依赖。〔orchestrator 补入 store.py：log/genconfig/process/ipcheck/subscriptions 均 `from . import store`，为地基依赖，Must-have 原漏列〕
  Closes: GAP-1, GAP-9
  Parallelization: Wave 1 | Blocked by: — | Blocks: 7,8,12
  References: `~/Projects/nekorouter/src/nekorouter/linkparser.py`（660 行，7 协议解析 + 去重）、`~/Projects/nekorouter/src/nekorouter/log.py`（282 行，stdlib logging + 脱敏 + 轮转）、`~/Projects/nekorouter/tests/test_linkparser.py`、`~/Projects/nekorouter/tests/test_log.py`
  Acceptance criteria: `~/.venvs/oxr/bin/python -m pytest tests/test_net_linkparser.py tests/test_net_log.py tests/test_net_store.py -q` → `0 failed`，通过数 ≥ 170；`~/.venvs/oxr/bin/python -c "from net.linkparser import *; from net.log import *; from net.store import *; print('ok')"` 输出 `ok`；`net/` 三模块 import 期无副作用（不建目录/不写文件/不起进程）。
  QA scenarios: happy = 上述 pytest；failure = 故意把某断言改为 `assert False` 跑一次确认红，再还原（证明测试有牙）。Evidence `.omo/evidence/nekorouter-merge/task-2-nekorouter-merge.txt`
  Commit: Y | feat(net): 迁入 linkparser 7 协议解析 + log 脱敏轮转（含原测试）

- [x] 3. `net/ctlclient.py` + `net/constants.py` 迁入（mihomo external-controller 客户端）
  Recommended task executor category: deep-low
  What to do / Must NOT do: 迁入 `~/Projects/nekorouter/src/nekorouter/net/ctlclient.py`（105 行，stdlib urllib）为 `net/ctlclient.py`；新建 `net/constants.py` 集中默认值：`MIXED_PORT=7890`、`EC_URL="http://127.0.0.1:9090"`、`LISTENER_BASE_PORT=7891`、`STATE_DIR=Path.home()/".local/share/neko-olmr/net"`、`MIHOMO_BIN=os.environ.get("NEKO_MIHOMO_BIN","/usr/bin/mihomo")`。不得改为 httpx/aiohttp；不得删除 `_network_error`/`_format_error` 的中文可读错误。
  Closes: GAP-1
  Parallelization: Wave 1 | Blocked by: — | Blocks: 4,7,8
  References: `~/Projects/nekorouter/src/nekorouter/net/ctlclient.py:33-104`（`__init__/_headers/_request/get/put/get_proxies/get_proxy/put_proxy/get_connections`）
  Acceptance criteria: 新增 `tests/test_net_ctlclient.py`，用 stdlib `http.server.ThreadingHTTPServer` 起临时端口，断言：`put_proxy("G","n1")` 实际发出 `PUT /proxies/G` 且 body `{"name":"n1"}`；带 secret 时 `Authorization: Bearer <secret>` 存在；EC 返回 401 时抛出异常且消息含 `401`。`pytest tests/test_net_ctlclient.py -q` → 0 failed。
  QA scenarios: happy = 上述测试；failure = 把临时服务器关掉后调用 `get_proxies()`，断言抛出的错误消息含 `连接失败` 或 `URLError` 字样（不吞异常）。Evidence `.omo/evidence/nekorouter-merge/task-3-nekorouter-merge.txt`
  Commit: Y | feat(net): 迁入 mihomo EC 客户端与集中常量

- [x] 4. `net/genconfig.py` 迁入 + 端口安全断言（取消 socks-port，消除 7891 冲突）
  Recommended task executor category: deep-low
  What to do / Must NOT do: 迁入 `genconfig.py`（303 行）为 `net/genconfig.py`，保留 `_atomic_write`/`generate_config`/`render_yaml`/`write_config`/`validate_config`/`_assign_listener_ports` 全部语义；**另迁 `preflight.py`（195 行）为 `net/preflight.py`**（orchestrator 补入：genconfig:38 与 process:28 均 `from nekorouter.preflight import find_mihomo_binary, missing_mihomo_hint`；preflight 自身只依赖已迁的 store + stdlib，测试 `tests/test_preflight.py` 一并迁入）；补一条显式断言：生成结果**不含** `socks-port` 键，且 `listeners[*].port` 唯一、均 ≠ `mixed-port`、每个 listener 带 `bind-address: 127.0.0.1`。不得改 `LISTENER_BASE_PORT`（保持 7891）；不得允许 listener 绑 `0.0.0.0`。
  Closes: GAP-1, GAP-2
  Parallelization: Wave 1 | Blocked by: 3 | Blocks: 8,13
  References: `~/Projects/nekorouter/src/nekorouter/net/genconfig.py:62`（`LISTENER_BASE_PORT=7891`）、`:126-151`（`_assign_listener_ports` 校验）、`:152-235`（`generate_config`：`"mixed-port": MIXED_PORT` 在 :216、`"listeners"` 在 :233）、`:236-265`（`render_yaml/write_config`）、`:266+`（`validate_config`）
  Acceptance criteria: `pytest tests/test_net_genconfig.py tests/test_net_preflight.py -q` → 0 failed；追加断言测试：`cfg=generate_config(demo_config, demo_state)` 后 `"socks-port" not in cfg`、`len({l["port"] for l in cfg["listeners"]})==len(cfg["listeners"])`、`all(l["bind-address"]=="127.0.0.1" for l in cfg["listeners"])`。
  QA scenarios: happy = 上述 pytest；failure = 构造两个 binding 指派同一端口，断言抛 `ValueError` 且消息含 `重复`。Evidence `.omo/evidence/nekorouter-merge/task-4-nekorouter-merge.txt`
  Commit: Y | feat(net): 迁入 mihomo 配置生成并固化监听端口安全断言

- [x] 5. `net/process.py` 迁入（mihomo 进程生命周期与日志）
  Recommended task executor category: deep-low
  What to do / Must NOT do: 迁入 `process.py`（242 行）为 `net/process.py`，保留 `ProcessHandle`/`start_mihomo`/`stop_mihomo`/`_MihomoLogWriter`；运行时目录改为 `net.constants.STATE_DIR`（`~/.local/share/neko-olmr/net/{mihomo,logs,run}`），二进制取 `MIHOMO_BIN`；保留 SIGTERM→等待→SIGKILL 的优雅停止顺序。不得写 systemd unit；不得以 root 运行；不得把二进制或配置写入仓内。
  Closes: GAP-2
  Parallelization: Wave 1 | Blocked by: 3 | Blocks: 8
  References: `~/Projects/nekorouter/src/nekorouter/net/process.py`（`ProcessError`/`ProcessHandle`/`start_mihomo`/`stop_mihomo`）、`net/constants.py`（本计划 todo 3）
  Acceptance criteria: `pytest tests/test_net_process.py -q` → 0 failed（测试用 `-t` 校验路径，不真起进程占端口）：`/usr/bin/mihomo -t -f <generated.yaml>` 退出码 0；`start_mihomo` 在 `MIHOMO_BIN=/bin/false` 时抛 `ProcessError` 且 1s 内返回（不挂死）。
  QA scenarios: happy = 上述两条；failure = 指向不存在的配置路径，断言抛 `ProcessError` 且消息含路径。Evidence `.omo/evidence/nekorouter-merge/task-5-nekorouter-merge.txt`
  Commit: Y | feat(net): 迁入 mihomo 进程生命周期管理（本仓状态目录）

- [x] 6. `net/ipcheck.py` 迁入（出口 IP 与地理信息）
  Recommended task executor category: deep-low
  What to do / Must NOT do: 迁入 `ipcheck.py`（280 行）为 `net/ipcheck.py`，保留 `check_ip`/`IpChecker`/`normalize_geoip`/`_redact_ip`；默认回显 URL 保持 `IPSB_URL`，允许 `net.json` 覆盖；保留缓存与失败返回 `{"error": ...}` 不抛的契约。不得在日志中输出完整 IP（除非 `privacy.full_ip=true`）。**〔orchestrator 补：传输层 aiohttp→httpx 1:1 替换〕** `~/.venvs/oxr`（网关运行时）无 aiohttp 且「不得引入新依赖」，而 httpx 0.28.1 双解释器齐备且已是网关既有依赖：`aiohttp.ClientSession(proxy=None, trust_env=False, cookie_jar=DummyCookieJar(), timeout=ClientTimeout(total=X))` → `httpx.AsyncClient(proxy=None, cookies=None, timeout=httpx.Timeout(X))`；`aiohttp.ClientError` → `httpx.HTTPError`。除此映射外不得改任何行为/解析/脱敏/缓存语义；原 test_ipcheck.py 中 3 处 aiohttp 引用同步换。
  Closes: GAP-4
  Parallelization: Wave 1 | Blocked by: 3 | Blocks: 8
  References: `~/Projects/nekorouter/src/nekorouter/net/ipcheck.py:113`（`check_ip`）、`:170-224`（`IpChecker.__init__/check_binding`）
  Acceptance criteria: `pytest tests/test_net_ipcheck.py -q` → 0 failed；新增测试用 stub session 返回固定 JSON，断言 `check_ip` 解析出 `ip/country` 且 `_redact_ip("1.2.3.4")` 结果不等于原文。
  QA scenarios: happy = 上述 pytest；failure = stub 返回 500/超时，断言函数返回 `{"error": ...}` 而不是抛出。Evidence `.omo/evidence/nekorouter-merge/task-6-nekorouter-merge.txt`
  Commit: Y | feat(net): 迁入出口 IP 检测与脱敏

- [x] 7. `net/nodeguard.py` 迁入（节点备援池、`pool:auto` 单飞、预算）
  Recommended task executor category: deep-low
  What to do / Must NOT do: 迁入 `nodeguard.py`（378 行）为 `net/nodeguard.py`，保留 `ProbeResult`/`NodeHealth`/`PoolUnavailable`/`NodeGuard`；预算与 `free_tier_rotate_ttl` 从 `config/net.json` 的 `health` 段读取，缺省沿用原代码默认；保留「先测再用」「单飞解析」语义。不得引入后台线程常驻探活（那属于 todo 13 的 supervisor）。
  Closes: GAP-3
  Parallelization: Wave 2 | Blocked by: 2,3,5,6 | Blocks: 8
  References: `~/Projects/nekorouter/src/nekorouter/net/nodeguard.py:124-221`（`NodeGuard.__init__`、`budget_exhausted_until`）、`~/Projects/nekorouter/tests/test_nodeguard.py`
  Acceptance criteria: `pytest tests/test_net_nodeguard.py -q` → 0 failed；通过数 ≥ 原测试数；新增断言：`budget_exhausted_until()` 返回 `{节点: epoch}` 且值 > 当前 `time.time()`。
  QA scenarios: happy = 上述 pytest；failure = 所有候选节点都不可达时断言抛 `PoolUnavailable`（不是返回 None）。Evidence `.omo/evidence/nekorouter-merge/task-7-nekorouter-merge.txt`
  Commit: Y | feat(net): 迁入节点守护与 pool:auto 解析

- [x] 8. `gateway/netctl.py` 编排层 + 网关 lifespan 接线（网络层失效不影响模型转发）
  Recommended task executor category: deep-low
  What to do / Must NOT do: 新建 `gateway/netctl.py`，实现 `class NetLayer`：`available`、`ensure_running()`、`shutdown()`、`status()`、`nodes()`、`switch(group, node)`、`refresh(source=None)`、`egress_ip()`、`reload_config()`；在 `gateway/gateway.py` 现有 `@asynccontextmanager` lifespan 的 startup 里 `await netlayer.ensure_running()`（包在 `try/except` 中，失败只记 warning 并把 `available=False`），shutdown 里 `netlayer.shutdown()`。**硬约束**：`NEKO_NET_DISABLED=1` 时完全跳过；任何 `netctl` 异常都不得让 `/v1/*` 失败。不得在 import 期起进程；不得阻塞 startup 超过 8s（用 `asyncio.wait_for`）。
  Closes: GAP-2, GAP-5(部分)
  Parallelization: Wave 2 | Blocked by: 7 | Blocks: 9,11
  References: `gateway/gateway.py`（lifespan 定义处、`WEBUI_DIR`/`app.mount` 附近约 :1500-1580）、`net/{process,genconfig,ctlclient,ipcheck,nodeguard}.py`
  Acceptance criteria: `NEKO_NET_DISABLED=1 ~/.venvs/oxr/bin/python -c "import gateway.gateway"` 成功；`curl -s -o /dev/null -w '%{http_code}' -X POST localhost:8100/v1/chat/completions -H 'Content-Type: application/json' -d '{"model":"bonsai-2b","messages":[{"role":"user","content":"ok"}],"max_tokens":4}'` 在 mihomo 停止后仍返回 200（证明无硬依赖）。
  QA scenarios: happy = 上述 200；failure = `NEKO_MIHOMO_BIN=/bin/false` 启动实例，断言 `/api/net/status` 返回 `available:false` 且 `/v1/models` 仍 200。Evidence `.omo/evidence/nekorouter-merge/task-8-nekorouter-merge.txt`
  Commit: Y | feat(gateway): 网络层编排与 lifespan 接线（可降级）

- [x] 9. `/api/net/*` 五个端点（先写失败测试）
  Recommended task executor category: deep-low
  What to do / Must NOT do: 在 `gateway/gateway.py` 新增：`GET /api/net/status` → `{available,running,pid,mixed_port,ec_url,nodes:{total,alive,selected},egress:{ip,country,ms},updated_at}`；`GET /api/net/nodes` → `[{name,type,alive,delay_ms,selected,group,budget_until}]`；`POST /api/net/switch` body `{group?,node}`；`POST /api/net/refresh` body `{source?}` → `{ok,total,alive,config_path,reload}`；`POST /api/net/ip` → `{ip,country,ms}`。`available=false` 时：`GET` 类端点（status/nodes）返回 **200** 且 body 含 `available:false`（状态可观测）；`POST` 类端点（switch/refresh/ip）返回 **503** 且 body 含可操作中文提示。不得复用 `/api/ui/action`；不得在这五个端点里做写 registry 的操作。
  Closes: GAP-3, GAP-4, GAP-7(部分)
  Parallelization: Wave 2 | Blocked by: 8 | Blocks: 11,16,17
  References: `gateway/gateway.py`（现有端点风格、`ui_action` 的 RuntimeError→503 处理器）、`gateway/netctl.py`
  Acceptance criteria: `pytest tests/test_api_net.py -q` → 0 failed（用 `fastapi.testclient.TestClient`，注入 fake NetLayer）；5 个端点 happy 路径 schema 断言；`available=false` 时：`GET /api/net/status`、`GET /api/net/nodes` 返回 **200**（body 带 `available:false`，状态可观测），`POST /api/net/switch`、`POST /api/net/refresh`、`POST /api/net/ip` 返回 **503** 且 body 含可操作中文提示。
  QA scenarios: happy = `curl -s localhost:8100/api/net/status | jq -e '.nodes.total>=0'`；failure = 停掉 mihomo 后 `curl -s -o /dev/null -w '%{http_code}' localhost:8100/api/net/status` → 期望 200 且 `available:false`（状态可查），而 `POST /api/net/switch` → 503。Evidence `.omo/evidence/nekorouter-merge/task-9-nekorouter-merge.txt`
  Commit: Y | feat(gateway): /api/net 五个网络运维端点

- [x] 10. `config/net.json` + unit 降级为 fallback + `docs/NET-LAYER.md`
  Recommended task executor category: unspecified-low
  What to do / Must NOT do: 新增 `config/net.json`：`{enabled, mihomo_bin, mixed_port:7890, socks_port:null, ec_url, state_dir, subscription_sources:[{id,kind:"file"|"url",path|url,priority}], probe:{threads,timeout_ms}, health:{budget_ttl_s}, refresh:{interval_s}, privacy:{full_ip:false}}`，默认源指向 FlClash profile 路径与 `http://132.226.169.119/clash.yaml`（priority 1/2）。迁入 unit 为 `deploy/systemd/nekorouter-mihomo.service` 并加 `ConditionPathExists=!%h/.local/share/neko-olmr/net/.gateway-owned`，网关接管时写该哨兵文件；写 `docs/NET-LAYER.md` 说明接管/回滚（删哨兵 + `systemctl --user start nekorouter-mihomo`）。不得把订阅 URL 里的 token 写进仓；不得删除现有 `deploy/systemd/llm-gateway.service`。
  Closes: GAP-2
  Parallelization: Wave 2 | Blocked by: 7,9 | Blocks: 11
  References: `~/.config/systemd/user/nekorouter-mihomo.service`（`Restart=on-failure`/`RestartSec=3`/`LimitNOFILE=65535`）、`~/.local/share/nekorouter/mihomo/config.yaml:1,5,1261`（`socks-port:7891` 将被弃用）
  Acceptance criteria: `~/.venvs/oxr/bin/python -c "import json;json.load(open('config/net.json'))"` 成功；`systemd-analyze verify deploy/systemd/nekorouter-mihomo.service` 无 error；`docs/NET-LAYER.md` 含「接管」「回滚」「端口表（7890/7891+/9090）」三节。
  QA scenarios: happy = 上述三条；failure = 临时创建哨兵文件后 `systemctl --user start nekorouter-mihomo` 应被 Condition 跳过（`systemctl --user show -p ActiveState` 非 active），随后删除哨兵还原。Evidence `.omo/evidence/nekorouter-merge/task-10-nekorouter-merge.txt`
  Commit: Y | chore(net): net.json 配置 + mihomo unit 降级为 fallback + 运维文档

- [x] 11. WebUI 第五页「网络」（存活计数 / 节点表 / 出口 IP / 切换 / 刷新）
  Recommended task executor category: visual-engineering
  What to do / Must NOT do: `webui/index.html` 增 `page-net` 与导航项（`data-nav="net"`，图标用现有 stroke 风格 SVG），`webui/app.css` 增网络页样式（复用 Prism token，**不引入新色值**），`webui/app.js` 增 `renderNet()` + `netAct()`；页面含四张统计卡（存活节点 `alive/total`、出口 IP+国家、mixed-port/EC 状态、当前选中节点）、节点表（名称/类型/延迟/存活/预算/操作）、三个动作按钮（刷新订阅 / 检测出口 IP / 切换选中节点）。键盘 `5` 切页；切页接入 `webui/app.js` 现有 hash 路由（`location.hash` 初始页 L635/652、`history.replaceState` L100），不新增路由机制（截图经 `/ui#net` 直达）。移动端底栏现有 5 项 → 增为 6 项后必须重新验证不溢出（历史缺陷：`nav{width:100%}` 把末项挤出视口）。不得改其它四页结构；不得引入图表库。
  Closes: GAP-8
  Parallelization: Wave 3 | Blocked by: 8 | Blocks: 20
  References: `webui/index.html`（`.rail` 导航、`section.page` 结构、`#online-grid` 卡片范式）、`webui/app.css`（Prism token、`.online`/`.probe` 卡片、`@media (max-width:600px)` 块内 `.rail nav{flex:1 1 auto;width:auto;min-width:0}`）、`webui/app.js`（`renderOnline`/`renderProbes`/`act`/`jsonFetch`）
  Acceptance criteria: `curl -s localhost:8100/api/net/status` 有数据时，`chromium --headless=new ... --window-size=1440,1200 --screenshot` 截图 URL 固定为 `http://127.0.0.1:8100/ui#net`（hash 路由已由 `webui/app.js:635/652` 支持；dark 为默认、`?theme=light` 为浅色）；三种视口（1440x1200 dark、light、390x844）截图 `look_at` 均无裁切/重叠/空洞；`bun -e 'new Function(require("fs").readFileSync("webui/app.js","utf8"))'` 无异常。
  QA scenarios: happy = 三视口截图 + `look_at` 全 OK；failure = 把 `/api/net/nodes` 人为返回 503（`NEKO_NET_DISABLED=1`），断言页面显示错误态文案且不白屏。Evidence `.omo/evidence/nekorouter-merge/task-11-nekorouter-merge.png`
  Commit: Y | feat(webui): 网络页（节点/出口 IP/切换/刷新）+ 移动端 6 项导航适配

- [x] 12. `net/subscriptions.py` 迁入 + 定时热刷（不打断在途请求）
  Recommended task executor category: deep-low
  What to do / Must NOT do: 迁入 `subscriptions.py`（276 行）；在 lifespan 内注册 `asyncio` 定时任务（interval 取 `config/net.json` 的 `refresh.interval_s`，默认 1800s）；热刷流程：多源按 priority 取最新 → `linkparser` 解析 → `genconfig.write_config` 到临时文件 → `mihomo -t` 校验 → `ctlclient.put("/configs?force=true", {"path": tmp})` → 成功则替换正式文件；失败回退 `process.stop/start`。每次刷新追加 `.omo/evidence/nekorouter-merge/refresh-history.jsonl`（`{ts,source,total,alive,reload,error}`）。不得在刷新期间持有 httpx 客户端；不得阻塞事件循环（用 `asyncio.to_thread` 包同步 IO）。
  Closes: GAP-7
  Parallelization: Wave 4 | Blocked by: 2,4 | Blocks: 20
  References: `~/Projects/nekorouter/src/nekorouter/net/subscriptions.py`（276 行：`classify_subscription`/`node_key`/`node_fingerprint`/`build_snapshot`/`diff_snapshots`/`record_history`/`recommended_interval_se*`）、`~/Projects/nekorouter/tests/test_subscriptions.py`
  Acceptance criteria: `pytest tests/test_net_subscriptions.py -q` → 0 failed；`POST /api/net/refresh` 期间并发跑 20 次 `POST /v1/chat/completions`（`bonsai-2b`，max_tokens 4），失败数 = 0；`refresh-history.jsonl` 新增 1 行且 `total>0`。
  QA scenarios: happy = 上述并发测试；failure = 把订阅源指向不存在的文件，断言端点返回 503 且 history 记录 `error`，mihomo 仍在运行（旧配置未被破坏）。Evidence `.omo/evidence/nekorouter-merge/task-12-nekorouter-merge.jsonl`
  Commit: Y | feat(net): 订阅快照/热刷 + 定时刷新任务

- [x] 13. `net/supervisor.py` 迁入 + 自愈（崩溃重建、全节点失效重建配置）
  Recommended task executor category: deep-low
  What to do / Must NOT do: 迁入 `supervisor.py`（90 行）并扩展：每 30s 检查 `ProcessHandle.poll()`；进程死 → `start_mihomo` 重建；连续 3 次探活无存活节点 → 强制 `refresh()` 一次；每次动作记 warning 日志与 METRICS（复用现有 `_record_call` 之外的新计数键 `net_restarts`）。不得与 systemd unit 同时管理（哨兵文件存在时 unit 不启）；不得无限快速重启（指数退避 3/6/12/30s 封顶）。
  Closes: GAP-5
  Parallelization: Wave 4 | Blocked by: 2,4 | Blocks: 20
  References: `~/Projects/nekorouter/src/nekorouter/net/supervisor.py`（90 行）、`~/Projects/nekorouter/tests/test_supervisor.py`、`net/process.py`
  Acceptance criteria: `pytest tests/test_net_supervisor.py -q` → 0 failed；集成测试：`kill -9` mihomo 子进程后 ≤ 10s 自动恢复（`/api/net/status.running == true`），`net_restarts >= 1`。
  QA scenarios: happy = 上述 kill 恢复；failure = 让重建持续失败（`MIHOMO_BIN=/bin/false`），断言退避生效（10s 内重启尝试 ≤ 3 次）且不占满 CPU（`ps -o %cpu` < 50）。Evidence `.omo/evidence/nekorouter-merge/task-13-nekorouter-merge.txt`
  Commit: Y | feat(net): supervisor 自愈与指数退避

- [x] 14. `tools/modelsync.py`：opencode 模型库 → registry enrich（只增改不删）
  Recommended task executor category: deep-low
  What to do / Must NOT do: 新建 `tools/modelsync.py`（stdlib only）：读 `~/.cache/opencode/models.json`（6.1MB，236 provider / 9128 条）；对 `gateway/registry.json` 每个模型按顺序匹配：① 精确 model id 全 provider 命中 → ② `canonical_model_id` 相同 → ③ 归一化别名（小写、去 `-latest`/日期后缀）；把命中项写入 `ctx`（`limit.context`）、`ctx_source:"models.dev"`、`max_output`（`limit.output`）、`canonical_model_id`、`reasoning`、`tool_call`、`attachment`、`modalities`、`cost`；**未命中者保留原值并写 `ctx_source:"local"`**。`--dry-run` 打印逐模型 diff 并写 `.omo/evidence/nekorouter-merge/modelsync-diff.json`；`--apply` 写前备份 `gateway/registry.json.bak-<ts>`。不得删除/重命名任何模型；不得改 `backend`/`base_url`/`key_path`/`proxy`/`model_prefix`；不得联网。
  Closes: GAP-10
  Parallelization: Wave 4 | Blocked by: 4,13 | Blocks: 20
  References: `~/.cache/opencode/models.json` 结构 `{providerId:{id,env,npm,api,name,doc,models:{modelId:{id,name,description,family,attachment,reasoning,tool_call,temperature,knowledge,release_date,last_updated,modalities,open_weights,limit:{context,input,output},cost,canonical_model_id}}}}`；抽样命中：`gemini-2.5-flash` 15 provider / `glm-5.2` 29 / `deepseek-v4-flash` 25 / `kimi-k3` 32 / `sensenova-6.8-flash` **0**；`gateway/registry.json` 现有 24 模型
  Acceptance criteria: `~/.venvs/oxr/bin/python tools/modelsync.py --dry-run --catalog ~/.cache/opencode/models.json` 退出 0 且 diff 中 `enriched >= 20`；`sensenova-6.8-flash` 条目 `ctx_source == "local"` 且 `ctx` 未被改动；`--apply` 后再跑 `--dry-run` 输出 `changes: 0`（幂等）；`git diff --stat gateway/registry.json` 仅 `ctx*/max_output/canonical_model_id/reasoning/tool_call/attachment/modalities/cost` 类字段变化。
  QA scenarios: happy = 上述四条；failure = 用截断为 10 条的假 catalog 跑 `--apply`，断言不删除任何现有模型（`len(models)` 不变）且退出码 0。Evidence `.omo/evidence/nekorouter-merge/modelsync-diff.json`
  Commit: Y | feat(tools): modelsync 以 opencode 模型库 enrich registry（幂等/不删）

- [x] 15. registry schema 预留（多帐号 / 编组 / 暴露策略）——只接受不实现
  Recommended task executor category: quick
  What to do / Must NOT do: 在 `gateway/gateway.py` 的 registry 校验处允许并保留可选字段：`accounts: list`（默认 `[]`）、`exposure: "group"|"raw"`（默认 `"group"`）、`priority: int`（默认 0）、`canonical_model_id: str`；这些字段**不参与**路由决策（路由仍按现有 `backend`/`model_prefix`/`resolve`）。在 `docs/REGISTRY-SCHEMA.md` 记录字段与「预留=当前忽略」语义。不得实现多帐号轮换；不得实现编组；不得改 `/v1/models` 输出形状（除非加透传字段且默认关闭）。
  Closes: GAP-6（schema 部分）
  Parallelization: Wave 4 | Blocked by: 4,13 | Blocks: 20
  References: `gateway/registry.json`（24 模型，顶层 `default/idle_seconds/port_pool/models`）、`gateway/gateway.py`（registry 加载与校验、`resolve()`）
  Acceptance criteria: 给某模型加 `accounts:[{},{}]` 后 `/v1/models` 仍 200 且模型数不变；`/v1/chat/completions` 该模型仍按原后端路由（日志中 backend 名不变）；`pytest tests/ -q` 0 failed。
  QA scenarios: happy = 上述三条；failure = 写入 `exposure:"bogus"`，断言启动时给出明确校验错误（不静默接受）。Evidence `.omo/evidence/nekorouter-merge/task-15-nekorouter-merge.txt`
  Commit: Y | feat(gateway): registry 预留 accounts/exposure/priority/canonical_model_id

- [x] 16. contract drift：registry 声明 vs 上游 `/models` 实际（只报告）
  Recommended task executor category: deep-low
  What to do / Must NOT do: 新建 `GET /api/net/contract-drift`（或并入 `/api/ui/overview.contract_drift`），对每个 online 后端拉 `{base_url}/models`（带 key，6s 超时），输出 `{backend, declared:[...], actual:[...], missing:[...], extra:[...], checked_at}`。只读：**不得**自动改 registry、不得自动禁用模型。失败后端记 `error` 不抛。
  Closes: GAP-10（验证侧）
  Parallelization: Wave 5 | Blocked by: 8 | Blocks: 20
  References: 现有 `_probe_online()`（`GET {base_url}/models`）、`_online_snapshot()`、`gateway/registry.json`
  Acceptance criteria: `curl -s localhost:8100/api/net/contract-drift | jq -e 'length >= 6'`；`google-aistudio`、`sensenova-flash`、`openrouter` 至少 3 个 `extra` 或 `missing` 有值；调用后 `git diff gateway/registry.json` 为空。
  QA scenarios: happy = 上述两条；failure = 把一个后端 `base_url` 改成不可达，断言该项返回 `error` 且整体仍 200。Evidence `.omo/evidence/nekorouter-merge/task-16-nekorouter-merge.json`
  Commit: Y | feat(gateway): 上游模型契约漂移只读报告

- [x] 17. usage 并入现有 METRICS（不新增第二套计数）
  Recommended task executor category: deep-low
  What to do / Must NOT do: 复用 `METRICS` 环形缓冲，增加聚合视图 `usage`：按 `{backend, model}` 汇总 `calls/tokens_in/tokens_out/errors/p50_ms/p95_ms/last_ts`（token 数从上游 `usage` 字段取，缺失记 0）；暴露在 `GET /api/ui/metrics` 的 `usage` 键。不得新建第二个缓冲区；不得改变现有 `entries/max` 语义；不得把 usage 写入 registry。
  Closes: IS-7（保持单一事实源）
  Parallelization: Wave 5 | Blocked by: 8 | Blocks: 20
  References: `gateway/gateway.py`（`METRICS` 定义、`_record_call`、`/api/ui/metrics`）
  Acceptance criteria: 跑 3 次 `bonsai-2b` 请求后 `curl -s 'localhost:8100/api/ui/metrics?window=3600' | jq -e '.usage | length >= 1'`；某条目 `calls == 3`；`len(METRICS["entries"])` 仍 ≤ 5000。
  QA scenarios: happy = 上述断言；failure = 上游不返回 `usage`（mock），断言 `tokens_in/out == 0` 且不抛。Evidence `.omo/evidence/nekorouter-merge/task-17-nekorouter-merge.json`
  Commit: Y | feat(gateway): usage 聚合视图并入 METRICS

- [x] 18. translate 按需：先证明缺口，再决定是否迁入
  Recommended task executor category: deep-low
  What to do / Must NOT do: 先写失败用例：构造 3 类跨方言请求（Anthropic `tool_use` → OpenAI `tool_calls`、OpenAI `image_url` → Anthropic `image/source`、Gemini `parts` ↔ 两者），打到现有 `/v1/messages` 与 `/v1/chat/completions` 交叉路径，记录实际失败点。**仅在确有失败时**迁入 `~/Projects/nekorouter/src/nekorouter/gateway/translate.py`（112 行）并接线；若无失败，本 todo 以 `N/A` 关闭并把证据写入 `task-18-nekorouter-merge.md`（含 3 个用例的实际响应）。不得为了「以后可能用到」而预先迁入。
  Closes: IS-7（按需）
  Parallelization: Wave 5 | Blocked by: 8 | Blocks: 20
  References: `~/Projects/nekorouter/src/nekorouter/gateway/translate.py`（112 行）、`gateway/gateway.py` 的 `/v1/messages`、`/v1/chat/completions`、`/v1beta/models/{model_path}`
  Acceptance criteria: 3 个用例的实际 HTTP 响应与 body 摘录写入证据文件；若迁入，则 `pytest tests/test_translate.py -q` 0 failed 且 3 个用例转为通过。
  QA scenarios: happy = 3 用例全部成功或明确记录为 N/A；failure = 迁入后某用例仍失败 → 断言该失败被如实记录（不得标记通过）。Evidence `.omo/evidence/nekorouter-merge/task-18-nekorouter-merge.md`
  Commit: Y | feat(gateway): 按需补齐跨方言字段翻译（或记录 N/A）

- [x] 19. README + AGENTS.md 能力溯源更正
  Recommended task executor category: writing
  What to do / Must NOT do: `README.md` 增「网络层」章节（能力清单、`/api/net/*` 表、端口表 7890/7891+/9090、接管与回滚）与「能力溯源」表（哪项来自 NekoRouter 私有仓 `Hope2333/nekorouter`，哪项本仓新建）；`AGENTS.md` 的 Workspace memory 段更正：NekoRouter 已合入 net 层、8317 未迁、TUI deferred、modelsync 事实源路径。不得写订阅 URL 的 token；不得声称未验证的能力。
  Closes: GAP-11, IS-10
  Parallelization: Wave 6 | Blocked by: 2–18 | Blocks: 20
  References: `README.md`（现有架构表/WebUI 章节/UI API 表）、`~/.config/opencode/AGENTS.md`（`# Workspace memory (2026-11-13)` 三段）
  Acceptance criteria: `grep -c 'api/net' README.md` ≥ 1；`grep -c 'nekorouter' README.md` ≥ 1；`grep -c 'nekorouter' ~/.config/opencode/AGENTS.md` ≥ 1；`git diff --stat` 仅 `README.md`（AGENTS.md 在仓外 `~/.config/opencode/AGENTS.md`，以 grep 核验，不参与 git diff）。
  QA scenarios: happy = 上述 grep；failure = 搜索 README 是否残留「4 服务」等过期表述，若有不一致则修正（记录 diff）。Evidence `.omo/evidence/nekorouter-merge/task-19-nekorouter-merge.diff`
  Commit: Y | docs: 网络层能力与溯源（README + AGENTS）

- [x] 20. 回归对比：改造后与 baseline 逐项比对
  Recommended task executor category: unspecified-high
  What to do / Must NOT do: 重跑 `tools/baseline.py` 输出 `after.json`；逐项比对 `baseline.json`：同一 path 的 `status` 必须相同、`body_sha256` 允许变化的仅 `/api/ui/overview`、`/api/ui/metrics`、`/ui`、`/ui/assets/*`（因新增字段）；其余路径 sha256 必须一致（**plan-amended 2026-11-14 收口时修订**：豁免 4 路径——/health、/api/tags 因 body 含 idle_seconds/mtime/运行态计数，任意两次运行 sha 必不同（非确定性，self-stable=False 实证）；/v1/models、/v1beta/models 因 t14 modelsync 富化（计划授权「只增改不删」）传播 context_length/inputTokenLimit（13 模型仅该字段，45=45 集合不变，scratch 对照实验实证）。豁免逐条根因证据见 regression-report.md，status 一致性 12/12 与双闸门不放宽）。IS-7 子要求零回归两项：断言 `baseline.state_probes.sessions ⊆ after.state_probes.sessions` 且 `baseline.state_probes.blacklist ⊆ after.state_probes.blacklist`（学习态只增不删）；以同法在 HEAD 重算 `routing_fingerprints` 与 `baseline_commit` 值逐一相等（`record_model_404`/`_model_404_blacklisted`/`pick_online_backend`/`session_affinity_get`/`session_affinity_set` 五函数字节不变，即 404 黑名单与会话亲和行为不变）；两项写入 `regression-report.md` 为 `state_probes` / `routing_fingerprints` PASS/FAIL 行。3 张 UI 截图重拍并 `look_at` 对照有无回归。输出 `regression-report.md` 列每项 PASS/FAIL。不得为了让报告通过而放宽比对范围。
  Closes: IS-7（证明）
  Parallelization: Wave 6 | Blocked by: 1,11–18 | Blocks: —
  References: `.omo/evidence/nekorouter-merge/baseline.json`、`tools/baseline.py`
  Acceptance criteria: `regression-report.md` 中 FAIL 数 = 0（含 `state_probes` ⊆ 断言与 `routing_fingerprints` 相等两项）；`/v1/models` 模型数 ≥ 24；`/api/ui/overview` 中 `t1.decision.tier` 与 baseline 同为 `bonsai-9b`（或记录环境变化原因）。
  QA scenarios: happy = FAIL=0；failure = 人为修改某端点返回（如临时删一个模型），断言报告如实标 FAIL（证明比对有牙），随即还原。Evidence `.omo/evidence/nekorouter-merge/regression-report.md`
  Commit: Y | test(regression): 改造前后 18 端点与 UI 四页零回归报告

## Final verification wave
> Runs in parallel after ALL todos. ALL must APPROVE. Surface results and wait for the user's explicit okay before declaring complete.
- [ ] F1. Plan compliance audit
  Recommended task executor category: unspecified-high
  Verify every todo row is checked with an evidence file that exists; every commit message matches its todo; no scope creep into Must-NOT-have list (grep for `gateway/forward.py`, `tui/`, `get-mihomo.sh`, `8317` in the diff); 另 `ss -ltnpH 'sport = :8317'` 输出为空（IS-1：8317 无残留监听）.
- [ ] F2. Code quality review
  Recommended task executor category: unspecified-high
  No `as any`/`@ts-ignore`/empty catch; no hardcoded secrets; net layer has no import-time side effects; `pytest tests/ -q` 0 failed; `bun -e new Function(app.js)` clean; Python `py_compile` clean on all changed files.
- [ ] F3. Real-path QA（agent-executed，零人工介入）
  Recommended task executor category: unspecified-high
  IS-4 自愈真实路径（kill -9 → supervisor 拉起）由 `tests/test_f3_realpath.py`（新增，随 todo 13 的验收一并写）agent 执行证明，不得依赖人工在生产机上操作：脚本内 `subprocess` 启动一次独立 mihomo（复用 `config/net.json` 的 `state_dir` 之外的临时 state 目录，`-d` 后台 + `-d` 日志落 `.omo/evidence/`），`kill -9` 其 pid，轮询 ≤10s 内 `ctlclient.get("get_version")` 或 `ProcessHandle.poll()` 恢复，断言 `net_restarts >= 1`；同脚本再对 8100 生产网关做无副作用只读核对：`/ui` 第五页可达（`curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8100/ui` = 200）、`/api/net/status` = 200、`/v1` 一次 200 调用。每条附 curl/pytest 输出到 `.omo/evidence/nekorouter-merge/f3-realpath.txt`。
- [ ] F4. Ideal-state fidelity
  Recommended task executor category: unspecified-high
  Walk IS-1..IS-10 one by one against Success criteria rows; any shortfall becomes a new `- [ ] N.` todo, never a note.
- [ ] F5. Docs and provenance truth check
  Recommended task executor category: writing
  README/AGENTS claims matched against actual endpoints/paths by scripted grep; no claim without a passing test; NekoRouter repo URL recorded.

## Commit strategy
- 每 todo 一个 commit，Conventional Commits 中文正文，scope 取 `net` / `gateway` / `webui` / `tools` / `docs` / `test`。
- 前缀顺序即依赖顺序；Wave 内 todo 可乱序提交但不得交叉依赖未提交文件。
- `gateway/registry.json` 的 modelsync 变更单独成 commit（便于 revert），提交前必须附 `modelsync-diff.json`。
- 禁止 `git add -A`；每次只 add 该 todo 涉及的文件。
- 不 push（本仓无远端约定），不 amend 已提交 commit。

## Success criteria
> One row per IS row. The plan is complete only when every IS row has a delivering todo and a proving QA scenario; F4 checks the delivered behavior against these rows 1:1, and a shortfall becomes new `- [ ] N.` rows, never a note.
| IS | Delivering todo(s) | Proving QA scenario | Evidence |
| --- | --- | --- | --- |
| IS-1 | 8, 9, 10 | `/api/net/status` 与 `/v1/*` 同端口 200；8317 无监听 | `.omo/evidence/nekorouter-merge/task-9-nekorouter-merge.txt` |
| IS-2 | 2,3,4,5,10,12,13 | 删掉仓外脚本后仍可启动与刷新 | `.omo/evidence/nekorouter-merge/task-12-nekorouter-merge.jsonl` |
| IS-3 | 6,7,9,11 | 网络页显示 `alive/total`、延迟、预算、出口 IP | `.omo/evidence/nekorouter-merge/task-11-nekorouter-merge.png` |
| IS-4 | 13 + F3 | `kill -9` 后 ≤10s 自愈（agent 执行 `tests/test_f3_realpath.py`，零人工介入） | `.omo/evidence/nekorouter-merge/f3-realpath.txt` |
| IS-5 | 15（schema 预留）· **deferred** | 本计划仅交付全局 mixed-port 默认 + schema 预留；「按后端指定独立出口节点」路由逻辑延期至后续 plan（C11，随 accounts/多帐号），届时加 `accounts` 后路由不变 | `.omo/evidence/nekorouter-merge/task-15-nekorouter-merge.txt` |
| IS-6 | 12 | 刷新期间 20 并发调用 0 失败 | `.omo/evidence/nekorouter-merge/task-12-nekorouter-merge.jsonl` |
| IS-7 | 1, 20 | regression-report FAIL=0 | `.omo/evidence/nekorouter-merge/regression-report.md` |
| IS-8 | 2,3,4,5,6,7,12,13 | `pytest tests/ -q` 0 failed | `.omo/evidence/nekorouter-merge/task-2-nekorouter-merge.txt` |
| IS-9 | 14 | `enriched >= 20`、`sensenova-6.8-flash` 标 local、幂等 | `.omo/evidence/nekorouter-merge/modelsync-diff.json` |
| IS-10 | 19 | README/AGENTS grep 命中且无过期表述 | `.omo/evidence/nekorouter-merge/task-19-nekorouter-merge.diff` |