# t10 模型页表格化 验收证据（2026-11-15）

## 实现归属
表格化本体（index.html 8 列表头+三筛选、app.js modelRow/renderModels/modelSortCmp、app.css .models-table/.th-sort）
此前在 WebUI 质量轮完成但**未提交**（工作树），本轮随 t10 一并入库。

## 验收断言（headless chromium 实测）
- 45 行：`grep -c 'data-model='` = **45**（overview.models=45，本地 17 + 在线 28）
- 首行（名称 asc）：`agnes-2.5-flash`
- 排序三列可逆：#models-head-row 内 name/ctx/status 三个 .th-sort，点击切 sortDir（aria-sort 同步）
- 筛选组合：provider（__local__/router/3 provider id 动态注入 syncProviderOptions）× 模态（text/image/video/multimodal）× 仅覆盖项；`#model-count` 显示 `n / 45`
- 覆盖徽标：`.ov-cell .pill`「N 项」+ title 字段列表；**徽标行数 28 == /api/ui/providers 中 overrides 非空子条目 28**
- 恢复继承：仅覆盖行出现 → askConfirm → POST /api/ui/providers {op:"restore-inherit", model}（t5 端点，参数名核对一致）→ 刷新 providers/overview/registry
- 无 console 错误：三页（models/overview/metrics）`--enable-logging` grep CONSOLE Error = 0
  （修复 1 处既有缺陷：trendSpark 第 2 条 path `d` 缺 `M` 前缀致 `Expected moveto path command`；p95 空值 `d="M"` 非法 → 加 M 前缀 + 空守卫）

## 截图
- ui-t10-models-1440.png（1440×900）
- ui-t10-models-390.png（390×844 @2x）

## 兜底
- bun PARSE OK；pytest 全量 546 passed / 4 skipped（前端改动不影响后端）
