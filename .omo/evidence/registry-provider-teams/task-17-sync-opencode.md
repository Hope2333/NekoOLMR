# task-17 — `tools/sync_opencode.py`（registry v2 → opencode.json 模型段同步器）

日期：2026-11-15
范围：仅新增 `tools/sync_opencode.py`、`tests/test_sync_opencode.py`；未改仓库其它文件，
未写真实 `~/.config/opencode/opencode.json`（只读 + dry-run）。

## 交付

| 文件 | 说明 |
|---|---|
| `tools/sync_opencode.py` | registry v2 → `provider.neko-olmr.models` 同步器；`--dry-run` 默认 / `--apply`；`--registry` / `--opencode` 可指定路径 |
| `tests/test_sync_opencode.py` | 11 条测试，全部在 `tmp_path` 临时 HOME 的副本上运行 |

复用 `tools/migrate_providers.py` 的先例：模块顶层把仓库根插入 `sys.path` 后
`from gateway.registry import load`，纯 stdlib + registry 纯逻辑，不触网关。

## 生成规则（实现）

1. **可见集**
   - 文本模型：`registry.models()` 镜像（当前 45 条）。
     若模型名本身是 `kind=="gp"` 团组 canonical 且 `teams[name].passthrough` 不为
     `true` → 不生成（当前 25 个 gp 组全部 `passthrough=false`；命中的模型名只有
     `google-aistudio` 与 `agnes-3.0-pro`）。
   - 图像模型：`registry.data["image_models"]`（5 条）全部生成——它们是 registry v2
     的另一事实源（`/v1/images/*`），只是不在 `models` 镜像里。
   - 结果：45 − 2（GP canonical）+ 5（图像）= **48 条生成**。
2. **limit 必填**
   - 已存在条目 **fill-only**：`limit.context/output` 已有值一律不动，只补缺失项。
     context ← `resolve_model(name).ctx`（图像用 cfg `ctx`），缺省 `32768`；
     output ← cfg `max_output`，缺省 `32768`（现有 opencode.json 里最常用的值）。
   - 新条目：context/output 同上；`name` 由 id 人类可读化，能力布尔位/cost 从 cfg 带出。
3. **保留性条目**：现文件中存在但生成集没有的 key **原样保留**（只增改不删）。
4. **只动 models**：`npm` / `name` / `options`（含既有 `apiKey":"local"`）与其它
   provider 一律原样保留；本工具不写 key。

### 为什么是 fill-only（重要）

registry 每条在线模型的 `note` 都写着「ctx/能力以 opencode.json 为真值」。
实测 registry 的 ctx 与现文件不一致，例如：

| 模型 | registry ctx | opencode `limit.context` |
|---|---|---|
| `agnes-2.5-flash` | 512000 | 524288 |
| `bonsai-9b-fast` | 32768 | 262144 |
| `qwen35-08b-wsp` | 32768 | 262144 |

若按 registry 全量覆盖，会把 opencode 的权威值改小（可见性/能力回退），
也必然产生大量字段 diff，违背本任务的验收「dry-run diff 为 0」。
因此实现取「已有值优先、只补缺失」：既不回退现值，又保证新条目/缺字段条目
一定带必填 limit。该取舍已由 `test_registry_change_is_not_applied_to_existing_values`
与 `test_missing_limit_fields_are_filled_not_overwritten` 固化。

> 范围外观察（仅报告，未改）：registry 的 ctx 与 opencode.json 真值长期分叉，
> 是否反向回填 registry 属于另一项任务。

## 49 vs 45 差额定性

现文件 `neko-olmr.models` = 49 条，registry `models()` = 45 条。精确集合差：

- `opencode − models()` = 5 条：`sensenova-u1.5-lite`、`gemini-2.5-flash-image`、
  `gemini-3-pro-image`、`gemini-3.1-flash-image`、`gemini-nano-banana-2.1`
  → **全部是 registry `image_models`**，不是手工条目；生成器现已覆盖（+5）。
- `models() − opencode` = 1 条：`google-aistudio`
  → 它是 `kind=gp`、`passthrough=false` 的 GP canonical，按规则不写。
- `45 − 2 + 5 = 48` 生成；现文件多出的 1 条保留性条目是 `agnes-3.0-pro`
  （同样是 gp canonical：`teams["agnes-3.0-pro"]={"kind":"gp","passthrough":false,
  "members":[{"ref":"model:agnes-3.0-pro"}]}`）。按「不删除」原则**原样保留**，
  不参与生成。`48 + 1 = 49`，账平。

保留性条目逐条说明：

| key | 来源定性 | 处理 |
|---|---|---|
| `agnes-3.0-pro` | registry 模型，但其名字同时是 `passthrough=false` 的 GP canonical → 不可见 | 原样保留（不生成、不删除、不改值） |

## 真实文件 `--dry-run`（未写盘）

```
$ python3 tools/sync_opencode.py --dry-run
neko-olmr.models: 49 → 48 (+0 新增, 1 保留, 0 补 limit)
= agnes-3.0-pro (非 registry 来源，原样保留)
diff: 0
dry-run: 未写盘
dry-run: /home/miao/.config/opencode/opencode.json
EXIT=0
```

`diff: 0` 表示无任何条目新增、字段改动或删除；唯一列出的 `=` 行是上述保留性条目。
写前/写后真实文件 md5 不变：`8e2fbf3821a11d38e4052c69e2c3b2a2`。
（目录里原有 46 个历史 `.bak-*`；本次未新增。）

## 验证输出（真实）

```
$ python3 -m py_compile tools/sync_opencode.py && echo COMPILE_OK
COMPILE_OK
```

```
$ PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_sync_opencode.py -q
...........                                                              [100%]
11 passed in 0.13s
```

```
$ PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q
........................................................................ [ 22%]
.....................sss................................................ [ 33%]
........................................................................ [ 44%]
........................................................................ [ 55%]
...s.................................................................... [ 66%]
........................................................................ [ 77%]
........................................................................ [ 88%]
........................................................................ [100%]
644 passed, 4 skipped, 1 warning in 20.95s
```

基线 ≥633 passed 不回归：644 = 633 + 11 条新测试。

### 覆盖的测试点

- `--dry-run` 不落盘且 `diff: 0`（对比真实文件副本字节）。
- `--apply` 幂等：第二次 apply 文档完全相同、不产生第二个备份。
- 备份生成且内容等于写盘前原文（删一个模型制造真实变化后 apply）。
- 生成集与保留集所有条目 `limit.context` / `limit.output` 必填（`missing == []`）。
- 缺失字段按注册表补，已有值不覆盖。
- 手工条目（`handmade-local`）原样保留。
- `npm`/`name`/`options` 不变，models 里不出现 `apiKey`；其它 provider 不动。
- GP canonical（`google-aistudio` / `agnes-3.0-pro`）不生成；gp 普通成员仍生成。
- 已在现文件里的 GP canonical 作为保留性条目原样留下。
- registry ctx 改变不影响已存在条目的 context。

## 边界遵守

- 未 `git add -A`；未提交（按编排要求由编排方核验后提交）。
- 未改 `ocr/mcp_server.py`、`.omo/notepads/`；未重启生产网关。
- 未删除 opencode.json 其它 provider、未写 key。
- 工作区在本次任务前已有的改动（未触碰）：`M gateway/registry.json`、
  `M ocr/mcp_server.py`、`?? .omo/notepads/`。
