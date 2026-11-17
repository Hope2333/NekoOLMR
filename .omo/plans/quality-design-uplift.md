# Plan: Quality & Design Uplift

> 状态：已批准（2026-11-17，「按推荐」= Q1② / Q2做 / Q3缓存+通知 / Q4 M0M1；追加 owner 决策「碰 ocr」= 纳入 Wave 6）
> 意图：CLEAR · review_required: false · 草稿：`.omo/drafts/quality-design-uplift.md`
> 批准时 HEAD：2941a93

## 0. 目标与理想态

用户逐字目标：「进行一波大的质量与设计提升计划」。承接 m04548「修复缺陷、完成提出但未实现的部分、修复不合理设计、深度提升前后端质量与前端设计语言/元素/动效、提高排版与设计感；预算不限，竭力提升质量」。

**受影响用户与理想态**（计划要闭合每一条差距）：
- **OLMR 操作者**：看仪表盘判断 429 消化/缓存生效/provider 健康 → 一眼可读、无 FOUC、暗/亮/amoled 三主题一致、骨架/空态/aria 齐备。
- **下游 agent 会话**：消费 `/v1` 与 `/GP` API → 错误形状稳定、无双重编码、空 `choices` 不 500、事件循环不被同步调用阻塞。
- **未来维护者**：改一处全生效、可按页拆分 → 测试缝收敛到 `gateway/state.py` + `gateway/seams.py`，无巨型单文件。

## 1. Owner 决策（已拍板）

| # | 决策 | 取值 |
|---|---|---|
| Q1 | 后端结构重构 | **只建 `state.py` + `seams.py` 地基**；`gateway.py` 的 53 端点/6133 行本轮**不拆 routes** |
| Q2 | `app.js` 拆模块 | **本轮做**（前端无 monkeypatch 缝，风险低于后端） |
| Q3 | 进阶能力 | **只做缓存经济学 + 通知事件入库**；成本闸/会话粘性档位/OpenAPI scope 不做 |
| Q4 | Go/Rust 重写 | **只做 M0/M1**（契约冻结 + 差分回放工具，不切流、不写 Rust/Go） |

## 2. Must-NOT-Have（硬约束，违反即失败）

1. ~~不改 `ocr/` 任何文件~~ **已解除**（owner「碰 ocr」）：ocr/ 纳入 Wave 6，但仍有硬约束——`multi_tools.py` 必须与 `mcp_server.py` 同批入库（后者 import 前者，单独入库会崩）；5 个 `.bak-*` 纯时间戳备份**必须清理、不入库**。
2. **不提交 `.omo/notepads/`、`*.bak-*`**（含 ocr 下 5 个 bak；入库清单须逐文件 `git add`，禁 `git add -A`/`git add .`）。
3. **不切换生产 cutover**：`NEKO_NET_DISABLED=1` 保持；不动 `nexorouter-mihomo.service` / 哨兵。
4. **不改三个 `error.type` 不变量**：`neko.upstream_error` / `neko.local_rate_limit` / `neko.retry_budget_exhausted` 及 `Retry-After` 语义；429 永不透传。
5. **不删除任何 monkeypatch 缝**：拆 `app.js` 后 166 处 `monkeypatch.setattr(gw, …)` 必须全部继续有效，全套测试零改测试即通过。
6. **不引入新运行时依赖**：零新增 pip/npm 包；`copy.deepcopy` 用标准库。
7. **不在事件循环上做同步阻塞 I/O**：新增代码禁止 `time.sleep` / 同步 `subprocess.run` / 同步文件写。

## 3. 证据基线（勘探，2026-11-17）

- 前端：`index.html` 604 / `app.css` 2484 / `app.js` 3761（142 函数）/ `ui.js` 37 行；`innerHTML` 62（全部 `esc()`，无 XSS）；`box-shadow` 实样 3（app.css:575-577）；硬编码 `#hex` 仅在 `:root` token 块；`onclick=` 0；emoji 0；`addEventListener` 96。
- 后端：`gateway.py` 6133 行 / 53 端点 / 214 顶层函数；`monkeypatch.setattr(gw` 166 次 / 25 文件 / 37 属性；16 处模块级可变状态；`_registry_save` 18 处调用。
- **ocr（第三份勘探，2026-11-17）**：`ocr.py` 704 行 / `mcp_server.py` 370 行 / `multi_tools.py` 267 行（未跟踪，被 mcp_server import）/ `paddle_worker.py` 139 / `oxr_int8_loader.py` 77；11 工具单 stdio MCP server（无 SDK，逐行 JSON-RPC），注册于 opencode.json:1563-1571；未提交改动 +371/−20（imggen/imgedit 走网关端点 + 4 模型配置键 + 多工具升级）；**0 测试覆盖**；同步 requests + `IMG_TIMEOUT_S=380` 卡会话 6 分钟；硬编码 `"agnes-3.0-flash"` 3 处；README.md:144 工具数过期（写 5 实 11）。
- 具体缺陷（带行号）见草稿 `.omo/drafts/quality-design-uplift.md` §2，每个 todo 的 What-to-do 已内联对应行号与 grep 定位式。

