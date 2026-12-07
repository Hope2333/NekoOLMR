# 特殊模式开关合并 + 色阶语义修正

## 1. 纯黑 / 墨水屏合并为一个开关
- 原两行独立开关改为单行 `#opt-special`：暗色显示「纯黑背景（仅暗色模式 · 默认关）」，亮色显示「墨水屏模式（仅亮色模式 · 灰阶 · 默认关）」。
- 底层仍分别持久化 `pureBlack` / `eink`，互不影响；切主题只切换显示与绑定目标。
- 实测：暗开 → localStorage pureBlack=true/eink=false；切亮 → 显示墨水屏、eink=false；再开 → eink=true；回暗 → 开关仍为开（pureBlack 保留）。

## 2. 开关复用团组/插件样式
- 改用 `<label class="switch"><input type=checkbox><i></i><span>开/关</span></label>`（与团组/插件同款 34×19 轨道 + 滑块），右对齐（`.set-row > .switch { justify-self: end }`）。
- 实测轨道宽 34px，标签「开/关」随状态更新。

## 3. 色阶 = 高亮填充色（不是背景）
- 点击色阶一律写 `accent`（高亮填充），背景只由「背景跟随主题 / 背景色」控制。
- 深/灰族：`--primary` 直接跟随所选色（实测 #77aeff → --primary #77aeff，填充 #4d72a7 为白字 AA 加深版）。
- 浅色族：文字强调色保持 baseAccent 锚（#9ec5ff 不变），填充改为所选淡彩（#1e3760），避免淡色文字不可读。
