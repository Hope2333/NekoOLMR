# 设计系统权威说明（NekoOLMR WebUI）

> 本文档为 `webui/ui/designs.js` · `theme-math.js` · `skins.js` · `audience.js` 与
> `webui/app.css` / `tests/ui/` / `tools/ui-audit.mjs` 的**单一权威说明**。
> 全部数字、键名、壳名均从源码实取（`bun -e` 导入 / grep 现查），未凭记忆补写。
> 若代码与本文冲突，以代码为准并修正本文。

## 1. 分层正交模型

设计系统由 **五个正交轴** 组成，任一轴可独立换档、互不耦合；**组合预设包**（`DESIGNS`）是
各轴取值的笛卡尔积抽稀，不是第六个正交轴。

| 轴 | 载体 | 档位 | 说明 |
|---|---|---|---|
| 颜色主题 | `theme-math.js` `PRESETS` | **8** 套 | `legacy`(不可变) / `prism` / `deepsea` / `forest` / `sunset` / `violet` / `contrast` / `mono`；另 `PALETTES` 6 组（default/vivid/contrast/grayA/grayB/grayC）做饱和度/明度再映射 |
| 主题细节 | `theme-math.js` `detailVars` | **19** token | 见 §3；由 `DETAIL_DEFAULT`（font/scale/lh/radius/density/stroke/motion）推导 |
| 壳层框架 | `designs.js` `SHELLS` | **14** 种 | 见 §2；每壳一条 `SHELL_TOPOLOGY` 拓扑表 |
| 皮肤引擎 | `skins.js` | 6 图案 × 3 材质 × 3 动效 | 见 §4；与颜色正交，`currentColor` 着色 |
| 交互模式 | `audience.js` | 专家 / 新手 | 新手收敛 5 页（overview/models/providers/keys/blueprints）；`normalizeAudience` 非 novice 一律 expert（安全默认） |

**组合预设**：`designs.js` `DESIGNS` = **47** 套，`id = <shell>-<skin>-<seq>`，每套 = 壳 × 皮肤 ×
卡型（solid/outline/band）× 标题型（normal/wide/underline）。默认 `DESIGN_DEFAULT = "rail-prism-1"`。
（源码首行注释写「策划 35 套」是过时值；实际数组已扩到 47，以运行时 `DESIGNS.length` 为准。）

## 2. 14 框架清单

壳名与代表预设 id 全部从 `SHELLS` / `DESIGNS` 实取。三端列描述「桌面 → 平板(768–1023) → 手机(<768)」
折叠行为，取自 `SHELL_TOPOLOGY` 的 `nav`（anchor/pos/size/flow）。

