# task-12-teams — 团组解析器（gateway/teams.py + tests/test_teams.py）

交付：
- `gateway/teams.py`：纯逻辑团组解析器（成员解析 / weight×ctx_pref 打分 / health+limits 冷却 / 原因分类 / team 只读查询）。
- `tests/test_teams.py`：21 条测试（过滤、打分单调性、冷却、passthrough、空成员、provider default_model、纯逻辑约束）。
- 未改 `gateway/gateway.py` 路由面；`/v1/models` 暴露与通知接线留给 t14。

## 1. 基线（开工实测）

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q
```
```
554 passed, 4 skipped, 1 warning in 19.62s
```

## 2. 定向测试

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_teams.py -q
```
```
21 passed in 0.10s
```

系统解释器（stdlib-only 约束）：

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 /usr/bin/python3 -m pytest tests/test_teams.py -q
```
```
21 passed in 0.03s
```

## 3. 全量测试（提交前，neko-test venv，Python 3.14.9）

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q
```
```
575 passed, 4 skipped, 1 warning in 19.73s
```
575 = 554 基线 + 21 条新增，0 failed。

## 4. 纯逻辑校验

`gateway/teams.py` 全部 import 行：

```bash
grep -n "^import \|^from " gateway/teams.py
```
```
30:from __future__ import annotations
32:import math
33:import time
34:from typing import Any
```

无 fastapi / httpx / aiohttp / gateway.* 依赖；`tests/test_teams.py::test_module_has_no_web_or_gateway_imports`
用 AST 校验 import 集合，防止今后回归。

## 5. 打分公式边界处理（实现落点）

`score = weight * (1 + ctx_pref/100 * log(model_ctx / max(min_ctx, 1)))`

- **log 除零**：分母恒为 `max(min_ctx, 1)`；`min_ctx=0` 时以 1 为基准（不再是 0）。
- **缺 ctx / ctx≤0**：`score = 0.0`，不进入 `math.log`（避免 `ValueError: math domain error`）；
  ctx 缺失按 0 参与过滤（`ctx_hint=0,min_ctx=0` 时可通过、得 0 分；`ctx_hint>0` 时被过滤）。
- **负 log**：ctx 过滤保证 `ctx >= max(ctx_hint, min_ctx) >= min_ctx`；当 `min_ctx>=1` 时
  `ctx/max(min_ctx,1) >= 1`，当 `min_ctx=0` 且 `ctx>=1` 时分母为 1 → log ≥ 0。
- **平局**：`min(candidates, key=(-score, ref))` → ref 字典序小者胜，重复调用结果稳定。
- **权重/字段类型**：`weight`/`ctx_pref`/`min_ctx` 非法值回退默认（1.0/0/0），未知字段忽略；
  bool 不被当成数字。
- **不可用原因**：`no_members`（无成员/非 list）→ `all_filtered`（全被解析或 ctx 过滤）
  → `all_cooling`（至少一个成员通过 ctx 过滤但全在 health/limits 冷却）。
- **provider 成员**：读取 provider 条目的 `default_model`；字段缺失、空串或不在该
  provider 子条目 → 该成员不可用（跳过，不抛异常）。

## 6. 验收覆盖对照

| 验收项 | 测试 |
| --- | --- |
| min_ctx 不足被过滤 | `test_min_ctx_and_ctx_hint_filter`、`test_missing_ctx_counts_as_zero` |
| 理想排序随 ctx_pref 单调 | `test_ctx_pref_monotonic_toward_larger_ctx` |
| 权重生效 | `test_weight_wins`、`test_score_formula_matches_spec` |
| 平局确定性 | `test_tie_break_is_lexicographic_and_stable` |
| health 冷却跳过 / 过期恢复 | `test_health_cooldown_skips_then_expires` |
| 全冷却 → (None,"all_cooling") | `test_all_cooling_reason` |
| limits provider 冷却 | `test_limits_provider_cooldown_skips` |
| 空 members → (None,"no_members") | `test_empty_members_returns_no_members` |
| provider default_model 缺失/不在子条目 | `test_provider_member_without_default_model_is_filtered`、`test_provider_default_model_not_in_children_is_filtered` |
| 字符串简写 | `test_model_shorthand_selects_member`、`test_provider_shorthand_resolves_default_model` |
| 未知字段忽略 | `test_unknown_member_fields_ignored` |
| passthrough / max_chain 可查询 | `test_team_defaults_are_queryable`、`test_list_and_passthrough_teams` |
| 不修改入参 team | `test_select_member_does_not_mutate_team` |

## 7. team 只读视图（供 t14 消费，不接线）

- `get_team(registry, tid) -> dict|None`：原字段保留 + 补 `id/name/kind/passthrough/max_chain/members` 默认值。
- `list_teams(registry)` / `passthrough_teams(registry)`：后者只返回 `passthrough is True` 的团组。
- `max_chain` 读取顺序：顶层 `max_chain` → `retry.max_chain` → 2。
- `passthrough` 缺省：`gp=False`，其它 `True`（计划 §2.4）。

## 8. 范围外观察（未修改）

- `gateway/registry.json` 的 5 个团组仍是 `members: []` 空壳，provider 条目尚无
  `default_model` 字段；解析器已按缺省/缺失路径测试，实际配置由后续 todo 落盘。
