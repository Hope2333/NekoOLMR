# 模型/提供者/钥匙 切换器位置与高亮修复

用户 m07849：「模型 提供者 钥匙 这个菜单存在问题：位置和高亮设置不对」

## 两个根因（都是我加指示条时引入/暴露的）
1. **位置**：加 `.mtab-ind` 时补了一行 `.mtabs { position: relative; }`，**覆盖了原 `position: sticky; top:64px`**，
   导致 `top:64px` 变成 relative 下推偏移 → 切换条落到 top=143，正好压在页面首行（page-models 115+padding 28=143）。
   修：删掉该 relative（.mtabs 本就是 sticky=定位元素，指示条可直接相对它绝对定位）→ 切换条回 top=79（贴顶栏下）。
2. **高亮**：`positionMtabInd` 只遍历 `#models-tabs`，漏了顶栏镜像 `#models-tabs-top`（class 是 mtabs-top）
   → 镜像条指示条宽 0、无高亮滑动。修：改为 `$$("#models-tabs, #models-tabs-top")`。

## 验证
- 三页指示条与 is-on 完全对齐：models left666/w56 · providers left724/w68 · keys left794/w56（aligned=true）
- 位置：切换条 top=79（紧贴顶栏下），`position: sticky` 恢复；不再与页面首行重叠
- 滚动：镜像条 opacity=1，其指示条 left/width 正确（跟随 is-on）；主条 opacity=0 让位
- console_errors=0；全量 932 passed / 4 skipped
