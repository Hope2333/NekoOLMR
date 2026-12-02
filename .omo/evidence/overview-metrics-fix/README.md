# 总览指标「死亡」修复

## 两个独立根因
1. **重复模块实例**：`_JS_IMPORT_RE` 只匹配 `./x.js`，不匹配 `../core.js` →
   `ui/pages/overview.js` 拿到**未加版本戳**的第二份 core.js 实例，
   其 `state` 与 bind.js 的不是同一个对象 → `state.metrics24h` 永远为 null。
   修：正则改 `(?:\.\.?/)[^"']+?\.js`；实测 pages 与 bind 都引用同一 `core.js?v=1796231240`。
2. **总览不返回 24h 聚合**：`ui_overview.metrics` 只有 `{entries,max}`。
   修：抽出 `_metrics_agg(window)`（供 `/api/ui/metrics` 复用），
   `ui_overview` 增加 `metrics24h` 字段；前端 core.js 收到后写入 `state.metrics24h`，
   磁贴 calls/p95/cache/sessions/trend 改读 `m24.summary`（24h）。

## 实测
- `/api/ui/overview`：metrics24h.summary.total=2206、calls=2206、cache.hit_ratio=0.8253、sessions.active=15
- 总览磁贴：调用 2,206 次 / 缓存 83% / 活跃会话 15 / P95 60,727ms / 趋势 2,206 次
- console_errors=0；全量 907 passed / 4 skipped
