# F1–F5 终验波（2026-11-15）

## F1 合规
- 计划 20/20 [x]（勾选随本提交）；证据 28 项在 .omo/evidence/registry-provider-teams/
- 本次执行起点=60d801e（t1 基线快照）；60d801e..HEAD 内 **net/ 0 提交**（未改）；npm 0；git add -A 无痕迹；ocr/mcp_server.py 未入库（工作树 M 恒在）
- ss :8317 = 0

## F2 质量
- 全量 `pytest tests/ -q` → **652 passed / 4 skipped / 0 failed**
- bun PARSE OK；8 个 gateway 新模块 py_compile 全过
- fresh-HOME import 无副作用（/tmp/fimp-home/.local 未建）
- 秘钥/空catch/as any 扫描 0（唯一 1 命中为证据文件注释）

## F3 真实路径
- tests/test_gp_scope.py + test_policy_integration.py + test_tier_team.py = **31 passed**（agent 执行）
- 生产只读：/v1/models=45；/GP/v1/models=25 张卡全 GP/ 前缀、与整体面重名 0（隔离成立）；
  /api/ui/providers=200；/api/ui/notifications=200（GET；POST 405=设计，端点只读）

## F4 理想态逐条
- 45 指纹全等：snapshot --compare → OK count=45 aggregate 03aaf589…41
- 8 类错误动作：test_policy 25 passed
- 限流超限被拦：test_limits 11 passed
- GP 默认不 passthrough：25 gp 团队全 false
- T1 行为不变：test_tier_team 12 passed
- 团组页可编辑：/api/ui/teams update 主力 ctx_pref 10→0 活体 200
- 模型表 45 行可批量：t11 实证（父/子两模式）+ /api/ui/providers 200

## F5 文档真值
- 随 t19（0e8580b）完成：字段名 25/25 代码 grep 命中、死链 0、sk-/绝对路径 0 命中
