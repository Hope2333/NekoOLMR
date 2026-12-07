# 文本模式修复：滚动 / 悬停手册 / 胶囊文字跟主题

1. **无滚动条、不能滚**：`.cfg-editor` 只有 `min-height:360/max-height:540`，内部 `.cfg-code-wrap` 高度未定 → textarea `height:100%` 展开到 1440px，被祖先 `overflow:hidden` 裁掉，自身无内部滚动。
   修：编辑器改 `height: clamp(360px,62vh,540px)` + `grid-template-rows: minmax(0,1fr)`；`.cfg-gutter/.cfg-code-wrap{height:100%;min-height:0;overflow:hidden}`。
   实测：textarea 高 538 / clientHeight 538 / scrollHeight 1440 / scrollTop 可设 400，且高亮层 pre.scrollTop 同步 400（不脱层）。
2. **悬停字段看手册未生效**：原来用 `keyPathAtCaret()`（看光标），鼠标悬停时光标不在该行 → 取错/取空。
   修：新增 `keyAtPoint()`，按悬停行（含向上 40 行回溯）取 `"key":`。
   实测：悬停第 43 行 `retry` → `#cfg-hover` 显示「retry object / 重试策略对象。max=-1 表示无限…」。
3. **胶囊文字不跟主题**：`.tok-num` 依赖未定义的 `--tertiary`（恒为固定绿）；非选中 `.mtab` 与行号在亮色下偏淡。
   修：`.tok-num → var(--success)`；`.mtab` 文字 = on-surface 82% + on-surface-variant；行号 = 70% 混合。
   实测（计算）：暗 tab rgb(223,223,223) ≈ 11:1；亮 tab rgb(38,38,38) ≈ 12:1；行号亮色 ≈4.6:1。
4. 顺带：给 textarea/补全列表加主题滚动条样式（10px，拇指为 on-surface-variant 45%），亮暗均可见。
