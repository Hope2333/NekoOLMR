"""近 30 天窗口：/api/ui/metrics 与 /api/ui/analysis 的 window 路径不再被夹到 7 天。

背景：前端「近 30 天」预设发 `window=2592000`，曾因后端把 window 夹到 7 天
（604800）而只看到 7 天；自定区间 since/until 路径早已允许 30 天，且 rollup
默认保留 30 天（rollup_keep_s=2592000）。修复后两条路径上限一致（30 天）。
"""
import asyncio
import time

import pytest

from gateway import gateway as G

MONTH = 30 * 86400


def test_metrics_window_30d_not_clamped():
    r = asyncio.run(G.ui_metrics(window=MONTH))
    assert r["window_seconds"] == MONTH


def test_metrics_window_over_30d_still_clamped():
    r = asyncio.run(G.ui_metrics(window=MONTH * 3))
    assert r["window_seconds"] == MONTH


def test_metrics_30d_series_within_point_cap():
    r = asyncio.run(G.ui_metrics(window=MONTH))
    assert len(r["series"]) <= 96


def test_analysis_window_30d_not_clamped():
    before = time.time()
    r = asyncio.run(G.ui_analysis(dim="model", window=MONTH))
    after = time.time()
    assert r["window"] == MONTH
    assert before - MONTH - 3 <= r["since"] <= after - MONTH
    assert before - 3 <= r["until"] <= after


def test_analysis_window_30d_time_dim_bucketed_6h():
    r = asyncio.run(G.ui_analysis(dim="time", window=MONTH))
    assert r["window"] == MONTH
    assert r["bucket"] == 21600
    assert len(r["rows"]) <= 200
