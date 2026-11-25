# OpenDesign craft pass + 缺陷修复（2026-11）

## 用户指令（逐字）
「总览-磁贴上移下移仍然不生效。另外，我们接入OpenDesing获得全面深度设计语言升级和必要部分重新设计。[Image 2]鼠标处无法之前约定的提供组绑定批量编辑功能编辑，而且模板和编辑、添加似乎有许多误解。[Image 1] 布局诡异且无法实际使用。」

## OpenDesign 接入结论
技能 `frontend-design-open-design`（name=frontend-design）已读。其 Open Design Integration 条款：仓库已有 DESIGN.md/tokens 为 source of truth。故 **Prism（docs/DESIGN-LANGUAGE.md）为品牌契约优先**，OpenDesign 提供 craft 审查视角（排版/色彩/布局/动效/anti-slop/状态完整性）。本轮 craft pass 全在 Prism 契约内：无 box-shadow（grep 仅 1 注释命中）、无彩色侧条、色调阶梯分层、动效只服务状态。

## 修复 1：磁贴上下移（c0e4c26，前轮）
renderStats keyed diff 缺 DOM 重排 → 按 order `host.appendChild(el)` 逐序移动 + chips 重新置底。CDP 实证 GPU/档位互换、order 变化。

## 修复 2：providers 类型切换丢字段（真 BUG）
- 根因：`.frow:has(> input[data-k]), .frow:has(> input[list]` 选择器缺 `]`；且 `insertAdjacentHTML("beforebegin", …)` 把新字段插到 `<form>` 外（sibling），导致字段脱离表单、提交丢失。
- 修法：动态字段包进 `<div class="frows" data-frows>`；类型切换时快照同名键值→`box.innerHTML = …`（容器内），同名键回填防止误解（切换不丢值）。
- CDP 实证：online 8 字段 → 切 llama 10 字段，全部 `closest('form')===form`，字段名正确，console 0。

## 修复 3：批量归组可发现性 + 语义
- 根因：批量条 `#apis-bulk` 默认 `hidden`，未勾选行时完全不可见 → 用户「鼠标处无法批量编辑」。
- 改为常驻：未选时文案「勾选行后可批量操作」+ 按钮/下拉 disabled（色调弱化 `opacity .45`，非灰度）；选中后文案「已选 N · 可批量归组/探活/删除」+ 全部 enable；`:has(input[data-sel]:checked)` 容器上 `--primary-container` 洗色提示激活态。
- CDP 实证：bar 可见、disabled before=true→after=false、组选项 `["","主力","__none__"]`、文案更新，console 0。

## 修复 4：蓝图页布局层级（OpenDesign craft）
- `.bp-meta` 5 列@178px 过窄 → `minmax(180px,1fr)` 4 列@222px + gap sp-3；移动端 2 列。
- `.cfg-modes` tab 与说明挤一行 → `flex-wrap` + hint `flex:1 1 100%` 独占行（实测 hint 宽 509px），tab min-width 64px 居中。
- `.bp-sec h3` 用 `--primary` ink（实测 rgb(158,197,255)）作视觉锚点；`.bp-canvas-bar` 工具组右对齐、提示独占行。
- CDP 实证：metaCols=4×222px、tabsWrap=wrap、hint 独立、h3 primary，console 0。OCR 实证各区块文字不溢出。

## 复验
- 全量 793 passed / 4 skipped；bun PARSE OK；box-shadow 实规则 0。
- 4 组 CDP 截图 console_errors 全 0：fix-prov/fix-bulk/fix-bp/fix-tile。
- 生产 health=200（网关已重启）。
