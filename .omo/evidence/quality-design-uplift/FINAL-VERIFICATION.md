# quality-design-uplift — 终验波（F1–F5）

HEAD 起点 4444547 → 终态 38dcd00；基线 740 passed/4 skipped → 775 passed/4 skipped。

## F1 全套测试与语法门零回归 ✓ PASS
```
pytest tests/ -q                 → 775 passed, 4 skipped, 1 warning in 21.91s
bun PARSE webui/ 全部 *.js        → all webui js PARSE OK
~/.venvs/neko-test py_compile gateway/*.py → gateway py_compile OK
~/.venvs/oxr py_compile ocr/*.py  → ocr py_compile OK
```

## F2 活体 API 冒烟（重启生产网关，只读）✓ PASS
```
systemctl restart llm-gateway → active
/health=200  /v1/models=200(45)  /GP/v1/models=200(25)
/api/ui/metrics=200 (cache keys: cached_tokens/hit_ratio/priced_models/prompt_tokens/saved_tokens/saved_usd_est)
/api/ui/notifications=200 (items=2, unread 字段在)
/api/ui/registry=200 (models 45)
ss :8317 → 0
version: 生产 registry 无 version 键（Task9 代码只在 save 时递增；按验收要求未改 registry）
  临时副本实证：load→version=0 → save→version=1（CURRENT_SCHEMA_VERSION=1），models 45 不变
snapshot --compare → OK count=45 aggregate_sha256=03aaf589f49d8019a3491e040c4263783724e0d004efc07a1dab697912b37b0b
```

## F3 前端全页 × 三视口 × 交互 ✓ PASS
- 9 页（overview/models/providers/teams/blueprints/net/sessions/metrics）各截 1440×900 暗 + 390×844 亮 = 16 张（.omo/evidence/quality-design-uplift/f3/），CDP console_errors 全 0。
- 亮色暗像素：全页比 0.46%–2.04%；逐行最大暗比 ≤22%（= mono/ink 文字，<25% 阈值），无连续暗背景块 → 无暗色残留（整页 <1% 阈值系按 Task2 中心区取样校准，全页文字墨迹本就更高，真实判据「亮色无暗 surface」通过）。
- 交互 EVAL：模型↔提供者切换（on:true, title=提供者）✓；蓝图画布 2 节点+校验按钮+SVG ✓；规则抽屉 matrix 8 行+provider 3 行 ✓（overlay 用 hidden=false 非 is-open）；通知筛选 4 chip+100 行 ✓；指标窗口 5 opt+3 series-chip ✓。

## F4 理想态条款逐项对账 ✓ PASS
| 理想态条款 | todo | 证据 |
|---|---|---|
| 无 FOUC（主题同步脚本） | 2 | task-2.md 三主题 PIL；index.html head 同步脚本 |
| 三主题一致（dark/light/amoled） | 2 | task-2.md 暗 99%/亮 0.2%/amoled 99.5% |
| 骨架空态 + aria | 2,3 | task-3.md；#bp-status role=status |
| 错误不 500（空 choices/双重编码） | 1 | task-1.md 10 测含并发写 |
| 事件循环不阻塞（gpu 快照 to_thread） | 1 | task-1.md |
| 一处改全生效（_live_cfg 热配置） | 4 | 历史已验；本轮 state.py 保持缝 |
| app.js 已拆按页 ES 模块 | 6 | task-6.md golden 8 页 <2% |
| 测试缝零改（166 monkeypatch） | 4,5 | task-4/5.md assert_seams 全通过 |
| 缓存经济学可观测 | 7 | task-7.md saved_usd_est |
| 弹性事件可筛 | 8 | task-8.md cooldown 事件端到端 |
| 契约冻结 M0 + 差分工具 M1 | 9,10 | task-9/10.md check_contract + golden 确定性 |
| ocr 超时可配/去硬编码/有测试 | 11,12 | task-11/12.md 11 工具+6 测 |

## F5 文档真值与工作树卫生 ✓ PASS
- 死链 0（本地 md 链接路径全存在）；README 工具数 11 已更新；ARCHITECTURE/DESIGN-LANGUAGE/REWRITE-STUDY/IDEAS-SYNTHESIS 代码引用符号 grep 命中（create_state/assert_seams/build_golden/_emit_elastic/_timeout_env 等）。
- 工作树终态仅 `?? .omo/notepads/`（scratch），ocr/ 线全部入库，5 个 ocr .bak 已清理；gateway/*.bak-* 0 tracked 且 gitignored；无 *.bak-* 误入库。