## 4. 依赖矩阵

| Todo | Depends | Blocks | 文件域（独占，串行保证单一写入者） |
|---|---|---|---|
| 1 | — | 4,7,8 | `gateway/gateway.py` + `tests/test_correctness_hardening.py` |
| 2 | — | 3 | `webui/index.html`, `webui/app.css`, `webui/ui.js` |
| 3 | 2 | 6 | `webui/app.js`, `webui/index.html` |
| 4 | 1 | 5,6 | `gateway/state.py`(新) + `gateway/gateway.py` |
| 5 | 4 | — | `gateway/seams.py`(新) + `docs/ARCHITECTURE.md` |
| 6 | 3,4 | — | `webui/ui/*`(新), `webui/index.html`, `webui/app.js` |
| 7 | 1,3 | — | `gateway/gateway.py`, `webui/app.js`, `gateway/registry.json` 不改 |
| 8 | 1,4 | — | `gateway/gateway.py`, `gateway/notify.py`, `webui/app.js` |
| 9 | — | 10 | `gateway/gateway.py`, `gateway/registry.py`, `docs/REWRITE-STUDY.md` |
| 10 | 9 | — | `tools/replay_diff.py`(新), `tests/test_replay_diff.py`, `docs/REWRITE-STUDY.md` |
| 11 | — | 12 | `ocr/`（入库止血，独占 ocr/ 全目录） |
| 12 | 11 | — | `ocr/mcp_server.py`, `ocr/multi_tools.py`, `ocr/ocr.py`, `tests/test_ocr_*`(新), `README.md` |
| F1–F5 | 1–12 | — | 全仓只读验证 |

**执行顺序**：Wave1 = 1 → 2 → 3；Wave2 = 4 → 5；Wave3 = 6；Wave4 = 7 → 8（7/8 不同文件域但都碰 gateway.py，串行）；Wave5 = 9 → 10；**Wave6 = 11 → 12**（ocr 线，与前面文件域完全不重叠，可放在最后独立执行）；终验 = F1–F5。同一时刻只跑一个子代理。

## 5. 测试与产物路径

- 测试命令：`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q`（基线 740 passed / 4 skipped）
- 前端语法门：`bun -e 'const s=require("fs").readFileSync("webui/app.js","utf8"); new Bun.Transpiler({loader:"js"}).transformSync(s)'`（app.js 是 ESM，勿用 `new Function`）
- 截图脚本：`/tmp/shot.mjs`（CDP：args url out w h expr → 输出 EVAL/SAVED/console_errors；chromium 最小视口 500px）
- 证据目录：`.omo/evidence/quality-design-uplift/task-N-<slug>.md` + 截图同目录
- registry 指纹：`tools/snapshot_registry.py --compare .omo/evidence/registry-before.json`（期望 `03aaf589…`，45 模型；T9 加 version 字段后单独记账）

---

## Todos

