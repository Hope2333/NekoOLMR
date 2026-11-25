# 亮色主题深度审查（light-theme deep audit）

## 目标
深度审查 light 主题的配色、元素、视觉设计与纰漏（用户指令 m06534）。

## 方法（客观量优先，主观感受经取证才采纳）
1. **静态 CSS 扫描**：非主题变量块里的硬编码 hex/rgb → 仅 1 处（`.stat.collapsed .stat-body` 的 mask 渐变 `#000`，非配色，无害）。全部颜色走 `var()`，`color-scheme` meta 随主题同步（afd445d 已修）。
2. **逐页 computed 对比度**（CDP，强制 light + 等 700ms transition 完成后采集，遍历所有直接含文本节点，WCAG 比值 <4.5:1 / 大字 <3:1 判定）：7 页（overview/models/teams/blueprints/net/sessions/metrics）**全部 0 个低对比元素**。
   - 关键教训：初版在 `setAttribute('data-theme','light')` 后立即采集，读到 `.stat`/`.rail-btn` 的 `transition` 起始暗色值 → 虚假 323 项；等 transition 完成归零。
3. **SVG text fill 对比度**（蓝图节点/图表 `<text>` 用 `fill` 而非 `color`）：overview/blueprints/metrics **0 个低对比**。BP_NODE accent 用 CSS 变量（light 下 `--primary #0b57d0`/`--prism-violet #6d3fd1`/`--success #17743a`/`--prism-amber #9a6200`），在浅底上均足够深。
4. **像素暗块扫描**（light 截图逐带采样，luminance<60）：7 页暗带均值 0.1%–0.8%，无高暗带（>15%）→ 无暗色背景残留。
5. **视觉模型复核**（agnes-3.0-flash 看 3 张 light 图）：报「浅灰文字对比不足/节点文字浅」，经上述 computed/SVG 取证**不成立**（`--on-surface-variant #4c4c58 on #e9e9f0` ≈7:1，远超 4.5）；其「表格分隔线不可见」也不成立（`table.data td` 已有 1px `--outline-variant`=#c8c8d4）；「蓝图网格脏灰/红色按钮突兀/5+2 网格留白」属设计取向，非缺陷，未改。

## 采纳的改进（有据、低风险）
- `.online .nums .k` 与 `.model .nums .k`：9px→10px（uppercase mono 小标签低于舒适阅读尺寸，字距 0.08→0.06em 补偿）。
- `table.data th`：10px→11px，字距 0.08→0.06em（表头字号比正文还小，VLM 与常识均支持）。
- 未改：9px 的 `.sort-ind`（箭头指示）、`.me-badge`（徽章）——非主阅读内容。

## 复验
- 改后重跑对比度：7 页 + 3 页 SVG 仍 0 低对比。
- CSS 大括号配对 OK；全量 pytest **782 passed / 4 skipped**（基线 782，无回归）。
- 最终 light 截图 `.omo/evidence/light-audit/{overview,models,blueprints}-light.png`：暗像素 0.30%/0.13%/0.76%（<1%）。

## 结论
亮色主题在 WCAG 对比度、暗色残留、SVG/图表文字、配色一致性各客观维度**全部干净**，无缺陷。仅做 3 处字号微调提升小标签与表头可读性。未发现需结构性修复的纰漏。
