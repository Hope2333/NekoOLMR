# 配置/文档漂移审计 Round 5（2026-12-20，HEAD 4f82b2c）

范围：文档↔代码漂移、配置漂移、死代码、TODO 标记、依赖/门禁覆盖。方法：registry/opencode.json/oml.json 全量 JSON 解析 + 文档声称逐条 grep 对账 + pytest/bun 实跑（1076 passed / 186 tests）。只读，未改代码。

## P1（会误导/风险）

1. `~/.config/opencode/opencode.json:1491,1520` → neko-olmr 段挂了 `agnes-2.5-pro` / `agnes-2.5-pro-theta`，registry 三处（models/image_models/providers）均无（只有 pro-alpha/pro-beta，见 registry.json:883/961）；宿主选中即 404。建议：删两条或改指 pro-alpha。
2. `~/.config/opencode/oml.json:52,152,166` → `neko-olmr/sensenova-6.9-flash-lite` 在 registry 全量解析中 0 命中（全仓 grep 亦无）；命中 3 处 = `agents.librarian` + `categories.writing` + `categories.unspecified-low`（无 fallback 链绕行），三处主模型不可路由。建议：改指 `sensenova-6.8-flash-lite`（在 registry）或注册 6.9-flash-lite。
3. `docs/FOLLOW-UP-PLAN.md:43` → 前置事实「net/ 尚未迁入 NekoOLMR（ls NekoOLMR/net 不存在）」过期：net/ 已迁入（提交链 c63e684→da470f3，netctl/全套在 HEAD）。建议：该条改标「已完成」或删。
4. `README.md:22` → 「在线：sensenova/agnes/bailing/openrouter/modelscope/opencode-go」过期：registry providers 实为 3 家（token-sensenova-cn / apihub-agnes-ai-com / generativelanguage-googleapis-com）；bailing 等 4 名在 dfd75f1「以 opencode.json 为真值重建在线段」时已剔除，且漏了 google。建议：改「sensenova / agnes / google 三家」。
5. `README.md:15,109` → WebUI「总览/模型/会话/指标四页」「模型（23 条）」过期：index.html 实为 14 个 page div（ui/pages/ 14 模块），registry 45 模型 + 7 图像模型。建议：更新页数与条数。

## P2（卫生）

6. `docs/DEVELOPING.md:24-26` → 基线数字过期：pytest「1023 passed」实 1076 passed/5 skipped；bun「175 tests」实 186（14 文件）；ui-audit「117 项」实 126（3 视口×3 主题×14 页）。建议：按本次实跑刷新。
7. `README.md:180` → 「78 项 UI 审计」过期（78 是 d22117c 入库基线 2 主题×13 页；现 126）。建议：改 126 或注「随页面数变」。
8. `docs/PROVIDERS-TEAMS.md:116` → 「neko-olmr 49」过期：opencode.json neko-olmr 段实 53 条（含 P1-1 两条过期）。建议：删 P1-1 后改 51。
9. `docs/ARCHITECTURE.md:22` → 「webui/app.js ~3,000 行·9 页」与同文件 L70「已拆分为 2 行壳（06781c5）」自相矛盾；app.js 现实为 2 行 `export * from ./ui/core.js`。建议：L22 同步改。
10. `docs/ARCHITECTURE.md:89` → 语法门禁式 `bun -e "new Function(readFileSync('webui/app.js'))"` 对 ESM 壳必炸（export 在 Function 体非法）。建议：改 `bun build webui/ui/bind.js --no-bundle` 或 node ESM import 检查。
11. `.omo/boulder.json` → 指向 registry-provider-teams：completed=25 > total=20、计划文件 0 未勾、registry v2 已稳定——计划实际完成，ledger 仍 status="executing"（2026-11-15 起）。建议：收口或指向下一计划。
12. `gateway/netctl.py:29-30,59,136` → 注释「wait_ready 读上游 nekorouter 缺省 state 路径，故本模块不调用」过期：`net/process.py:127` wait_ready 已改读 `constants.STATE_DIR/run/state.json`（与其 docstring 一致，地雷已拆）。建议：删「绕开上游路径」理由，保留「生产不调用」。
13. `webui/ui.js:30` → `capsuleNote` 导出（配套 CSS 注释 `webui/app.css:3285`）全仓 0 调用方——唯一证实的 webui 死导出。建议：删函数+CSS 注释。
14. `tools/check.sh:22` → py_compile 覆盖漏 `pvl/*.py`、`oxr-serving/*.py`、`tools/*.py`（11 个脚本）；网关离线时 ui-audit SKIP 后 webui JS 无任何语法门禁。建议：补 py_compile 范围 + 加一条离线 JS 语法检查。
15. `docs/REGISTRY-SCHEMA.md` → 无 `settings` 段章节：registry 8 个 settings 键的 spec 实际在 `gateway/gateway.py:8054-8077`（13 键，含 env 映射）；registry 侧 8 键全部在 spec 内、**无孤儿键**（已核）。建议：文档补 settings 表或指向 gateway.py。
16. `docs/FOLLOW-UP-PLAN.md:37,55,60` → 引用 `webui/app.js`（「app.js 渲染」「webui/{index.html,app.js}」）过期：网络页实为 `webui/ui/pages/net.js`（06781c5 模块化后）。建议：改指 ui/pages/。
17. `gateway/gateway.py:3018` vs `:3581` → `_post_json_with_retry` 与 `_open_stream_with_retry` 共享约 40 行 route/ensure/限流/退避骨架（json/流式两个变体，非死代码）。建议：抽公共骨架，P2 重构。

