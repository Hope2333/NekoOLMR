"""Task 5：seam 契约清单测试。"""

from __future__ import annotations

import re
from pathlib import Path

import gateway.gateway as gw
from gateway.seams import (
    DATA_SEAMS,
    EXTRA_SEAMS,
    FUNCTION_SEAMS,
    SEAM_NAMES,
    assert_seams,
    missing_seams,
)


# 勘探得到的「测试实际 patch 的 gw 属性名」并集（40 个）。
KNOWN_PATCHED = {
    "asyncio", "BACKENDS", "ensure", "_exec_modality_tool", "_provider_conn",
    "_modal_policy_call", "_fetch_upstream_models",
    "_gpu_snapshot", "_hedge_plan", "iter_openai_chunks", "_limits_mgr",
    "LOG_POLICY_DEFAULT", "_LOG_PRUNE_LAST", "METRICS", "_metrics_flush",
    "METRICS_FLUSH_MIN_S", "METRICS_STATE", "MODALITY_OUTPUT_DIR", "MODEL_HEALTH",
    "MODELS", "netlayer", "_notify_store", "NOTIFY_STORE", "_ORIG_REG_PATH",
    "_pinned_model", "_post_json_with_retry", "_probe_all", "_probe_online",
    "_recent_p50_ms", "REG", "_registry_backup", "_registry_save", "REG_PATH",
    "RETRY_STATS", "route", "SESSION_SEEN", "TEAM_HEALTH", "_tier_decision",
    "_upstream_open_stream", "_upstream_post",
}


def test_seam_names_cover_all_patched_attributes():
    """SEAM_NAMES 必须覆盖全部已知被 patch 的 gw 属性名。"""
    assert KNOWN_PATCHED <= SEAM_NAMES
    assert len(FUNCTION_SEAMS) == 17
    assert len(DATA_SEAMS) == 15  # +_reg_data / _plugin_on / FAILOVER_ENABLED（插件侧载 + 413 重试测试）
    assert SEAM_NAMES == FUNCTION_SEAMS | DATA_SEAMS | EXTRA_SEAMS


def test_assert_seams_current_module():
    """当前 gateway 模块暴露全部 seam 名 → assert_seams 为真，缺失集合为空。"""
    assert assert_seams(gw) is True
    assert missing_seams(gw) == frozenset()


def test_patched_names_in_tests_are_covered():
    """从 tests/ 源码正则扫出的 setattr(gw, NAME) 也被 SEAM_NAMES 覆盖（防漂移）。"""
    tests_dir = Path(__file__).resolve().parent
    found: set[str] = set()
    pat = re.compile(r'setattr\(\s*gw\s*,\s*"([A-Za-z_][A-Za-z0-9_]*)"')
    for f in tests_dir.glob("test_*.py"):
        found |= set(pat.findall(f.read_text(encoding="utf-8")))
    assert found <= SEAM_NAMES, f"未被清单覆盖的 patch 缝：{sorted(found - SEAM_NAMES)}"
