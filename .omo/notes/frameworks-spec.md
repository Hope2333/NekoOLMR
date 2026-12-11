# 六新框架决策级规格（T9–T14）

供实现 agent 直接照做，零判断空间。通用约束：零依赖、零位图、GPU-only 动效、reduced-motion 停动、
业务 DOM 不动（只重排槽位）、三模式导航（图标+文字/仅图标/仅文字）保留、既有 117 项审计必须过。

## 通用 token 契约（新增，全部在 app.css `:root`）
```
--dense-gap: 8px;      --dense-row: 28px;    --dense-font: 12px;
--mono: var(--font-mono);                    --eyebrow: 10.5px/1 letter-spacing .08em uppercase;
--rule: 1px solid var(--outline-variant);    --panel-bg: var(--surface-container-low);
```

## T9 terminal-dense（等宽高密度 · 键盘优先）
- 槽位：nav=left(thick 48, 图标 only) · canvas=main · inspector=right(collapsible 280)
- 骨架：顶 `statusline`（h=26，mono 11px：`olmr ~ 8100 · 45 models · up 2h`），主体左右分栏（1fr 280），
  底部 `keyhint bar`（h=24：`⌘K 命令 · g 跳转 · ? 帮助`）
- 表格：行高 28，字号 12，`--mono` 全表；斑马纹用 `--surface-container 40%`；hover 行仅背景变化
- 关键交互：`⌘K`/`Ctrl+K` 打开命令面板（overlay 输入 + 过滤列表，Esc 关闭，↑↓ 选择，Enter 执行；
  命令源=铁轨页签 + 主题切换 + 刷新探活）
- 三端：≤1023 inspector 默认折叠；≤600 隐藏 statusline/keyhint，nav 变底栏 48
- 坑：mono 表格列宽用 `ch` 单位防抖动；命令面板 z-index 高于 drawer

## T10 palette（命令面板优先 · 无侧栏）
- 槽位：nav=none · canvas=main · inspector=none
- 骨架：顶部 44px 居中搜索条（`placeholder="搜索模型 / 页面 / 动作…"`），下方内容 max-width 1100 居中；
  左侧无栏，页签收进头像菜单
- 关键交互：`/` 或 `⌘K` 聚焦搜索；输入即实时过滤（页面名+模型 id+动作），回车跳转；
  结果分组标题用小号 eyebrow 文字
- 三端：≤600 搜索条吸顶、结果全屏列表；浮动 `+` 不出现（本框架克制）
- 坑：不要在搜索条上加彩色描边（用 focus-visible 环）；空结果给「无匹配 · Esc 清空」

## T11 bento（便当格 · 磁贴可拖拽重排）
- 槽位：nav=left(thick 64) · canvas=main · inspector=none
- 骨架：12 列 grid，`gap: var(--gap-s)`，卡片跨度预设 `span-3/4/6/8/12`；每卡 min-h 120，
  仅总览页启用 bento 布局（其他页保持普通列表，避免过度）
- 关键交互：卡片 `dragstart/dragover/drop` 重排（HTML5 DnD，`data-span` 保留），顺序持久化
  `localStorage olmr.bento.order`；触屏用长按 + 上下箭头按钮（不实现复杂手势）
- 三端：≤1023 6 列；≤600 全 span-12 单列、禁用拖拽（显式排序按钮）
- 坑：拖拽中禁止 view-transition；`drop` 后仅重排 DOM 不重渲染内容（keyed diff 已存在）

## T12 hud（监控台 · 大数字 + 状态灯墙）
- 槽位：nav=top(h=40, 文字 only) · canvas=main
- 骨架：顶部 4 个大数字卡（48px tabular 数字 + 12px 标签 + 迷你 sparkline svg 120×28），
  下方 2 列状态灯墙（每个后端/节点：8px 方灯 + 名称 + 延迟；绿/琥珀/红/灰=未探）
- 关键交互：灯墙 10s 轮询（复用现有探活接口），悬停显示 `title` 详情；点击灯 → 跳到提供者行
- 三端：≤1023 两列；≤600 单列、数字卡 2×2
- 坑：灯色必须同时有文本状态（不能只靠颜色，AA）；sparkline 用现有 trendSpark 数据

## T13 broadsheet（报版 · 多栏）
- 槽位：nav=top(h=52, 居中 masthead) · canvas=main
- 骨架：masthead 居中（wordmark 20px 衬线 + 日期行 11px uppercase 双细线上下夹），
  内容 CSS multi-column：`column-count:3; column-gap:32px; column-rule:var(--rule)`；
  标题衬线 26px/1.15，首段首字下沉（`::first-letter`），图片/表格 `break-inside:avoid`
- 关键交互：无特殊；页签为 masthead 下方一行小 caps 链接
- 三端：≤1023 2 栏；≤600 1 栏、masthead 改左对齐、字号降 15%
- 坑：多栏的阅读顺序是列优先，表格必须 `break-inside:avoid` 否则撕裂

## T14 focus（一次一事 · 单内容居中）
- 槽位：nav=left(collapsed 默认 56, 悬停展开 200) · canvas=main(max 720) · inspector=none
- 骨架：内容列 max-width 720 居中，`padding-inline: 24`，背景纯 `--surface` 无卡片边框，
  标题 28px，正文 15px/1.7；顶部只有一行极简 breadcrumb（当前页 + 计数）
- 关键交互：`⌘.` 切换 nav 完全隐藏（真专注），Esc 恢复；页内仅保留当前页内容，其他页签变底部
  极小点标（也可隐藏）
- 三端：≤600 nav 默认 hidden，顶部细条点击唤出；内容 padding 16
- 坑：隐藏 nav 后必须留键盘可达路径（Esc / 左上角 24px 热区）

## 验收统一口径（每框架）
- 结构断言（bun）：shell=xxx 时 nav 位置/宽度、canvas max-width、列数（broadsheet）、
  grid 列数（bento）、命令面板存在（palette/terminal-dense）
- 三视口截图 1440/834/390×3 主题抽 1 主题；console 0；`ui-audit` AUDIT OK 117
- 不得改动既有 8 壳规则；新增框架 id 形如 `terminal-dense-prism-21`，进入 PRESETS 分组
