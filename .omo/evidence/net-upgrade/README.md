# 网络页升级（NekoRouter 插件条）

用户 m07827：「…另外启用NekoRouter插件后，将提供NekoRouter/模型和模型列表，并升级网络页面。」

## 交付
- `webui/index.html`：net 页 toolbar 后新增 `#net-nr` 插件状态条（状态 pill / 上游 base / 模型数 / 端点 / 测试上游 / 插件页 / 停用）。
- `webui/ui/pages/net.js`：`renderNrStrip()`（plugins 列表判启用 → 拉 status 填模型数与 upstream.base；停用则整条 hidden）；`netAct` 新增 `nr-test`（POST test 端点 + toast）/`nr-toggle`（停用插件 + syncPluginNav + 刷新）/`nr-open`（hash → #nr）。
- `webui/ui/bind.js`：三按钮监听。
- `webui/app.css`：`.net-nr/.net-nr-head/.net-nr-body`（token，无 box-shadow）。

## 实测
- 启用时：条显式，`上游模型 108 个`，note=`https://opencode.ai/zen/v1`，按钮 3 个。
- 测试上游：toast「上游测试 ok · 108 模型 · 2199ms」（CDP 实测，console_errors=0）。
- 停用：条 hidden + rail `#nr` 隐藏；重新启用恢复。
- 钥匙 tab 高亮 + 指示条动画（is-on/aria-selected/indLeft==tabLeft==794）此前已验（0f50db4）。
- 全量 932 passed / 4 skipped。

## 备注
- 活体切换插件状态会写 registry.json → 每次活体后 `git checkout -- gateway/registry.json` 还原（旧进程停机钩子会写回脏数据，教训同前）。

## 修复：节点表全量渲染把页面撑到 9000+px
- 症状（CDP 体检）：`#net-group-body`（代理组）y=8554、订阅 8784、绑定 9001、日志 9166；docH 9000+
  → 169 个节点全量渲染（266→8554），代理组/订阅/绑定/日志全埋到屏幕外。
- 修：`renderNodeTable` 默认只渲染前 25 行 + 「还有 N 个未显示」提示行；
  节点列表标题加「显示全部 (N)/收起」开关（net.js `toggleNodesAll` + bind.js 监听）。
- 复验：默认 26 行（25+提示）、代理组 y=1829、docH 2512、console 0、展开 169 行/收起 26 行、932 passed。
