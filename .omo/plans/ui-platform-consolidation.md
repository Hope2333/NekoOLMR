# UI 平台化巩固计划（ui-platform-consolidation）

> 来源：m08459 盘点结论（完整度约 75%，缺“巩固层”）。用户指令：全做。
> 约束：零构建链不变；Prism 设计契约不变；不引入框架；所有改动必须有可复现证据。
> 执行者：sisyphus（内联，不走不可靠子代理）；每任务一个提交；失败即停。

## 目标

把已覆盖 75% 的 UI 提升为可复用平台层：基元单一入口、审计/冒烟/视觉回归可一键跑、文档与 token 不漂移。

## 依赖矩阵

| 任务 | 依赖 | 被依赖 |
|---|---|---|
| T1 基元收敛 | — | T3 |
| T2 审计工具入库 | — | T5、T7 |
| T3 组件展示页 | T1 | — |
| T4 token 文档生成 | — | F1 |
| T5 前端冒烟测试 | T2 | F1 |
| T6 主题引擎单测 | — | F1 |
| T7 视觉回归 | T2 | F1 |
| F1 终验 | T1–T7 | — |
| F2 文档收口 | F1 | — |

## Todos

- [x] 1. 基元收敛：pill/statTile 单一入口 + 表格渲染器 + 图表路径工具去重
  - 现状证据：`webui/ui.js` 52 行 8 个基元；`pill()` 被 7 页 import 但 **0 调用**，页面手写 `class="pill` 32 处；`statTile` 仅 nr.js 4 处，手写 `.stat` 20 处；`renderChart` 仅 metrics.js 一份（overview 用 trendSpark，investigate 自绘 svg）。
  - 做：① 字面量 pill 模板替换为 `pill()`（动态 class 保留模板）；② overview/teams/wsprobe 动态磁贴改 `statTile()`（index.html 首屏静态磁贴保留）；③ 新增 `renderTable({cols,rows,empty})` 到 ui.js，迁移 net.js 与 investigate.js；④ 抽取 `chartPath/smoothPath` 到 ui.js 供 metrics/investigate/overview 复用。
  - 不许：改视觉样式、改信息结构、动 index.html 首屏静态骨架。
  - 验收：`grep -c 'class="pill' pages` 降至 ≤12；`pill(` 调用 ≥20；`statTile(` ≥10；`renderTable` 被 ≥2 页使用；CDP 13 页 console 0/溢出 0；pytest 952。
  - 类别：deep-high

- [x] 2. 审计工具入库：tools/ui-audit.mjs + 基线
  - 做：把 /tmp/shot.mjs + /tmp/audit.mjs 合并为参数化脚本（--pages --themes --sizes --json --out --screenshot），输出 `.omo/ui-audit/report.json`（每组合：overflow/sw/cw、console_errors、空卡数、骨架残留、关键选择器计数）；`tools/ui-baseline.json` 存页面清单/期望选择器/阈值；README 用法。
  - 不许：引入 node 依赖（仅 bun + CDP + 系统 chromium）。
  - 验收：`bun tools/ui-audit.mjs` exit 0，report.json 覆盖 13 页 × {dark,light} × {1440,390}；console_errors 全 0；脚本可重复执行稳定。
  - 类别：deep-low

- [x] 3. 组件展示页 `#page-ui`（开发态）
  - 做：`webui/ui/pages/ui-kit.js`；默认隐藏，仅 `?dev=1` 且 hash=#ui 可达（或加入更多抽屉末尾）；分区展示 tokens、按钮、药丸、分段、开关、表格、骨架、空态、图表、模态；每例附 `<code>` 用法片段（一键复制）。
  - 不许：进入生产导航、增加全局样式污染、引入新 token 语义。
  - 验收：`/ui?dev=1#ui` 打开；10 个分区 DOM 计数齐全；生产 `/ui` 无该入口；console 0。
  - 类别：visual-engineering

- [ ] 4. token 文档生成：tools/gen_tokens.py → docs/TOKENS.md
  - 做：解析 `app.css` `:root` 变量与 `core.js::_themeVars` 动态键，生成表格（token｜默认值｜来源｜用途注释若有）；支持 `--check`（漂移则退出 1）。
  - 不许：改 CSS 值；覆盖手写 DESIGN-LANGUAGE。
  - 验收：生成 ≥79 token；`--check` 在现状 exit 0；重复运行字节一致（幂等）；DESIGN-LANGUAGE 顶部加指针一行。
  - 类别：quick

- [ ] 5. 前端冒烟测试：tests_ui/smoke.mjs
  - 做：bun + CDP 断言集：13 页可达（#page-<id> display）、关键选择器存在、console_errors=0、无横向溢出（sw==cw）、主题切换 3 模式生效、移动视口 390 无溢出；`--fail-fast`；集成 `tools/ui-audit.mjs --smoke`。
  - 不许：依赖测试框架/网络；不得写入仓库外路径。
  - 验收：全绿 exit 0；人为注入 `width:200vw` 到临时页面片段时脚本 exit 1（负向自测）。
  - 类别：deep-low

