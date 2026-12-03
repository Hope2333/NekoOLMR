# 提供者页打磨 + 代理 7890 修复

## 用户报告（m07867/m07871）
- gemini-3.8-flash 不可达（ConnectError via 127.0.0.1:7890）
- 「看，许多问题」（提供者页截图）

## 根因与修复
1. **gemini 不可达**：生成的 mihomo 配置 `rules: [MATCH,DIRECT]`，mixed-port 7890 把被墙流量直连 → 超时。
   改 `net/genconfig.py` 兜底规则为 `MATCH,GLOBAL`（走 GLOBAL 选择器=当前节点）。
   实测：`curl -x 7890 https://generativelanguage.googleapis.com` → 403（到达谷歌）；gemini-3.8-flash 从 ConnectError 变为上游 503「高需求」（Google 侧）。
2. **api5202030 模板残留**：`registry.json.templates` 删除 `api5202030-openai-compat`（12 个模板保留）。
3. **在线组/模板层级混乱**：原来两类 chip 混渲进 `#groups-chips`；改为模板独立 `#tpls-row`（12 chip）。
4. **批量条灰色噪声**：未选中时只显示「勾选行后可批量操作」，按钮/下拉 `display:none`（`.bulk-bar:not(.has-sel)`）。
5. **说明/路径列过宽**：`.apis-desc` 380px ellipsis + title 悬浮看全文，账号 pill 保留在外。

## 视觉模型误报（已用 DOM 尺寸证伪，未改）
- 副标题截断：scrollWidth==clientWidth==200（未截断）
- GPU 文字与进度条重叠：文字 x=1204，进度条 1107–1110，不重叠
- 表格横向溢出：table scrollWidth==clientWidth==1298

## 验证
- 模板行独立（tplChips=12 / groupChips=1）；批量条未选中时按钮隐藏；console_errors=0。
- 全量 932 passed / 4 skipped。
