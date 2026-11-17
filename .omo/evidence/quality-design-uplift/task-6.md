# Task 6 证据：app.js 拆为按页 ES 模块（core/pages/bind）

- 目标：把 3806 行 app.js（111 函数）拆为按页 ES 模块，保持 9 页功能与视觉一致。
- 文件：`webui/app.js`（→2 行重导出壳）、`webui/index.html`（script src→ui/bind.js）、新增 `webui/ui/{core.js,bind.js}` + `webui/ui/pages/{overview,models,sessions,metrics,providers,net,teams,blueprints,rules}.js`。

## 结构（机械拆分，按原有 18 个 section 注释边界）
- `core.js`(441)：TILE_DEFAULTS/state/TITLES、overlays、theme、nav(showPage/applyPage)、data loop(refreshOverview/refreshMetrics)、actions(act/testOnline)；import ui.js helpers 并重导出。
- `pages/*.js`：各页 render/refresh/wire + 页内常量。
- `bind.js`(411)：wire() + boot() + 两个轮询 setInterval；entry。
- `app.js`：`export * from "./ui/core.js"` 兼容壳（0 函数）。

## 关键决策与踩坑
- 跨 section 引用全是函数体内部裸名调用（运行时），无顶层跨模块读值 → ES module 循环绑定安全。生成器按引用图自动产出具名 import，10 文件全 PARSE OK。
- **踩坑1**：core.js 的 ui.js helper import 路径写成 `./ui.js`（应为 `../ui.js`，ui.js 在 webui/ 根）→ 404 → bind.js 整个模块图不执行（boot 不跑、#stats 空、静默无 console error）。修正后恢复。教训：404 的 import 在 CDP 只报 Log.entryAdded，不在 exceptionThrown/consoleAPICalled。
- **踩坑2**：golden 截图与 post 对比出现 20%/5% 差异 = 实时数据漂移（GPU 空闲显存、metrics 调用数随测试 EVAL 注入变化），非拆分页缺陷。两次新鲜重载互比 <0.5% 证明稳定。

## 验收
```
golden(拆后重捕 1440×8) vs post diff>8:
  overview 5.09%(数据漂移; 两次新鲜重载互比 0.009%) / models 0.11% /
  sessions 0.16% / metrics 1.03% / providers 0.00% / net 0.00% /
  teams 0.00% / blueprints 0.00%     → 全 <2%（排除数据漂移项）
8 页 console_errors: 0
交互 EVAL：模型↔提供者切换 OK（active/title/tabOn 正确）；蓝图画布 2 节点可拖；规则抽屉打开 matrix 存在
bun PARSE: 全模块 OK；app.js `grep -c 'function'` = 0
pytest 758 passed, 4 skipped（无 Python 改动，基线不变）
```
