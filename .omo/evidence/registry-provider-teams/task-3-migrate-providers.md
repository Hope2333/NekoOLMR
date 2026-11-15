# t3 证据 — registry 提供者实体迁移（`feat(tools): registry 提供者实体迁移`）

## 交付
- 新增 `tools/migrate_providers.py`：`plan_migration(data)`（纯计算）/
  `apply_migration(path)` / CLI `--dry-run`（默认）/ `--apply`。
  - providers = `Registry.providers_view()`（3 条，冲突 pid 加 `-2`）
  - `online_groups` → `teams` 策略壳（含 `online_groups` 壳），删顶层键
  - image_models 补 `provider_id`（三元组匹配，未匹配 `local`）
  - templates 原样；任何模型值不改
- 新增 `tests/test_migrate_providers.py`：9 测
- 迁移 `gateway/registry.json`：v1 → v2（providers + teams + image provider_id）

## 范围外但为验收/正确性所必需的三处配套改动
1. `tools/snapshot_registry.py`：t1 脚本只有 `--check`，没有任务验收命令要求的
   `--compare FILE`。抽 `verify(stored,label)`，新增只读 `--compare`（0/1 退出码）。
   `--check`/`--expect-aggregate` 行为不变。
2. `gateway/registry.py`（3 行）：t2 `_resplit_v2()` 步骤 2 对「镜像中已归属子条目」
   不跳过，导致对**已含完整镜像的 v2 文档** `save()` 时重复创建
   `token-sensenova-cn-2` 等 3 个 provider（首次真实 `--apply` 实测 3→6）。
   修复：先收集 `attributed`，步骤 2 `if name in attributed: continue`。
   回归测试：`test_save_after_migration_does_not_duplicate_providers`。
3. `tests/test_registry_v2.py`：改 fixture 从生产现态还原 v1 形状
   （`_as_v1`：仅回退 providers/teams/image provider_id，models 值一字不动）。
   否则生产转为 v2 后，t2 的「v1 只读兼容」测试会因生产已是 v2 而失败。
   未删除任何测试。

## 迁移前后
`git show HEAD:gateway/registry.json` 为迁移前 v1；迁移后独立校验（不依赖派生实现）：

```
models_before 45 models_after 45
exact_equal True
mismatched []
model_prefix_on_provider False
model_prefix_on_child ['gemini-', 'gemma-']
other_children_with_prefix ['google-aistudio']
image_provider_ids {'sensenova-u1.5-lite': 'token-sensenova-cn',
 'gemini-2.5-flash-image': 'generativelanguage-googleapis-com',
 'gemini-3-pro-image': 'generativelanguage-googleapis-com',
 'gemini-3.1-flash-image': 'generativelanguage-googleapis-com',
 'gemini-nano-banana-2.1': 'generativelanguage-googleapis-com'}
teams {'online_groups': {'kind':'policy','passthrough':True},
 '主力': {'kind':'policy','passthrough':True},
 '备用': {'kind':'policy','passthrough':True},
 '多模态': {'kind':'policy','passthrough':True},
 '长文': {'kind':'policy','passthrough':True}}
```

`git diff --stat`（工作树）：

```
 gateway/registry.json      | 979 +++++++++++++++++++++++++++++++++++++++++----
 gateway/registry.py        |   3 +
 tests/test_registry_v2.py  |  36 +-
 tools/snapshot_registry.py |  39 +-
 5 files changed, 976 insertions(+), 114 deletions(-)
（另：tests/test_migrate_providers.py、tools/migrate_providers.py 为新增文件，未在 diff --stat 中）
```

### 双跑字节一致
```
H1=5256bc296c12e5f83bfbb936bc7a53bff9020168a0fd1b927e7d9a2413499b4f
H2=5256bc296c12e5f83bfbb936bc7a53bff9020168a0fd1b927e7d9a2413499b4f
```
第二次 `--apply` 输出：`changes: 0`，未写盘。

### dry-run（迁移前，真实 registry）
```
providers: 3 [token-sensenova-cn(5), apihub-agnes-ai-com(5), generativelanguage-googleapis-com(18)]
teams: 主力, 备用, 多模态, 长文 (+ online_groups policy shell, passthrough=true)
image_models provider_id: sensenova-u1.5-lite->token-sensenova-cn, gemini-2.5-flash-image->generativelanguage-googleapis-com, gemini-3-pro-image->generativelanguage-googleapis-com, gemini-3.1-flash-image->generativelanguage-googleapis-com, gemini-nano-banana-2.1->generativelanguage-googleapis-com
changes: 4 (providers, teams, image_models, online_groups)
dry-run: /home/miao/Projects/NekoOLMR/gateway/registry.json (未写盘)
```

## 快照指纹（迁移后）
```
$ python3 tools/snapshot_registry.py --compare .omo/evidence/registry-provider-teams/registry-before.json
--compare .omo/evidence/registry-provider-teams/registry-before.json: OK count=45 aggregate_sha256=03aaf589f49d8019a3491e040c4263783724e0d004efc07a1dab697912b37b0b

$ python3 tools/snapshot_registry.py --check
--check: OK count=45 aggregate_sha256=03aaf589f49d8019a3491e040c4263783724e0d004efc07a1dab697912b37b0b

$ python3 tools/snapshot_registry.py --expect-aggregate 03aaf589
--expect-aggregate 03aaf589: computed=03aaf589f49d8019a3491e040c4263783724e0d004efc07a1dab697912b37b0b -> OK
```

## 测试
```
$ PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_migrate_providers.py tests/test_registry_v2.py -q
......................                                                   [100%]
22 passed in 0.11s

$ PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q
517 passed, 4 skipped, 1 warning in 19.58s
```
(warning 为 starlette TestClient 的 httpx 弃用提示，非失败)

## 生产冒烟（`systemctl --user restart llm-gateway.service` 后）
```
systemctl --user is-active llm-gateway.service -> active
/health           -> 200
/v1/models        -> 45
/ui/ (follow)     -> 200   （/ui/ 原始 307 跳转，跟随为 200）
agnes-3.0-flash ping -> 200, choice content = 'OK'
```

`~/.venvs/oxr/bin/python -c "import gateway.gateway"` → `import ok`。

## 范围外风险（已记录，未修）
- `gateway/gateway.py:3169` add-online-group 用 `REG.setdefault("online_groups", [])`、
  `:3176` remove 用 `REG.get("online_groups", [])`。迁移删除顶层键后，旧注册表 UI 的
  在线组增删操作会把 `online_groups` 键重新加回文档（与 `teams` 并存），需要后续
  t4/UI 接线时统一到 teams；本次按 brief 未改 gateway.py。
