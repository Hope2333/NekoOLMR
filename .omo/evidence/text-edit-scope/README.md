# 文本编辑范围 / 补全 / 手册 / 模式丸 / 石墨烯底

1. **只编辑配置**：`textSpec()` 删除 `label`/`hint`（蓝图名称与说明属外观，切回时由输入框重新生成）；实测文本键 = ctx_range/graph/retry/limits/notify，无 label/hint。
2. **补全快捷键**：`Ctrl+Space`（被输入法占用）→ **Alt+/**；保留 `Ctrl+Shift+Space`。输入 `"`/`{`/`,` 时 120ms 自动弹出备选。
3. **定位**：补全与手册改为 `position:fixed` + 行号×行高换算（等宽字体），并夹紧视口；触屏同样落在当前编辑行附近。实测补全 top=8（当前行在视口顶部时的贴顶处理）、手册在悬停行**上方 10px**（bottom 617 < lineTop 618）。
4. **模式丸配色**：去掉蜂窝；高亮 = `--primary-fill`，文字 = `--on-primary-fill`（任何配色/主题下满足 AA）。
5. **石墨烯动态底**：改到**选中的蓝图卡片** `.bp-item.is-active`——`::after` 六边形蜂窝 mask（26×30）+ `grapheneDrift 16s` 向左位移；内容层 `z-index:1`；reduced-motion 停动。
