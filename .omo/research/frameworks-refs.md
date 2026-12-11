# T6/T9–T14 新框架 · 视觉参照调研

只读调研，零截图入库，纯文字。每个框架给 2–3 个真实产品参照（可点 URL）+ 四问：
① 布局骨架（导航在哪 / 内容怎么排 / 滚动归谁）② 2–3 关键视觉特征（间距节奏 / 字号层级 / 分隔方式）
③ 三端差异各一句（桌面 / 平板 / 手机）④ 踩坑提醒。
T9–T14 细节与 `.omo/notes/frameworks-spec.md` 对齐；「查不到」处标「无公开资料」。
验证口径：URL 以 2026-12-11 本环境 egress 实测为准（200/301 = 可达）；个别被 egress 挡的标「(egress 未达)」。

共用 token（`:root`，spec 第 6–11 行）：`--dense-gap:8px` · `--dense-row:28px` · `--dense-font:12px` · `--mono` · `--eyebrow:10.5px/1 letter-spacing .08em 大写` · `--rule:1px` · `--panel-bg`。
断点统一：≤1023（平板）/ ≤600（手机）；视口抽验 1440 / 834 / 390，3 主题抽 1。
验收口径（每框架共用）：`shell=xxx` 断言 nav 位置/宽、canvas max-width、列数 / bento grid 列数、命令面板存在；console 0、`ui-audit` AUDIT OK 117；不得改既有 8 壳规则，新增框架 id 形如 `terminal-dense-prism-21` 进 PRESETS 分组。