- [x] 1. 网关正确性加固：错误双重编码 / 空 choices / 同步阻塞 / registry 写竞态
  - What to do: 四处修复，全部在 `gateway/gateway.py`，用 grep 定位（行号会随改动漂移，以字符串为准）：(a) `grep -n 'json.dumps({"error": raw.decode' gateway/gateway.py` 找到 ollama 流式错误体双重编码（勘探 :3459）：上游错误 bytes 先 decode 成 str 再整体 json.dumps → 客户端收到字符串而非对象；改为 `json.loads(raw)` 成功后重包为标准错误形状，失败则 `yield raw + b"\n"`，与非流式路径形状一致。(b) `grep -n '\["choices"\]\[0\]' gateway/gateway.py` 的 9 处直接下标（勘探 :2364/2590/2635/3442/3462/3497/3513/3563/3630）：改为判空 `if not (result.get("choices") or [])` → 走 `error_payload(style, …)` 返回结构化的 no-choices 错误，不再 IndexError→500。(c) `grep -n 'subprocess.run' gateway/gateway.py` 的 `_gpu_snapshot()`（:3673）：改 `await asyncio.get_running_loop().run_in_executor(None, functools.partial(subprocess.run, ...))`，签名变 async，调用点（overview :3899→3905）加 await；保持 1.5s timeout 与返回结构不变。(d) `grep -n '_registry_save' gateway/gateway.py` 与 `registry.py:352 Registry.save()`：在 gateway.py 模块级加 `_REGISTRY_LOCK = asyncio.Lock()`，`_registry_save` 内 `async with _REGISTRY_LOCK`，并把 `REG.save()`（全量同步 I/O）改 `await asyncio.to_thread(REG.save)`；`REG.path` 的动态改写在锁内完成。禁止改 error.type 三个不变量。
  - Acceptance: 8 类错误形状 golden 不变；构造空 choices 的上游响应返回结构化错误而非 500；`_gpu_snapshot` 调用期间事件循环可并发响应 `/health`（实测并发请求延迟不随 1.5s nvidia-smi 阻塞）；并发 20 个写端点后 registry.json 仍是合法 JSON 且指纹正确、无 `.bak` 泛滥。
  - QA: 新增 `tests/test_correctness_hardening.py`，agent 执行 happy+failure：mock 上游空 choices 断言 200→结构化错误（非 500）；mock `_gpu_snapshot` 用 `time.sleep(0.3)` 断言并发 /health 延迟 <0.15s；`asyncio.gather` 20 个写端点断言 registry 可 json.load 且无异常；全量 pytest 零回归。证据写 task-1 md。
  - Commit: `fix(gateway): 错误体双重编码/空choices/同步阻塞/registry写竞态加固`
  - Recommended task executor category: deep-high

- [x] 2. 前端设计契约一致性：box-shadow / skeleton / FOUC / aria 基础
  - What to do: 四处，文件 `webui/app.css`、`webui/index.html`、`webui/ui.js`。(a) `app.css:575-577` `.status-dot` 三环 box-shadow → 改同色 ink 洗（外层 `background: color-mix(in srgb, currentColor 18%, transparent)` + 内层实心），保持状态色语义（up=绿/warn=琥珀/down=红）；这是全文件仅有的 box-shadow 实样，去掉后 `grep -n box-shadow webui/app.css` 应为 0。(b) `ui.js:35-37` `skeleton()` 产 `.skel`，CSS 定义 `.skeleton`（app.css:1234-1248）且 helper 未被使用 → 统一为 `.skeleton` 并在后续 todo 3 真正复用；保留 helper API。(c) `index.html:2` 硬编码 `data-theme="dark"` 致亮色/amoled 用户 FOUC → 在 `<head>` 内 `<script>` 同步读 `localStorage['neko-theme']`（缺省 dark）并 `document.documentElement.dataset.theme = ...`，与 app.js:3744 的 applyTheme 同源。(d) `index.html:508` `#bp-status` 加 `role="status"`，toast 容器（app.js:63-80 创建的节点）创建时设 `aria-live="polite"`。(e) `app.css:2324` 端口 hover 圆点 `r:7` 与 DESIGN-LANGUAGE.md:220 的 `r→8` 不一致 → 与文档对齐改 8（或同步改文档，择一并记账）。
  - Acceptance: `grep -c box-shadow webui/app.css` = 0；切到亮色/amoled 刷新无暗色闪屏（截图首帧背景色正确）；`role=status` 与 `aria-live` 在 DOM 中可查；暗/亮/amoled 三主题各截一图无残留暗色（PIL 采样亮色暗像素 <1%）。
  - QA: agent 执行：三主题各刷新截图 `.omo/evidence/quality-design-uplift/task-2-{dark,light,amoled}.png`；PIL 采样暗像素比例；`grep` 计数三条；bun 语法门校验 ui.js（app.js 本 todo 不改）。证据写 task-2 md。
  - Commit: `style(webui): 去 box-shadow/统一 skeleton/消除 FOUC/补 aria`
  - Recommended task executor category: visual-engineering

