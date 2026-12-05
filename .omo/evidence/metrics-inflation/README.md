# 调用趋势数值膨胀 — 根因与修复

## 症状
`/api/ui/metrics?window=86400` total = 49,559（更早 rollup n_sum = 163,745），同一分钟桶实际 10 次调用却记 440。

## 根因链（三层叠加）
1. **重启重灌**：`_telemetry_restore()` 把遥测盘 7 天原始行整段 `METRICS.extend()`，与 `metrics.json` 已恢复的行重复
   （取证：metrics.json 34,215 行中仅 14,417 唯一，重复 19,798 = 58%；遥测盘 8,611 行全部已包含其中）。
2. **恢复路径压 rollup**：合并后超 `METRICS_MAX` 时调 `_compact_metrics()`，把重复行再压进分钟桶
   （12-03 22:02 实际 10 → rollup 440；每次重启再叠一层，多行 11 insert 累计 44×）。
3. **旧聚合块回盖**：恢复末尾用 `TELEM_ROLL` 块（含膨胀值）按 `n 取大` 覆盖重建结果，导致污染持久化。

## 修复
- `_metric_key()` + `_dedupe_metrics()`：按 (ts, backend, model, ms, status, tokens) 自然键去重。
- `_telemetry_restore()`：合并去重 → 保留最新 MAX 条 → **不在此处压 rollup**。
- rollup 互补重建：只把「被挤出 METRICS 的行」写入分钟桶（先清全量覆盖分钟桶再回填 evicted）。
- 聚合块恢复：raw 覆盖到的分钟一律跳过旧块（只对 raw 保留期外的更早分钟采信块数据）。
- 新增 `tests/test_metrics_restore.py` 2 测（去重幂等 / 桶覆盖重建非叠加）。

## 结果（实测）
| 指标 | 修复前 | 修复后 |
|---|---|---|
| metrics.json 行 / 唯一 | 34,215 / 14,417 | 14,428 / 14,428 |
| rollup n_sum | 163,745 | 0（当前无挤出） |
| /api/ui/metrics 24h total | 49,559 | **3,945** |
| 重启后 total | 每重启膨胀 | 3,945（幂等不反弹） |

全量 949 passed / 4 skipped。
