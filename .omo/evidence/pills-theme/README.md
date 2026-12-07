# 药丸系统规范（丸中丸）+ 主题三模式 / 预设 / 多阶色

## 规范（写入 app.css 注释）
- 外层：`.seg` / `.pills` —— 胶囊容器：padding 3px、1px outline-variant、surface-container-low、radius:full
- 内层：`.seg > button` / `.pill` —— 子丸：radius:full；激活由 `.seg-hl`（单选滑块）或 `.is-on`（chip）填充 primary-container
- 选项多时单行横向滚动（nowrap + overflow-x:auto，隐藏滚动条），保证滑块几何正确
- 禁止彩色描边、box-shadow

## 修复
- `.set-row` 由三列（key/140px/1fr）改两列 → 控件不再被塞进 140px 固定列（此前药丸被挤成竖排圆圈）；多列场景保留 `.set-row.cols3`
- `.seg-wrap` 由 wrap 改 nowrap（wrap 会破坏绝对定位滑块）

## 主题
- 模式：亮色 / 暗色 / **跟随系统**（`prefers-color-scheme` 监听，auto 生效；`data-theme-mode=auto`）
- 预设主题 8 套：棱镜/深海/森林/日落/紫罗兰/纯黑 AMOLED/高对比/灰调（旧纯黑、高对比、灰配色保留）
- 多阶主题色：`accentRamp()` 生成 50–900 共 10 阶（CSS 变量 --accent-50..900），界面显示色阶条
- 覆盖项：亮/暗背景色、主题色（7 色快选+取色器）、6 种配色模式、应用/重置

## 实测（CDP）
- 桌面 1440：控件列宽 788–818px；theme/palette/nav 均单行（uniqueTops=1）；预设 8；色阶 10
- 纯黑预设 → --surface #000000 且该 pill is-on；森林 → --primary #5cc98b
- 跟随系统：模拟 prefers-color-scheme dark/light → data-theme 分别 dark/light
- 390：sw==cw（无溢出），palette 单行（scrollW 409 > 396 横向滚动）
- 全矩阵（13 页×暗/亮×桌面/移动）：溢出 0、console 0
- pytest: 949 passed / 4 skipped

## 填充型药丸文字色（对比度自适应）
- `_contrast(a,b)` + `_bestInk(fill, keep)`：默认取「偏色黑（mix 黑 88%）/ 偏色白（mix 白 90%）」中对比更高者；原样墨色若已达 AA 4.5 且与最佳差距 <1.2 则保留原样；偏色墨仍 <4.5 时退到纯黑/纯白。
- `--on-primary` 与 `--on-primary-container` 均按所在填充色计算。
- 实测 72 组合（6 预设 × 6 配色 × 亮/暗）：**0 组低于 4.5**，最低 `c1=4.64`（亮色·灰调·高对比）。
- 实际 .pill.is-on 文字色 rgb(15,25,19)（森林绿填充上的偏色黑）。
