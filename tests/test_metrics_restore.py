"""重启回放去重 + rollup 覆盖重建（修复趋势数值膨胀）"""
from gateway import gateway as gw


def _row(ts, backend="b", model="m", ms=10.0, status=200):
    return {"ts": ts, "backend": backend, "model": model, "ms": ms, "status": status,
            "tokens_in": 1, "tokens_out": 1}


def test_dedupe_metrics_removes_replayed_duplicates():
    rows = [_row(1000.0), _row(1000.0), _row(1001.0)]
    saved = gw.METRICS[:]
    try:
        gw.METRICS[:] = rows
        gw._dedupe_metrics()
        assert len(gw.METRICS) == 2
    finally:
        gw.METRICS[:] = saved


def test_rollup_rebuild_is_exact_not_additive():
    rows = [_row(1200.0 + i, ms=5.0 + i) for i in range(5)]
    saved_m = gw.METRICS[:]
    saved_r = dict(gw.METRICS_ROLLUP)
    try:
        gw.METRICS[:] = rows
        gw.METRICS_ROLLUP.clear()
        gw.METRICS_ROLLUP["1200"] = {"ts": 1200, "n": 440, "errors": 0, "ms_sum": 0,
                                     "ms_max": 0, "ms": [], "tokens_in": 0, "tokens_out": 0,
                                     "tokens_cached": 0, "tokens_prompt": 0,
                                     "status": {}, "by_backend": {}, "cache_by_model": {}}
        gw._rollup_rebuild_covered()
        assert gw.METRICS_ROLLUP["1200"]["n"] == 5
        assert gw.METRICS_ROLLUP["1200"]["ms_sum"] == sum(5.0 + i for i in range(5))
    finally:
        gw.METRICS[:] = saved_m
        gw.METRICS_ROLLUP.clear()
        gw.METRICS_ROLLUP.update(saved_r)