- [x] 3. 前端体验深化：全页骨架 / 蓝图空态与校验 / 探活去重 / 轮询门控
  - What to do: 文件 `webui/app.js`、`webui/index.html`。 (a) 加载骨架：勘探指出仅 stats 有骨架（app.js:3751-3752），models/registry/teams/blueprints 列表无 → 复用 todo 2 修复的 `skeleton()` helper，在这四页的 `refreshXxx()` 发起请求前插入 N 行骨架、数据到达后替换（与现有 stats 模式一致，保持 keyed 更新不重建 hover 菜单）。(b) 蓝图画布空态：`bpRender`（app.js:2471-2491）节点为空时渲染居中引导（SVG `<text>` 或叠加 div：「从左侧选择蓝图，或点『新建蓝图』开始」）；校验结果 `#bp-status`（index.html:508）从折叠 `<details>` 改为常显一行（成功绿/失败红 ink，不用彩条）。(c) 探活 toast 模板两份（app.js:1683-1684 与 3572-3573）收敛为 ui.js 的一个 `probeToast(result)` helper（todo 6 会进一步拆模块，此处只去重）。(d) 轮询门控：app.js:3757/3758 的 4s/6s `setInterval` 包 `if (document.hidden) return;`，并监听 `visibilitychange` 在回前台时立即刷新一次。
  - Acceptance: 四页加载态均有骨架且不破坏 hover 菜单；蓝图空画布有引导文案、校验反馈不用展开即可见；两张探活 toast 模板合并为 1 处调用；后台 tab 不产生轮询请求（CDP 模拟 hidden 后计数网络请求为 0，回前台 +1）。
  - QA: agent 执行：CDP 脚本对 models/registry/teams/blueprints 各截图（1440 + 390）并 EVAL 检查骨架 class 存在；模拟 visibilitychange 断言请求计数；bun PARSE OK。证据写 task-3 md + 4 张截图。
  - Commit: `feat(webui): 全页骨架/蓝图空态与校验常显/探活去重/轮询门控`
  - Recommended task executor category: visual-engineering

- [x] 4. 建 gateway/state.py 地基：聚合 16 处模块级可变状态（保持 monkeypatch 缝）
  - What to do: 新建 `gateway/state.py`（纯数据 + 工厂，零 I/O、零行为函数）。把勘探列出的 16 处模块级可变状态（gateway.py:441 SESSION_AFFINITY、:446 TEAM_HEALTH、:521 METRICS、:523 RETRY_STATS、:527 SESSION_SEEN、:532 MODEL_HEALTH、:902 _POLICY_SINGLETON、:1242 _CFG_CACHE、:1427 _HTTP_POOL、:2744 IMAGE_MODELS、:2751 VIDEO_MODELS、:3660 GPU_CACHE、:3719 ONLINE_PROBE、:4501 _KEY_FILE_HINTS、:4941 RULE_PRESETS、:5117 BUILTIN_BLUEPRINTS + todo1 新增的 `_REGISTRY_LOCK`）定义进一个 `class GatewayState` 的字段工厂 `create_state()`（每个字段的类型/初始值/注释与现状逐字一致；常量数据如 RULE_PRESETS 可为模块级常量，不强制进实例）。`gateway/gateway.py` 顶部 `from gateway.state import create_state ...`（双模式 `except ImportError: from state import ...`，对齐既有双模式导入先例）；`_state = create_state()` 后以模块级别名暴露：`METRICS = _state.metrics` 等——**关键设计**：容器实例在 state.py，但 gateway.py 保留所有原模块名作为绑定引用，使 166 处 `monkeypatch.setattr(gw, "METRICS", ...)` 继续作用于 gateway.py 的绑定（测试缝零改动）。state.py 内不得有任何读取 `gw.METRICS` 的代码（否则 patch 失效）。为防回归，新增 `tests/test_state.py` 断言：对一份关键属性（METRICS/REG/BACKENDS/_REGISTRY_LOCK）patch gw 后，gateway.py 内函数确实读到 patch 值。
  - Acceptance: 全套测试**零改测试**通过（166 处 patch 仍生效）；`state.py` 可被独立 import 无副作用（fresh HOME 下不建目录）；双模式（包/脚本）import gateway.py 均 OK。
  - QA: agent 执行：`tests/test_state.py`（4 测：fresh import 无副作用 / 三属性 patch 生效 / 双模式 import / create_state 字段齐全）；全量 pytest 零回归；fresh-HOME import 证据写 task-4 md。
  - Commit: `refactor(gateway): 建 state.py 聚合可变全局（保持 monkeypatch 缝）`
  - Recommended task executor category: deep-high

