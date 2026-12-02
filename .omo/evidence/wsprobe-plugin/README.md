# wsprobe 插件 + 导航高亮/移动二级 + 插件页门禁

## 变更
- 插件框架新增 `wsprobe`（本地 LLM 与 GPU：T1 阶梯 / 显存 / 本地后端），默认启用；`nekorouter` 默认停用。
- `is_enabled` 未配置时按 `DEFAULT_ENABLED` 返回；`/api/ui/plugins` 列表含两者。
- GPU/T1 阶梯/选档历史从总览迁入 `#page-wsprobe`（总览保留：调用/缓存/会话/P95/服务探活/趋势）。
- 未启用插件的页面深链 → 回总览 + toast（`PAGE_PLUGIN` 门禁）；rail 按钮按启用显隐。
- 桌面高亮修复：仅移动端把 aria-current 让给「更多」；桌面二级页高亮在本页按钮下。
- 移动端「更多」双图标模式：`更多 | <当前页图标>` + aria-label「更多 · 团组」。

## 实测
- 桌面 teams/blueprints/net/nr/wsprobe：aria-current 均在本页按钮（cur=["teams"]…）
- 移动 390：主项 5（总览/模型/会话/指标/更多）；进团组后 more `is-dual`、aria-current=page、label「更多 · 团组」
- wsprobe 页：磁贴 4、阶梯 5 档、本地后端表有数据
- 停用 nekorouter 后深链 #nr → 回总览且 rail 隐藏；重新启用恢复
- 全量 914 passed / 4 skipped；console_errors=0
