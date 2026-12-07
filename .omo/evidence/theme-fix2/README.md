# 解耦返工：圆点语义恢复 / 浅色系保色相 / 原色锚定

## 1. 状态圆点被主题色污染（截图红圈）
- 根因：上一轮加的 `.pill .dot { background: var(--c, var(--primary)) }` 是全局选择器，把 `.pill .dot{background:currentColor}` 覆盖 → 所有状态点变成主题色（日落主题下=橙红）。
- 修：收敛为 `#theme-presets .pill .dot`（预设圆点专用）。实测：pill.ok 圆点 rgb(78,196,122) 绿、pill.mute 圆点 rgb(164,164,165) 灰、探活点绿。

## 2. 浅色系=灰色系
- 根因：浅色系 sat×0.55 又被文本可读性守卫（亮色 lum>0.72 压黑 35%）二次洗灰。
- 修：浅色系 sat×0.95，且作为“填充族”不做文本可读性压缩。实测色相通道差（max-min）：暗 24→126、亮 39→165（有明确色相），不再是灰阶。

## 3. 多次改色忘却原色
- 根因：色阶从“当前 accent”生成，点色阶又改 accent → 基准漂移。
- 修：新增 `cfg.{dark,light}.baseAccent` 作为色阶锚；点色阶只改 accent（填充），取色器/色板/预设同时更新 baseAccent。实测连续点 3 个不同色阶后，10 个色块与点击前逐项相等（stable=true）。

## 4. 浅色系填充与文字
- 浅色系下：`--primary-container` = 淡色填充（暗 #b1c7e6 / 亮 #b3d1fd），`--on-primary-container` = 深墨（#15181c / #15191e），对比 10.9 / 12.0；文本强调色仍由 baseAccent 生成（暗 10.8:1，亮沿用原主题）。

## 选经典（锁定）时冻结主题色阶
- `renderRamp` 对 `cfg.locked` 加 `.is-disabled`（opacity .45 + grayscale .35 + pointer-events:none）与 `aria-disabled=true`；点击处理器首行 `if (themeCfg().locked) return;`。
- 实测：棱镜 opacity 1 → 经典 0.45/aria=true → 点击色块被忽略（--primary 不变）→ 切回棱镜恢复 1。
