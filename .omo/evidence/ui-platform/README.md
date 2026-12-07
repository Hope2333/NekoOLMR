# UI 平台化 T5–T7 证据

## T5 冒烟 `scripts/smoke.sh`
- 后端 10 项：health / ui / overview / v1/models / providers / net status / settings / plugins / chat completion 全 200 → `SMOKE OK`。
- `--with-ui` 追加 `tools/ui-audit.mjs`（78 检查）。

## T6 主题单测 `bun test tests/ui/`
- `webui/ui/theme-math.js`（纯函数，无 DOM）：THEME_DEFAULT / ACCENT_* / PALETTES / PRESETS / RAMP_* / accentRamp / themeVars(cfg,dark) / 颜色数学。
- `tests/ui/theme.test.js` **13 passed / 254 expect**：黑白对比 21、阶数 5–16、深色系单调+跨度、灰族色度 ≤34、8 预设×双主题对比（正文≥3 / 填充≥4.5 / 语义≥4.5）、success 固定、日落 warn/err 色相 ≥20°、纯黑/墨水屏覆盖、浅族锚色。
- 修复记录：`_ensureInk` 文本对比兜底（灰调亮色 2.62 → ≥3）；灰族 sat 0.18→0.15。

## T7 视觉回归 `tools/ui-visual-diff.mjs`
- 重拍 → 逐像素比对（PNG 自解码，容差 8/255，默认阈值 0.5%）。
- 默认跳过实时数据页（overview/keys/metrics/analysis/investigate/sessions/wsprobe/nr，48 张）；稳定页 30 张。
- 首次基线早于本轮视觉改动 → 重冻；`dark-1440-providers.png` 曾为陈旧基线（195KB），重拍后归零。
- 终态：**30 张全部 0% 差异，超阈值 0**。
