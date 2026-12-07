# 蓝图页三处排版修复

## 1. 蓝图/积木/文本 模式条
- 根因：`#cfg-modes` 复用 `.mtabs` 类 → 继承 `position:sticky; top:64px; width:fit-content`，在设置卡片内部会吸顶错位；且选中态靠 `.mtab-hl` 滑块，该组没有滑块元素 → 三个按钮看起来都没选中。
- 修：`#cfg-modes{position:relative;top:auto;width:auto}` + 补 `<span class="mtab-hl">`；切模式/切分区后 `requestAnimationFrame(positionMtabInd)`。
- 实测：1440 → 蓝图 left 3/w 64、积木 75/64、文本 147/64；390 → 三等分 133 且滑块跟随。

## 2. 提供者规则 按键排版
- 根因：`.prov-row` 三列网格，第三列 `auto` 被下拉长文案撑到 263px，整个控件组列 341px；同时 `.dd-btn` 在窄容器里被拉宽。
- 修：行改 flex 换行（`.prov-main/.prov-src/.prov-sum` 各自 `flex:1 1 …`、`.prov-acts` 固定右侧 `flex:0 0 auto`），下拉定宽 168px + 文本省略；≤600 控件组独占一行。
- 实测：1440 控件组 224px（下拉 168 + 清空 44 + 间距），行高 65–91；390 无横向溢出（sw==cw=500）。

## 3. 展开菜单（details）一致性
- `.bp-json summary` / `.net-log-sum` 统一为 flex 行 + 右侧箭头，open 时箭头旋转；去掉原生 marker。
- 实测：bp-json / set-acc 展开后 1440 与 390 的 `scrollWidth==clientWidth`（溢出 0）。

## 门禁
UI 审计 78 OK；bun 13 测 254 断言；pytest 952 passed / 4 skipped。
