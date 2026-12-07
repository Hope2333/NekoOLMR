# UI 审计基线（tools/ui-audit.mjs）

- 运行：`bun tools/ui-audit.mjs [--keep-shots] [--update-baseline] [--json] [--theme dark|light|auto] [--viewport 1440|390] [--pages a,b] [--out DIR]`
- 检查项：横向溢出 / 骨架残留 / 空磁贴空卡 / console 异常 / 交互控件无可访问名称（A11Y）
- 矩阵：3 主题（暗/亮/跟随系统·亮）× 2 视口（1440/390）× 13 页 = 78 检查
- 退出码：0 全绿，1 有违例（CI/终验门禁用）
- 本次基线：78/78 通过；`baseline.json` 为回归比对基线，PNG 78 张为像素对照。

## 本轮顺带修复
- 提供者页 46 个批量选择复选框缺可访问名称 → 行复选框加 `aria-label="选择 <名称>"`，全选框加 `aria-label="全选"`。