## 1. atlas — 两级导航（一级分组页签 + 页内目录 + 面包屑）
- 参照：[Stripe Docs](https://docs.stripe.com/)（200）· [MDN Web Docs](https://developer.mozilla.org/)（200）· [Notion](https://www.notion.so/)
- ①骨架：左侧「组→条目」两级分组导航常驻 sticky，页顶面包屑定位，页内右侧「On this page」目录 rail；主栏独立滚动，两侧 rail 不随正文滚。
- ②视觉：字号三级（组 eyebrow 10.5 大写 / 条目 13 / 正文 15）；分隔用 1px rule 不用卡片；选中=左侧 3px 竖条 + 浅底色，禁彩色描边。
- ③三端：桌面=左组栏 + 右目录双 rail；平板=组栏折成顶 tab 手风琴、目录改「跳至」下拉；手机=单栏、导航进 drawer、面包屑可省。
- ④坑：① 组多时 scroll 高度不齐，rail 需 max-height + 顶部 sticky；② 面包屑与左侧选中态重复时去其一；③ 目录 anchor 留 `scroll-margin-top:12px` 防被顶栏盖。
- ⑤复用：侧栏/面包屑复用既有组件；页内目录 rail 由 h2/h3 自动生成锚点，零手维护。

## 2. terminal-dense — 等宽高密度 · 键盘优先 + ⌘K
- 参照：[Warp](https://warp.dev)（301）· [k9s](https://k9scli.io/)（200）· [GitHub Codespaces](https://github.com/features/codespaces)
- ①骨架：顶 statusline（h26 mono 11px `olmr ~ 8100 · 45 models · up 2h`），主体左右 1fr / 280 inspector，底 keyhint bar（h24）；正文滚动归主栏。
- ②视觉：全表 `--mono`、行高 28、字号 12；斑马纹用 surface-container 40%；hover 行仅背景变；⌘K 面板 = overlay 输入 + 过滤列表（Esc 关 / ↑↓ 选 / Enter 执行）。
- ③三端：≤1023 inspector 默认折叠；≤600 隐藏 statusline+keyhint、nav 变底栏 48。
- ④坑：mono 表格列宽用 `ch` 单位防抖；⌘K 面板 z-index 必须高于 drawer，否则弹层被侧栏盖。
- ⑤复用：statusline 文本 = 网关 8100 模型数 + 探活时长（复用现有探活）；⌘K 命令源 = 铁轨页签 + 主题切换 + 刷新探活。

## 3. palette — 命令面板优先 · chrome 极简无侧栏
- 参照：[Raycast](https://www.raycast.com)（200）· [macOS Spotlight](https://support.apple.com/)（无独立产品页，系统内置）· [Linear ⌘K](https://linear.app/docs)（200）
- ①骨架：无侧栏；顶 44px 居中搜索条（`搜索模型 / 页面 / 动作…`），内容 max-1100 居中，页签收进头像菜单；滚动归主栏。
- ②视觉：结果分组标题用小号 eyebrow；聚焦用 focus-visible 环非彩色描边；极简 chrome，零常驻侧栏。
- ③三端：≤600 搜索条吸顶、结果全屏列表；本框架克制，不出现浮动 `+`。
- ④坑：搜索条勿加彩色描边（focus-visible 环）；空结果给「无匹配 · Esc 清空」；`/` 与 ⌘K 都要能聚焦。
- ⑤复用：搜索过滤源 = 页面名 + 模型 id + 动作，直接读 registry 现有索引，零新增数据。

## 4. bento — 便当格磁贴拖拽重排
- 参照：[Apple 小组件 HIG](https://developer.apple.com/design/human-interface-guidelines/widgets/)（200）· [Vercel 仪表盘](https://vercel.com/) · [Linear 项目概览](https://linear.app/docs)（200）
- ①骨架：12 列 grid、gap var(--gap-s)、卡片跨度预设 span-3/4/6/8/12，每卡 min-h 120；仅总览页启用 bento，其余页保持列表（防过度）；滚动归主栏。
- ②视觉：磁贴顶部对齐不等高；卡内留白统一 --dense-gap；拖拽 ghost 半透明；分隔靠 gap 不靠边框。
- ③三端：≤1023 6 列；≤600 全 span-12 单列、禁拖拽、改显式排序按钮。
- ④坑：① 触屏拖拽与滚动冲突→长按唤起 + 上下箭头按钮，不做复杂手势；② 拖拽中禁 view-transition；③ drop 后仅重排 DOM 不重渲染内容（keyed diff 已存在）；顺序持久化 `localStorage olmr.bento.order`。
- ⑤复用：卡片内容 = 既有总览页列表项重排（keyed diff 已存在，不重渲染）；拖拽用 HTML5 DnD + `data-span` 保留。

## 5. hud — 监控台（大数字 + 迷你图 + 状态灯墙）
- 参照：[Grafana](https://grafana.com/) · [Datadog](https://www.datadoghq.com/)（产品级监控台，非科幻 HUD）
- ①骨架：顶 4 个大数字卡（48px tabular 数字 + 12px 标签 + 迷你 sparkline svg 120×28），下方 2 列状态灯墙（每后端/节点：8px 方灯 + 名称 + 延迟）；滚动归主栏。
- ②视觉：数字用 tabular-nums 防抖；sparkline 复用现有 trendSpark 数据；灯色 绿/琥珀/红/灰（灰=未探）+ 文本态。
- ③三端：≤1023 两列；≤600 单列、数字卡排 2×2。
- ④坑：① 灯色必须同时配文本状态（不能只靠颜色，AA 达标）；② 10s 轮询复用现有探活接口；③ 点击灯 → 跳到对应提供者行。
- ⑤复用：sparkline 直接喂现有 `trendSpark` 数据；状态灯墙 10s 轮询复用现有探活接口，零新增后端。

## 6. broadsheet — 报纸多栏（桌面 3 / 平板 2 / 手机 1）
- 参照：[NYT](https://www.nytimes.com/) · [The Economist](https://www.economist.com/) · [The Guardian](https://www.theguardian.com/)
- ①骨架：顶 masthead（h52 居中 wordmark 20px 衬线 + 日期行 11px 大写双细线上下夹），内容 CSS multi-column `column-count:3 / column-gap:32 / column-rule`；滚动归主栏。
- ②视觉：标题衬线 26px/1.15；首段首字下沉 `::first-letter`；栏间 column-rule 1px 分隔；图片/表格 `break-inside:avoid`。
- ③三端：≤1023 2 栏；≤600 1 栏、masthead 改左对齐、字号降 15%。
- ④坑：① 多栏阅读顺序是**列优先**（读完左列再下一列），非线性；② 表格必须 `break-inside:avoid` 否则跨栏撕裂；③ 图片/表格同。
- ⑤复用：仅换 CSS multi-column + 衬线字体，业务 DOM 不动（只重排槽位），符合 spec 通用约束。

## 7. focus — 一次一事 · 隐藏导航 · 单栏 720
- 参照：[iA Writer](https://iwriter.app)（egress 未达，规范域名）· [Bear](https://bear.app/)（200）· [Medium 编辑器](https://medium.com/)
- ①骨架：左 nav（collapsed 56、悬停展开 200）+ 内容 max-720 居中、padding-inline 24、纯 `--surface` 无卡框；顶一行极简 breadcrumb（当前页 + 计数）；滚动归主栏。
- ②视觉：单栏 720 阅读宽度；标题 28 / 正文 15/1.7；其他页签降级为底部极小点标（可隐藏）；无卡片边框纯背景。
- ③三端：≤600 nav 默认 hidden、顶部细条点击唤出；内容 padding 16。
- ④坑：① 隐藏 nav 后必须留键盘可达路径（`⌘.` 隐藏 / Esc 恢复 / 左上角 24px 热区）；② 页内只留当前页内容，别串页。
- ⑤复用：nav 折叠/展开 + `⌘.` 隐藏，复用既有三模式导航（图标+文字/仅图标/仅文字）保留，不新增导航形态。

## 跨框架一致性（选框架时的取舍）
- 共享底座：七者共用同一 token 契约 + 断点（≤1023 / ≤600）+ 117 项审计，差别只在「槽位/导航/滚动归属」。
- 键盘优先轴：atlas / bento / hud / broadsheet / focus 无 ⌘K；terminal-dense / palette 有 ⌘K 面板（面板 z-index 要压过 drawer）。
- 侧栏轴：atlas/terminal-dense/bento/focus 有侧栏（宽 48–64 或折叠），palette/hud/broadsheet 无侧栏（顶栏或无栏）。
- 密度轴：terminal-dense 最高（12px 全 mono）→ focus 最疏（15/1.7 单栏 720 阅读）；bento/hud 居中。
- 动效纪律：全 GPU-only、reduced-motion 停动；bento 拖拽中禁 view-transition（唯一例外触发点）。

## 通用对照速查
| 框架 | 导航位 | 滚动归属 | 命令面板 | 三端断点 | 核心坑 |
|---|---|---|---|---|---|
| atlas | 左双 rail | 主栏 | 无 | 双 rail→手风琴→drawer | anchor 偏移 |
| terminal-dense | 左 48 图标 | 主栏 | ⌘K 有 | inspector 折叠/隐藏 | 面板 z-index |
| palette | 无（顶搜索条） | 主栏 | ⌘K 有 | 搜索条吸顶全屏 | 空结果提示 |
| bento | 左 64 | 主栏 | 无 | 12→6 列→单列 | 触屏拖拽冲突 |
| hud | 顶 40 | 主栏 | 无 | 两列→单列 2×2 | 灯色配文本(AA) |
| broadsheet | 顶 52 | 主栏 | 无 | 3→2→1 栏 | 列优先阅读/表格撕裂 |
| focus | 左 56 折叠 | 主栏 | ⌘. 隐藏 | nav 隐藏细条唤出 | 键盘可达路径 |
