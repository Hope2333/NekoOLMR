# UI 资产总览（平台化后的结构索引）

> 新增/修改 UI 前先读本页 + `docs/DESIGN-LANGUAGE.md`；token 表见 `docs/TOKENS.md`（自动生成）。

## 分层

| 层 | 文件 | 职责 |
| --- | --- | --- |
| 基元 | `webui/ui.js` | `$`、`$$`、`esc`、`pill()`、`statTile()`、`emptyRow()`、`skeleton()`、`probeToast()`、`smoothPath()` — 无业务、无 fetch |
| 壳/主题 | `webui/ui/core.js` | 路由与页面切换、主题应用（DOM）、分段药丸定位、镜像 tabs、toast/dialog、`jsonFetch`、轮询调度 |
| 主题数学 | `webui/ui/theme-math.js` | 纯函数：预设/色板/色阶/`themeVars()`/对比度与墨色；**无 DOM，可单测**（`bun test tests/ui/`） |
| 页面 | `webui/ui/pages/*.js` | 15 个页面模块（overview/models/providers/keys/teams/sessions/metrics/analysis/investigate/blueprints/net/nr/wsprobe/components/…） |
| 样式 | `webui/app.css` | 设计 token（`:root` / `[data-theme]`）+ 组件类；禁止 box-shadow、彩色侧条 |

## 设计语言包（独立项目）

- 位置：`~/Projects/neko-ui-design`（README / SPEC.md=Simple v1 契约 / themes=35 套 JSON / reference=壳层截图）。
- 代码侧：`webui/ui/designs.js`（SHELLS×SKINS×PRESETS）→ 外观页「设计语言」下拉切换。

## 约定

- 新 token 只加在 `app.css` 的 token 段 → 运行 `python3 tools/gen_tokens.py` → `docs/TOKENS.md` 同步更新（`--check` 失败即 CI 红）。
- 新页面：`index.html` 加 `<section class="page" id="page-x">`（与其它 page 平级）→ `TITLES`、`nav` 按钮、`applyPage` 分支；随后跑审计确认检查数扩展到新页（把页名加入 `tools/ui-audit.mjs` 的 `ALL_PAGES`——缺漏会被 `tests/ui/audit-contract.test.js` 契约拦下）。
- 视觉状态只用 token 表达式（`color-mix` / `var()`），不写死色值；选中填充统一 `--primary-fill` / `--on-primary-fill`。

## 工具与门禁

| 命令 | 作用 |
| --- | --- |
| `node tools/ui-audit.mjs` | **213 检查**：(15 路由 + 7 设置面板) × 暗/亮/跟随系统 × 1440/834/390 + 15 结构卫生，溢出/骨架/空卡/console/控件可访问名；`--keep-shots --out DIR` 保留截图，`--update-baseline` 更新基线 |
| `node tools/ui-visual-diff.mjs` | 重拍并与基线逐像素比对；默认跳过实时数据页；退出码 2 = 超阈值 |
| `python3 tools/gen_tokens.py [--check]` | 生成/校验 `docs/TOKENS.md` |
| `scripts/smoke.sh [--with-ui]` | 端点冒烟（可选追加 UI 审计） |
| `bun test tests/ui/` | 主题纯函数单测（13 测 / 254 断言） |
| `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q` | 后端全量 |

## 证据

- 审计基线：`.omo/evidence/ui-audit/`（baseline.json + 78 PNG）
- 组件展示：`#components`（深链直达，不进导航）
