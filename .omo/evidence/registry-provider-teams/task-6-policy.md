# task-6-policy — 429 裁决核心证据（gateway/policy.py + tests/test_policy.py）

提交前基线：full suite `433 passed / 4 skipped`。

## 1. 全量测试（neko-test venv）

命令：
```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q
```
输出（tail）：
```
458 passed, 4 skipped, 1 warning in 18.38s
```
458 = 433 基线 + 25 条新增（tests/test_policy.py）。

## 2. policy 测试（系统 python3，stdlib-only 约束验证）

命令：
```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 /usr/bin/python3 -m pytest tests/test_policy.py -q
```
输出：
```
25 passed in 0.02s
```
（neko-test venv 下同文件亦 25 passed；两解释器均为 Python 3.14.9。）

## 3. 429 穷尽路径演示（python3 -c）

命令：
```bash
/usr/bin/python3 -c '
from gateway.policy import PolicyEngine, classify
print("classify(429) =", classify(429))
eng = PolicyEngine({"id": "prov-a", "model": "m1"})
for attempt in (0, 1, 2):
    print(f"attempt={attempt}:", eng.actions_for(classify(429), attempt=attempt))
print("穷尽 pinned（无下一家 provider）:", eng.actions_for("rate_limit", attempt=2, pinned=True))
print("notifications =", eng.notifications)
'
```
输出（真实）：
```
classify(429) = rate_limit
attempt=0: [{'kind': 'retry', 'wait_ms': 1000}]
attempt=1: [{'kind': 'retry', 'wait_ms': 2000}]
attempt=2: [{'kind': 'next_provider'}, {'kind': 'notify', 'event': 'rate_exhausted'}]
穷尽 pinned（无下一家 provider）: [{'kind': 'stop'}, {'kind': 'notify', 'event': 'rate_exhausted'}]
notifications = [{'event': 'rate_exhausted', 'error_class': 'rate_limit', 'ts': 0}, {'event': 'rate_exhausted', 'error_class': 'rate_limit', 'ts': 0}]
```
即：429 重试 1/2s 后穷尽 → next_provider（或 pinned/无下一家时 stop，调用方返回网关自撰 503）+ rate_exhausted 通知；绝不透传上游 429。

## 4. 设计取舍（非偏差，规格未钉死处的选择）

- server/timeout 类退避阶梯：规格仅 rate_limit 给定 [1000,2000,4000]；server/timeout 沿用同一阶梯（确定性、与计划 §2.3「5xx 同 provider 重试 ≤2（退避）」一致）。
- provider `retry.max` 覆盖默认 cap（规格「capped by max (default 2)」：缺省 2，provider 显式给定则用其值）。
- `on_blacklist(model, provider)` 的 model/provider 取自 provider_cfg 的 "model" 与 "id"（或 "provider"）键——actions_for 签名由规格钉死、无 model 参数。
- pinned 穷尽时 notify 保留：rate_limit → `[stop, notify rate_exhausted]`。
- notifications 的 `ts` 恒 0，保证字节级确定性（接线时由调用方替换真实时间戳）。
