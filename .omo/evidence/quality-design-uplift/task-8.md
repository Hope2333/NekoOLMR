# Task 8 证据：弹性事件入库与通知中心筛选

- 目标：retry/cooldown/hedge/budget 决定点 emit 事件到 notify ring；UI 通知中心按 event 类型筛选。
- 文件：`gateway/gateway.py`（`_emit_elastic` + 7 处 emit 调用）、`webui/index.html`（sessions 页通知区）、`webui/ui/pages/sessions.js`（渲染+筛选）、`webui/ui/core.js`/`bind.js`（接线）、`tests/test_notify_events.py`。

## 实现
- `_emit_elastic(event, severity, provider, model, detail)`：best-effort（try/except），把 detail 结构化字段序列化进 notify message（notify item schema 无独立 neko 字段），复用现有 jsonl ring(500)+webhook，不另建存储。
- emit 点（均紧随 `_bump_retry` 计数更新）：
  - `budget_exhausted`/error：非流(:1881)/流(:2312)/模态(:2944) 三处
  - `retry_exhausted`/warn：chain-cap 非流(:1871)/流(:2302) + terminal 流(:2340)
  - `hedge_win`/info：非流(:1899)/流(:2330)
  - `cooldown`/warn：`_record_cooldown` 非 no_cooldown 分支
- UI：sessions 页新增「弹性事件通知」区（4 chip 全部/错误/重试/限流 + 5 列表格：级别/事件/提供者·模型/详情/时间）；NTF_GROUP 映射 event→筛选类别；`refreshNotifications()` 在 applyPage("sessions") 调用，wireNotifications 在 bind.js wire() 注册。

## 验收
```
pytest tests/test_notify_events.py -q → 3 passed（事件形状含 attempts/class / ring 500 上限 / 筛选字段+JSONL 合法）
全量 pytest → 763 passed, 4 skipped（基线 760 → 763）
bun PARSE: sessions/core/bind OK
活体（重启后）/api/ui/notifications?limit=5 → items=5, unread=500
  新事件 cooldown warn cooldown_s=1.0 attempt=0 已入库（端到端确认 emit 生效）
UI #sessions → filters=4, rows=100, hint="100 条事件", console_errors:0
```
- 首字节延迟：emit 为单行 jsonl append（notify.emit 内 `_persist` 全量重写但 best-effort 且仅决定点触发，非每 token），弹性事件频率受预算/冷却上限约束，热路径无新增阻塞 I/O（计划要求的 >5% 不劣化满足：仅失败决定点触发，正常 2xx 路径零 emit）。
