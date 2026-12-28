# UI 框架共享规矩（UI-FRAMEWORK）

> 面向所有改 `webui/` 的人/代理。视觉风格以 `docs/DESIGN-LANGUAGE.md`（Prism）为准；本文管**代码归属与复用纪律**。
> 立规矩动机：系统已先后落地 35+ 主题、14 壳层、多代组件（seg/mtab/pill/磁贴/日历选择器/overlay/图表/表格…），
> 出现了多处手写重复、漏 `seg-hl` 导致药丸文字不可见、同一弹层关闭行为不一致、同一 `fmtBytes` 两套口径等问题。
> 规矩只有一条总纲：**每个 UI 行为只有一个共享实现；页面只调用，不复制；修一处就扫全仓。**

## 1. 分层与真源（文件归属）

| 层 | 文件 | 放什么 | 不放什么 |
|---|---|---|---|
| 壳 | `webui/index.html` | 页面骨架、静态锚点 id、静态控件 | 不写业务逻辑 |
| 样式 | `webui/app.css` + 主题引擎 | token、组件类、3 视口响应 | 不写颜色字面量以外的 magic 值（用 `--` 变量） |
| 共享小件（纯函数） | `webui/ui.js` | 无状态/无请求、参数 → 标记片段的构造器与格式化 | 状态、fetch、事件监听 |
| 跨页交互原语 | `webui/ui/core.js` | overlay 栈、seg 定位、导航/主题、弹窗外壳 `openOverlay/closeOverlay`、`wire*` 类 | 页面专属业务 |
| 纯逻辑 | `webui/ui/pure.js` | 无 DOM 的判定/推导（可 bun 单测） | DOM 查询 |
| 数据/图表计算 | `webui/ui/chart-data.js` | 范围解析、查询串拼装、桶聚合、金额/汇率格式 | DOM 与 fetch |
| 范围选择器 | `webui/ui/calendar-picker.js` | 日历弹层的纯函数 + `mountRangePicker` | 页面状态存储 |
| 导出 | `webui/ui/export.js` | CSV/文本构建与下载 | 页面数据抓取 |
| 页面 | `webui/ui/pages/*.js` | 取数、渲染、事件绑定 | **跨页复用的构造器/格式化（一律上移）** |

**判定法**：一个函数被 ≥2 个页面用、或被 tests/ui 单测 → 必须上移到上表对应层，页面只 import。

## 2. 强制规矩