- [x] 5. 建 gateway/seams.py + 更新架构文档
  - What to do: 新建 `gateway/seams.py`：**只做 seam 契约清单，不迁函数**。以常量 + 类型注释列出 15 个稳定函数 seam 名（`route`, `_upstream_post`, `_post_json_with_retry`, `ensure`, `_limits_mgr`, `_hedge_plan`, `_tier_decision`, `_probe_online`, `_probe_all`, `_fetch_upstream_models`, `_exec_modality_tool`, `iter_openai_chunks`, `_registry_save`, `_registry_backup`, `_metrics_flush`）与 12 个数据 seam 名（REG/MODELS/BACKENDS/REG_PATH/METRICS/NOTIFY_STORE/TEAM_HEALTH/MODEL_HEALTH/SESSION_SEEN/RETRY_STATS/METRICS_STATE/netlayer），提供 `SEAM_NAMES` frozenset 与 `assert_seams(module)` 自省函数（检查给定模块是否仍暴露这些名字，供未来拆 routes 时 CI 用）。`docs/ARCHITECTURE.md` 的 §1 模块地图加 state.py/seams.py 两行、§5 债务表标注「地基已建、routes 未拆」、§2 四件套说明补 state/seams。禁止改任何测试行为。
  - Acceptance: `SEAM_NAMES` 覆盖勘探 37 属性名的并集（测试可断言 `set(known_patched) <= SEAM_NAMES`）；`assert_seams(gateway)` 当前返回 True；文档与代码一致（死链 0）。
  - QA: agent 执行：`tests/test_seams.py`（2 测：集合包含 / assert_seams 真）；`docs` grep 死链 0；证据写 task-5 md。
  - Commit: `docs+refactor: seams.py 契约清单 + 架构文档更新`
  - Recommended task executor category: deep-low

- [x] 6. 拆 app.js 为按页 ES 模块（Q2）
  - What to do: 把 `webui/app.js`（3761 行 / 142 函数）拆为 `webui/ui/core.js`（`$`/`$$`/`esc`/`state`/`toast`/`showPage`/轮询调度，导出具名符号）、`webui/ui/pages/{overview,models,teams,blueprints,net,sessions,metrics}.js`（各页 render + wire，import core）、`webui/ui/bind.js`（入口：import 全部页 + boot 调用）。`webui/index.html` 的 `<script type="module" src="app.js">` 改为 `src="ui/bind.js"`；`app.js` 保留为 1 行的重导出兼容壳（`export * from "./ui/core.js"`）以防外部深链引用。**必须**：所有跨模块共享的可变 `state` 只在 core.js 定义一次并导出引用（各页 import 同一对象，禁止复制）；`webui/ui.js`（todo 2/3 修复的 helper 模块）并入 core.js 或保留并由 core 重导出；每个页面的 `refreshXxx` 在 `bind.js` 的 `applyPage` 里按页调用（现有逻辑）。注意 ES module 的 import/export 作用域（非全局脚本），不可依赖隐式全局。
  - Acceptance: 9 个页面逐一打开无 console 错误、功能（切换器/模态编辑/蓝图拖拽/网络动作/规则抽屉）全部保留；每页 DOM 与拆前 golden 截图视觉一致（PIL 对比误差 <2%）；`bun` 逐文件 PARSE OK；`grep -c 'function ' app.js` 显著下降（薄壳）。
  - QA: agent 执行：拆前先为 9 页各截 golden（1440）存 `.omo/evidence/quality-design-uplift/golden/`；拆后逐页截图对比 PIL 像素误差；CDP 收集 console 错误断言 0；对关键交互（模型→提供者切换、蓝图节点拖拽、规则抽屉）做 EVAL 断言。证据写 task-6 md。
  - Commit: `refactor(webui): app.js 拆为按页 ES 模块（core/pages/bind）`
  - Recommended task executor category: deep-high