| # | 壳 (id) | 理念一句话 | 导航位置/厚度（桌面） | 内容排布（桌面） | 三端差异 | 代表预设 id |
|---|---|---|---|---|---|---|
| 1 | 侧栏 (rail) | 左侧图标栏 + 居中内容（经典） | left · sticky · 76px · 纵向 | `76px 1fr` | 平板 56px；手机转底部 fixed 横向 | `rail-prism-1` |
| 2 | 顶栏 (top) | 导航移到顶部横向条，内容全宽 | top · sticky · 100% · 横向 | `1fr` / rows `auto 1fr` | 三端均顶部横向 | `top-paper-2` |
| 3 | 右坞 (dock) | 导航停靠右侧，内容左对齐更宽 | right · sticky · 76px · 纵向（order 2） | `1fr 76px` | 平板 56px；手机转底部 | `dock-noir-3` |
| 4 | 浮岛 (float) | 底部悬浮胶囊导航，页面满幅 | bottom · fixed · auto · 横向 | `1fr` / mainPad 110px | 平板 bottom 118px；手机 60px 纵向 | `float-neon-4` |
| 5 | 杂志 (editorial) | 隐藏侧栏，窄栏居中，衬线大标题 | none · static · 0 · 隐藏 | `1fr` / max 980px | 平板 760px；手机不限宽 | `editorial-paper-5` |
| 6 | 终端 (terminal) | 窄等宽侧条 + 全幅表格，零圆角 | left · sticky · 56px · 纵向 | `56px 1fr` | 平板 48px；手机转顶部 | `terminal-mint-6` |
| 7 | 地图 (atlas) | 两级导航：分组页签 + 页内目录 + 内容地图 | left · sticky · 236px · 纵向 | `236px 1fr` / max 1120px | 平板 200px；手机顶部 static | `atlas-ocean-7` |
| 8 | 画布 (canvas) | 无固定导航，浮动工具岛，内容满幅 | float · fixed · auto · 纵向 | `1fr` | 平板横向浮岛；手机 56px 纵向 | `canvas-forest-8` |
| 9 | 高密度终端 (terminal-dense) | 等宽小字 + 状态行 + 键盘优先命令面板 | left · sticky · 48px · 纵向 | `48px 1fr`；aside 280px；overlay modal | 平板 48px；手机转底部 | `terminal-dense-mint-36` |
| 10 | 命令台 (palette) | 顶部搜索条 + 居中内容，无侧栏 | none · static · 0 · 隐藏 | `1fr` / max 1100px；overlay modal | 三端均无侧栏 | `palette-paper-38` |
| 11 | 便当格 (bento) | 左窄栏 + 12 列便当网格，卡片可拖拽重排 | left · sticky · 64px · 纵向 | `64px 1fr` / max 1320px | 平板 56px；手机转顶部 | `bento-prism-40` |
| 12 | 监控台 (hud) | 顶部 40px 导航 + 大数字卡 + 状态灯墙，仪表盘范式 | top · sticky · 100% · 横向 | `1fr` / rows `auto 1fr` | 三端均顶部 | `hud-prism-42` |
| 13 | 报版 (broadsheet) | 居中 masthead + CSS 多栏正文，报纸范式 | top · sticky · 100% · 横向 | `1fr` / rows `auto 1fr` / max 1440px | 平板同桌面；手机不限宽 | `broadsheet-paper-44` |
| 14 | 专注 (focus) | 单内容 720 居中 + 专注模式（⌘. 隐藏导航） | left · static · 200px · 纵向（可隐藏） | `200px 1fr` / max 720px | 无显式覆盖，走默认折叠 | `focus-paper-46` |

> `SHELL_TOPOLOGY` 共 **18** 条：14 个实现壳 + 4 个 `reserved` 占位（`split`/`sidebar`/`command`/`workbench`，
> 拓扑已备、未接 DOM）。`resolveShell("magazine")` 映射到 `atlas`（旧存储兼容，不触发回退告警）。

## 2b. 组合维度拆解（预设包由四者相乘）

`DESIGNS` 47 套 = 壳 × 皮肤 × 卡型 × 标题型，四者独立可选：

| 维度 | 取值 | 说明 |
|---|---|---|
| 壳 `shell` | 14 种（§2） | 结构层，决定导航/内容排布 |
| 皮肤 `skin` | **12** 种（designs.js `SKINS`） | `prism`/`paper`/`noir`/`neon`/`forest`/`ocean`/`plum`/`amber`/`slate`/`mint`/`rose`/`ice`；每皮肤带 sans/display/mono 三字体 + 圆角四档 + base/page/line/track/weight/border + 深浅色值 |
| 卡型 `card` | 3 种 | `solid`(实心) / `outline`(描边卡) / `band`(通栏卡) |
| 标题型 `head` | 3 种 | `normal` / `wide`(宽字标题) / `underline`(底栏标题) |

> 皮肤名（designs.js，12 种排版皮肤）与皮肤引擎图案名（skins.js，6 种纹理）是**两套不同命名**，
> 勿混：前者决定字体/圆角/色彩，后者是叠在上面的矢量纹理。

## 3. 主题细节 token 表

`theme-math.js` `detailVars(d)` 从 `DETAIL_DEFAULT`（`font:system, scale:13, lh:1.6, radius:20,
density:comfort, stroke:1, motion:1`）推导，输出 **19** 个 CSS 变量。`DENSITY_SCALE =
{compact:0.75, comfort:1, cozy:1.25}`；`FONT_STACKS` 四族（system/serif/mono/rounded）。

