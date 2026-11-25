# 亮色主题深度审查（v2 · 修正版）

## 审查结论：**发现并修复了一处明显缺陷**

初版审查（v1）结论「干净」是**错误的**——用户用真实截图指出蓝图页/指标页表单控件呈深灰近黑底，在亮色主题下几乎不可读。已修正。

## 根因

`webui/app.css` 原有 `button, input, select, textarea { font: inherit; color: inherit; }`——只继承前景色，**没有设置背景色**。原生控件背景随 `color-scheme` 渲染，与强制继承的主题文字色错位：

- 亮色主题：原生控件深底 + 继承的深色文字 → 近不可读
- 暗色主题：原生控件白底 + 继承的浅色文字 → 近不可读

蓝图页（`.bp-editor input/select`）、指标页日志条（`.logs-foot input[type=number]`）等**没有专属背景规则**的控件正中此缺陷。

## 修复

`app.css`：拆分 button 规则，并为所有文本类控件显式绑定主题 token：

```css
button { font: inherit; color: inherit; }
input:not([type=checkbox]):not([type=radio]):not([type=range]),
select, textarea {
  font: inherit;
  background: var(--surface-container-high);
  color: var(--on-surface);
  border: 1px solid var(--outline-variant);
  border-radius: var(--r-sm);
  padding: 6px 9px;
}
:root[data-theme="light"] input/select/textarea { color-scheme: light; }
:root[data-theme="dark"]  input/select/textarea { color-scheme: dark; }
```

已有专属规则的控件（`.modal-form`/`.matrix-row`/`.tpl-row`/`.dialog-input-row` 等）选择器优先级更高，不受影响。

## 客观复验（CDP computed，非主观）

| 控件 | 亮色 | 暗色 |
|---|---|---|
| `#bp-name` / `#bp-id` / `#bp-preset` | `bg rgb(224,224,233)` / `fg rgb(22,22,28)` = **13.73:1** | `bg rgb(34,34,42)` / `fg rgb(241,241,244)` = **14:1** |
| `.logs-foot input[type=number]` | 同上 13.73:1，color-scheme=light | 14:1，color-scheme=dark |
| checkbox | accent-color=primary（亮 `rgb(11,87,208)`） | accent=亮蓝 |

注：`ratio=2.48` 的 `.hint` 是脚本取透明背景的假象；实际背景为卡片 `#e9e9f0`，`--on-surface-variant #4c4c58` 实测约 **6.5:1**，达标。

VLM 复核（agnes-3.0-flash）确认两页控件均为亮底深字、无残留暗控件。

## 其它维度（初版已测，仍有效）

- 静态扫描非主题块仅 1 处 mask 渐变（`#000`，无害）
- 7 页文本对比度：0 个 <4.5:1（等 700ms transition 后采集）
- SVG `<text>` fill：0 个低对比
- 像素暗块：暗像素 0.1%–0.8%，无热带
- 字号微调（9→10px 两处、表头 10→11px）已随 `11c6fc7` 提交

## 证据

- 修复后截图：`.omo/evidence/light-audit/v2/{teams,blueprints,models,metrics}-light.png`
- 全量测试：782 passed / 4 skipped（无回归）
