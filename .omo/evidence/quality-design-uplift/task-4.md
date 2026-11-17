# Task 4 证据：state.py 聚合可变全局（保持 monkeypatch 缝）

- 目标：把分散的模块级可变全局集中到 `gateway/state.py`，为未来拆分 APIRouter 做准备，**166 处 `monkeypatch.setattr(gw, ...)` 缝零改动**。
- 文件：`gateway/state.py`（新增）、`gateway/gateway.py`（12 处定义改别名 + 双模式 import）、`tests/test_state.py`（5 测）。

## 设计决策
- 只迁 **12 个会被 mutate 的容器**（session_affinity/team_health/metrics/retry_stats/session_seen/model_health/policy_singleton/cfg_cache/http_pool/gpu_cache/online_probe/registry_write_lock）。
- 5 个只读配置表（RULE_PRESETS / BUILTIN_BLUEPRINTS / IMAGE_MODELS / VIDEO_MODELS / _KEY_FILE_HINTS）按计划授权保留 gateway.py 模块级，不强制进实例——降低大字面量搬运风险。
- 关键缝：业务代码继续用原模块名（`METRICS`、`RETRY_STATS` …），定义处改成 `NAME = _state.field`。`monkeypatch.setattr(gw, "METRICS", ...)` 改的是 gateway 模块绑定，函数模块级查找读到 patch 值 → 缝零改生效。state.py 绝不 import gateway（无循环依赖）。
- 双模式 import：`try: from gateway.state import create_state / except ImportError: from state import create_state`。
- 命名差异：计划写 `_REGISTRY_LOCK`，Task1 实装用 `_REGISTRY_WRITE_LOCK`（state 字段 `registry_write_lock`），此处统一保留后者，语义一致（RLock 串行化 registry 写盘）。

## 验收命令与输出
```
$ grep -nE '= _state\.' gateway/gateway.py     # 12 处别名全在
46:_REGISTRY_WRITE_LOCK = _state.registry_write_lock
451:SESSION_AFFINITY ... 456:TEAM_HEALTH ... 531:METRICS ... 533:RETRY_STATS
534:SESSION_SEEN ... 539:MODEL_HEALTH ... 909:_POLICY_SINGLETON ...
1249:_CFG_CACHE ... 1434:_HTTP_POOL ... 3701:GPU_CACHE ... 3760:ONLINE_PROBE

$ HOME=<fresh> python -c 'import gateway.gateway as gw; ...'
pkg ok list 7 RLock
no dirs: []          # fresh HOME import 零副作用

$ pytest tests/test_state.py -q
5 passed in 0.48s

$ pytest tests/ -q
755 passed, 4 skipped, 1 warning in 21.63s     # 基线 750 → 755，缝零回归
```
- test_state.py 5 测：create_state 字段齐全+实例隔离+初始值逐字一致 / fresh import 无副作用 / patch gw.RETRY_STATS 缝（_bump_retry 读到 patch 对象）/ patch gw.SESSION_SEEN+MODEL_HEALTH 缝（_note_session/_note_model_ok 读到 patch 对象）/ 脚本模式双 import。
