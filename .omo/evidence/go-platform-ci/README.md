# go-platform-ci 证据索引（P2.4 T5）

- 仓库：~/Projects/NekoOLMR · HEAD `566c4b4` · 2027-01-02T20:56+08:00 采集（T5 重跑时点）
- 执行者：t1273（P2.4 T5）；T1/T4 证据为原实现时点记录（保留），T2/T3 为本次重新采集
- 本机：linux/amd64 x86_64 · go1.27.5 · python `~/.venvs/neko-test`（3.14）

## 1. 文件清单

| 文件 | 内容 | 时点 |
|---|---|---|
| `T1.txt` | gofmt/vet/build/capabilities 冒烟测试/依赖数/platform.go 门禁/静态 QA（原 T1 实现记录，HEAD b981cbb 时点） | 保留 |
| `T2.txt` | omlr-capctl 两次 JSON 输出、stripped-PATH 降级、platform-check.sh 全输出、6 产物 ls | T5 重采 |
| `T3.txt` | capabilities `-v` 测试（10 顶层+19 子全 PASS）、compare_capabilities --check ×2、pytest 4 文件 48 passed | T5 重采 |
| `T4.txt` | 两 CI 草稿 grep 断言、ci.yml 合并说明、build 命令逐字一致、yaml 解析、rust-skeleton 审计 | 保留 |
| `T5-matrix.txt` | 3 OS × 2 arch 能力矩阵：linux 本机实测 + GOOS 编译期标签推导 darwin/windows 规则表 | T5 新增 |
| `F1-plan-compliance.txt` | 终验 F1（HEAD d886c03 重跑）：T1前=b981cbb、白名单 21/143、122 白名单外（121 兄弟计划+arch_test.go）、禁止路径 diff 归因、勾选 5[x]/3[ ]、P2.4 逐 commit、ci.yml 1489e44 两 job | F1 终验（重派） |
| `F2-final-gates.txt` | 终验 F2（HEAD d886c03 重跑）：干净副本 gofmt/vet/test/build、platform-check、6 产物、compare×2、pytest 48、确定性、依赖 2≤3、PASS 13≥10 | F2 终验（重派） |
| `F3-safety-boundary.txt` | 终验 F3（HEAD d886c03 重跑）：服务调用/测试写入/registry/网络/ci 草稿/yaml 5 job/回滚演练（HEAD 既有 test_contract_export 失败对照） | F3 终验（重派） |

## 2. 全量回归（命令 + 退出码 + 结论）

| # | 命令 | exit | 结论 |
|---|---|---|---|
| R1 | `cd go && go test ./... -count=1` | exit=0 | 33 包 ok / 4 cmd 无测试文件，全绿 |
| R2 | `cd go && go vet ./...` | exit=0 | 无告警 |
| R3 | `~/.venvs/neko-test/bin/python -m pytest tests/test_capabilities.py tests/test_capabilities_integration.py tests/test_platform_capabilities.py tests/test_platform_templates.py -q` | exit=0 | 48 passed（1 条 fastapi testclient 既有弃用 warning，与本计划无关） |
| R4 | `sh go/scripts/platform-check.sh` | exit=0 | gofmt ok / go vet ok / go test ok / 6 targets x 2 binaries ok / stripped-PATH degradation ok / compare_capabilities OK / PLATFORM CHECK OK |
| R5 | `git diff -- gateway/ net/ ocr/ contracts/ deploy/ rust/` | exit=0（命令本身） | **唯一内容 = 既有 `M gateway/registry.json`**（本任务开始前工作树已存在的他人修改，153+/154−，含 sensenova-6.8-flash-lite 条目变更；按任务说明记录、不算 T5 失败）。`git diff -- net/ ocr/ contracts/ deploy/ rust/` 输出为空（0 字节） |

边界核对：本 T5 只写 `.omo/evidence/go-platform-ci/` 下 4 个新文件；未改源码/计划/脚本；未 git commit；`go/dist/` 未 add（gitignore 覆盖）。

## 3. 两次一致（同组命令跑两遍，间隔 ≥1s，diff 结果）

