PLAN_SHA256 bc86e62735f03ca029409b7b87f9faee99274363a5129f7f4ab3359a85fa3377
PLAN_LINES 358

[1] todo9 contract (should be GET 200 / POST 503, no '5 个端点均 503')
L202: What to do / Must NOT do: 在 `gateway/gateway.py` 新增：`GET /api/net/status` → `{available,running,pid,mixed_port,ec_url,nodes:{total,alive,selected},egress:{ip,country,ms},updated_at}`；`GET /api/net/nodes` → `[{name,type,alive,delay_ms,selected,group,budget_until}]`；`POST /api/net/switch` body `{group?,node}`；`POST /api/net/refresh` body `{
L206: Acceptance criteria: `pytest tests/test_api_net.py -q` → 0 failed（用 `fastapi.testclient.TestClient`，注入 fake NetLayer）；5 个端点 happy 路径 schema 断言；`available=false` 时：`GET /api/net/status`、`GET /api/net/nodes` 返回 **200**（body 带 `available:false`，状态可观测），`POST /api/net/switch`、`POST /api/net/refresh`、`POST /api/net/ip` 返回 **503** 且 body 含可操作中文提

[2] IS-7 probes (t1 records 3 keys; t20 asserts subset+fingerprints; t1 must not claim all 12 are 200)
L122: What to do / Must NOT do: 新建 `tools/baseline.py`（stdlib only），对 `http://127.0.0.1:8100` 依次请求并记录 `{path, method, status, elapsed_ms, body_sha256, body_head_200}`：`/`、`/health`、`/v1/models`、`/v1beta/models`、`/api/ps`、`/api/tags`、`/api/show`、`/api/ui/overview`、`/api/ui/metrics`、`/ui`、`/ui/assets/app.css`、`/ui/assets/app.js`；另用 `chromium --headless=new` 抓 `/ui`（1440x1000 dark）、`/ui?theme=light`、`390x844` 三张图存 `.omo/evide
L126: Acceptance criteria: `~/.venvs/oxr/bin/python tools/baseline.py --out .omo/evidence/nekorouter-merge/baseline.json` 退出码 0；JSON 中 12 条记录均成功捕获 status：除 `/api/show`、`/api/ps` 外 10 条必须 200，`/api/show`、`/api/ps` 允许 405/400（如实记录）；`state_probes` 两集合与 `routing_fingerprints` 5 个键均非空；3 张 PNG 均 > 20KB。
L312: What to do / Must NOT do: 重跑 `tools/baseline.py` 输出 `after.json`；逐项比对 `baseline.json`：同一 path 的 `status` 必须相同、`body_sha256` 允许变化的仅 `/api/ui/overview`、`/api/ui/metrics`、`/ui`、`/ui/assets/*`（因新增字段）；其余路径 sha256 必须一致。IS-7 子要求零回归两项：断言 `baseline.state_probes.sessions ⊆ after.state_probes.sessions` 且 `baseline.state_probes.blacklist ⊆ after.state_probes.blacklist`（学习态只增不删）；以同法在 HEAD 重算 `routing_fingerprints` 与 `baseline_com
L316: Acceptance criteria: `regression-report.md` 中 FAIL 数 = 0（含 `state_probes` ⊆ 断言与 `routing_fingerprints` 相等两项）；`/v1/models` 模型数 ≥ 24；`/api/ui/overview` 中 `t1.decision.tier` 与 baseline 同为 `bonsai-9b`（或记录环境变化原因）。
L126: Acceptance criteria: `~/.venvs/oxr/bin/python tools/baseline.py --out .omo/evidence/nekorouter-merge/baseline.json` 退出码 0；JSON 中 12 条记录均成功捕获 status：除 `/api/show`、`/api/ps` 外 10 条必须 200，`/api/show`、`/api/ps` 允许 405/400（如实记录）；`state_probes` 两集合与 `routing_fingerp

