# Task 9 证据：registry version 契约冻结（M0）

- 目标：registry 写盘递增 version 且备份含旧值；§4 五组契约冻结为不可变字段表；架构债务表更新。
- 提交：`feat(contract): registry version + 数据面契约冻结（M0）`

## 实现
- **registry.py**：`CURRENT_SCHEMA_VERSION=1` + module logger；`Registry.__init__` 记录 `self.version`（缺省/非法→0）；`save()` 先备份旧文件（含旧 version）再 `self.version += 1` 写 `data["version"]` 后原子写；`load()` 低/高 version 只 `log.warning` 不拒绝（为数据面「只接受 version>=本地」预留）。
- **tools/check_contract.py**：离线自省——把 §4 冻结字段表写成 CONTRACT 常量，逐个 preset（7 个）跑 `compile_graph(preset_graph(k))`，断言输出 top keys 恰为 retry/limits/notify，retry 及子结构键 ⊆ 冻结表（可选字段可缺省），并文本检查 gateway.py 三个 error.type + SSE 帧 + 路由键存在 + CURRENT_SCHEMA_VERSION==1。退出码 0/1，报告 JSON。
- **docs/REWRITE-STUDY.md**：文首加冻结声明（2026-11-17，改动需 ADR + 校验命令）；§4.1 字段表改为与 compile_graph 实际输出逐字段一致（hedge 输入侧扩展键归一说明）；§6 M0 标已完成。
- **docs/ARCHITECTURE.md**：§5 债务表 app.js 拆分析旧（标已完成）；删重复的过期「## 6 导航信息架构（提案，未实施）」整节（与已收敛 §6 冲突）。

## 验收
```
pytest tests/test_registry_version.py -q → 3 passed（递增/兼容日志/备份旧值）
全量 pytest → 766 passed, 4 skipped（基线 763 → 766）
py_compile registry.py + check_contract.py → OK
tools/check_contract.py --out contract-fields.json → exit 0（7 presets，errors=[]）
文档死链扫描 → 0
snapshot --compare registry-before.json → OK count=45 aggregate=03aaf589…（version 只影响下次 save 的 registry.json，aggregate 仅覆盖 models 故不变；下次真实写盘后 version 入档，届时单独记账，非回归）
registry.json 当前无 version 键（未被测试污染）
```
- 契约字段一致：compile_graph 实际输出 retry{on{max,ignore_retry_after,no_cooldown,kind,wait_ms},max,ignore_retry_after,no_cooldown,hedge{n,delay_ms,adaptive,max_parallel},budget{max_wall_s,max_waves,max_parallel}} + limits{} + notify{}，与 §4 冻结表逐字段一致。