确定性字段口径与排除项：

1. **`go test ./... -count=1` 摘要**：两遍输出各经 `sed -E 's/[0-9]+(\.[0-9]+)?s$//'`
   剥离每包尾部计时后逐行 diff → **无差异（diff rc=0）**。
   排除项：每包 `ok … N.NNNs` 的计时值（时间相关，两次必然不同；包集合/ok 状态保留比较）。
2. **`tools/compare_capabilities.py --check`**：两次输出均单行 `compare_capabilities OK`，
   逐字节一致（diff rc=0）。无排除项。
3. **`olmr-capctl capabilities --all --json` 的 available/reason 字段**：两遍各投影
   11 能力 `{available, reason}` + `platform`，JSON 排序后 diff → **无差异（diff rc=0）**；
   且两次完整原始 JSON 亦逐字节一致（各 2275 字节，diff rc=0）。
   排除项（detail 内时间/容量相关字段，两次快照间可能漂移，不纳入比较）：
   - `fs_mounts.detail.{free_bytes,used_bytes}`（磁盘实时用量）；
   - `gpu.detail.{used_mib,free_mib,util_pct}`（显存实时占用）；
   - `git.detail.{commit,branch,subject,dirty}`（若两次快照间有并发提交——本次间隔 ~1s 内
     无提交，实际亦一致，但口径上按易变字段排除）；
   - `compsize/zfs.detail.stdout` 字节计数。
   available/reason 为确定性规则输出，全量纳入比较（本次全 true/false + reason 不变式均稳定）。

## 4. 能力矩阵（T5-matrix.txt 摘要）

- **linux**（本机实测）：正常 PATH 下 10/11 available（compsize missing_binary）；
  stripped-PATH 下仅 fs_mounts（宿主另叠加 paddle_worker，platform-check 用
  NEKO_REPO_ROOT 钉空目录消除宿主差异）。
- **darwin / windows**：GOOS 编译期标签推导——六目标 build + GOOS go vet 全 exit=0
  （fs_mounts 走 !linux 标签）；运行时规则表：darwin 下 fs_mounts/compsize =
  not_supported_platform、service_manager=launchctl、无 CHROME_BIN 时 chromium=missing_binary；
  windows 下 fs_mounts/compsize/zfs/paddle_worker = not_supported_platform、
  service_manager=schtasks、os 快照值 "win32"。arch 映射：x86_64/aarch64/arm64/AMD64。
  细节与规则出处行号见 `T5-matrix.txt`。

## 5. QA 敏感信息

- `grep -riE 'api[_-]?key|token|secret' .omo/evidence/go-platform-ci/`：命中 3 处，全部为描述性文本——
  T4.txt 既有命令标签行 `== grep secrets./shell: cmd ==`、本节 README 自述两行；
  **无任何 API key / token / secret 实际值**，未包含 `~/.secrets/*` 路径内容或
  registry.json 的 key 值。

## 6. 回滚说明（F3 口径）

P2.4 全部改动为纯新增文件（`go/internal/capabilities/*`、`go/internal/platform/arch.go`、
`go/cmd/olmr-capctl/*`、`go/scripts/platform-check.sh`、`go/PLATFORM.md`、
`go/ci/go-platform-job.yml`、`tools/compare_capabilities.py`、本证据目录）+ 草稿改写
（`go/ci/go-net-job.yml`）+ 主代理对 `ci.yml` 的两 job 变更。回滚：
`git revert <T1..T5 commits>`（或删上述路径 + `git checkout 4845c05 -- .github/workflows/ci.yml go/ci/go-net-job.yml`），
即回到 `4845c05` 行为；无数据迁移、无服务安装、无依赖变更、不改任何 Python 源码/契约资产/
部署模板；生产仍由 Python `gateway/` + `net/` 提供服务（不切流），
`NEKO_NET_DISABLED=1` 与 `OLMR_EDGE` 默认行为不变。本 T5 未产生任何代码改动，
证据文件本身亦可整目录删除（不影响运行行为）。
