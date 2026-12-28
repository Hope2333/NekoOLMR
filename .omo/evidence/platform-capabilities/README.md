# P0.3 platform-capabilities — T5 证据索引（.omo/evidence/platform-capabilities/）

实测日期 2026-12-29，仓库 HEAD `80173b2`（P0.3 T4 完成时点）。
命令均在 `/home/miao/Projects/NekoOLMR` 下执行；Python 解释器统一为 `~/.venvs/neko-test/bin/python`。
契约 snapshot 差异说明见 §2。

## 1. 文件索引（命令 → 产物 → 退出码 → 结论）

| 文件 | 命令 | 退出码 | 结论 |
|---|---|---|---|
| `capabilities.snapshot.json` | `~/.venvs/neko-test/bin/python -c "import json; from gateway import capabilities as c; print(json.dumps(c.probe_all(), ensure_ascii=False, indent=2))"` | exit=0 | `probe_all()` 输出 11 能力键集合完整，无异常；`gpu` 本机无 GPU 落 `available=false reason=nonzero_exit`（nvidia-smi rc=6 "No devices were found"），`compsize` 缺失落 `missing_binary` |
| `pytest-capabilities.txt` | `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_capabilities.py tests/test_capabilities_integration.py tests/test_platform_capabilities.py tests/test_platform_templates.py tests/test_metrics_range_storage_about.py tests/test_correctness_hardening.py tests/test_net_process.py tests/test_mihomo_restart_lock.py -q` | exit=0 | 8 个测试文件全绿：`76 passed, 1 warning in 2.63s`（warning 为 StarletteDeprecationWarning，非本任务引入） |
| `check-sh.txt` | `bash tools/check.sh` | exit=0 | 末尾 `CHECK OK`；py_compile / 全量 pytest / bun test / webui JS / ui-audit 全部 PASS |
| `platform-matrix.txt` | 临时脚本（monkeypatch `sys.platform` + `platform.machine` 后逐组合 `capabilities.clear_cache()` + `probe_all()`；脚本不入仓库） | exit=0 | 3 平台(linux/darwin/win32) × 2 架构(x86_64/aarch64 或 arm64) 共 6 组合键集合一致（11 键）、全程不抛；平台门控能力（`fs_mounts`/`compsize`/`zfs`/`service_manager`/`paddle_worker`）在 darwin/win32 按预期降级 |
| `contract-check.txt` | `~/.venvs/neko-test/bin/python tools/export_contract.py --check` | exit=0 | `[check] OK：contracts/fixtures 与重新生成结果逐字节一致` |
| `contract-check.txt` | `~/.venvs/neko-test/bin/python tools/route_inventory.py --check` | exit=0 | `OK: routes.json 一致（count=89, decorator_lines=91）`（89 路由不变） |

## 2. 契约 snapshot 差异与回填（T5 已执行）

`contracts/capabilities/capabilities.snapshot.json` 原为 **T1 结构占位**（11 能力全
`available=false reason=probe_failed detail={placeholder:true}`，`_note` 自述「由 T2
probe_all() 产出后回填（替换本文件为真实快照）」）。与本次实测
（`capabilities.snapshot.json`）的 `capabilities` 段不一致：占位全部 `probe_failed`，
实测 9 项 available（`fs_mounts`/`zfs`/`ffmpeg`/`ffprobe`/`git`/`chromium`/`xz`/
`paddle_worker`/`service_manager`），`gpu` 因本机无 NVIDIA 设备为
`available=false reason=nonzero_exit`（nvidia-smi 存在但 rc=6），`compsize` 为
`available=false reason=missing_binary`。
T5 已将该文件 `capabilities`/`platform`/`schema_version` 段回填为与
`.omo/evidence/platform-capabilities/capabilities.snapshot.json` 一致，并更新 `_note`
（保留来源命令说明）；回填后 schema 校验（`tools/export_contract.py` 的 `validate()`）
输出 `[]`、exit=0。

## 3. 自检

- 敏感值扫描：`grep -riE 'api[_-]?key|token|secret' .omo/evidence/platform-capabilities/`
  仅命中说明文字/字段名（本 README 第 3 节自身与 pytest 输出中不含任何真实密钥值）。
- 边界：未 `git add/commit/push`；未改 `gateway/registry.json`、其它 `.omo` 文件、任何代码；
  未启动/安装任何服务。

## 4. 退出码汇总

| 命令 | 退出码 |
|---|---|
| probe_all() 快照生成 | exit=0 |
| pytest 8 文件 | exit=0 |
| bash tools/check.sh | exit=0 |
| 平台矩阵脚本 | exit=0 |
| tools/export_contract.py --check | exit=0 |
| tools/route_inventory.py --check | exit=0 |
| 回填后 schema validate | exit=0 |
