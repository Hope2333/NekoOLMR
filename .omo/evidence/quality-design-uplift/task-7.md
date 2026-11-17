# Task 7 证据：缓存经济学（省 token 与估算金额）

- 目标：`/api/ui/metrics` 缓存块扩展 saved_tokens / saved_usd_est / priced_models；UI 磁贴显示估算行。
- 文件：`gateway/gateway.py`（ui_metrics 内计算）、`webui/ui/pages/overview.js`、`webui/ui/pages/metrics.js`、`tests/test_cache_economics.py`。

## 实现
- `_cache_rate(model)`：从 `MODELS[model].cost.cache_read`（per-1M，registry 现状单位）取费率，缺失/非数/负 → 0.0。
- 按 METRICS 每行的 `model` + `tokens_cached` 加权：`saved_usd_est = Σ cached × rate / 1e6`；`saved_tokens = Σ 有定价费率行的 cached`；`priced_models = 命中费率的不同模型数`。无 cost 字段的模型不计入且不崩。
- UI（foot 文案追加，走 esc）：`· 已省 ≈ N token / ≈ $X（估算）`（仅 saved_tokens>0 时显示）；overview cache 磁贴 + metrics 页缓存磁贴各一处。

## 验收
```
pytest tests/test_cache_economics.py -q → 2 passed（有 cost 加权 0.045 精确 / 无 cost 退化 0）
全量 pytest → 760 passed, 4 skipped（基线 758 → 760）
bun PARSE: overview.js / metrics.js OK
活体 GET /api/ui/metrics?window=3600 →
  cache={cached_tokens:2285696, saved_tokens:59520, saved_usd_est:0.000179, priced_models:1}
  自洽：saved_tokens ≤ cached_tokens；单位 per-1M（gemini cache_read=0.03 等）
```
- 说明：METRICS 行 model 为上游名；只有 registry 有 cost.cache_read 的模型计入 saved_tokens（其余 cached 仍计入 cached_tokens/hit_ratio 但不产生金额估算，UI 标注「估算」）。
