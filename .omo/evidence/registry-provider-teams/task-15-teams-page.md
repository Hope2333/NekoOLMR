# t15 团组页与组级编辑面板 证据（2026-11-15）

## 后端（/api/ui/teams + GP 透传）
- `GET /api/ui/teams` → {teams(31), cooling, probe_cache}
- `POST /api/ui/teams`：
  - `update`：字段白名单 ctx_min/ctx_pref/passthrough/retry/limits/weight/notes（越界 400；team 缺失 404；
    非法值 400；kind 不可改）→ _registry_save（备份+原子写）
  - `probe`（立即重试）：成员并发探活（在线=_probe_online GET /models 不耗 token；本地=alive），
    失败/未知 → TEAM_HEALTH[model]=now+300s 冷却；成功清除；返回 {results, cooling}
  - `manual`：团队标 manual:true（GP 刷新/apply 保护）
- **GP 透传（整体面）**：`gp_scope.passthrough_teams/passthrough_alias_cards`——gp 团队 passthrough=true
  时其 canonical 卡（GP/<canon>）进整体 /v1/models；`_gp_translate` 整体面 GP/ 前缀：
  未开透传 → 404「GP 团队 x 未开透传」；开了 → 选成员路由。GP 面（/GP/*）行为不变（无 passthrough 门）。
- 冷却回写接线：resolve() vram-tier 分派 + _gp_translate(GP 面) 传 `health=TEAM_HEALTH`。
- 缺陷修复（顺带）：`/ui/` 尾斜杠 307 丢 query string（?theme=light 失效）→ 显式
  `app.add_api_route("/ui/", ui_index)`。

## 验收实测（生产 8100）
- teams=31（T1 + 4 policy 壳 + 25 gp）；T1 present；cooling=0
- 开 gemini 透传 → /v1/models 45→46 且含 GP/gemini；整体面 POST model=GP/gemini
  → 日志 `[route] model=gemini-flash-latest -> gemini-flash-latest (online registry)`（成员路由成功）
- 未开透传 GP/agnes-3.0 → 404「GP 团队 agnes-3.0 未开透传（passthrough=false）」
- 还原 → 45；registry 指纹快照 compare 不变（passthrough 属 teams 键，models 聚合不受影响）
- tests/test_teams_page.py 8 测（白名单/404/探活回写/未知成员冷却/manual+GET/passthrough 计数 45↔46）
- 全量 pytest 633 passed / 4 skipped

## UI（#page-teams，rail 第 7 键 / 键盘 7——计划原文「第 5 键键盘 5」系 apis/net 未设定时所写，
现 6 页已占 1–6，偏差记录在此）
- 每团队卡：名称+kind pill（gp=accent 色调）+手动 pill、透传 switch（色调层，无彩条/描边）、
  ctx 门槛/ctx 偏好双滑条（0–1048576 step 1024 / 0–100）、成员数·重试·限流 meta、成员名 mono 行、
  立即重试/锁定手动 + 探活结果行
- GP 工具条：提议（count）/应用/刷新 → /api/ui/gp/*
- 事件委托：滑条/开关 change → update；重试 click → probe；手动 click → manual
- 截图：ui-t15-teams-{1440-dark,1440-light,390-dark}.png（PIL 非背景率 6.6–8.8% = 有卡片内容）
- bun PARSE OK；check-accent-stripes 0；console 无错