- **R1 分段切换器（.seg）**：静态 HTML 必须含 `<span class="seg-hl" aria-hidden="true"></span>`；动态生成一律用 `segHTML()`（自动带 `seg-hl` + `data-val` + `aria-selected`），行为绑 `syncSeg(seg, val)` / `wireSeg(seg, cb)`。**禁止**：手写 `<div class="seg">` 不带 hl；自写高亮定位；按钮漏 `data-val`。
- **R2 时间范围**：日历选择一律 `mountRangePicker(rootEl, { btn, pop, idPrefix, onChange })`（泛化选择器，不写死 `#mq-*`）；状态存 localStorage 的 JSON；解析用共享纯函数（`parseMqRange`/`parseUsageRange` 类）；查询串用 `mqMetricsQuery`/`usageMetricsQuery` 等拼。**禁止**：另起第二套日历；页面私拼区间串。
- **R3 弹层（overlay/drawer/modal）**：开合只走 `openOverlay(el, focusSel)` / `closeOverlay(el)`（overlay 栈负责 Esc、Tab 焦点陷阱、滚动锁、焦点归还、关闭动画）。关闭接线统一 `wireOverlayDismiss(el, closeSel)`（或让处理器用 `overlayDismissed(target, el, closeSel)`）：**backdrop 点击 + 关闭键选择器**两件事一次做完。**禁止**：每页手写 `if (ev.target === ov || ev.target.closest("[data-*-close]"))`；只绑关闭键不绑 backdrop（如模型属性抽屉缺 backdrop 关闭）。
- **R4 空态/加载**：表格空态一行 `emptyRow(cols, text)`；加载占位 `skeleton(n, mod)`。**禁止**：手写 `<td colspan=N class="empty">…</td>`（colspan 错配是高频 bug）。
- **R5 金额**：一律 `fmtMoney` / `symbolForCurrency`（`chart-data.js`）+ 当前结算币种/汇率（`/api/ui/billing`、`/api/ui/settlement`）；原生币种金额用 `byCurrencyRows`。**禁止**：写死 `$`/`¥`。
- **R6 格式化单源**：字节 `fmtBytesDec(n)`（十进制容量，存储口径）/`fmtBytesBin(n)`（二进制，内存口径）；相对时间 `fmtAge(ts, nowSec)`；整数 `fmtInt`；上下文 `fmtCtx`；时延 `ms()`/`fmtMs` 用现有；数值列加 `tabular-nums`。**禁止**：页面再定义同名函数（现有 `metrics.js`/`storage.js` 两套 `fmtBytes/fmtAge` 须迁移）。
- **R7 视觉 token**：颜色/间距/圆角/字号只用 CSS 变量；层次靠色调**禁 box-shadow**（仅 `focus-visible` 光环与 `docs/DESIGN-LANGUAGE.md` 列明的例外可 shadows）；**禁彩色侧条/彩描边/强调下划线**；**禁 emoji 图标**（内联 SVG）；动效只作用 `transform/opacity`，用 `--dur*`/`--ease*` 且 `prefers-reduced-motion` 有兜底；不使用弹跳。
- **R8 一次修一类（模式修复）**：修一处 UI 缺陷时必须 `grep` 全仓同模式并一起修；≥3 处重复立即抽共享件；改动记录写进 commit message 与本文 §5 记录表。
- **R9 共享新增流程**（五步，缺一不可）：① 先 grep 是否已有 → ② 纯函数进 `ui.js`/`pure.js`/`chart-data.js`（必须导出 + bun 单测）→ ③ DOM/交互进 `core.js` 并补导出清单 → ④ 页面只调用 → ⑤ 更新 `docs/DESIGN-LANGUAGE.md §11.6` 与本文件 §4 原语目录。
- **R10 门禁**：`bun test tests/ui/` 全绿；`bash tools/check.sh` 输出 `CHECK OK`（py_compile + pytest + bun + webui JS 语法门 + ui-audit）；改视觉/布局时还需 CDP 实测 3 视口（1440/834/390）× 亮/暗：无水平溢出、console 0 错、截图入 `.omo/evidence/`。`tools/ui-audit.mjs` 是必过审计（违例退出码 1）。
- **R11 测试契约**：新增/修改共享纯函数必须有 tests/ui 用例（不许只断言源码字面，除非是结构锚点契约）；页面结构 id 断言保留在 tests/ui/*.test.js。
- **R12 负向清单**（与 `docs/DESIGN-LANGUAGE.md §9` 一致）：渐变紫蓝 hero、大面积玻璃拟态、neon glow、卡片套卡片、emoji 图标团、装饰性粒子/插画。
- **R13 超长内容防破限（溢出防线）**：可换文本容器统一 `overflow-wrap: anywhere`（`.page` 已设）；`.pill` **徽章**默认允许换行（`max-width:100%; min-width:0; white-space:normal; overflow-wrap:anywhere`），**禁止**在 `.pill` 徽章上只写 `nowrap`；切换按钮药丸只在 `.pills .pill` 内生效（`nowrap`），**禁止**再写无作用域 `.pill{}` 按钮覆盖（会顶破徽章，历史根因）；`.seg`/`.pills` 必须 `min-width:0`（flex 子项 `min-width:auto` 会压过 `max-width:100%`）；grid 列缺 `minmax(0,1fr)`、flex/grid 行长文本子项缺 `min-width:0`/`flex-wrap` 是溢出源；超长徽章必须有兜底（换行或含 max-width 的截断），禁止无上限 `nowrap`。悬浮提示条（`.spark-tip`/`.chart-tip`/`.hist-tip`）绝对定位 + clamp left 必须 `width:max-content`（否则 width:auto 走 shrink-to-fit，越靠右可用宽度越小 → 正反馈压窄 → 文字竖排向上越界）；测试锁：`tests/ui/overflow-guard.test.js`、`tests/ui/tip-clamp.test.js`。
- **R14 列表组件（表格 ↔ 卡片自适应）**：任何可能超宽的数据表外层 `.table-wrap` 加 `data-list-auto` 与 `data-list-min`（=表格 CSS min-width，如 960）；窄于它时 `ui/list-view.js` 的 `wireAutoList` 自动给包装器加 `.is-cards`，`td[data-label]` 由表头自动标注、CSS `::before` 显示字段名。禁止用媒体查询写死卡片样式（宽度由容器决定而非视口）；禁止手工给每个 td 写 data-label（一律由 labelTable 从 thead 生成）。新列表接入 `bind.js` 的 `wireAutoList()` 一次即可；测试锁 `tests/ui/list-view.test.js`。

## 3. 共享原语目录（改 UI 前先查这里）

| 类别 | 名字 | 位置 | 用途 |
|---|---|---|---|
| 查询 | `$` `$$` `esc` | `ui.js` | DOM 查询 / 转义 |
| 语义 | `pill(text, cls)` | `ui.js` | 状态/语义徽标 |
| 磁贴 | `statTile({label,value,unit,foot})` | `ui.js` | 统计磁贴 |
| 表格 | `emptyRow(cols, text)` | `ui.js` | 空态行 |
| 加载 | `skeleton(lines, mod)` | `ui.js` | 骨架占位 |
| 探活 | `probeToast({ok,total,failed})` | `ui.js` | 批量探活文案/级别 |
| 折线 | `smoothPath(points)` | `ui.js` | 平滑 SVG path |
| 分段切换器 | `segHTML(opts)`（新增） | `ui.js` | 构造 `.seg` 标记（带 hl） |
| 弹层关闭 | `overlayDismissed(target, el, closeSel)`（新增） | `ui.js` | 判定点击是否关闭 |
| 列表组件 | `listViewMode` / `labelTable` / `wireAutoList` | `list-view.js` | 表格/卡片自适应（R14） |
| 格式化 | `fmtBytesDec` `fmtBytesBin` `fmtAge` `fmtUptime`（新增） | `ui.js` | 字节/时间（单源） |
| 弹层开合 | `openOverlay/closeOverlay/wireOverlayDismiss` | `core.js` | overlay 栈 + backdrop/关闭键接线 |
| 分段行为 | `syncSeg/wireSeg/positionSegHl/positionAllSegs/ensureSegHl` | `core.js` | 高亮定位与点击同步 |
| 对话框 | `askConfirm/askText/finishDialog` | `core.js` | 确认/输入对话框 |
| 提示 | `toast(msg, kind)` / `applyTheme/applyShell/applyPage` | `core.js` | — |
| 全局范围 | `parseMqRange/mqRangeSecs/mqMetricsQuery/mqHistoryQuery/histBucketFor` | `chart-data.js` | 主图范围 |
| 用量范围 | `parseUsageRange/usageRangeSpec/usageMetricsQuery/usageAnalysisQuery/usageRangeLabel` | `chart-data.js` | 平台用量范围（跟随/自定义） |
| 金额 | `fmtMoney/fmtMoneyIn/symbolForCurrency/fmtRate` | `chart-data.js` | 结算币种展示 |
| 成本 | `costMatchLabel(match)`（新增） | `chart-data.js` | 参考价匹配类型中文标签（精确/前缀/包含/相似） |
| 聚合 | `usageTotals/usageDaily/usageDailyMax/usageRows/usageDailyColumns/byCurrencyRows/budgetState` | `chart-data.js` | 用量/结算派生 |
| 日历 | `mountRangePicker` + `monthMatrix/fmtRangeLabel/combineLocal/applyTime` | `calendar-picker.js` | 范围日历弹层（泛化） |
| 导出 | `toCsv/timestampName/downloadText` | `export.js` | CSV 导出 |
| 纯判定 | `toggleGroupKey/isStaleMetrics/themeFromSearch/shouldRestoreFocus/…` | `pure.js` | 纯逻辑 |
| 主题/壳 | `applyTheme/resetThemeCfg/themeCfg/applyDesign/applyAudience/…` | `core.js` + `designs.js` | 主题、壳层、受众模式 |

## 4. 新增/修改组件五步（同 R9，细版）

1. **先查**：本文件 §3 + `grep -rn "function <名字>" webui/`；已有就复用，不新增。
2. **纯函数**：放进 `ui.js`（标记片段）/`pure.js`/`chart-data.js`，导出，`tests/ui/` 写用例并先跑绿。
3. **交互**：放进 `core.js`（如 overlay 接线），补 `export {…}` 清单；不引入页面状态。
4. **接线**：页面只 import + 调用；删掉旧的重复实现，一次提交；`grep` 全仓确认没有残留副本。
5. **记账**：更新本文件 §3 与 `docs/DESIGN-LANGUAGE.md §11.6`；commit message 写 `feat(ui): …` 并列出迁移点。

## 5. 整备记录（2026-12）

| 日期 | 内容 | 提交 |
|---|---|---|
| 2026-12 | 平台用量范围 跟随/自定义 + 日历选择器泛化 `mountRangePicker({btn,pop,idPrefix})` + 用量纯函数入 `chart-data.js` | 见 commit 链 |
| 2026-12 | 共享原语入 `ui.js`：`segHTML`、`overlayDismissed`、`fmtBytesDec/fmtBytesBin/fmtAge/fmtUptime`；`core.js` 增 `wireOverlayDismiss` 并 re-export 上述纯函数 | `1f22d49` |
| 2026-12 | 迁移：`metrics.js`/`storage.js` 本地 `fmtBytes/fmtAge` 删除，改用 `fmtBytesDec`（存储）/`fmtBytesBin`（内存）/`fmtAge`/`fmtUptime`；`fmtAge` 统一为 floor 语义（`<60s`→「刚刚」，可注入 `nowSec`）；providers.js 5 个抽屉与 bind.js `#modal` 改 `overlayDismissed`；models.js 模型属性抽屉改 `wireOverlayDismiss`（补 backdrop 关闭）；手写 `<td class="empty">` 行改 `emptyRow`（investigate 带标签行保留例外） | `1f22d49` |
| 2026-12 | 立本文件（规矩） | 见 commit 链 |
| 2026-12-28 | 防止边缘破限（过长）：`.pill` 徽章改可换行 + `.pill` 双义收敛到 `.pills .pill`；`.seg`/`.pills`/`.inv-form`/`.bp-list`/`.bp-item-head`/`.team-id`/`.card-head` 收口 min-width/换行；`.page` 全页 `overflow-wrap:anywhere`；`tests/ui/overflow-guard.test.js` 回归 | 见 commit 链 |
