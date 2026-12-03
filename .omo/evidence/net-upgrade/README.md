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
