# t4 证据：模型继承解析与覆盖集

日期：2026-11-15
范围：`gateway/registry.py`（+93 行）、新增 `tests/test_inheritance.py`

## 实现摘要

- `FROZEN_FIELDS = {"base_url","key_path","proxy","dialect"}`：子条目出现即 `ValueError`（构造 `load()` 与 `resolve_model()` 双重拦截，消息含模型名与字段名）。
- `resolve_model(name)`：`全局默认 policy_global < provider._base_fields < 子override`，dict 递归深合并（`_deep_merge`），返回独立拷贝。v1/本地模型 = 全局层 + 自身 cfg。
- `overrides(name)`：v2 返回子条目覆盖字段名集合；v1 / 非 provider 子模型返回 `set()`。
- `restore_inherit(name, fields=None)`：删除指定/全部覆盖项并 `_rebuild_mirror()`，保证随后 `save()` 的 re-split 不会从旧镜像把覆盖项写回；v1 no-op 返回 `set()`。

## 4 组矩阵（tests/test_inheritance.py）

1. **全局默认 < provider**：global `ctx=1` / `notify`，provider `ctx=2` → resolve 取 2；`notify` 从 global 继承。
2. **provider < 模型覆盖**：m1 覆盖 `ctx=3`，m2 无覆盖 → 3 / 2；`overrides` 分别为 `{"ctx"}` / `set()`。
3. **dict 递归深合并**：global `limits={rpm:1,burst:9}` + provider `limits={rpm:2,tpm:5}` + 子 `limits={tpm:7}` → `{rpm:2,tpm:7,burst:9}`（整键替换会丢 rpm/burst）。
4. **父改跟随/已覆盖不变**：provider `ctx` 2→99，未覆盖 m2 跟随 99，已覆盖 m1 保持 3；嵌套 `limits.rpm` 同验。

附加：4 个冻结字段逐一拒绝、构造后原地改 base_url 在 resolve 时拒绝、restore 选择性→全量（含 save 落盘重载）、v1 no-op、真实 registry 28 个子模型 `resolve_model == models()` 回归。

## 定向测试

```
$ PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_inheritance.py -q
..............                                                           [100%]
14 passed in 0.03s
```

## 全量测试

```
$ PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q
........................................................................ [ 13%]
.................................sss.................................... [ 26%]
........................................................................ [ 40%]
........................................................................ [ 53%]
...............s........................................................ [ 67%]
........................................................................ [ 80%]
........................................................................ [ 94%]
...............................                                          [100%]
531 passed, 4 skipped, 1 warning in 19.55s
```

基线 517 passed / 4 skipped → 531 passed / 4 skipped（+14 新测试，0 failed）。

## git diff --stat

```
$ git diff --stat -- gateway/registry.py
 gateway/registry.py | 93 +++++++++++++++++++++++++++++++++++++++++++++++++++++
 1 file changed, 93 insertions(+)
```

`tests/test_inheritance.py` 为新增未跟踪文件（提交时加入）。
