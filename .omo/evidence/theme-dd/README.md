# 主题引擎 + 全局自定义下拉 + 外观页重排

## 实测（CDP，console_errors=0）
- 18/18 select → 自定义下拉（.dd-btn ×18）
- 暗色默认 surface #0f0f13 / primary #9ec5ff；亮色 #f6f6f9 / #191919 / #3385ff
- 自定背景 #000 + 主题色 #b48cff + 高对比 → surface #000 / primary #a97aff / variant #c7c7c7
- 应用后 localStorage: {mode:dark, accent:#b48cff, bgDark:#000000, bgLight:#f6f6f9, palette:contrast}
- #metrics-window 下拉 7 选项；选「最近 7 天」→ value=604800、文案同步、弹层关闭
- 390 移动端：.dd-pop.sheet + backdrop，7 选项贴底（bottom=vh）
- pytest: 949 passed / 4 skipped

## 设计
- 主题仅 亮/暗；`<details id="theme-acc">` 默认折叠，含亮/暗背景色、主题色（色板+自选）、6 种配色模式（默认/鲜艳/高对比/灰A/B/C，基于主题色叠加计算）、应用/重置
- 下拉开到视口内自动上翻；键盘 ↑↓/Enter/Esc；移动端底部弹层
