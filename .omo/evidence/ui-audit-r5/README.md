# UI 审计第 5 轮（真缺陷修复）

## 修复
1. 团组页移动端溢出（sw=465 > cw=390）：根因 `.shell` 网格子项 `main` 默认 `min-width:auto`，内容 min-content 撑破网格 → `main/.page/.team-grid/.team-card` 加 `min-width:0`，移动端列改 `minmax(0,1fr)`。
2. `#investigate` 深链不切页：`hashchange` 只认 TITLES 中存在的名字，TITLES 缺 investigate → 补 `["调查","时间序列 · 表单 / 折线 / 对比 / 明细"]`。
3. 控制台 `AbortError: Transition was skipped`：快速连切时 ViewTransition promise 拒绝无人接 → showPage 对 ready/finished/updateCallbackDone 全部 catch，起始异常回退同步 apply。

## 全矩阵验证（CDP）
- 桌面 1440：13 页 × 暗/亮 → sw==cw=1440、骨架 0、空卡 0、console 0
- 移动 390：13 页 × 暗/亮 → 溢出 0、console 0
- pytest 949 passed / 4 skipped