- [x] 7. 缓存经济学：token 节省额与估算金额（Q3）
  - What to do: `gateway/gateway.py` 的 `GET /api/ui/metrics` 返回体（现有 `cache{cached_tokens,prompt_tokens,hit_ratio}`）扩展：`cache.saved_tokens_usd` 与 `cache.saved_usd_est`。计算：`cached_tokens` 已累计；金额用 registry 里各模型的 `cost`（`input` per-token 或 per-1M，依现有 cost 字段单位）按缓存 token 加权求和——若 cost 单位不统一，则退化为按 hit_ratio × 当期总 spend（METRICS 已有的 cost 字段）估算，并在 UI 标注「估算」。`webui/app.js` 指标页与总览的 cache 磁贴 foot 增加「已省 ≈ N token / ≈ $X（估算）」一行（走 todo 6 后的新模块结构）。不新增 pip 包。
  - Acceptance: `/api/ui/metrics` 返新字段且数值与 cached_tokens 自洽；UI 磁贴显示估算行；无成本字段的模型不计入且不崩；全量 pytest 零回归。
  - QA: agent 执行：`tests/test_cache_economics.py`（2 测：有 cost 加权 / 无 cost 退化）；活体 curl 断言字段存在；截图 metrics-1440。证据写 task-7 md。
  - Commit: `feat(metrics): 缓存经济学（省 token 与估算金额）`
  - Recommended task executor category: deep-low

- [x] 8. 通知事件入库：retry/cooldown/hedge/budget 可回溯（Q3）
  - What to do: `gateway/gateway.py` 的 `_bump_retry`（RETRY_STATS 更新处）、`_record_cooldown`、`_hedge_*` 的决定点、`_authored_budget_exhausted` 调用点，在更新计数后追加 `NOTIFY_STORE.emit(event, severity, provider, model, message)`（event 名固定：`retry_exhausted` / `cooldown` / `hedge_win` / `budget_exhausted`；severity 分别 warn/warn/info/error）。复用既有 notify.py 的 jsonl ring（500 条）与 webhook，不另建存储。`webui/app.js` 通知中心（现有会话页或独立区）加按 event 类型筛选的 chips（全部 / 错误 / 重试 / 限流），列表展示 `neko` 字段里的 attempts/waves/class。注意 notify.emit 是同步落盘，调用处若在热路径需 `asyncio.to_thread` 或确认现有 emit 已是同步轻量（勘探 notify.py:200）——保持首字节延迟不退化。
  - Acceptance: 制造一次 429→重试耗尽，通知中心出现 `retry_exhausted` 条目且带 attempts/class；筛选 chips 工作；首字节延迟对比拆前不劣化 >5%。
  - QA: agent 执行：`tests/test_notify_events.py`（3 测：emit 事件形状 / ring 上限 / 筛选数据字段）；活体制造 429 后 `/api/ui/notifications` 断言新事件；截图通知中心。证据写 task-8 md。
  - Commit: `feat(notify): 弹性事件入库与通知中心筛选`
  - Recommended task executor category: deep-low

- [x] 9. 契约冻结：registry version + REWRITE-STUDY 字段固化（Q4 M0）
  - What to do: (a) `gateway/registry.py` 的 `Registry.save()` 在写盘前递增 `data["version"]`（整数，缺省 0→1），备份文件含旧 version；`load()` 记录但不拒绝低 version（只写日志），为数据面「只接受 version>=本地」预留。(b) `docs/REWRITE-STUDY.md` §4 的五组契约逐字冻结为不可变字段表（编译结果 JSON 的 retry/limits/notify/ctx_range 每个子字段、三个 error.type、SSE 帧、路由键、配置版本），在文首加「冻结于 2026-11-17，改动需 ADR」。(c) `docs/ARCHITECTURE.md` §5 债务表更新：标注本轮已闭合项与剩余 P1（routes 未拆、成本闸等未做）。
  - Acceptance: 写一次 registry 后 version 递增且 `snapshot --compare` 的 aggregate 因 version 变化需单独记账（记入证据，不视为回归）；契约字段与 `bluegraph.compile_graph` 实际输出逐字段一致（agent 写脚本比对）；文档死链 0。
  - QA: agent 执行：`tests/test_registry_version.py`（3 测：递增 / load 兼容 / 备份含旧值）；compile_graph 输出字段 vs 契约表比对脚本；证据写 task-9 md。
  - Commit: `feat(contract): registry version + 数据面契约冻结（M0）`
  - Recommended task executor category: deep-low