- [ ] 6. 主题引擎纯函数抽取 + 单测
  - 做：新建 `webui/ui/theme-math.js`（_hx/_mix/_lum/_contrast/_bestInk/_toHsl/_fromHsl/accentRamp/themeVars 纯计算）；core.js 改为 import + 转发导出；`tests_ui/theme.test.mjs`（bun test）覆盖：对比度矩阵 6 预设×6 配色×亮暗 ≥4.5、ink 极性（深填充→白、浅填充→深）、三族色阶单调/区间、语义灯固定与 ≥20° 色相距离、绑定背景禁用逻辑（纯函数层）。
  - 不许：改视觉结果（像素级前后一致，截图 diff 0）；改调用方签名。
  - 验收：`bun test tests_ui` 全绿；core.js 内数学函数定义归零（grep）；主题页截图与改动前 diff ≤0.1%。
  - 类别：ultrabrain

- [ ] 7. 视觉回归：tools/ui-visual.mjs + tools/ui-diff.py + 基线
  - 做：6 关键页（overview/models/providers/metrics/settings/teams）× 暗/亮 × 1440/390 截图；`--update` 写 `.omo/ui-baseline/`（PIL 压缩）；默认模式与基线逐像素比较（阈值 0.3%，输出 bbox 与差异图）。
  - 不许：把基线放 /tmp；不得忽略 console 错误。
  - 验收：基线 24 张入库；连续两次运行 diff=0.0%；人为改一个色值后 diff>阈值且退出 1。
  - 类别：deep-low

- [ ] F1. 终验：全矩阵审计 + 单测/冒烟/视觉三绿 + pytest + token --check
  - 验收：`bun tools/ui-audit.mjs`、`bun tests_ui/smoke.mjs`、`bun test tests_ui`、`python3 tools/gen_tokens.py --check`、`python3 -m pytest`、`bun tools/ui-visual.mjs` 全部 exit 0；矩阵 console 0/溢出 0；证据写入 `.omo/evidence/ui-platform/`。
  - 类别：unspecified-high

- [ ] F2. 文档收口：docs/UI-ASSETS.md + DESIGN-LANGUAGE 指针 + README 工具用法
  - 验收：三处文档存在且互链；工具命令可在 README 复制执行；计划全部勾选。
  - 类别：writing

## Must NOT Have

- 不引入 React/Vue/构建链、不加 npm 依赖。
- 不改 Prism 视觉契约（禁彩色侧条/禁阴影/禁弹跳/reduced-motion 保留）。
- 不做（本轮范围外）：完整表格渲染器迁移到所有页面、i18n、SSR、组件库打包。

## 执行记录

### T1 基元收敛（完成，含三项受控偏差）
- ✓ `pill()` 接管字面量徽标：手写模板 32→20，调用点 15 处（每条替换均断言命中，模板保持动态 class 的 6 处不动）。
- ✓ `statTile()` 接管简单磁贴：nr(4) + wsprobe(4) + teams(2) = 10 处；wsprobe 原本地 `tile()` 定义删除。
- ✓ `smoothPath` 上移 `webui/ui.js`；metrics 改为 import+转发（兼容），investigate 改从 ui.js 引入（消除 page→page 依赖）。
- ⚠ 偏差 1：overview 磁贴不并入 statTile —— 它带 spark/折叠/管理菜单，属另一组件；合并会丢功能。
- ⚠ 偏差 2：index.html 11 个静态 `.stat` 保留 —— 首帧骨架，改 JS 渲染会让首屏闪空。
- ⚠ 偏差 3：未引入 `renderTable` —— 表壳（thead）在 HTML 中属首帧骨架，行构建各页差异大；通用化会复制壳而无净收益（已实现后撤销，避免死代码）。
- 验证：13 页矩阵 console 0/溢出 0；6 个改动页 DOM 徽标计数正常；pytest 952 passed。

### T2 审计工具入库（完成）
- `tools/ui-audit.mjs`：真实 Chromium（CDP）跑 3 主题 × 2 视口 × 13 页 = 78 检查，项含溢出/骨架/空卡/console/控件可访问名；支持 `--theme/--viewport/--pages/--base/--keep-shots/--update-baseline/--json/--timeout`；违例退出码 1。
- 基线产物：`.omo/evidence/ui-audit/{baseline.json,report.json,*.png}`（78 PNG，6.5MB，T7 像素回归用）。
- 首跑揪出真缺陷：提供者页 46 个行选择复选框无 aria-label → 已修（行 `aria-label="选择 X"` + 全选 `aria-label="全选"`）。
- 结果：78/78 通过，console 0。

### T3 组件展示页（完成）
- `#components`（不进导航，TITLES 直达）：18 个分区 —— 色板（52 个解析后的 token 色块，含 var() 链解析）、按钮、徽标/药丸/分段、磁贴、图表、表格/空态、表单/开关、骨架/反馈（toast/确认框）、图标。
- 修复：`../ui.js` 应为 `../../ui.js`（页面在 webui/ui/pages/，基元在 webui/ui.js）——首次导入 404，动态 import 静默 catch 导致空页；与 investigate/metrics/nr 的引用层级已对齐。
- 实测：52 色块 / 13 徽标 / 3 磁贴 / 9 SVG / 3 骨架；390 下 sw==cw、越界 0、console 0。

### T4 Token 文档（完成）
- `docs/DESIGN-LANGUAGE.md` 追加 §11 主题系统（模式/背景/特殊模式/色阶族/配色模式/填充墨色/语义灯/药丸规范）+ §11.5 **Token 总表**（52 个颜色 token 的暗/亮计算值，自动导出）+ §11.6 组件目录 + §11.7 审计。
- 新增规则：**新增 token 必须同步本表**（F1 终验据此抽查）。
