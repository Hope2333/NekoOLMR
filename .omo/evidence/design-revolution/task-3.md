# T3 · 35 套预设捆绑主题细节

目标：让「切预设主题 = 颜色 + 细节 + 壳层一起换」。给每套预设按壳层补 details，
并接进 applyThemeCfg 的合并链（预设 details 作基、用户手调作覆盖）。

## 改动点

### 1) webui/ui/designs.js
- module 顶层、`DESIGNS` 定义之前新增 `SHELL_DETAILS` 细节基表（按当前壳层 id，8 套互异）。
  rail/top/dock/float/editorial/terminal/magazine/canvas 各一组 font/radius/density/lh/motion/stroke。
  值严格按任务给定，未自行改动。magazine 键保留（后续 T6 改名 atlas，本任务不动）。
- `DESIGNS = PRESETS.map(...)` 返回对象里加一行（card/head 之后、group 之前）：
  `details: SHELL_DETAILS[shellId] || SHELL_DETAILS.rail,`
  → 35 套每套都带 details。
- KISS：细节只按壳层区分，未按 card/head 加变体。

### 2) webui/ui/core.js（applyThemeCfg）
- 细节合并行改为预设作基、用户覆盖（patch.details 优先），且不回写预设：
  ```js
  Object.assign(vars, designVars(dsn));
  Object.assign(vars, detailVars({ ...(dsn.details || {}), ...(cfg.details || {}) }));
  ```
- 其余 applyThemeCfg 逻辑一行未动。

### 3) 新增 tests/ui/design-details.test.js（bun:test，纯逻辑无浏览器）
参照 slots.test.js 风格，5 个用例：35 套每套有 details；terminal 系 mono/0/0；
editorial 系 serif/1.75/20；magazine 系 serif/8；合并优先级（用户 radius 9 赢、预设 radius 0 生效）。

## 验收（命令尾部）

```
bun test tests/ui/ 2>&1 | tail -3
  0 fail
  1285 expect() calls
  Ran 53 tests across 4 files. [20.00ms]        # 原 48 → 新增用例后 53，全 pass

bun tools/ui-audit.mjs 2>&1 | tail -1
  AUDIT OK（117 检查）

PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 timeout 280 ~/.venvs/neko-test/bin/python -m pytest tests/ -q -p no:cacheprovider 2>&1 | tail -1
  955 passed, 5 skipped, 1 warning in 34.16s
```

## CDP 实测（terminal 细节生效）

```
bun /tmp/shot.mjs "http://127.0.0.1:8100/ui" /tmp/t3.png 1440 900 "..." 2>&1 | grep -E "EVAL|console"
EVAL: "{\"design\":\"terminal-mint-6\",\"font\":\"\\\"JetBrains Mono\\\", \\\"Fira \",\"cardRadius\":\"0px\",\"shell\":\"terminal\"}"
SAVED /tmp/t3.png console_errors: 0
```

JSON: `{"design":"terminal-mint-6","font":"\"JetBrains Mono\", \"Fira ...","cardRadius":"0px","shell":"terminal"}`
- body 字体含 "JetBrains Mono"（mono 生效）；
- .card 圆角 0px（radius 0 → --r-lg 0px）；
- shell=terminal。CDP 已验证。
