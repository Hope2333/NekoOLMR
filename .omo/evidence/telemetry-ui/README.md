# 遥测历史 + 导航三模式 + Logo 位置 验收

## 后端
- `GET /api/ui/metrics/history?since&until&kind=rollup|raw&bucket`：since/until 接受秒级时间戳或 ISO8601；rollup 空自动回退 raw（前端）。
- 实测：`kind=raw&since=-10min` → n=3 桶，含 n/errors/avg_ms/p95_ms/tokens；rollup 尚无闭合桶时为 0。
- 块存储目录 `$GATEWAY_STATE_DIR/../telemetry`（`GATEWAY_TELEMETRY_DIR` 可覆盖）；1MiB 轮转、保留期/容量裁剪可配（设置→系统 5 项）。
- tests/test_telemetry.py 5 测；全量 939 passed / 4 skipped。

## 前端（CDP 实测，console_errors=0）
- 外观新增 Logo 位置（左/上/右）：`parent` 校验——top→`.topbar-inner`、right→顶栏且 `body.brand-right`、left→`.rail`。
- 导航三模式：icon→`.mtab span` display none / svg inline；text→反之；both→两者 inline。
- 子标签图标：模型/提供者/钥匙/会话/指标/分析 各 14px SVG。
- 历史卡片：`#hist-chart` 3 条 path、7 个数据点 `<title>` 悬停提示；hint「3 点 · raw · 桶 60s · 原始保留 7.0 天 / 256 MiB」。
- 矩阵扫描（9 页 × 暗/亮 × 1440/390）：横向溢出 0、骨架残留 0、console 0。
- 亮色/暗色原生控件 color-scheme 修正（含 amoled）。
