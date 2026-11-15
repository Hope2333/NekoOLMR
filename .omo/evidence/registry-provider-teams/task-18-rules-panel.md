# t18 全局规则设定面板 证据（2026-11-15）

## 实现
- 数据源 `registry.json` 顶层 `policy_global`（缺省={}=内置默认）；端点 POST /api/ui/policy
  op=get-global / set-global / reset-global（写盘走 _registry_save 备份+原子写）。
- 校验：retry.on 逐类（8 类 rate_limit/server/auth/model_missing/bad_request/timeout/moderation/other）
  动作 kind∈{retry,next_provider,stop,strip_and_retry,blacklist_model,notify}；标量 max/backoff_cap_ms/
  cooldown_cap_s 非负；limits rpm/tpm/concurrency 非负；notify events 白名单 + webhook。
- 热生效：引擎构造三级合并 `_global_retry_cfg`（全局<provider<模型，on 逐类替换）；
  退避/冷却上限 `backoff_cap_ms`/`cooldown_cap_s`；未配 limits 的 provider 取全局限流默认；
  notify webhook/events 回落全局（事件白名单过滤后 emit，webhook 先 provider 后 global）。
- 双模式导入补全：包模式 try 分支原缺 `from gateway import policy as _policy_mod`（实测 NameError 后补）。

## /ui/ 缺陷修复（顺手）
FastAPI 尾斜杠 307 丢 query（`/ui/?theme=light` 曾 307→/ui 主题失效）→ 显式
`add_api_route("/ui/", ui_index)`；修后 200，PIL 亮底 (246,246,249)。

## 验收（活体 8100）
- get-global=200（空 policy_global + defaults 8 类）；set-global=200 落盘 policy_global
  （备份 registry.json.bak-20261115-220654）；reset-global 清除 ✓
- 429→stop 不自撰重试：tests/test_policy_global.py::test_429_stop_no_retry_authored_503
  （全局 rate_limit=[stop] → fake 429 → 503 neko.upstream_error 且上游 calls==1）
- 顶栏：#rules-toggle 在 #theme-toggle 后（rail 列，≤600 底栏最右），抽屉
  矩阵 8 行 + 限流 3 桶 + 通知白名单/ webhook；rules-panel-1440.png / rules-panel-390.png
  （CDP 驱动打开态，drawer 特征色命中；390 底栏 7 钮 ~46px 不溢出=CSS flex 规则+前轮 mobile 实证）

## 事故与教训（本任务发生）
- **registry 污染**：set-global 测试经 _registry_save 把 REG.path 重置回 REG_PATH（真实 registry.json），
  测试 4 行极简 REG 覆盖了生产 45 模型 registry → `git checkout -- gateway/registry.json` 还原
  （45/31 恢复）；后续 _reg fixture 同步 `monkeypatch.setattr(gw, "REG_PATH", p)` 防再犯。

## 兜底
- pytest 全量 652 passed / 4 skipped；bun PARSE OK；py_compile OK
- 全局限流共享 LimitManager（rpm=1 第二请求本地 429 neko.local_rate_limit，上游仅 1 次）实证
