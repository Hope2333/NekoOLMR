"""网关 seam 契约清单（只做清单，不迁任何函数）。

背景：未来若把 gateway.py 按域拆成 APIRouter（providers/teams/blueprints/rules/metrics），
测试里有约 166 处 `monkeypatch.setattr(gw, "<name>", ...)` 依赖这些名字仍挂在 gateway
模块上。本模块把「稳定 seam 名」列成契约，供拆分时的 CI 自省检查：
拆完后 `assert_seams(gateway)` 必须仍为 True，否则说明某个测试缝被搬走/改名。

纪律：
- 本模块不 import gateway（避免循环依赖）；assert_seams 接收调用方传入的 module。
- 只声明名字，不改任何测试行为、不重导出函数。
"""

from __future__ import annotations

from types import ModuleType

# 17 个稳定「函数 seam」——测试通过 patch 这些名字注入 fake 上游/策略/缓存。
FUNCTION_SEAMS: frozenset[str] = frozenset({
    "route",
    "_upstream_post",
    "_post_json_with_retry",
    "ensure",
    "_limits_mgr",
    "_hedge_plan",
    "_tier_decision",
    "_probe_online",
    "_probe_all",
    "_fetch_upstream_models",
    "_exec_modality_tool",
    "_provider_conn",
    "_modal_policy_call",
    "iter_openai_chunks",
    "_registry_save",
    "_registry_backup",
    "_metrics_flush",
})

# 12 个稳定「数据 seam」——测试 patch 这些容器/配置以隔离状态。
DATA_SEAMS: frozenset[str] = frozenset({
    "REG",
    "MODELS",
    "BACKENDS",
    "FAILOVER_ENABLED",
    "REG_PATH",
    "METRICS",
    "NOTIFY_STORE",
    "TEAM_HEALTH",
    "MODEL_HEALTH",
    "_reg_data",
    "_plugin_on",
    "SESSION_SEEN",
    "RETRY_STATS",
    "METRICS_STATE",
    "netlayer",
})

# 自 Task1-4 起新增 / 既有的补充 patch 缝（同样不可在拆分中丢失）。
EXTRA_SEAMS: frozenset[str] = frozenset({
    "METRICS_ROLLUP",
    "METRICS_MAX",
    "SESSION_AFFINITY",
    "TELEM_RAW",
    "TELEM_ROLL",
    "_running_local_count",
    "asyncio",
    "_gpu_snapshot",
    "LOG_POLICY_DEFAULT",
    "_LOG_PRUNE_LAST",
    "METRICS_FLUSH_MIN_S",
    "MODALITY_OUTPUT_DIR",
    "_notify_store",
    "_ORIG_REG_PATH",
    "_pinned_model",
    "_recent_p50_ms",
    "_upstream_open_stream",
    "T1_STABLE",
    "_LOCAL_LAUNCH_LOCK",
    "_tier_plan",
    "LAN_ACCESS",
    "_MAX_BODY_BYTES",  # 审计 R4#8：请求体上限（测试 patch 小值验证 413）
    # Round12 回归测试（tests/test_round12_fixes.py）patch 的 seam
    "resolve",
    "pick_online_backend",
    "_online_fallback_name",
    "_maybe_auto_prune",
    # 汇率绑定 / 模型成本库（tests/test_billing_fx_costdb.py）
    "_FX_CACHE",
    "_COST_DB_CACHE",
    "_fx_fetch_upstream",
    # 遥测归档（tests/test_telemetry_archive.py）
    "_telemetry_flush",
    # 拒答/内容过滤自动重试（gateway/refusal.py + tests/test_refusal.py）
    "REFUSAL_RETRY",
    "REFUSAL_RETRY_MAX",
})

# 全集：必须覆盖测试里全部被 patch 的 gw 属性名。
SEAM_NAMES: frozenset[str] = FUNCTION_SEAMS | DATA_SEAMS | EXTRA_SEAMS


def assert_seams(module: ModuleType) -> bool:
    """检查 module 是否仍暴露全部 seam 名；缺任一返回 False。

    供未来拆 routes 时的 CI/测试调用：assert_seams(gateway) 当前应为 True。
    """
    return all(hasattr(module, name) for name in SEAM_NAMES)


def missing_seams(module: ModuleType) -> frozenset[str]:
    """返回 module 上缺失的 seam 名（诊断用）。"""
    return frozenset(name for name in SEAM_NAMES if not hasattr(module, name))
