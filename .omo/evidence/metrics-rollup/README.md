# 调用趋势断档修复（>1500 次后不再记录）

## 根因
`METRICS_MAX=1500`：内存指标表满 1500 条即 `del` 最旧行，24h 趋势只剩最近 1500 次调用。

## 修复
- 原始表上限 1500 → **4000**（`GATEWAY_METRICS_MAX` 可覆盖）。
- 溢出不再丢弃：`_compact_metrics()` 把最旧批次压进 **分钟级聚合** `METRICS_ROLLUP`
  （n / errors / ms 采样 / max / tokens / status 分布 / by_backend / cache_by_model），
  保留 25h，随遥测快照一起落盘、重启恢复。
- `ui_metrics` 合并原始行与聚合桶：`summary.total/errors`、状态分布、token、缓存经济学、
  吞吐全部按 `n` 加权；新增 `rollup` 数组（ts/n/errors/avg_ms/p95_ms）。
- 前端 `sparkBuckets()` 合并 rollup（`counts += r.n`，`errs += r.errors`，P95 采样），
  24h 趋势不再在 1500 处截断。

## 验证
- `tests/test_metrics_rollup.py` 3 测：溢出保留总量（12 次 → 5 原始 + 7 聚合）、
  429 权重（8 次全部 rate_limited）、快照/恢复保留 rollup。
- 全量 **894 passed / 4 skipped**。
- 活体：`/api/ui/metrics?window=86400` 带 `rollup` 字段，`calls=1500`（历史）、`total=1500`。