[3] IS-5 success row (deferred + todo 15 + C11)
L34: | IS-5 | 默认全局 mixed-port，可按后端指定独立出口节点 | 不同上游最优出口不同 |
L45: | GAP-6 | 只有全局 `proxy`，无法按后端选节点 | IS-5 |
L353: | IS-5 | 15（schema 预留）· **deferred** | 本计划仅交付全局 mixed-port 默认 + schema 预留；「按后端指定独立出口节点」路由逻辑延期至后续 plan（C11，随 accounts/多帐号），届时加 `accounts` 后路由不变 | `.omo/evidence/nekorouter-merge/task-15-nekorouter-merge.txt` |

[4] matrix (3 columns; rows == per-todo lines) + rule + waves + TLDR
L93: | Todo | Depends on | Blocks |
L9: **Why this approach:** 只吸收网络层、不搬第二个网关——因为能力重叠会让配置双份漂移；模型元数据以本机 opencode 目录为事实源——因为它已有 9128 条真实记录且带跨提供商同模型标识，比手工维护可靠。
L38: | IS-9 | 模型上下文/能力元数据以 opencode 模型库为事实源固化进 registry | 现有 `ctx` 值与实际不符 |
L91: > 调度唯一事实源 = 各 todo 的 `Parallelization:` 行；下表为其生成视图（若不一致，以 per-todo 行为准并须更正本表）。intra-wave 执行顺序：被阻者在阻塞者之后（Wave 1：2,3 → 4,5,6；Wave 2：7 → 8 → 9 → 10；Wave 4：12,13 → 14,15）。
L283: Closes: IS-7（保持单一事实源）
L302: What to do / Must NOT do: `README.md` 增「网络层」章节（能力清单、`/api/net/*` 表、端口表 7890/7891+/9090、接管与回滚）与「能力溯源」表（哪项来自 NekoRouter 私有仓 `Hope2333/nekorouter`，哪项本仓新建）；`AGENTS.md` 的 Workspace memory 段更正：NekoRouter 已合入 net 层、8317 未迁、TUI 
L83: - **Wave 2** (4 todos，intra-wave 顺序 7→8→9→10): nodeguard + orchestration + endpoints + config/unit.
L91: > 调度唯一事实源 = 各 todo 的 `Parallelization:` 行；下表为其生成视图（若不一致，以 per-todo 行为准并须更正本表）。intra-wave 执行顺序：被阻者在阻塞者之后（Wave 1：2,3 → 4,5,6；Wave 2：7 → 8 → 9 → 10；Wave 4：12,13 → 14,15）。
L83: - **Wave 2** (4 todos，intra-wave 顺序 7→8→9→10): nodeguard + orchestration + endpoints + config/unit.
L21: > TL;DR (machine): XL / Medium — 20 todos across 7 waves (0–6): absorb NekoRouter net layer into NekoOLMR/net, gateway-owned mihomo lifecycle, /api/net/*, WebUI net page, modelsync from opencode catal
matrix table rows:
  L95: | 1 | — | 20 |
  L96: | 2 | — | 7,8,12 |
  L97: | 3 | — | 4,7,8 |
  L98: | 4 | 3 | 8,13 |
  L99: | 5 | 3 | 8 |
  L100: | 6 | 3 | 8 |
  L101: | 7 | 2,3,5,6 | 8 |
  L102: | 8 | 7 | 9,11 |
  L103: | 9 | 8 | 11,16,17 |
  L104: | 10 | 7,9 | 11 |
  L105: | 11 | 8 | 20 |
  L106: | 12 | 2,4 | 20 |
  L107: | 13 | 2,4 | 20 |
  L108: | 14 | 4,13 | 20 |
  L109: | 15 | 4,13 | 20 |
  L110: | 16 | 8 | 20 |
  L111: | 17 | 8 | 20 |
  L112: | 18 | 8 | 20 |
  L113: | 19 | 2–18 | 20 |
  L114: | 20 | 1,11–18 | — |

[5] todo11 (URL pinned /ui#net, hash routing cited, no hedge)
L222: What to do / Must NOT do: `webui/index.html` 增 `page-net` 与导航项（`data-nav="net"`，图标用现有 stroke 风格 SVG），`webui/app.css` 增网络页样式（复用 Prism token，**不引入新色值**），`webui/app.js` 增 `renderNet()` + `netAct()`；页面含四张统计卡（存活节点 `alive/total`、出口 IP+国家、mixed-port/EC 状态、当前选中节点）、节点表（名称/类型/延迟/存活/预算/操作）、三个动作按钮（刷新订阅 / 检测出口 IP / 切换选中节点）。键盘 `5` 切页；切页接入 `webui/app.js` 现有 hash 路由（`location.hash` 初始页 L635/65
L226: Acceptance criteria: `curl -s localhost:8100/api/net/status` 有数据时，`chromium --headless=new ... --window-size=1440,1200 --screenshot` 截图 URL 固定为 `http://127.0.0.1:8100/ui#net`（hash 路由已由 `webui/app.js:635/652` 支持；dark 为默认、`?theme=light` 为浅色）；三种视口（1440x1200 dark、light、390x844）截图 `look_at` 均无裁切/重叠/空洞；`bun -e 'new Function(require("fs").readFileSync("webui/app.js","utf8"))'` 无异常。
L222: What to do / Must NOT do: `webui/index.html` 增 `page-net` 与导航项（`data-nav="net"`，图标用现有 stroke 风格 SVG），`webui/app.css` 增网络页样式（复用 Prism token，**不引入新色值**），`webui/app.js` 增 `renderNet()` + `netAct()`；页面含四张统计卡（存活节点 `alive/total`、出口 IP+国家、mixed-port/EC 状态、当前选中节点）、节点表（名称/类型/延迟/存活/预算/操作）、三个动作按钮（刷新订阅 / 检测出口 IP / 切换选中节点）。键盘 `5` 切页；切页接入 `webui/app.js` 现有 hash 路由（`location.hash` 初始页 L635/65
L226: Acceptance criteria: `curl -s localhost:8100/api/net/status` 有数据时，`chromium --headless=new ... --window-size=1440,1200 --screenshot` 截图 URL 固定为 `http://127.0.0.1:8100/ui#net`（hash 路由已由 `webui/app.js:635/652` 支持；dark 为默认、`?theme=light` 为浅色）；三种视口（1440x1200 dark、light、390x844）截图 `look_at` 均无裁切/重叠/空洞；`bun -e 'new Function(require("fs").readFileSync("webui/app.js","utf8"))'` 无异常。

[6] F3 + IS-4 row
L328: - [ ] F3. Real-path QA（agent-executed，零人工介入）
L330: IS-4 自愈真实路径（kill -9 → supervisor 拉起）由 `tests/test_f3_realpath.py`（新增，随 todo 13 的验收一并写）agent 执行证明，不得依赖人工在生产机上操作：脚本内 `subprocess` 启动一次独立 mihomo（复用 `config/net.json` 的 `state_dir` 之外的临时 state 目录，`-d` 后台 + `-d` 日志落 `.omo/evidence/`），`kill -9` 其 pid，轮询 ≤10s 内 `ctlclient.get("get_version")` 或 `ProcessHandle.poll()` 恢复，断言 `net_restarts >= 1`；同脚本再对 8100 生产网关做无副作用只读核对：`/ui` 第五页可达（`curl -s -o /dev/null -w '%{http_code}' http:/
L352: | IS-4 | 13 + F3 | `kill -9` 后 ≤10s 自愈（agent 执行 `tests/test_f3_realpath.py`，零人工介入） | `.omo/evidence/nekorouter-merge/f3-realpath.txt` |
L33: | IS-4 | mihomo 崩溃或节点全失效时自动重建并重启，网关不返回 HTTP 000 挂死 | 现失败模式是客户端静默等待 |
L44: | GAP-5 | 无 supervisor 自愈（仅 systemd Restart） | IS-4 |
L352: | IS-4 | 13 + F3 | `kill -9` 后 ≤10s 自愈（agent 执行 `tests/test_f3_realpath.py`，零人工介入） | `.omo/evidence/nekorouter-merge/f3-realpath.txt` |

[7] touched-region anchors
L254: Parallelization: Wave 4 | Blocked by: 4,13 | Blocks: 20
L264: Parallelization: Wave 4 | Blocked by: 4,13 | Blocks: 20
L306: Acceptance criteria: `grep -c 'api/net' README.md` ≥ 1；`grep -c 'nekorouter' README.md` ≥ 1；`grep -c 'nekorouter' ~/.config/opencode/AGENTS.md` ≥ 1；`git diff --stat` 仅 `README.md`（AGENTS.md 在仓外 `~/.config/opencode/AGENTS.md`，以 grep 核验，不参与 git diff）。
L324: Verify every todo row is checked with an evidence file that exists; every commit message matches its todo; no scope creep into Must-NOT-have list (grep for `gateway/forward.py`, `tui/`, `get-mihomo.sh`, `8317` in the diff); 另 `ss -ltnpH 'sport = :8317'` 输出为空（IS-1：8317 无残留监听）.

[1b] tails of decisive long lines (verbatim)
L202 TAIL: ...mixed_port,ec_url,nodes:{total,alive,selected},egress:{ip,country,ms},updated_at}`；`GET /api/net/nodes` → `[{name,type,alive,delay_ms,selected,group,budget_until}]`；`POST /api/net/switch` body `{group?,node}`；`POST /api/net/refresh` body `{source?}` → `{ok,total,alive,config_path,reload}`；`POST /api/net/ip` → `{ip,country,ms}`。`available=false` 时：`GET` 类端点（status/nodes）返回 **200** 且 body 含 `available:false`（状态可观测）；`POST` 类端点（switch/refresh/ip）返回 **503** 且 body 含可操作中文提示。不得复用 `/api/ui/action`；不得在这五个端点里做写 registry 的操作。
L122 TAIL: ...ce/nekorouter-merge/baseline/`。输出 `.omo/evidence/nekorouter-merge/baseline.json`，其中另记三个键：`baseline_commit`（`git rev-parse HEAD`）；`state_probes`：从 `GET /api/ui/overview` 响应的 `sessions`/`blacklist` 数组提取并归一化为集合 `sorted[(sid,backend)]` / `sorted[(model,backend)]`；`routing_fingerprints`：对 `gateway/gateway.py` 中 `record_model_404`、`_model_404_blacklisted`、`pick_online_backend`、`session_affinity_get`、`session_affinity_set` 五个函数用 `ast.get_source_segment` 提取源码并各记 `sha256`（404 黑名单与会话亲和逻辑的指纹）。**只读**：不得调用任何 `POST` 动作端点，不得重启服务。
L312 TAIL: ...求零回归两项：断言 `baseline.state_probes.sessions ⊆ after.state_probes.sessions` 且 `baseline.state_probes.blacklist ⊆ after.state_probes.blacklist`（学习态只增不删）；以同法在 HEAD 重算 `routing_fingerprints` 与 `baseline_commit` 值逐一相等（`record_model_404`/`_model_404_blacklisted`/`pick_online_backend`/`session_affinity_get`/`session_affinity_set` 五函数字节不变，即 404 黑名单与会话亲和行为不变）；两项写入 `regression-report.md` 为 `state_probes` / `routing_fingerprints` PASS/FAIL 行。3 张 UI 截图重拍并 `look_at` 对照有无回归。输出 `regression-report.md` 列每项 PASS/FAIL。不得为了让报告通过而放宽比对范围。
L316 TAIL: ...  Acceptance criteria: `regression-report.md` 中 FAIL 数 = 0（含 `state_probes` ⊆ 断言与 `routing_fingerprints` 相等两项）；`/v1/models` 模型数 ≥ 24；`/api/ui/overview` 中 `t1.decision.tier` 与 baseline 同为 `bonsai-9b`（或记录环境变化原因）。
L226 TAIL: ...  Acceptance criteria: `curl -s localhost:8100/api/net/status` 有数据时，`chromium --headless=new ... --window-size=1440,1200 --screenshot` 截图 URL 固定为 `http://127.0.0.1:8100/ui#net`（hash 路由已由 `webui/app.js:635/652` 支持；dark 为默认、`?theme=light` 为浅色）；三种视口（1440x1200 dark、light、390x844）截图 `look_at` 均无裁切/重叠/空洞；`bun -e 'new Function(require("fs").readFileSync("webui/app.js","utf8"))'` 无异常。