| 键 | 推导/范围 | 影响 |
|---|---|---|
| `--font-sans` / `--font-display` / `--font-ui` | `FONT_STACKS[font]` | 界面/标题/控件字体 |
| `--base-size` | `clamp(11, scale, 16)`px | 正文字号 |
| `--line-height` | `clamp(1.3, lh, 2.0)` | 行高 |
| `--r-xs` / `--r-sm` / `--r-md` / `--r-lg` / `--r-xl` | `radius*{0.2,0.4,0.7,1,1.3}`px | 圆角阶梯 |
| `--r-full` | `radius===0 ? "2px" : "999px"` | 胶囊/全圆 |
| `--page-pad` | density→`compact/comfort/cozy` 三段 | 页边距 |
| `--gap` / `--gap-s` / `--gap-xs` | `round(16/8/4 × ds)`px | 间距阶梯 |
| `--ctl-h` / `--row-h` | `round(34/44 × ds)`px | 控件高/行高 |
| `--stroke-w` | `stroke 0/1/2 → 0/1/2px` | 描边粗细 |
| `--motion-ms` | `round(200 × motion)`ms，motion∈[0,2] | 动效时长 |

颜色变量另由 `themeVars(cfg, dark)` 产出（surface/on-surface/primary/primary-container/primary-fill/
success/warning/error/outline/scrim 等，含可读性守卫与色相隔离），不在此表。

## 4. 皮肤引擎（skins.js）

零位图、零依赖。三层正交：**图案层**（SVG data URI repeat）/ **材质层**（feTurbulence 烤 128px 瓦）/
**动效层**（transform/opacity），一律 `currentColor` 着色，不读颜色主题变量。

- **6 图案**：`grid`(瓦顶边+左边) · `dots`(瓦心圆) · `hex`(单六角 28:48) · `wave`(半波贝塞尔) ·
  `contour`(三条错相波线) · `circuit`(走线+焊点)。
- **3 材质**：`noise`(fractalNoise 0.9/2 oct，无缝) · `paper`(turbulence 0.04/0.9，纸纤维) · `none`。
- **3 动效**：`drift` · `breathe` · `scan`（`data-motion` 驱动，时长 = `--skin-speed` 秒）。
- **`buildSkin(cfg)` 产出 4 变量**：`--skin-pattern` / `--skin-material` / `--skin-opacity` /
  `--skin-speed`；`pattern/material` 包 `url("data:...")` 才是合法 `<url>`，`none` 时回退 `none`。
- **reduced-motion 约定**：`@media (prefers-reduced-motion: reduce)` 只关运动、不关纹理
  （静态图案/材质保留）；`--skin-speed=0` 同样静止。
- **6 套示范**：`hex`(蜂巢·noise·drift/28) · `dots`(点阵·none·none/20) · `grid`(网格·paper·breathe/9) ·
  `wave`(波纹·none·scan/14) · `circuit`(电路·none·none/36) · `contour`(等高线·noise·breathe/11)。
- `SKIN_IDS = ["none", ...]`，默认 `SKIN_DEFAULT = "none"`。

## 5. 如何新增一个框架

1. **`designs.js`**：`SHELLS` 加 `{ id, name, desc }`；`SHELL_TOPOLOGY` 加一条 `TOPO(nav, content, extra)`
   （含 tablet/phone 折叠覆盖）；`PRESETS` 加 `[shellId, skinId, card, head]` 组合。
2. **`app.css`**：加 `[data-shell="x"]` 三段断点规则（≥1024 / 768–1023 / ≤767），消费拓扑产出变量；
   纯拓扑壳只写结构键，不再堆 if-else。
3. **可选拓扑槽位**：`aside` / `overlay`（sheet/dialog/full）按需在 `extra` 填。
4. **`tests/ui/`**：加结构断言（`resolveShell` 不回退、预设 ≥2 套、CSS 三段关键属性），如
   `frameworks-batchN.test.js` 模式。

最小骨架（≈15 行）：

```js
// designs.js —— 壳 + 拓扑 + 预设组合
SHELLS.push({ id: "myframe", name: "我的框架", desc: "一句话理念" });
SHELL_TOPOLOGY.myframe = TOPO(
  { anchor: "left", pos: "sticky", size: "72px", flow: "column" },
  { cols: "72px 1fr", max: "1180px" },
  { tablet: { nav: { size: "56px" }, content: { cols: "56px 1fr" } },
    phone:  { nav: { anchor: "top", pos: "sticky", size: "100%", flow: "row" }, content: { cols: "1fr" } } },
);
PRESETS.push(["myframe", "prism", "solid", "normal"]);
// app.css —— [data-shell="myframe"] 消费 --slot-* 变量即可成型
```

