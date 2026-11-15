# t13 GP 自动编组 证据（2026-11-15）

## 交付
- gateway/gp.py（204 行纯逻辑）：normalize_name 归一规则（取 / 后最后一段、小写、_→-、
  反复剥 -flash/-lite/-preview/-latest/-alpha/-beta/-it 尾缀，pro/omni 能力名保留，
  全剥空退回原名）；canonical_of（canonical_model_id 优先）；propose（providers_view
  遍历子条目，{canonical:[成员]} 双排序）；apply_teams（幂等：一致的非 manual gp 组不写；
  manual:true 或同 id 非 gp 组跳过）；refresh（added/updated/skipped_manual）；mark_manual。
  成员写法 `{"ref":"model:<名>"}`（现有 provider 无 default_model，不造 provider 成员）。
- gateway.py 三端点（:3580+）：GET /api/ui/gp/propose（纯读）、POST apply（幂等 + 写盘）、
  POST refresh（manual 保护 + 写盘）；写盘走 _registry_save()。

## t13 事故（已修复，同提交）
worker 双模式导入块只接 ModuleNotFoundError；生产脚本模式 `from gateway import gp` 抛
**ImportError（循环导入，gateway 命名空间遮蔽）** 未捕获 → llm-gateway 49 次重启循环。
修复：except ImportError 无条件回落顶层 import gp（gp.py 损坏时 fail-fast 可见）。
其余 4 个导入块（registry/netctl/policy+limits/notify）用长形式 `from gateway.X import Y`
生产实证安全，未动。

## 验证
- tests/test_gp.py 28 passed（聚合/幂等/manual 保护/passthrough false/端点 200 形状）
- 全量 604 passed / 4 skipped（含 f3 活体：修复后生产 /ui=200）
- 生产冒烟：restart 后 active、health=200、ui=200、/api/ui/gp/propose=200
  （count=25 组，v2；样例 agnes-2.5-pro=[-alpha,-beta] 并组成功）
