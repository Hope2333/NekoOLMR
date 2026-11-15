# task-5：/api/ui/providers CRUD + 旧 op 兼容映射

日期：2026-11-15
状态：完成（测试 + 生产冒烟全绿）

## 交付

- `gateway/registry.py`
  - 新增 `RegistryConflict` / `RegistryMissing`（端点映射 409/404）。
  - `models()` 两种模式都返回 `data["models"]` **同一个活 dict**；v2 由
    `_rebuild_mirror()` 派生并**原地 clear+update**，`gateway.MODELS` 别名不悬空。
  - `save()` 记录 `last_backup`；同一秒内多次写盘时备份名追加 `-N`，保证每写操作 1 份 `.bak-`。
  - 新增变更 API：`add_model` / `update_model` / `remove_model`（v2 归入三元组
    匹配 provider，无匹配建 `adhoc-<n>`；FROZEN 字段落入 provider 基座、差异留子条目；
    删空 provider 剪除）、`add_provider` / `update_provider` / `remove_provider(cascade)`。
  - v1 文档调用 provider 变更时 `_ensure_providers()` 显式升级为 v2；普通保存仍不发明 providers。
- `gateway/gateway.py`
  - `REG = load(REG_PATH)`（包/脚本双模式导入，仿 netctl）→ `MODELS = REG.models()`。
  - 4 处旧写盘（pin-default / meta-op / set-tool-mode / 通用模型 op）统一走
    `_registry_save()` → `Registry.save()`；pin-default 保留「写失败 only in-memory」语义，
    其余写失败 500（原子写 + 自动备份，旧文件保持完整）。
  - `GET /api/ui/registry` 返回 `REG.data`（FastAPI 可序列化）。
  - 新增 `GET /api/ui/providers`（`{providers, count}`；provider 含基座字段、每个子模型
    解析后 cfg + `overrides` 字段名列表、`health` 由 METRICS 聚合，无数据为 null）。
  - 新增 `POST /api/ui/providers`：`add|update|remove|add-model|update-model|remove-model|restore-inherit`。
  - 旧 `POST /api/ui/registry` 的 add/update/remove(-model) 与新端点共用
    `_validate_model_op` + `_registry_model_write`，保证最终 providers 结构一致；
    image-model 变体保持顶层 `image_models`（不进 providers）。
  - 写模型 op 后维持 `MODELS[name]` / `BACKENDS[name]` 热更新（remove 时 pop + stop）。
  - provider `remove` 无 `cascade` 且有子模型 → 409；默认模型所在 provider 级联删除 → 409（保护 default 不悬空）。

## 测试

新增 `tests/test_api_providers.py`（TestClient + temp registry 注入）：

- provider GET 视图、`/api/ui/registry` 序列化
- add-model 三元组匹配 / 新三元组建 `adhoc-<n>` / 重复 409 / 缺失 update 404
- update-model 重算 diff + 换 provider
- remove-model + 默认模型 409 + 空 provider 剪除
- provider add/update/remove + 有子 409 + cascade 级联 + 运行时清理
- restore-inherit 删 override 并重建镜像
- 旧 op 与新 op 四步序列 → 最终磁盘 providers 深度相等
- image-model 仍留顶层
- 每次写操作 `.bak-` +1
- save 前后 `gw.MODELS is reg.data["models"]`
- v1 文档同套 op 可用

命令与真实输出：

```text
$ PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_api_providers.py -q
15 passed, 1 warning in 0.42s

$ PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q
546 passed, 4 skipped, 1 warning in 19.63s
```

基线 531 + 新增 15 = 546。

## 生产冒烟

```text
$ systemctl --user restart llm-gateway.service
$ curl -s -o /tmp/smoke.json -w '%{http_code}' http://127.0.0.1:8100/health
200
$ curl ... /v1/models        → 200，count 45
$ curl ... /api/ui/providers → 200，21108B
$ curl ... /api/ui/registry  → 200，48223B
```

providers 响应样例（截断 200 字节）：

```json
{"id": "token-sensenova-cn", "backend": "online", "base_url": "https://token.sensenova.cn/v1", "key_path": "~/.secrets/sensenova-api-key", "models": {"sensenova-6.8-flash": {"backend": "online", "base
```

`count = 3`：`token-sensenova-cn` / `apihub-agnes-ai-com` / `generativelanguage-googleapis-com`；
`/api/ui/registry` 内 `models` = 45。同时验证 t2 接线遗留（`REG` 为 Registry 对象）
在生产活体正常。

## brief 外修正（需知会）

1. `_registry_save()` 在 `REG.path != REG_PATH` 时同步写盘目标。原因：既有测试
   （`tests/test_modality_tools.py`）只 monkeypatch `REG_PATH` 作为历史 seam；不同步会把
   测试内存里的 `test-online`/`x` provider 写进真实 registry.json（本次测试过程中已复现并
   用 `git checkout -- gateway/registry.json` 还原，测试产生的 2 个 `.bak-` 已删除）。
2. 保留 `_registry_backup()` 兼容 shim（仅复制文件，不再被内部调用），因为上述既有测试
   monkeypatch 该符号。
3. `Registry.save()` 备份名同秒冲突追加 `-N`，满足「每写操作 1 个备份」验收。
4. provider 级联删除若包含 `default` 模型 → 409（避免 default 指向不存在的模型）。