## 6. 验收口径

| 门禁 | 命令 | 期望 |
|---|---|---|
| 单元测试 | `bun test tests/ui/` | 全绿（10 文件，**156** 个 `test()`；实测：shell-viewport 26、frameworks-batch3 28、skins 20、frameworks-batch1 16、frameworks-batch2 15、theme 13、audience 12、canvas-dock 11、slots 10、design-details 5；156 = 8×3+2 的 26 + 其余 130） |
| UI 审计 | `node tools/ui-audit.mjs` | `AUDIT OK`，**213 项** = 3 主题(dark/light/auto) × 3 视口(1440/834/**390**) × 22 巡检点(15 路由 overview/models/media/sessions/metrics/providers/keys/net/teams/investigate/blueprints/analysis/nr/components/wsprobe + 7 设置面板 blueprints:rules/apply/global/system/appearance/plugins/ext) + 15 结构卫生（每页 1 次）。`ALL_PAGES` 与 `core.js TITLES`、`SET_PANES` 与 `index.html` 面板由 `tests/ui/audit-contract.test.js` 契约强制 |
| 三视口 | 1440×1000 · 834×1180 · 390×820 | 0 横向溢出 / 0 骨架残留 / 0 空卡 / 0 无可访问名 / console 0 |

> 注：视口**含 390**（`tools/ui-audit.mjs` VIEWPORTS 明确列出 390×820 mobile:true；计划 IS-6 亦为
> 1440/834/390）。「headless 最小宽 500 故无 390」的说法与当前代码不符，已据此更正。
> `bun test` 的 shell-viewport 断点用 841/768/1023/767（桌面≥1024、平板 768–1023、手机≤767），
> 26 项 = **24 组结构断言（8 壳 × 3 端：rail/top/dock/float/editorial/terminal/atlas/canvas）**
> + 2 项完整性（媒体块存在性、SHELLS 定义齐全 14 种）。新批壳（bento/hud/broadsheet/focus 等）在
> `frameworks-batch1-3` 各自断言，不在 shell-viewport 的 8 壳集合内。

## 7. 禁止清单（DESIGN-LANGUAGE.md + 审计规则提炼）

- ❌ 彩色侧边竖条 / 卡片彩色描边（命中档只用 `--primary-container` 填充 + 1px `--primary` 34% 描边；
  `seg`/`pill` 选中只许 `--primary-fill`/`--on-primary-fill`）
- ❌ `box-shadow` 层次（卡片填充 = 下一 surface 阶梯，无 border、无 box-shadow；hover 抬 surface 不用阴影）
- ❌ 弹跳/回弹动画（只用 `--ease-standard` / `--ease-emph`，无 spring 回弹；时长限 `--dur-fast/slow`）
- ❌ emoji 图标（每张卡带 emoji + 彩色 tag 是反例；图标走 SVG）
- ❌ 位图皮肤（皮肤引擎零位图、SVG data URI + currentColor）
- ❌ 非合成层动画（只动 transform/opacity；`will-change` 谨慎）

## 8. 已知缺口

- `bun test` 的 shell-viewport 断点（841/768/1023）与审计视口（1440/834/390）**不完全对齐**——测试按
  ≥1024/768–1023/≤767 分档，审计按实际像素；两者口径差异需知悉，勿混用。
- `bento` 卡片拖拽**触屏**需按钮兜底（拖拽 `cursor:grab` 主要针对指针设备）。
- 4 个 `reserved` 壳（split/sidebar/command/workbench）拓扑已备、DOM 未接，不算「已支持」。
- `DESIGNS` 首行注释「35 套」为过时值，与运行时 `DESIGNS.length=47` 不符——已在本节与 §1 标注。
- 审计 `ALL_PAGES` 覆盖 15 路由 + 7 设置面板；新增页/面板由 `tests/ui/audit-contract.test.js` 契约测试强制同步（`ALL_PAGES == TITLES`、`SET_PANES == index.html 面板`）。
