# contracts/capabilities — 平台能力探测契约（P0.3）

本目录是 `platform-capabilities` 计划的**能力清单与探测结果契约**（Todo 1 产出），
对应权威文档 `docs/CAPABILITIES.md`。实现模块 `gateway/capabilities.py` 属 Todo 2，不在本目录。

## 文件

| 文件 | 说明 |
|---|---|
| `capabilities.schema.json` | 探测结果快照 schema（`probe_all()` 返回形状；draft 2020-12 子集） |
| `inventory.schema.json` | 能力清单 schema |
| `inventory.json` | 能力清单：11 个能力的 id / 描述 / 探测方式 / 结果字段 / 缺失降级语义 / 平台矩阵 / 消费点 file:line / 测试锚点 |
| `capabilities.snapshot.json` | **T1 结构占位**（非实测结果），T2 `probe_all()` 产出后回填为真实快照 |

## 为什么不在 `contracts/schemas/`

`tools/export_contract.py:162` 的 `load_schemas()` 载入 `contracts/schemas/*.schema.json` 全部文件，
`:212-214` 对未被任何 fixture 校验覆盖的 schema 报错，`:528` 的 `manifest["schema_count"]` 固定为 10
（增到 11 会破 golden）。能力契约独立成目录，不改 `contracts/routes.json`、不新增路由。

## 快照形状

```json
{
  "schema_version": "1",
  "platform": {"os": "linux", "arch": "x86_64"},
  "capabilities": {
    "<id>": {
      "available": false,
      "reason": "missing_binary",
      "tool_path": null,
      "version": null,
      "detail": {}
    }
  }
}
```

- `capabilities` 键集合固定为 11 个 id：`gpu`、`fs_mounts`、`compsize`、`zfs`、`ffmpeg`、`ffprobe`、
  `git`、`chromium`、`xz`、`paddle_worker`、`service_manager`（与 `docs/CAPABILITIES.md` §1 一致）。
- `reason` 词表：`missing_binary` / `not_supported_platform` / `timeout` / `nonzero_exit` /
  `parse_error` / `probe_failed`；`available=true` 时 `reason` 必须为 `null`。
- 能力 id 与字段名是契约，Rust/Go 实现须产出同形快照。

## 示例 / 占位快照与来源命令

`capabilities.snapshot.json` 是 T1 结构占位（每能力 `available=false, reason="probe_failed"`，`detail.placeholder=true`），
用于自检 schema。**不是实测结果**；T2 用下列命令产出并回填：

```bash
~/.venvs/neko-test/bin/python -c "import json; from gateway import capabilities as c; print(json.dumps(c.probe_all(), ensure_ascii=False, indent=2))"
```

## 自检（只读）

```bash
cd ~/Projects/NekoOLMR
~/.venvs/neko-test/bin/python - <<'PY'
import json, pathlib, sys
sys.path.insert(0, "tools"); import export_contract as e
d = pathlib.Path("contracts/capabilities")
pairs = [
    (d / "capabilities.schema.json", d / "capabilities.snapshot.json"),
    (d / "inventory.schema.json", d / "inventory.json"),
]
bad = 0
for sp, vp in pairs:
    errs = e.validate(json.loads(sp.read_text()), json.loads(vp.read_text()))
    print(f"{vp.name} vs {sp.name}: {errs}")
    bad += len(errs)
sys.exit(1 if bad else 0)
PY
~/.venvs/neko-test/bin/python tools/export_contract.py --check
```
