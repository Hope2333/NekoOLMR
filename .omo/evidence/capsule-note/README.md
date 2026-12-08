# 胶囊注释（可复用）

- 新增基元 `ui.js::capsuleNote(text, id, extra)` → `<p class="capsule-note">`：全圆角胶囊、11px、`--on-surface-variant` 墨色、`surface-container-low` 底 + 1px outline；块级 `display:flex; width:fit-content`（inline-flex 会产生行盒行距，实测多出 12px）。
- 用法：`#cfg-mode-hint` 已改用该类；模式药丸与注释间距 = 父级 flex gap 12 − 4 = **8px**（实测），字号 11px，浅/暗均 AA。
- 组件页新增示例，后续注释类文本统一走该组件。
