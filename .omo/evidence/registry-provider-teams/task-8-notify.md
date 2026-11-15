# task-8-notify — 站内通知与 webhook 证据（gateway/notify.py + /api/ui/notifications 三端点）

提交前基线（任务启动时）：full suite `458 passed / 4 skipped`。

## 1. 新增测试

命令：
```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_notify.py tests/test_api_notifications.py -q
```
输出（真实）：
```
16 passed, 1 warning in 1.55s
```
- tests/test_notify.py：12 条（emit 形状 / 构造器零 I/O / ring 500（505 emit → 文件恰 500 行、最旧 5 条消失、最新在）/ list since/unread_only/limit 过滤 / mark_read 未知 id→False + read_all 幂等 / 持久化跨实例 / 损坏文件三形态（非 JSON、二进制 junk、非 dict JSON）全部干净重启 / webhook 本地 ThreadingHTTPServer 收到 POST 且 body 含全部 6 字段（POST 的是最新一条）/ webhook 空 ring 不 POST / webhook 关闭端口 await 不抛（stderr 留痕）/ emit 两次 id 唯一 / make_store 读 GATEWAY_NOTIFY_STATE 且不建文件）。
- tests/test_api_notifications.py：4 条（GET 200 形状 {items,unread} + limit 钳制不 422 + unread=true / read-all 200 {"ok":true,"read":N} 且幂等 / 未知 id read → 200 ok:false（不 404）/ unread 口径 API 与 store 一致）。

## 2. 全量测试（neko-test venv）

命令：
```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q
```
输出（真实）：
```
485 passed, 4 skipped, 1 warning in 19.39s
```
485 = 458 基线 + 16（本提交新增）+ 11（并行任务 untracked `tests/test_limits.py`，**不在本提交内**）。

## 3. gateway.py delta：纯新增、单一邻域

命令：
```bash
git diff --numstat -- gateway/gateway.py
git diff -- gateway/gateway.py | grep "^-[^-]" | wc -l
```
输出（真实）：
```
37 0  gateway/gateway.py
0
```
37 插入 / 0 删除；新增块插在 `ui_registry_edit` 返回行（原 :3135）与 `/api/net/*` 区段注释之间——
`NOTIFY_STORE: NotifyStore = make_store()` + 三端点（GET /api/ui/notifications、
POST /{ntf_id}/read、POST /read-all）+ 仿 netctl(:622-627) 的双模式 try/except import。
零 I/O 保证：`make_store()` 构造不建目录/文件/读盘（test_notify.py::test_constructor_does_no_io 钉死）。

脚本模式回落验证（`cd gateway/` 下 `from notify import ...`，即 gateway.py 遮蔽命名空间包时的 except 分支目标）：
```bash
cd gateway && ~/.venvs/neko-test/bin/python -c "from notify import NotifyStore, make_store; s = make_store(); print('fallback import ok:', s.path)"
```
输出（真实）：
```
fallback import ok: /home/miao/.local/share/neko-olmr/gateway/notifications.jsonl
```

## 4. 设计取舍（规格未钉死处的选择，非偏差）

- `since` 排他（ts > since）；since 解析失败 → 不过滤、不崩（API 永不 500 于坏参数）。
- 任何变更（emit/mark_read/read_all）都整体重写 jsonl（= ring 全量）：可观察文件状态与规格
  「append；>500 时重写保最新 500」完全一致，且避免 append/rewrite 混合态；500 行小文件重写成本可忽略。
- id = `ntf_` + uuid4().hex[:8]，与 ring 内已有碰撞则重新生成（测试 8 的「唯一」由此钉死，而非依赖概率）。
- `webhook(url)` POST 的是 ring 最新一条；空 ring → 不 POST、返回 False；失败一律吞异常打一行 stderr 返回 False。
- endpoint `limit` 钳制 1..200（0 → 1）；未知 ntf_id 的 read 端点返回 200 ok:false（规格明令不 404）。
- `NOTIFY_STORE: NotifyStore = make_store()` 用类型注解消费 NotifyStore 导入（免 unused import 告警）。