- [x] 10. 差分回放工具（Q4 M1，仅 Python 侧自洽）
  - What to do: 新建 `tools/replay_diff.py`：从 `METRICS` 持久化文件（`~/.local/share/neko-olmr/gateway/metrics.json`）与可选的访问日志抽取 (请求 path/body, 上游响应序列) 样本，喂给当前 Python 数据面（直接调用 `policy.classify` + `PolicyEngine.actions_for` + `bluegraph.compile_graph` + 错误形状构造函数）产出结构化 golden 报告（JSON：每条样本的 attempts/waves/error.type/SSE 帧边界）。内置 5 类故障注入语料：持续 429、500、超时、半途断流、慢速首字节（可用 mock，不真打上游）。报告写 `.omo/evidence/quality-design-uplift/replay-golden.json`；`docs/REWRITE-STUDY.md` §6 里程碑表更新 M1=已完成、M2=未开始（Rust 不实现）。**不写任何 Rust/Go 代码，不切流。**
  - Acceptance: 工具可离线跑通（不依赖上游/网络），输出确定性的 golden JSON；5 类故障各产生预期 attempts/waves；同一输入两次运行结果逐字节一致。
  - QA: agent 执行：`tests/test_replay_diff.py`（3 测：golden 确定性 / 5 类故障形状 / 离线无网络）；跑一次产出 golden 文件；证据写 task-10 md。
  - Commit: `feat(tools): 差分回放 golden 工具（M1，不切流）`
  - Recommended task executor category: deep-high

- [x] 11. ocr 线止血入库：multi-tools 半成品安全收编 + 备份清理
  - What to do: 把另一会话遗留的 ocr 未提交改动整理为可提交状态。前置必查：`git diff ocr/mcp_server.py | grep -n 'import multi_tools'` 确认 mcp_server 顶部 import 了 multi_tools → 则 `ocr/multi_tools.py`（未跟踪）**必须同批入库**，否则 mcp_server 启动 import 崩。逐文件 `git add ocr/mcp_server.py ocr/ocr.py ocr/config.json ocr/multi_tools.py`（**禁 `-A`/`.`**，绝不 add 5 个 `.bak-*`）；确认这 4 文件改动自洽（mcp_server 11 工具 dispatch、imggen/imgedit 走网关 images 端点 `IMG_TIMEOUT_S=380`、config 4 新模型键）。清理 5 个 `ocr/*.bak-*`（纯时间戳备份，git 已有等价历史）——用 `rm` 删除工作树文件，不入提交。验证 ocr 层作为 opencode MCP server 可启动：用 `~/.venvs/oxr/bin/python ocr/mcp_server.py` 走一次 JSON-RPC `tools/list` 握手（stdin 喂一行 `{"jsonrpc":"2.0","id":1,"method":"tools/list"}`，stdout 应返 11 工具），确认无 import 错。README.md:144 工具数「5」改「11」并入本提交。
  - Acceptance: 提交后 `git status ocr/` 只剩 `.bak` 删除（另行确认）与 `__pycache__`（忽略）；tools/list 返回 11 工具无异常；config.json 4 新键可被 mcp_server 读取；5 个 .bak 从工作树消失且未入库。
  - QA: agent 执行：tools/list 握手输出（11 工具名列表）+ `git show --stat` 确认 4 文件+README + `git status --short ocr/`（无 .bak、无 multi_tools.py 未跟踪遗留）；证据写 task-11 md。
  - Commit: `feat(ocr): 收编 multi-tools 升级线（11 工具 MCP server + 网关图像端点）`
  - Recommended task executor category: deep-low

