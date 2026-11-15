# t15 团组页与组级编辑面板 证据（2026-11-15）

## 交付
- 后端 `GET/POST /api/ui/teams`（list/update/probe/manual，gateway.py 区 3640+）
- GP 透传（整体面）：gp_scope.passthrough_teams / passthrough_alias_cards；
  openai_models 追加透传卡（默认全关=45 不变）；_gp_translate 双态（GP 面=选成员+health 冷却，
  整体面=GP/ 前缀需 passthrough，未开 404 明确文案）
- 冷却接线：resolve() vram 分派 + gp translate 传 health=TEAM_HEALTH（TEAM_PROBE_COOLDOWN=300s，
  probe 失败/未知置冷却、成功清除）
- 缺陷修复：`/ui/` 尾斜杠 307 丢 query（?theme= 失效）→ 显式 add_api_route("/ui/")
- UI：#page-teams（rail 第 7 键 / 键盘 7；团队卡=kind 色调 pill+透传 switch+双滑条
  ctx_min 0-1M step1024 / ctx_pref 0-100+成员 mono 行+立即重试/锁定手动）；GP 工具条（提议/应用/刷新）；
  事件全委托；移动端单列+底栏 7 钮 flex:1
- tests/test_teams_page.py 8 测（白名单/404/探活回写/未知成员冷却/manual+GET/passthrough 计数 45↔46 双断言）

## 验收实测（生产 8100）
- teams=31（T1+4 policy 壳+25 gp）；T1 present；cooling=0
- 开 gemini 透传 → /v1/models 45→46 含 GP/gemini；整体面 POST model=GP/gemini → 成员路由
  （[route] model=gemini-flash-latest → online registry 实证）
- 未开透传 GP/agnes-3.0 → 404「GP 团队 agnes-3.0 未开透传（passthrough=false）」
- 还原后 /v1/models=45；快照 compare 03aaf589 全等
- `/ui/?theme=light` = 200（修复前 307 丢 query）；亮底 PIL (246,246,249)

## 全量与门
- pytest 633 passed / 4 skipped；bun PARSE OK；check-accent-stripes 0；三页 console 无错
- 截图：ui-t15-teams-{1440-dark,1440-light,390-dark}.png