## 存疑（未证实，不下结论）

- 「旧 nekorouter 兼容路径」：未见独立死兼容层——`gateway/plugin_nekorouter.py` 是活动插件（registry plugins: [nekorouter, wsprobe]），`net/log.py:261` 注释表明落盘已收口本仓 state 目录。若指他处请给线索。
- 「被取代的旧函数」：gateway 全量 grep「取代/替代/弃用/不再使用」仅 `gateway.py:448` 一条 T1 旧阈值历史注释，无函数级死码。
- 兼容期条目（今日 12-20 均仍有效，**不是**当前漂移）：`registry.json:664-666` sensenova-6.8-flash「兼容至 2026-12-28」；`registry.json:1715,1726` u1.5-lite/u1.5-fast「2026-12-24 前重定向 u1.6-lite」——两条均有设计内到期日，逾期未清理才升 P1。
- webui index.html 14 页中是否存在无 JS 引用的 DOM id：未做静态分析，不判。

## 已证实干净（防重报）

- TODO/FIXME/XXX 全仓（排除 .omo）0 条；`net/linkparser.py:652`/`tests/test_net_linkparser.py:831` 的 `\uXXXX` 是转义说明文字，非标记。
- registry teams/graph 成员 model 引用全部可解析（无孤儿）；空成员 teams（online_groups/主力/备用/多模态/长文）为 policy/tag 设计。
- oml.json 模型引用共 5 个不同值，仅 sensenova-6.9-flash-lite 不可解析（见 P1-2）；legacy OMO 名 hephaestus/metis/multimodal-looker 与归一名模型一致、无分歧。
- DSH `~/.dsh/settings.yaml.imported` neko-olmr 4 模型（6.9-flash/deepseek-flash/agnes-3.0-flash/6.8-flash-lite）全在 registry → 无漂移。
- `gateway/gateway.py` 45 处 print 全部是活的心跳/路由日志（无 logging 模块，stdout 即日志）——「45 处 print 是死代码」假设已否证。
- `net/process.py:127` wait_ready 生产零调用（仅 `tests/test_net_process.py:159` 测试调用），属 test-only 非地雷。
- requirements.txt 无缺包/多包：aiohttp 仅 `net/preflight.py:70` 白名单登记、确无直接 import（注释准确）；torch 为 pvl 可选且已注明。
- OCR MCP 11 工具（look/nl_process/ml_process/multi_engines/ocr_batch/ocr_engines/ocr_oxr/ocr_paddle/ocr_pvl/img_edit/img_gen）与 README:144 一致；ocr/config.json 端口 8000/8090/8094 与文档一致。
- `config/net.json`（7890/9090/mihomo_bin）与 docs/NET-LAYER.md 一致；「NEKO_NET_DISABLED=1 降级位、cutover 未执行」描述与生产一致。