- [x] 12. ocr 质量加固：测试覆盖 / 超时阻塞 / 硬编码 / 冗余工具裁定
  - What to do: 在 task-11 已入库基线上加固，全部在 `ocr/` + 新测试。 (a) **测试覆盖**（勘探：0 测试）——新建 `tests/test_ocr_layer.py`，用 mock HTTP（不真打网关/OXR）覆盖：`ocr.ocr_engines()` 健康检查解析、`mcp_server` 的 JSON-RPC dispatch（tools/list 计数、单工具调用成功/失败形状）、`multi_tools.look()` 的 OXR→网关回退路径（mock 8090 返 500，断言回退 chat/completions）、img_gen 的错误截断与落盘。测试解释器用 `~/.venvs/neko-test/bin/python`，注意 ocr 模块依赖（requests/yaml）在该 venv 的可用性，缺则对 ocr 模块用 `sys.modules` 桩或归入可选 skip 并写明。(b) **同步阻塞**：`ocr.py:448/514` 的 `requests` + `IMG_TIMEOUT_S=380` 会卡死 MCP stdio 会话 6 分钟——改为可配置超时（默认降到 60s，env `OCR_IMG_TIMEOUT_S` 覆盖）+ 超时返回结构化 MCP error 而非挂起；`multi_tools.look` 的 OXR 调用同理设短超时（5s）再回退。(c) **硬编码**：`multi_tools.py:62/125/253` 三处 `"agnes-3.0-flash"` 提为 `config.json` 的 `fallback_model` 键（缺省仍 agnes-3.0-flash），读取走既有 config 加载函数。(d) **冗余工具裁定**：`ml_process`（multi_tools.py:196）是 reserved stub（`wired=False`）——**保留但在 MCP schema description 明确标注「预留/未接线，调用返回 reserved=true」**，避免下游误用；不删除（保留契约）。(e) README.md 工具表补全 11 工具一行说明。
  - Acceptance: `tests/test_ocr_layer.py` 全绿（happy+失败+回退）；tools/list 握手仍 11 工具；img_gen 超时 ≤60s 返结构化错误不挂起；`grep -c 'agnes-3.0-flash' ocr/multi_tools.py` 应为 0（移到 config）；全量 pytest 零回归。
  - QA: agent 执行：新测试文件运行结果 + tools/list 输出 + grep 计数 + 超时行为实测（mock 慢响应断言 60s 内返回错误，用 monkeypatch 缩短超时到 0.2s 做快测）；证据写 task-12 md。
  - Commit: `test+fix(ocr): 测试覆盖/超时可配/去硬编码/预留工具标注`
  - Recommended task executor category: deep-low

## Final verification wave

- [x] F1. 全套测试与语法门零回归
  - `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q` 期望 ≥740 passed / 4 skipped / 0 failed（新增测试后总数应上升，含 ocr 测试）；`bun` 对 webui/ 全部 js 逐文件 PARSE OK；`py_compile` 对 gateway/*.py 全绿；`~/.venvs/oxr/bin/python -m py_compile ocr/*.py` 全绿。证据：命令原文 + 退出码 + 末尾统计行。
  - Recommended task executor category: unspecified-high

- [x] F2. 活体 API 冒烟（生产网关，只读）
  - restart `llm-gateway.service` 后：`/health`=200、`/v1/models`=45、`/GP/v1/models`=25、`/api/ui/metrics` 含 cache.saved_usd_est、`/api/ui/notifications` 含新事件字段、`/api/ui/registry` version 已递增、`ss :8317`=0。证据：curl 原文 + HTTP 码 + 关键 JSON 字段。禁止改 registry（version 递增是 save 副作用，记账即可）。
  - Recommended task executor category: unspecified-high

- [x] F3. 前端全页 × 三视口 × 交互视觉验收
  - 对 9 页各截 1440×900 暗色 + 390×844 亮色 + 总览三主题，PIL 采样亮色暗像素 <1%；CDP 收集 console 错误断言 0；对关键交互（模型↔提供者切换、蓝图拖节点+校验、规则抽屉、通知筛选、指标窗口切换）做 EVAL 断言。证据：截图路径 + PIL 比例 + console 输出。
  - Recommended task executor category: unspecified-high

- [x] F4. 理想态条款逐项对账
  - 建一张对账表：每个 §0 理想态条款（无 FOUC/三主题一致/骨架空态 aria/错误不 500/事件循环不阻塞/一处改全生效/app.js 已拆/测试缝零改）→ 对应 todo 与证据路径，全部 PASS。
  - Recommended task executor category: unspecified-high

- [x] F5. 文档真值与工作树卫生
  - `docs/ARCHITECTURE.md`/`DESIGN-LANGUAGE.md`/`REWRITE-STUDY.md`/`IDEAS-SYNTHESIS.md`/`README.md`（工具数 11）与代码一致（死链 0、行号/函数名 grep 命中）；工作树只剩 `?? .omo/notepads/`（scratch），ocr/ 线已全部入库、5 个 `.bak-*` 已清理、无未跟踪遗留；本计划产出全部已提交且无 `*.bak-*` 误入库。
  - Recommended task executor category: unspecified-high

## 6. 已决不做（Deferred，非本计划范围）

- routes/*.py 拆分（Q1 只建地基）、成本闸/会话粘性档位/OpenAPI scope（Q3 未选）、Rust/Go 实现与切流（Q4 只 M0/M1）、网络层 cutover、视频余额充值。
- ~~ocr/ 归属~~ 已纳入 Wave 6（owner「碰 ocr」，2026-11-17）。
