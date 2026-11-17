# Task 2 前端设计契约一致性 — 证据（执行者 + orchestrator 双重核验）

## 改动（webui/app.css / index.html / ui.js，仅三文件）
- (a) `.status-dot.ok/.warn/.err` 的 box-shadow 光环 → 同色 ink 洗（外层 color-mix 22% + ::after 实心内点），基类加 position:relative。语义色不变。`grep -n box-shadow webui/app.css` 仅剩第 4 行注释，实样 0。
- (b) ui.js `skeleton()` helper 产出 class `skel` → `skeleton`（与 app.css:1234 CSS 定义统一），API 签名不变。
- (c) index.html `<head>` CSS link 前插入同步内联脚本：读 localStorage["neko-theme"]（缺省 dark）、校验 dark/light/amoled、设 documentElement.dataset.theme（amoled→dark + data-amoled=1），与 app.js:236-241 applyTheme 完全同源。消除亮色/amoled 刷新 FOUC。
- (d) `#bp-status` 加 role="status"；`#toast` 本就是 index.html:555 静态元素且已带 role="status" aria-live="polite"（计划假设需补，经查已满足，如实记录，未重复添加）。
- (e) app.css 端口 hover r:7 → r:8，与 docs/DESIGN-LANGUAGE.md:220 对齐。

## QA（真实输出）
- `grep -n box-shadow webui/app.css` → 仅第 4 行注释；实样 0 ✓
- `grep -n 'class="skeleton"' webui/ui.js` → 命中 36 行 ✓
- `grep -n neko-theme/dataset.theme/documentElement webui/index.html` → FOUC script 命中 ✓
- `grep -n 'role="status"' webui/index.html` → bp-status + toast 容器命中 ✓
- `bun` Transpiler 语法门 → UIJS_OK ✓
- 三主题截图 PIL 采样（1440×813）：
  - dark 中心 (26,26,32)，暗像素 99.0%
  - light 中心 (233,233,240)，暗像素 0.2%（<1% ✓，无暗色残留）
  - amoled 中心 (14,14,18)，暗像素 99.5%
- 三主题截图 console_errors = 0
- 截图：task-2-{dark,light,amoled}.png

## 计划与现实不符（如实记录）
(d) toast 部分前提不成立：#toast 本就是 index.html 静态元素且已带 aria-live，无需补、无需 app.js 配合。
