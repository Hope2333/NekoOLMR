# task-7-limits — provider/account 级 tpm/rpm/并发限流证据（gateway/limits.py + tests/test_limits.py）

提交前基线（todo 7 开工时实测）：full suite `458 passed / 4 skipped`。

## 1. 全量测试（neko-test venv，Python 3.14.9）

命令：
```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q
```
输出（tail）：
```
485 passed, 4 skipped, 1 warning in 19.49s
```
⚠ 本仓为共享工作树：运行时有并行 agent 在途 todo 8 的未跟踪文件
（`gateway/notify.py`、`tests/test_notify.py`、`tests/test_api_notifications.py`，
共 16 条测试）与 `gateway/gateway.py` 的 37 行未提交改动（非本任务产生）。
排除它们后的可归因数字（即 baseline 458 + 本任务 11 条新增）：
```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q \
  --ignore tests/test_notify.py --ignore tests/test_api_notifications.py
```
输出：
```
469 passed, 4 skipped, 1 warning in 18.15s
```
469 = 458 基线 + 11 条新增（tests/test_limits.py）。本 commit 只 add 本任务 3 个文件，
不含 todo 8 在途文件与 gateway/gateway.py 改动。

## 2. limits 测试（双解释器）

neko-test venv（同上命令单文件）：`11 passed in 0.07s`
命令：
```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 /usr/bin/python3 -m pytest tests/test_limits.py -q
```
输出：
```
11 passed in 0.01s
```
（两解释器均为 Python 3.14.9；系统 python3 通过 = stdlib-only 约束成立。）

## 3. 纯 stdlib 校验

命令：
```bash
grep -n "httpx\|fastapi\|aiohttp" gateway/limits.py
```
输出：无匹配行，退出码 1（0 matches）。

另（补充，非验收项）：`HOME=/tmp/opencode/fakehome python3 -c "import gateway.limits"`
无文件系统副作用，默认状态路径解析为
`/tmp/opencode/fakehome/.local/share/neko-olmr/gateway/limits.json`（证明 import 无 I/O、
路径随 HOME 走）。

## 4. 状态路径决策（编排方裁定）

计划 §2.4 不变量 4 只写「持久化到 `state/limits.json`」，未钉死 `state/` 的解析。
编排方裁定：`LimitManager` 默认状态路径 =
`$GATEWAY_LIMITS_STATE`（env 覆盖，构造时读取）；未设 env 时 =
`~/.local/share/neko-olmr/gateway/limits.json`（user-share，网关以用户身份运行，
放 user-share 与仓库写权限解耦，且计划 §7 回滚步骤 4「可直接删除重建」
依赖用户可写位置）。`LimitManager(state_path=...)` 显式传参优先（测试用 tmp_path）。
默认路径只在构造时解析为 str，import 时零 I/O。

## 5. 设计取舍（规格未钉死处的选择）

- 窗口为半开 (now-60, now]（purge 丢弃 ts <= now-60）：保证 RateLimited.wait_s
  严格可行——等待恰好 wait_s 后最早条目已出窗，不会「等满仍被拦」。
- try_acquire 检查顺序：concurrency（硬顶，wait_s=0.0, reason="concurrency"）
  → rpm（wait = 最早条目出窗时刻 - now，恒 >0）→ tpm（wait = 最早「能腾出
  est_tokens 额度」的出窗时刻 - now；est > tpm 时返回 60.0 整窗）。
- record() 幂等（lease._recorded 标记）；条目已被窗口 purge 时仍释放 in-flight。
- decay_from_persisted：limits 仅对 data 中出现的键原地更新（缺键保留现值；
  load() 路径上桶为新建，现值 0，行为不变）；in-flight 恒重置 0（在途请求不跨
  重启，恢复会白占并发额度）；保留条目的 tokens 一律降级 0——重启后只计请求数
  （rpm），不放大 tpm 额度（计划 §2.4 不变量 4 / §8 风险对策）。
- persist() 节流 5s 用 time.monotonic() 实墙时钟（与可注入的 now_fn 假时钟解耦，
  测试不靠 sleep）；首次 persist 必写；flush()/close() 无条件写（tmp + os.replace
  原子落盘）。
- load() 损坏态（JSON 解析失败 / 顶层非 dict / 条目畸形）一律干净启动并打
  stderr 一行日志，永不 raise。

## 6. 偏差记录

- 共享工作树并行 agent 在途 todo 8 文件使字面全量命令输出为 485（含其 16 条）；
  可归因数字 469 已在 §1 给出。本 commit 未触碰 `gateway/gateway.py`（其 37 行
  改动属 todo 8 在途，未 stage）。
- 初版 limits.py docstring 以「不 import fastapi/httpx/aiohttp」表述纯 stdlib 约束，
  导致 §3 grep 命中 docstring 行；已改写为「不 import 任何 web 框架或 HTTP 客户端
  库」，grep 归零（非行为改动，改后 11/11 复跑通过）。
