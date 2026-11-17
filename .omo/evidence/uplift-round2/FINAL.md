# 质量提升回合 2 — 7 项缺陷/优化终验

起点 4444547 → 终态（本回合）2342099。基线 740 → 782 passed/4 skipped。

## 用户 7 项请求（逐字要点）→ 交付
1. 亮色模式勾选框/输入框发黑 → color-scheme 与主题同步（index.html 内联脚本 + core.js applyTheme）：light→`light dark`，dark/amoled→`dark light`。验证 theme=light meta=light dark，搜索框背景 rgb(239,239,244)，console 0。
2. 缓存命中统计无效 → 根因总览缓存卡读 `state.metrics`（仅指标页填充，总览为 null）；改读 `state.metrics24h`（overview.js cache + sess 两卡）。验证卡显 78% / 10.2M prompt / 已省数据，console 0。
3. 暗色蓝图板块标题发黑 → 真凶是 `.bp-node-type` 的 `fill:var(--node-accent)`，变量写在兄弟 `<rect>` 上不继承 → 回落黑色；移到父 `<g>` + 兜底值。验证 fill=rgb(158,197,255)，对比度 ≥6:1。
4. 模型/提供者切换器滚动动效 → 顶部态下移居中（y=95），滚动>12px 原切换器淡出、标题栏镜像槽淡入（y=17），回顶反向；两处状态同步、点击均切页；transform/opacity + reduced-motion。子代理实现，orchestrator 独立验收（文件范围/语法/我的改动未被覆盖/3 态截图）通过。
5. T1 一直下降 → 新增稳定选档层 `_pick_tier`：加回已加载档显存（消除 raw free 重复计入的螺旋）+ 连续 2 票/降档 20s 冷却 + 在飞请求锁档 + 稳定档历史 `[t1-stable]`。raw `_tier_decision` 纯快照与 legacy 断言不动。模拟 12 次连打：9b→27b 稳定，无降到 4b/2b。
6. 本地模型排队 → 全局 `_LOCAL_LAUNCH_LOCK` 串行所有本地档启动（原 per-backend lock 不跨档，并发 ensure 互相 terminate）。7 测覆盖防螺旋/防抖/在飞锁档/锁串行。
7. (内部) seams 清单随新 patch 缝自动更新（T1_STABLE/_LOCAL_LAUNCH_LOCK），防拆分漂移机制生效。

## 提交链
- afd445d fix(webui): 亮色原生控件配色同步 + 总览缓存/会话卡读24h指标
- 7ba20df feat(webui): 切换器滚动联动 + 修复暗色蓝图标题发黑
- 2342099 fix(gateway): T1 稳定选档防降级螺旋 + 本地后端全局启动锁排队

## 终验
- 全量 pytest **782 passed / 4 skipped**（基线 740 + 新增 tier_stability 7 + seam 清单覆盖）
- py_compile gateway.py OK；全部改动 js bun PARSE OK
- 生产重启 active，health/models/overview=200
- 5 态截图 .omo/evidence/uplift-round2/{light-form,cache-card,tabs-top,tabs-scroll,bp-dark}.png，console_errors 全 0
- 工作树仅 ocr/* 遗留（另一会话 multi-tools 线）+ .omo/notepads/（scratch），本回合逐文件 git add 未混入

## 未做/范围外
- 切换器互切时浏览器把 scrollY 夹到 0（provider 页异步渲染瞬间高度不足）——既有行为，原切换器同样存在，未修。
- overview「当前 T1 档位」显示 raw VRAM 建议（legacy 测试锁定），实际路由用稳定档；真实换档记入 T1_HISTORY 的 [t1-stable] 行。
