"""网关可变状态容器（纯数据 + 工厂，零 I/O、零行为函数）。

背景：gateway.py 历史上用十余处模块级可变全局。为未来拆分 APIRouter 做准备，
把这些「会被 mutate 的容器」集中到本模块；gateway.py 顶部以模块级别名绑定
（`METRICS = _state.metrics`），业务代码仍用原模块名，使历史 monkeypatch
（`monkeypatch.setattr(gw, "METRICS", ...)`）测试缝零改动继续生效。

纪律：
- 本模块不得 import gateway / 读取任何 gw.* 名字（否则 patch 失效 + 循环依赖）。
- create_state() 只构造容器，不读文件、不建目录、不探测硬件（fresh HOME 无副作用）。
- 只读配置表（RULE_PRESETS / BUILTIN_BLUEPRINTS / IMAGE_MODELS / VIDEO_MODELS /
  _KEY_FILE_HINTS）按计划授权保留在 gateway.py 模块级，不强制进实例。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any


@dataclass
class GatewayState:
    """全部会被运行时 mutate 的共享容器，逐字段对齐 gateway.py 原定义。"""

    # 会话粘性：sid -> (provider, monotonic)
    session_affinity: dict[str, tuple[str, float]] = field(default_factory=dict)
    # 团组成员探活冷却：模型名 -> 冷却结束 monotonic
    team_health: dict[str, float] = field(default_factory=dict)
    # 调用遥测
    metrics: list[dict[str, Any]] = field(default_factory=list)
    # 分钟级聚合（24h 趋势不被 METRICS_MAX 截断）：key=str(分钟起点) → 汇总行
    metrics_rollup: dict[str, dict[str, Any]] = field(default_factory=dict)
    # 重试/对冲统计
    retry_stats: dict[str, Any] = field(default_factory=lambda: {
        "retries": 0, "by_class": {}, "hedge_wins": 0, "hedge_waves": 0,
        "cooldown_disabled": 0, "exhausted": 0, "local_limited": 0,
    })
    # 会话上下文（首末时间/调用数/max_ctx）
    session_seen: dict[str, dict[str, Any]] = field(default_factory=dict)
    # 死模型健康
    model_health: dict[str, dict[str, Any]] = field(default_factory=dict)
    # 策略引擎单例容器
    policy_singleton: dict[str, Any] = field(default_factory=lambda: {"limits": None})
    # resolve_model 结果缓存
    cfg_cache: dict[str, dict[str, Any]] = field(default_factory=dict)
    # httpx 连接池：((proxy, timeout)) -> AsyncClient
    http_pool: dict[tuple[str, float], Any] = field(default_factory=dict)
    # GPU 快照缓存
    gpu_cache: dict[str, Any] = field(default_factory=lambda: {"ts": 0.0, "value": None})
    # 在线探活缓存
    online_probe: dict[str, dict[str, Any]] = field(default_factory=dict)
    # registry 写盘串行锁（Task 1 引入；RLock 可重入）
    registry_write_lock: Any = field(default_factory=threading.RLock)


def create_state() -> GatewayState:
    """构造一组全新的可变容器。每次调用返回互相隔离的实例（测试友好）。"""
    return GatewayState()
