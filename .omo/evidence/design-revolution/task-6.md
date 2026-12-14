# T6 · magazine → atlas：两级导航 + 内容地图面包屑 + 三端响应式

把 WebUI 壳 `magazine` 全量重命名为 `atlas`，并落地两级导航（一级 rail 保留不动；二级页内 TOC + 面包屑）。壳名迁移 + renderAtlasToc 主体由子代理 t797 完成；验收阶段发现并修复 applyShell 缺陷（见下）。改动留工作区未提交（HEAD 回到 62c5dff，仅工作区变更），待人工验收后提交。

## 改动清单（文件:行）

### webui/ui/designs.js（改名，拓扑/细节值不动）
- L21 SHELLS：`id:"magazine"` → `id:"atlas"`（name「地图」，desc 两级导航版式）。
- PRESETS 5 处（L93/95/99/102/106）`"magazine"` → `"atlas"`。
- SHELL_DETAILS：`magazine:` 键 → `atlas:`，值 `{font:"serif",radius:8,density:"comfort",lh:1.65,motion:1,stroke:1}` 不变。
- SHELL_TOPOLOGY：`magazine: TOPO(...)` → `atlas:`，值原样（desktop 236px 栏 / content `236px 1fr` max 1120px；tablet 200px；phone 顶部 static 单栏）。
- resolveShell（L271）：`if (id === "magazine") return { id:"atlas", fallback:false }` —— 旧 localStorage 存 magazine 仍能解析，不回退告警；非法名仍 rail+fallback:true。

### webui/ui/core.js（两级导航 + 壳切换同步）
- 新增 `clearAtlasNav` / `atlasSections` / `scrollAtlasTo` / `renderAtlasToc`（L631-701，均在 export 块导出 renderAtlasToc）。
- `renderAtlasToc`：开头 `clearAtlasNav()` 幂等清旧节点；仅 `document.documentElement.dataset.shell==="atlas"` 时注入；从 `.page` 内 `h2, .card-head h3, .section-title h2` 派生条目并补稳定 id（`atlas-sec-N`）；注入 `.atlas-crumb`（壳名 · 页名 · 首区块，页名取 `TITLES[state.nav][0]`）与 `.atlas-toc`（`<details>` 折叠，锚点平滑滚动）。非 atlas 或切走：只清不注入。
- `applyPage()` 末尾调用 `renderAtlasToc(document.querySelector('.page[data-active="1"]'))`。
- **验收修复（本轮）**：`applyShell()` 原先只设 dataset/CSS 变量，不重建/清理导航 → 通过设置切换设计壳时 TOC 不更新、切走不清理，且 CDP `applyShell("rail")` 后 `.atlas-toc` 不归零。加 `renderAtlasToc(document.querySelector('.page[data-active="1"]'))`（函数声明提升，安全）。修复后 afterSwitchToc=0。

### webui/app.css（19 处改名 + atlas 新样式，其他 7 壳零改动）
- 19 处 `[data-shell="magazine"]` → `[data-shell="atlas"]`：desktop L3409-3415、tablet L3500-3502、phone L3597-3607，数值照搬。
- 新增 `.atlas-crumb` / `.atlas-toc` 三端样式（desktop L3417-3432 / tablet L3520-3523 / phone L3630-3632）：desktop 面包屑 flex gap:8px + `::before "·"` 分隔、TOC details 折叠；tablet 收窄字号；phone 折叠为顶栏下拉。

### 测试同步（断言强度不变，只改名/加兼容）
- tests/ui/shell-viewport.test.js：SPEC.magazine→atlas（sel 改 `[data-shell="atlas"]`，cols 236/200、phone pos static 不变）；L177 ids 顺序 `"magazine"`→`"atlas"`（仍 8 个）。
- tests/ui/slots.test.js：SHELL_TOPOLOGY.magazine→.atlas（cols 236/200 不变）；新增 `resolveShell("magazine")→{id:"atlas",fallback:false}` 兼容断言（增强）。
- tests/ui/design-details.test.js：`x.shell==="magazine"`→`"atlas"`，details serif/8 断言不变。

## 验收命令尾部（原始）
```
bun test tests/ui/      → Ran 54 tests across 4 files.  1286 expect() calls  (0 fail)
bun tools/ui-audit.mjs  → AUDIT OK（117 检查）
pytest tests/ -q        → 955 passed, 5 skipped, 1 warning in 33.02s
```
注：任务书预期 53 tests，实测 54 —— 较基线多 1 条为 slots.test.js 新增的 magazine→atlas 兼容断言（增强，非变弱）。

## CDP 取证（/tmp/shot.mjs，动态 import core.js 走真实 applyShell）
1440×900（atlas 皮肤 atlas-ocean-7，测 rail 宽 + TOC + 面包屑，再 applyShell("rail") 验清理）：
```json
{"before":{"shell":"atlas","railW":"236px","toc":1,"crumb":"地图总览服务探活"},"afterSwitchToc":0}
```
390×844（手机折叠态）：
```json
{"shell":"atlas","toc":1,"tocOpen":false,"crumb":"地图总览服务探活"}
```
两轮 console_errors 均为 0。结论：atlas 壳 rail 宽 236px、`.atlas-toc` 存在(length≥1)、`.atlas-crumb` 文本非空；`applyShell("rail")` 后 `.atlas-toc` 归零（清理生效）；手机端目录 details 折叠(open=false)。

## 截图
- `.omo/evidence/design-revolution/task-6-atlas-1440.png`（1440×900，atlas：左侧 236px 文字目录 + 面包屑「地图 · 总览 · 服务探活」+ 目录折叠块）
- `.omo/evidence/design-revolution/task-6-atlas-390.png`（390×844，atlas 手机：顶部横向导航 + 折叠「目录」下拉）

## 备注
- 清理了 magazine 业务引用；grep 残留仅 resolveShell 兼容分支（有意保留）。
- 工作区此前已存在一版未提交的 atlas 前置改动（含旧命名「地图」），本轮在其上完成并修复 applyShell；stale 的 task-6-atlas-{desktop,phone,tablet}.png 为旧尝试产物，以本轮 1440/390 为准。
- 未 commit：HEAD 回到 62c5dff，全部代码/测试/证据为工作区改动。
