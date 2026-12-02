# 「蓝图」升级为「设置」：多级导航 + 四分区

## 目标
原蓝图大区只做规则包编辑，全局规则藏在抽屉、应用入口散在编辑器底部。
升级为设置中心：左侧多级导航（规则 / 全局 / 系统），右侧分区面板。

## 结构
- **规则设定**：原蓝图编辑器（节点图 / 积木 / 文本三视图、列表、校验、保存、编译结果）。
- **规则应用**：对象 × 当前绑定 × 一键应用（提供者 / 团组）；保留原「直接应用到」下拉。
- **全局规则**：从抽屉迁入（提供者规则、错误矩阵、默认限额、通知默认、退化保护敏感度、恢复默认/应用）。
- **系统与存储**：后端 `/api/ui/settings` 驱动的热配置表单。

## 后端
- `GET /api/ui/settings`：按组返回规格（key/label/type/min/max/step/unit/default/desc + 当前值）。
- `POST /api/ui/settings {changes}`：校验 → 热应用 → 写入 `registry.settings`（`_registry_save` 备份+原子写）。
- 可热改项：`metrics_max`、`metrics_flush_s`、`session_ttl_s`、`team_probe_cooldown_s`、
  `model_hide_after`、`model_hide_ttl_s`、`idle_seconds`、`t1_reserve_mib`。
- 启动时 `_apply_persisted_settings()` 恢复；`metrics_max` 调小时溢出批次压入分钟聚合（不丢趋势）。
- `tests/test_settings_api.py` 5 测（规格/热应用+持久化/idle 双写/非法 400/启动恢复）。

## 验证
- 全量 **899 passed / 4 skipped**。
- 活体：默认值 GET 200；`metrics_max=4100` 200 且回读 4100；越界 9 → 400；之后还原 registry 并重启。
- CDP：4 个导航项、4 个面板；系统面板 8 个输入；规则应用 34 行；
  全局面板 matrix 8 行 + 敏感度滑条存在；console_errors 全 0。
- 截图：`rules-390.png`、`system-1440.png`、`apply-1440.png`、`global-1440.png`。
