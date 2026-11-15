"""遥测落盘：快照/恢复/节流，不依赖网关实例。"""
import importlib
import json
import time

import pytest


@pytest.fixture()
def gw(tmp_path, monkeypatch):
    monkeypatch.setenv("GATEWAY_METRICS_STATE", str(tmp_path / "metrics.json"))
    monkeypatch.setenv("GATEWAY_METRICS_FLUSH_S", "0")
    import gateway.gateway as mod

    mod = importlib.reload(mod)
    mod.METRICS.clear()
    mod.SESSION_SEEN.clear()
    for key in list(mod.RETRY_STATS):
        if key == "by_class":
            mod.RETRY_STATS["by_class"] = {}
        else:
            mod.RETRY_STATS[key] = 0
    return mod


def test_flush_then_restore_roundtrip(gw, tmp_path):
    gw.METRICS.extend(
        [
            {"ts": 1.0, "backend": "b", "model": "m", "status": 200, "ms": 12.0,
             "tokens_in": 3, "tokens_out": 5, "tokens_cached": 1, "tokens_prompt": 3},
            {"ts": 2.0, "backend": "b", "model": "m", "status": 429, "ms": 30.0},
        ]
    )
    gw.RETRY_STATS["retries"] = 4
    gw.RETRY_STATS["by_class"]["rate_limit"] = 3
    gw.SESSION_SEEN["s1"] = {"first": time.time() - 10, "last": time.time(), "calls": 2, "max_ctx": 900}
    assert gw._metrics_flush(force=True) is True

    payload = json.loads((tmp_path / "metrics.json").read_text())
    assert payload["version"] == 1 and len(payload["metrics"]) == 2
    assert payload["retry_stats"]["retries"] == 4
    assert payload["retry_stats"]["by_class"]["rate_limit"] == 3

    gw.METRICS.clear()
    gw.SESSION_SEEN.clear()
    gw.RETRY_STATS["retries"] = 0
    gw.RETRY_STATS["by_class"] = {}
    assert gw._metrics_restore() is True
    assert len(gw.METRICS) == 2 and gw.METRICS[-1]["status"] == 429
    assert gw.RETRY_STATS["retries"] == 4
    assert gw.RETRY_STATS["by_class"]["rate_limit"] == 3
    assert "s1" in gw.SESSION_SEEN


def test_restore_drops_expired_sessions(gw, tmp_path):
    gw.SESSION_SEEN["old"] = {"first": 1.0, "last": time.time() - gw.SESSION_SEEN_TTL - 5, "calls": 1, "max_ctx": 0}
    gw.SESSION_SEEN["fresh"] = {"first": time.time(), "last": time.time(), "calls": 1, "max_ctx": 0}
    gw._metrics_flush(force=True)
    gw.SESSION_SEEN.clear()
    gw._metrics_restore()
    assert "old" not in gw.SESSION_SEEN and "fresh" in gw.SESSION_SEEN


def test_restore_missing_file_is_silent(gw, tmp_path):
    assert gw._metrics_restore(str(tmp_path / "nope.json")) is False


def test_flush_throttled(gw, monkeypatch):
    monkeypatch.setattr(gw, "METRICS_FLUSH_MIN_S", 3600.0)
    gw._METRICS_LAST_FLUSH = time.monotonic()
    assert gw._metrics_flush() is False
