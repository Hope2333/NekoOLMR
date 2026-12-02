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

## 跟进（2026-12-03）
- 总览残留孤儿标题「T1 档位阶梯」（卡片已迁 wsprobe，标题漏删）→ 删除。
- 移动端「更多」不稳定两处真因：
  1. 双图标模式仍显示文字标签 → 48px 按钮内容溢出挤压（`.rail-more.is-dual > span:not(.more-dual){display:none}` + 图标缩 16px）；
  2. `moreOpen` 首项 focus 未防滚动 → 开 sheet 页面跳动（`focus({preventScroll:true})`）。
- 实测：双图标态按钮宽度恒 84.8px、开合 6 次状态稳定（O/C 交替）、sheet 项 5 个全可见、scrollDelta=0、主页态 5 槽（总览/模型/会话/指标/更多）。

## 修复（wsprobe 面板 null.textContent）
- 根因：`renderLadder` 写 `#tier-hint`，但该 hint 随孤儿标题一并从 index.html 移除 → `null.textContent` 抛错（面板中断）。
- 修：wsprobe 页阶梯卡前补回 `<span class="hint" id="tier-hint">按剩余显存与并行压力动态选择</span>`。
- 实测：tiles 4 / ladder 5 / hist 1 / local 17 / hint 文本正常 / console_errors=0。

## 修复（#wsprobe 空白）
- 根因：`#page-wsprobe` 被误插入 `#nr-body` 内部（按第一个 `</section>` 定位，实为 nr 页内卡片闭合标签）→ `#page-nr` 隐藏时整页跟着隐藏。
- 修：整块移出，插到 `</main>` 前（与 `#page-nr` 平级）。
- 实测：parent=main、display=block、tiles 4 / local 17、`#nr-body` hidden=true、nr 自身磁贴 0；桌面+390 均正常；console_errors=0。
