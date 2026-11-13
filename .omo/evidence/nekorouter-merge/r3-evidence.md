# R3 review evidence pack (deterministically extracted)

- plan: /home/miao/Projects/NekoOLMR/.omo/plans/nekorouter-merge.md
- sha256: `bc86e62735f03ca029409b7b87f9faee99274363a5129f7f4ab3359a85fa3377`
- plan_lines: 358

## item1_todo9_contract
  L206: Acceptance criteria: `pytest tests/test_api_net.py -q` → 0 failed（用 `fastapi.testclient.TestClient`，注入 fake NetLayer）；5 个端点 happy 路径 schema 断言；`available=false` 时：`GET /api/net/status`、`GET /api/net/nodes` 返回 **200**（body 带 `available:false`，状态可观测），`POST /api/net/switch`、`POST /api/net/refresh`、`POST /api/net/ip` 返回 **503** 且 body 含可操作中文提示。

## item2_is7_probes
  L122: What to do / Must NOT do: 新建 `tools/baseline.py`（stdlib only），对 `http://127.0.0.1:8100` 依次请求并记录 `{path, method, status, elapsed_ms, body_sha256, body_head_200}`：`/`、`/health`、`/v1/models`、`/v1beta/models`、`/api/ps`、`/api/tags`、`/api/show`、`/api/ui/overview`、`/api/ui/metrics`、`/ui`、`/ui/assets/app.css`、`/ui/assets/app.js`；另用 `chromium --headless=new` 抓 `/ui`（1440x1000 dark）、`/ui?theme=light`、`390x8
  L126: Acceptance criteria: `~/.venvs/oxr/bin/python tools/baseline.py --out .omo/evidence/nekorouter-merge/baseline.json` 退出码 0；JSON 中 12 条记录均成功捕获 status：除 `/api/show`、`/api/ps` 外 10 条必须 200，`/api/show`、`/api/ps` 允许 405/400（如实记录）；`state_probes` 两集合与 `routing_fingerprints` 5 个键均非空；3 张 PNG 均 > 20KB。
  L312: What to do / Must NOT do: 重跑 `tools/baseline.py` 输出 `after.json`；逐项比对 `baseline.json`：同一 path 的 `status` 必须相同、`body_sha256` 允许变化的仅 `/api/ui/overview`、`/api/ui/metrics`、`/ui`、`/ui/assets/*`（因新增字段）；其余路径 sha256 必须一致。IS-7 子要求零回归两项：断言 `baseline.state_probes.sessions ⊆ after.state_probes.sessions` 且 `baseline.state_probes.blacklist ⊆ after.state_probes.blacklist`（学习态只增不删）；以同法在 HEAD 重算 `routing_fingerpri
  L316: Acceptance criteria: `regression-report.md` 中 FAIL 数 = 0（含 `state_probes` ⊆ 断言与 `routing_fingerprints` 相等两项）；`/v1/models` 模型数 ≥ 24；`/api/ui/overview` 中 `t1.decision.tier` 与 baseline 同为 `bonsai-9b`（或记录环境变化原因）。

## item3_is5_row
  L34: | IS-5 | 默认全局 mixed-port，可按后端指定独立出口节点 | 不同上游最优出口不同 |
  L45: | GAP-6 | 只有全局 `proxy`，无法按后端选节点 | IS-5 |
  L353: | IS-5 | 15（schema 预留）· **deferred** | 本计划仅交付全局 mixed-port 默认 + schema 预留；「按后端指定独立出口节点」路由逻辑延期至后续 plan（C11，随 accounts/多帐号），届时加 `accounts` 后路由不变 | `.omo/evidence/nekorouter-merge/task-15-nekorouter-merge.txt` |

## item4_matrix
  L83: - **Wave 2** (4 todos，intra-wave 顺序 7→8→9→10): nodeguard + orchestration + endpoints + config/unit.
  L90: ### Dependency matrix
  L91: > 调度唯一事实源 = 各 todo 的 `Parallelization:` 行；下表为其生成视图（若不一致，以 per-todo 行为准并须更正本表）。intra-wave 执行顺序：被阻者在阻塞者之后（Wave 1：2,3 → 4,5,6；Wave 2：7 → 8 → 9 → 10；Wave 4：12,13 → 14,15）。
  L93: | Todo | Depends on | Blocks |

## item4_wave2_tldr
  L21: > TL;DR (machine): XL / Medium — 20 todos across 7 waves (0–6): absorb NekoRouter net layer into NekoOLMR/net, gateway-owned mihomo lifecycle, /api/net/*, WebUI net page, modelsync from opencode catalog, then drift/usage/translate and full zero-regression proof.
  L83: - **Wave 2** (4 todos，intra-wave 顺序 7→8→9→10): nodeguard + orchestration + endpoints + config/unit.
  L91: > 调度唯一事实源 = 各 todo 的 `Parallelization:` 行；下表为其生成视图（若不一致，以 per-todo 行为准并须更正本表）。intra-wave 执行顺序：被阻者在阻塞者之后（Wave 1：2,3 → 4,5,6；Wave 2：7 → 8 → 9 → 10；Wave 4：12,13 → 14,15）。
  L184: Parallelization: Wave 2 | Blocked by: 2,3,5,6 | Blocks: 8
  L194: Parallelization: Wave 2 | Blocked by: 7 | Blocks: 9,11
  L204: Parallelization: Wave 2 | Blocked by: 8 | Blocks: 11,16,17
  L214: Parallelization: Wave 2 | Blocked by: 7,9 | Blocks: 11

## item5_todo11
  L222: What to do / Must NOT do: `webui/index.html` 增 `page-net` 与导航项（`data-nav="net"`，图标用现有 stroke 风格 SVG），`webui/app.css` 增网络页样式（复用 Prism token，**不引入新色值**），`webui/app.js` 增 `renderNet()` + `netAct()`；页面含四张统计卡（存活节点 `alive/total`、出口 IP+国家、mixed-port/EC 状态、当前选中节点）、节点表（名称/类型/延迟/存活/预算/操作）、三个动作按钮（刷新订阅 / 检测出口 IP / 切换选中节点）。键盘 `5` 切页；切页接入 `webui/app.js` 现有 hash 路由（`location.hash` 初始页 L635/652、`history.replaceSt
  L226: Acceptance criteria: `curl -s localhost:8100/api/net/status` 有数据时，`chromium --headless=new ... --window-size=1440,1200 --screenshot` 截图 URL 固定为 `http://127.0.0.1:8100/ui#net`（hash 路由已由 `webui/app.js:635/652` 支持；dark 为默认、`?theme=light` 为浅色）；三种视口（1440x1200 dark、light、390x844）截图 `look_at` 均无裁切/重叠/空洞；`bun -e 'new Function(require("fs").readFileSync("webui/app.js","utf8"))'` 无异常。

## item6_f3_is4
  L33: | IS-4 | mihomo 崩溃或节点全失效时自动重建并重启，网关不返回 HTTP 000 挂死 | 现失败模式是客户端静默等待 |
  L44: | GAP-5 | 无 supervisor 自愈（仅 systemd Restart） | IS-4 |
  L328: - [ ] F3. Real-path QA（agent-executed，零人工介入）
  L330: IS-4 自愈真实路径（kill -9 → supervisor 拉起）由 `tests/test_f3_realpath.py`（新增，随 todo 13 的验收一并写）agent 执行证明，不得依赖人工在生产机上操作：脚本内 `subprocess` 启动一次独立 mihomo（复用 `config/net.json` 的 `state_dir` 之外的临时 state 目录，`-d` 后台 + `-d` 日志落 `.omo/evidence/`），`kill -9` 其 pid，轮询 ≤10s 内 `ctlclient.get("get_version")` 或 `ProcessHandle.poll()` 恢复，断言 `net_restarts >= 1`；同脚本再对 8100 生产网关做无副作用只读核对：`/ui` 第五页可达（`curl -s -o /dev/null -w '
  L352: | IS-4 | 13 + F3 | `kill -9` 后 ≤10s 自愈（agent 执行 `tests/test_f3_realpath.py`，零人工介入） | `.omo/evidence/nekorouter-merge/f3-realpath.txt` |

## regress_t14_t19_f1
  L126: Acceptance criteria: `~/.venvs/oxr/bin/python tools/baseline.py --out .omo/evidence/nekorouter-merge/baseline.json` 退出码 0；JSON 中 12 条记录均成功捕获 status：除 `/api/show`、`/api/ps` 外 10 条必须 200，`/api/show`、`/api/ps` 允许 405/400（如实记录）；`state_probes` 两集合与 `routing_fingerprints` 5 个键均非空；3 张 PNG 均 > 20KB。
  L254: Parallelization: Wave 4 | Blocked by: 4,13 | Blocks: 20
  L264: Parallelization: Wave 4 | Blocked by: 4,13 | Blocks: 20
  L306: Acceptance criteria: `grep -c 'api/net' README.md` ≥ 1；`grep -c 'nekorouter' README.md` ≥ 1；`grep -c 'nekorouter' ~/.config/opencode/AGENTS.md` ≥ 1；`git diff --stat` 仅 `README.md`（AGENTS.md 在仓外 `~/.config/opencode/AGENTS.md`，以 grep 核验，不参与 git diff）。
  L324: Verify every todo row is checked with an evidence file that exists; every commit message matches its todo; no scope creep into Must-NOT-have list (grep for `gateway/forward.py`, `tui/`, `get-mihomo.sh`, `8317` in the diff); 另 `ss -ltnpH 'sport = :8317'` 输出为空（IS-1：8317 无残留监听）.

## matrix_block_verbatim
```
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
```

## per_todo_parallelization_lines
```
L120: - [ ] 1. 基线快照：在任何改动前固化生产 8100 的 18 端点响应与 UI 四页截图
L124: Parallelization: Wave 0 | Blocked by: — | Blocks: 20
L130: - [ ] 2. `net/` 包骨架 + `linkparser.py` + `log.py` 迁入并跑通原测试
L134: Parallelization: Wave 1 | Blocked by: — | Blocks: 7,8,12
L140: - [ ] 3. `net/ctlclient.py` + `net/constants.py` 迁入（mihomo external-controller 客户端）
L144: Parallelization: Wave 1 | Blocked by: — | Blocks: 4,7,8
L150: - [ ] 4. `net/genconfig.py` 迁入 + 端口安全断言（取消 socks-port，消除 7891 冲突）
L154: Parallelization: Wave 1 | Blocked by: 3 | Blocks: 8,13
L160: - [ ] 5. `net/process.py` 迁入（mihomo 进程生命周期与日志）
L164: Parallelization: Wave 1 | Blocked by: 3 | Blocks: 8
L170: - [ ] 6. `net/ipcheck.py` 迁入（出口 IP 与地理信息）
L174: Parallelization: Wave 1 | Blocked by: 3 | Blocks: 8
L180: - [ ] 7. `net/nodeguard.py` 迁入（节点备援池、`pool:auto` 单飞、预算）
L184: Parallelization: Wave 2 | Blocked by: 2,3,5,6 | Blocks: 8
L190: - [ ] 8. `gateway/netctl.py` 编排层 + 网关 lifespan 接线（网络层失效不影响模型转发）
L194: Parallelization: Wave 2 | Blocked by: 7 | Blocks: 9,11
L200: - [ ] 9. `/api/net/*` 五个端点（先写失败测试）
L204: Parallelization: Wave 2 | Blocked by: 8 | Blocks: 11,16,17
L210: - [ ] 10. `config/net.json` + unit 降级为 fallback + `docs/NET-LAYER.md`
L214: Parallelization: Wave 2 | Blocked by: 7,9 | Blocks: 11
L220: - [ ] 11. WebUI 第五页「网络」（存活计数 / 节点表 / 出口 IP / 切换 / 刷新）
L224: Parallelization: Wave 3 | Blocked by: 8 | Blocks: 20
L230: - [ ] 12. `net/subscriptions.py` 迁入 + 定时热刷（不打断在途请求）
L234: Parallelization: Wave 4 | Blocked by: 2,4 | Blocks: 20
L240: - [ ] 13. `net/supervisor.py` 迁入 + 自愈（崩溃重建、全节点失效重建配置）
L244: Parallelization: Wave 4 | Blocked by: 2,4 | Blocks: 20
L250: - [ ] 14. `tools/modelsync.py`：opencode 模型库 → registry enrich（只增改不删）
L254: Parallelization: Wave 4 | Blocked by: 4,13 | Blocks: 20
L260: - [ ] 15. registry schema 预留（多帐号 / 编组 / 暴露策略）——只接受不实现
L264: Parallelization: Wave 4 | Blocked by: 4,13 | Blocks: 20
L270: - [ ] 16. contract drift：registry 声明 vs 上游 `/models` 实际（只报告）
L274: Parallelization: Wave 5 | Blocked by: 8 | Blocks: 20
L280: - [ ] 17. usage 并入现有 METRICS（不新增第二套计数）
L284: Parallelization: Wave 5 | Blocked by: 8 | Blocks: 20
L290: - [ ] 18. translate 按需：先证明缺口，再决定是否迁入
L294: Parallelization: Wave 5 | Blocked by: 8 | Blocks: 20
L300: - [ ] 19. README + AGENTS.md 能力溯源更正
L304: Parallelization: Wave 6 | Blocked by: 2–18 | Blocks: 20
L310: - [ ] 20. 回归对比：改造后与 baseline 逐项比对
L314: Parallelization: Wave 6 | Blocked by: 1,11–18 | Blocks: —
```
