# 配置三模式系统 — 升级证据

## 目标（用户逐字）
「蓝图升级为配置：类似模型窗口：可以通过3个模式编辑配置文件：蓝图、积木（类似少儿编程积木编程模式，但没必要拆得太细，积木也可变）、文本（内置编辑器UI,含内置高亮 + LSP + handbook +悬浮备选补全机制，便利高级玩家使用（人类），且同时利于Agent直接接管控制配置文件）」

## 架构
三模式共享同一 spec（`{label,hint,ctx_range,graph,+派生 retry/limits/notify}`），沿用既有 `bpSave`/`bpValidate`（写回以 graph 编译为准）。

### 后端（ed5390f + 本轮补全修复）
- `gateway/config_api.py`（纯逻辑，不 import gateway）：`FIELDS` schema 元数据（含 doc/type/default/enum）、`schema_view()`/`handbook(key)`/`complete(text,pos)`/`lint(text)`。`complete` 用花括号栈解析当前打开的对象路径（避免把已闭合的 graph 算进 retry），lint 做 JSON 语法定位 + 顶层类型 + graph 编译 + 错误类白名单。
- gateway 四个薄端点：`GET /api/ui/config/schema`、`GET /api/ui/config/handbook?key=`、`POST /api/ui/config/complete`、`POST /api/ui/config/lint`（双模式 import）。
- `tests/test_config_api.py` 11 测。

### 前端（本轮）
- `webui/index.html`：bp-editor 内加 `#cfg-modes` 三 tab（蓝图/积木/文本）+ 三个 `.cfg-pane`。积木区：`#cfg-blocks` + 类型选择/添加。文本区：`#cfg-editor`（gutter + highlight overlay + textarea + 补全/hover 弹出层）+ 格式化/校验/应用工具栏 + `#cfg-diag`。
- `webui/app.css`：`.cfg-modes/.cfg-pane/.cfg-block*/.cfg-editor/.cfg-gutter/.cfg-highlight/.cfg-textarea/.tok-*/.cfg-complete/.cfg-hover/.cfg-diag`，Prism token 配色（键 primary/字符串 prism-violet/数字/布尔 error），无 box-shadow/无彩色侧条，≤600px 单列。
- `webui/ui/pages/config-modes.js`（新）：模式切换（localStorage 持久化）；积木（`BLOCK_META` 6 类、点选展开参数、↑↓ 调序、删除、参数变更→重建线性 edges→bpRender/bpPreview 同步图）；文本（JSON 高亮 + 行号 + Ctrl+Space/`.` 补全 + Tab 缩进/采纳 + hover handbook + debounce lint + 格式化 + 应用（文本权威，写回 label/hint/graph + cfgExtra））。
- `webui/ui/bind.js`：import + `wireConfigModes()`。`blueprints.js` 的 `bpFillForm` 填充 `state.cfgExtra`（派生字段随配置保留供文本完整展示）。

## 验收（客观，非 VLM 主观）
- 语法：全部 webui js `bun Transpiler` PARSE OK；accent-stripe 扫描 0 违规。
- 测试：`793 passed / 4 skipped`（含 config_api 11）。
- 浏览器 CDP（`bun /tmp/shot.mjs`，console_errors 全 0）：
  - 三 tab 渲染；切换 graph→blocks→text 均正确（`data-cpane` 对应，pane hidden 同步）。
  - 积木：默认 2 块（触发器#1 / 动作#2），点动作块展开 props，改 wait_ms=250→摘要变 `retry · wait=250`，edges 重建→bp-json 编译正常。
  - 文本：`"graph"`/`"retry"` 均在 JSON 中；gutter 44 行；`.tok-key` 高亮生效；lint 报 `✓ 配置合法`；Ctrl+Space 在 `"retry": {` 后弹出 8 项（首项 max）；handbook 端点 retry.hedge.n 返回 found/type/doc；改 label→「应用到配置」→bp-name 更新（文本权威）。
  - 亮色：text 模式浅底、gutter/工具栏清晰（OCR 实证工具栏「格式化/校验/应用到配置」、行号 1–20、JSON 键值）。
- 截图：`.omo/evidence/config-system/{graph-dark,blocks-dark,text-light}.png`；OCR 实证积木「触发器#1 / rate_limit,server,timeout / 动作#2 / retry·wait=0」、文本「格式化/校验/应用到配置」+行号 1–20+JSON 键值。

## 已知边界（非缺陷）
- 文本写入以 graph 编译为准：直接改 retry/limits/notify 文本字段仅供阅读/补全，落盘时由 graph 重新编译（三模式单一真源）。
- LSP 为内置轻量实现（补全/手册/诊断/高亮），非真正 Language Server 协议；Agent 可直接读写 `#cfg-textarea` 对应的 JSON。
- 待办（未列本轮）：真正 LSP 协议桥接、文本直写 retry 不走 graph、积木块连线可视化（当前为线性链）。
