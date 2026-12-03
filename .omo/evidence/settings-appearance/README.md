# 设置 → 外观（主题 + 导航显示药丸）+ 设置导航药丸化 + 插件开关

用户 m07898 ①②④。

- 新增设置分区「外观」：主题药丸（暗色/亮色/纯黑）与导航显示药丸（图标+文字/仅图标/仅文字），
  复用通用分段药丸（`.seg` + 滑动 `.seg-hl`，220ms，reduced-motion 关）。
- 导航模式落 body class：`.rail-icon-only` / `.rail-text-only`，持久化 `localStorage.olmr.railmode`，boot 应用。
- 设置左导航项药丸化（全圆角 + primary-container 选中态）。
- 插件卡片启用/停用按钮改为团组卡片同款 `.switch`，靠右（`margin-left:auto`），change 事件驱动。

实测：外观 pane 可见；themeOn=dark、railOn=both；仅图标→span display:none；仅文字→svg display:none；
亮色切换后回暗色；插件开关右间距 17px、checked=true；set-item 圆角 999px；console 0。
