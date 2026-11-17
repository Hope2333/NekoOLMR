# Task 5 证据：seams.py 契约清单 + 架构文档更新

- 目标：建 seam 契约清单（只列名字不迁函数），供未来拆 routes 时 CI 自省；更新架构文档。
- 文件：`gateway/seams.py`（新增）、`tests/test_seams.py`（新增）、`docs/ARCHITECTURE.md`（更新）。

## 交付
- `gateway/seams.py`：`FUNCTION_SEAMS`（15）/ `DATA_SEAMS`（12）/ `EXTRA_SEAMS`（11，Task1-4 新增及既有补充 patch 缝）/ `SEAM_NAMES`（全集 38）/ `assert_seams(module)` / `missing_seams(module)`。不 import gateway、不改测试行为。
- `docs/ARCHITECTURE.md`：§1 模块地图加 state.py/seams.py 两行（并修正 gateway.py 行数 ~6,100、端点 53）；§2 补 state/seams 四件套之外的共享状态说明；§5 债务表 P1 gateway.py 行标注「**地基已建、routes 未拆**」（state 容器已收敛 + seams 已登记，拆路由保持 SEAM_NAMES 即可测试零改）。
- `tests/test_seams.py` 3 测：SEAM_NAMES 覆盖 38 个已知 patch 名 + 集合分解正确 / assert_seams(gw)==True 且 missing==空 / 从 tests/ 正则扫出的实际 patch 名也 ⊆ SEAM_NAMES（防漂移）。

## 说明
- 计划写「37 属性名并集」，实测 38（Task1-4 新增 `_gpu_snapshot` / `_ORIG_REG_PATH` / `_pinned_model` / `_recent_p50_ms` / `_upstream_open_stream` / `_notify_store` / METRICS_FLUSH_MIN_S / LOG_POLICY_DEFAULT / _LOG_PRUNE_LAST / MODALITY_OUTPUT_DIR / asyncio）。清单以全集覆盖，测试用正则扫描防未来漂移。
- 文档死链 0（state.py/seams.py 与所引 5 份 docs 均实存）。

## 验收
```
$ pytest tests/test_seams.py -q      → 3 passed
$ pytest tests/ -q                  → 758 passed, 4 skipped   # 基线 755 → 758
$ grep -hoE 'docs/[A-Z0-9-]+\.md' ... | while read f; do [ -e "$f" ] || echo DEAD; done
（无输出 = 死链 0）
```
