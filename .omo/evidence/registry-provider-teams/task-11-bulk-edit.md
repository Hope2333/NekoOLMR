# t11 批量编辑与父/子编辑范围 证据（2026-11-15）

## 实现面
- 批量条（#models-bulk）：全选 checkbox + 行 .chk、#edit-scope 单选（父·提供者默认 / 子·选中行覆盖，默认子）、
  4 字段（ctx / max_output 数字、reasoning 开/关/不变、模态 text/image/video 勾选）、
  预览「将影响 N 个模型（其中 M 个已覆盖）」、应用/清除（webui/index.html:158-186、app.js renderModelsBulk/applyModelsBulk :826-990 区）。
- 父模式 = POST /api/ui/providers {op:"update", name:pid, cfg:基座+字段}；子模式 = 逐选中行 {op:"update-model", name, cfg:resolved+字段}（整体替换语义，前端回传完整 cfg）。
- 本地模型/跨 provider 选中 → 父模式禁用（提示需同一 provider）。

## 缺陷与修复（本轮 E2E 实证）
1. **FROZEN 静默上移事故**：update-model 带 proxy/base_url 变更 → _place_model 把值上移到 provider 基座
   = 单个模型静默改写整组连接目标（E2E 中 evil proxy 200 落盘，registry 指纹 83 行漂移）。
   修复：_registry_model_write（旧/新端点共享）update 分支拦截 FROZEN 变更 → 400「须走父级 provider update」
   （registry.py 保持宽容 + 注释指明端点为校验层；v1 模式不拦截保持旧行为；模型不存在不拦，走 404）。
2. 测试规格修正：test_api_providers::test_update_model_rewrites_diff_and_moves_provider
   三元组移动段 200→400（t4 计划「模型不可覆盖 base_url」优先于 t5 上移语义）；
   test_bulk_edit 同名用例改拒绝断言。

## 定向 + 全量
- tests/test_bulk_edit.py：8 passed（父/子两模式 + 预览对账 + FROZEN 拒绝/同值放行）
- 全量：554 passed / 4 skipped / 0 failed

## 活体 E2E（生产 8100，改后已恢复）
- 子模式 kimi-k3 ctx→999999 = 200，盘上 overrides 含 ctx
- 父模式 apihub-agnes-ai-com ctx→300000 = 200（基座写入；5 子全带 ctx 覆盖值 → 不跟随=覆盖优先设计）
- evil proxy update-model → **400 FROZEN**（修复前 200）
- 恢复：git checkout registry + rm bak + restart → 快照 --compare OK aggregate 03aaf589…45 全等；health=200 models=45

## 截图
ui-t11-models-1440.png / ui-t11-models-390.png（批量条在无选中时 hidden，展开态见 app.js DOM 逻辑 + 测试覆盖）
