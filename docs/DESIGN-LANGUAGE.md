# NekoOLMR Design Language — **Prism**

> 一个入口，折射多源。三元 prism 容器是项目的技术原点，也是视觉隐喻：
> 白光经棱镜分解为光谱 —— 单一 endpoint 折射出本地档位与在线 provider。

本文件是 `webui/` 的唯一视觉契约。所有颜色、圆角、动效、排版必须引用此处的 token，
不得在 CSS 里写魔法值。

---

## 1. 基调（NekoOLMR 原有基因）

| 决策 | 值 | 理由 |
|---|---|---|
| 默认主题 | **暗色优先**（dark-first） | 这是路由器/网关控制台，长时间盯屏；FlClash 也以暗色为主场景 |
| 角色定位 | 仪器面板（instrument panel），非营销页 | 信息密度优先，装饰最小化 |
| 数值呈现 | **JetBrains Mono**，等宽对齐 | t/s、MiB、PPL、延迟必须竖排对齐，便于扫读 |
| 色彩情绪 | 近中性底 + 单一强调色 | 底噪足够低，让状态色（成功/警告/错误）唯一承载语义 |
| 提供 AMOLED 纯黑 | 可选开关，`surface` → `#000` | 与 FlClash 的 `toPureBlack` 一致 |

## 2. 颜色 Token（M3 色调阶梯，chroma ≤ 3）

种子色默认 `#007AFF`（iOS 蓝，FlClash 同源）。可用强调色 8 选：
`#007AFF` `#CB30E0` `#FF2D55` `#FF383C` `#FF8D28` `#FFCC00` `#34C759` `#8E8E93`。

```css
:root {
  /* ---- dark（默认）---- */
  --surface:              #101014;  /* tone 5  */
  --surface-container-low:#16161a;
  --surface-container:    #1a1a1f;  /* tone 15 */
  --surface-high:         #232329;  /* tone 21 */
  --surface-highest:      #2c2c34;  /* tone 27 */
  --on-surface:           #f2f2f5;  /* tone 97 */
  --on-surface-variant:   #a8a8b3;
  --outline:              #46464f;
  --outline-variant:      #2e2e37;

  --primary:              #9ec5ff;  /* 由种子在暗色下取 tone 80 */
  --primary-container:    #1d3a5c;
  --on-primary-container: #d6e4ff;

  --success:              #4CAF50;  /* 固定语义色 */
  --warning:              #FF9800;
  --error:                #FF4245;

  --scrim:                rgba(0,0,0,.48);
}

/* 亮色：阶梯反转 —— 页面是 container，卡片是 bright（卡片比页更亮） */
:root[data-theme="light"] {
  --surface:              #f7f7fa;
  --surface-container-low:#f1f1f6;
  --surface-container:    #ebebf1;
  --surface-high:         #e4e4ec;
  --surface-highest:      #dcdce6;
  --on-surface:           #1a1a1f;
  --on-surface-variant:   #4a4a55;
  --outline:              #7a7a88;
  --outline-variant:      #c9c9d4;
  --primary:              #0b57d0;
  --primary-container:    #d7e6ff;
  --on-primary-container: #001c38;
  --scrim:                rgba(0,0,0,.20);
}

/* AMOLED 开关 */
:root[data-amoled="1"] { --surface:#000; --surface-container-low:#0a0a0c; }
```

语义使用规则：

- **强调色只做三件事**：当前激活态、主按钮、图表主线。绝不用于大面积背景。
- 状态三色只用于状态：`success` 服务可达 / 延迟 <600ms；`warning` 延迟 ≥600ms 或冷却中；`error` 不可达 / 4xx-5xx / 黑名单命中。
- `on-surface-variant` 承载所有次级文字（标题下方说明、单位、时间戳）。

## 3. 形状（squircle）

```css
--r-xs:4px; --r-sm:8px; --r-md:16px; --r-lg:20px; --r-xl:24px; --r-2xl:28px; --r-full:999px;
```

- 卡片 **16px**，输入框 16px，抽屉/对话 24–28px，pill 用 `--r-full`。
- 尽可能使用连续曲率（squircle）：`border-radius` + `corner-smoothing: squircle`（不支持的浏览器降级为圆角，可接受）。
- 半径上限约束：`min(值, 容器短边/3)`。

## 4. 表面与层次（无阴影）

FlClash 的核心手法：**层次靠色调，不靠阴影**。

- 卡片填充 = 下一个 surface 阶梯（暗色下 `--surface-container`，亮色下 `--surface-high`），**无 border、无 box-shadow**。
- 卡片间用 1px 的 `--outline-variant` 分隔仅在列表行使用；卡片块之间靠间距。
- 唯一允许的"浮起"：菜单/抽屉用 `--surface-highest` + `--scrim` 遮罩，仍不加阴影。
- 焦点态：`outline: 2px solid var(--primary); outline-offset: 2px`。

## 5. 排版（iOS Dynamic Type + 两个自定义步长）

系统字体栈（正文）：`-apple-system, "SF Pro Text", "Segoe UI", Roboto, "Noto Sans SC", sans-serif`
等宽（数值）：`"JetBrains Mono", ui-monospace, monospace`

| role | size/leading | weight | 用途 |
|---|---|---|---|
| display | 40/44 | 700 | hero 数字（总请求、总 token） |
| largeTitle | 34/41 | 700 | 页面主标题 |
| title1 | 28/34 | 700 | 区块标题 |
| pageTitle | 24/30 | 600 | 卡片组标题 |
| title2 / title3 | 22/28 · 20/25 | 700 / 400 | 子区块 |
| headline / body | 17/22 | 600 / 400 | 行标题 / 正文 |
| subheadline | 15/20 | 600 | **卡片默认文本** |
| footnote / caption | 13/18 · 11/13 | 400 | 辅助信息 |

`letter-spacing: 0`；所有数字列用 `font-variant-numeric: tabular-nums`。

## 6. 布局

断点：**≤600 手机 · ≤840 笔记本 · >840 桌面**。

- 桌面：左侧可展开侧栏（256px）+ 主内容区；笔记本：折叠轨道（72px，仅图标）；手机：底部 dock + 顶栏。
- 栅格：`grid-template-columns: repeat(auto-fill, minmax(250px, 1fr))`。
- 卡片间距：手机 8px / 笔记本 12px / 桌面 16px。
- 内容最大宽度 1440px，居中；页面左右留白 24/32px。

## 7. 组件规则

**模型卡（核心组件）**
- 顶部：模型名（headline 17/600）+ 右侧状态点（8px 圆点，语义色，带 2px 同色 20% 外晕）
- 中部：三个等宽数值列 —— `ctx` / `quant` / `est MiB`（footnote，`on-surface-variant` 标签在上，value 在下）
- 底部：来源徽标（`local` / `online` / `static`）+ 运行态（`running` 实心 pill，`idle 42s` 文本）
- 交互：hover 抬升 1 个阶梯色；按下用 FlClash 的 iOS 单元格高亮（`rgba(255,255,255,.06)` 覆盖层 120ms）
- 无 badge 堆砌；一个模型卡最多 2 个徽标。

**档位阶梯（T1 专属可视化）**
- 垂直 5 档：27B-long / 27B / 9B / 4B / 2B
- 当前命中档用 `--primary-container` 填充 + `--on-primary-container` 文字 + 勾号，1px `--primary` 34% 描边；其余档用 `--surface-high`（**禁止任何彩色侧边竖条**）
- 每档右侧显示 `需要 ≥X MiB` 与 `自由 Y MiB`，命中档打勾

**Pill（状态/延迟）**
- 高度 24px，padding 0 10px，`--r-full`，字号 12/600
- success 背景 `color-mix(in srgb, var(--success) 16%, transparent)`，文字 `--success`

**图表（请求延迟/流量）**
- 平滑面积图：2px `--primary` 描边 + 14% 同色填充，**无网格线**，仅基线
- 数据点用 Catmull-Rom 平滑 + 轻微高斯模糊（σ≈1.5）
- 重绘节流 300ms

**表格/日志**
- 行高 36px，斑马纹用 `--surface-container-low`，等宽时间戳，hover 整行高亮
- 错误行整行 `--error` 7% 洗色 + 首列文字 `--error`（**禁止彩色侧边竖条**）

**团队卡（#teams 页，t15）**
- 网格 `.team-grid`（`repeat(auto-fill, minmax(300px, 1fr))`，间距 12px）；卡 `.team-card`
  背景 `--surface-container`，hover 抬 `--surface-high`（无阴影、无彩条、无 accent 描边）
- 头部 `.team-head`：团队名 headline-sm + kind 徽标（`gp`/`vram-tier`/`policy` pill，`--surface-container-high`
  底 + `--on-surface-variant` 字，**非彩色**）+ 右侧 `.switch`（透传开关）
- 双控滑条 `.team-row`：`ctx_min`（门槛）/ `ctx_pref`（偏好 0–100），原生
  `input[type=range]` 主题化 —— track 2px `--outline-variant`，thumb 14px
  `--primary`（hover `scale(1.12)`、`focus-visible` 2px `--primary` 40% 光环）；
  当前值 `.team-row output` 等宽右对齐（tabular-nums）
- 成员区 `.team-members`：mono 12px，`ref` + weight，超 5 行折叠「+N」
- 页脚 `.team-foot`：`.mini` 动作（立即重试 / 锁定 manual）+ `.team-probe-out`
  探活结果（成功 success 点 / 失败 error 点 + 8px 同色 20% 外晕，状态点规则同模型卡）
- 开关 `.switch`：34×19 轨道（`--w:34px/--h:19px`）`--surface-highest`（checked 时
  `--primary-container`），滑珠 15px（`h-4`）`--on-surface`，位移 120ms
  `--ease-standard`；`focus-visible` 2px 光环
- GP 工具条（页首）：三个 `.btn`（提议/应用/刷新）+ `.hint` 说明，结果内联
  toast，不弹模态

**全局规则抽屉（#rules-panel，rail #rules-toggle 后）**
- scrim `--scrim` + `backdrop-filter: blur(3px)`，面板 `min(400px, 100%)` 右列
- 错误矩阵 8 行（类名 mono + 动作 select + wait 输入）/ 限流 3 桶（rpm/tpm/concurrency）/
  通知（事件白名单 checkbox + webhook url）
- 开合 240ms `--ease-emph`（`drawer-in`）；Esc 关、焦点陷阱、
  关闭焦点归还 `#rules-toggle`（overlay 栈规则同模态）
- 应用热生效不重启（`set-global` 写 `policy_global` + 备份）；「恢复默认」= `reset-global`

## 8. 动效

```css
--ease-standard: cubic-bezier(.2,0,0,1);
--ease-decel:    cubic-bezier(.05,.7,.1,1);
--dur: 200ms;
```

- token：`--dur-fast:120ms` / `--dur:200ms` / `--dur-slow:260ms`；`--ease-standard:cubic-bezier(.2,0,0,1)`、`--ease-emph:cubic-bezier(.2,.8,.2,1)`。**不使用弹跳/回弹**（仪器感）。
- 可用动效清单：页面 fade-through（旧 90ms / 新 220ms）、侧栏指示器位移 260ms、模型卡 hover 抬一阶、按钮 `:active scale(.97)`、菜单 140ms、模态 scrim 240ms + 卡 220ms、toast 堆叠 3.6s 进度线、图表首次绘制 700ms、骨架 shimmer 1.6s。
- 页面切换：fade-through（旧内容淡出 90ms → 新内容淡入缩放 0.98→1）。
- 数值变化：数字滚动（只对 hero 数字，≤300ms）。
- 数据流：会话亲和连线的流动用 stroke-dashoffset 8s 线性循环（唯一允许的循环动画）。
- `prefers-reduced-motion: reduce` → 位置/缩放/位移类动效禁用（`transform:none`、View Transitions 跳过），仅保留 opacity 与颜色 120ms 交叉淡化；图表直接呈现终态。

## 9. 必须避免（AI slop 清单）

- ❌ 渐变紫蓝 hero、玻璃拟态大面积模糊、neon glow 边框
- ❌ 每张卡都带 emoji 图标和彩色 tag
- ❌ 卡片套卡片套卡片
- ❌ 阴影堆叠营造层次（本设计只用色调）
- ❌ 超过 2 种强调色同时出现
- ❌ 装饰性插画/3D 球体/粒子背景

## 10. 落地映射（CSS 变量 → 页面）

| 页面元素 | 使用的 token |
|---|---|
| 页面底 | `--surface` |
| 侧栏 | `--surface-container-low` |
| 模型卡 | `--surface-container`，hover `--surface-high` |
| 顶栏（sticky） | `--surface` + 底边 `--outline-variant` |
| 主按钮 | `--primary` 底 + `--surface` 字 |
| 次级按钮 | 透明底 + `--outline` 边框 |
| 危险操作 | `--error` 文字 + `--error` 16% 底 |
| 选中项 | `--primary-container` 底 + `--on-primary-container` 字 |
## 9. 蓝图节点编辑器（Blender 式，2026-11）

- **画布**：`--surface-container-low` 底 + 左上径向 primary 7% 洗色；高 `clamp(320px, 42vh, 520px)`；
  1px `--outline-variant` 描边、`--r-md` 圆角；`cursor: grab`，拖拽时 `grabbing`。
- **节点**：`--surface-container-high` 填充、1px outline 描边、`--r-md` 圆角、宽 176px；
  hover 升 `--surface-highest`；选中 1.5px `--node-accent` 描边（**仅 1.5px，不构成 accent outline**）。
  类型色：trigger=primary / condition=prism-violet / action=success / 修饰器=prism-amber。
  文本层次：类型 11px mono 大写 +0.06em 彩色；id 10px mono 右对齐；摘要 11px mono 82% 不透明。
- **端口**：6px 圆点，`--surface` 填充 + `--outline` 1.5px 描边，hover 变 primary 且 r→8（120ms）。
- **连线**：1.6px `--outline` 贝塞尔（C 控制点 ±40px），hover/选中变 primary；拖拽中虚线 5/4。
- **交互**：拖节点移动、拖背景平移、滚轮以光标为锚缩放 0.35–2.2、端口对拖连线（同源出边唯一）、
  Delete/Backspace 删除选中、自动布局按 trigger 深度分层。
- **检查器**：`--surface-container-low` 卡 + 1px 描边；按节点类型渲染字段；
  触发器用错误类多选（全不选=承接全部）。
- **编译结果**：`details` 折叠 + `pre` mono 12px，实时显示编译后的 `retry`（只读）。
- **列表**：左栏 `minmax(240px,320px)`，卡片 active 用 `--surface-highest` + primary 文字；
  chips 用 24px pill；「应用于」chip 用 primary 文字（不用彩色底）。
- **移动端 ≤840px**：单列（列表在上、编辑器在下），画布高降到 `clamp(260px, 38vh, 420px)`，
  图例隐藏。

---

## 11. 主题系统（2026-12 定型）

### 11.1 主题模式与背景

- 模式：**暗色 / 亮色 / 跟随系统**；`data-theme` 存生效值，`data-theme-mode` 存配置值，`prefers-color-scheme` 变化实时跟随。

- 背景：可由「背景跟随主题」自动取预设背景，或手动指定；**纯黑背景**仅暗色可选（`pureBlack`），**墨水屏**仅亮色可选（`eink`，全灰阶）。两者合并为一个随主题切换显示的开关，但配置键独立。

- 主题色：取色器 / 7 色色板 / 色阶 / 8 套预设（棱镜、深海、森林、日落、紫罗兰、高对比、灰调、经典=锁定）。

- 色阶族：**深色系**=主题色自身深浅（写填充）；**浅色系**=背景被主题色染色的深浅；**灰色系**=低饱和灰润。阶数 5/8/10/12/16 可选；锁定的「经典」冻结整组色阶。

- 配色模式（叠加于主题色）：默认 / 鲜艳（sat×1.35）/ 高对比（sat×1.15 + L 固定）/ 高级灰 A/B/C（sat×0.45 / 0.22 / 0.10）。


### 11.2 填充与墨色（对比度自适应）

- `--primary-fill` / `--on-primary-fill`：填充亮度 <0.42（深/饱和）→ 加深到白字对比 ≥4.5，墨色偏白；浅填充 → 深墨；兜底纯黑/纯白。选中态统一引用这组 token。

- 浅色族：文字强调色用 `baseAccent` 锚（可读），填充用所选淡彩（`--primary-container` + 深墨）。


### 11.3 语义指示灯

- **成功/中性完全固定**，不随主题色变化（暗 `#4ec47a` / 亮 `#17743a`；中性走 `--on-surface-variant` 阶）。

- **警告/错误** 仅保留 8% / 6% 主题倾向，并强制与主题色色相距离 ≥20°（暖色主题下自动绕开），且对 surface 与 14% 着色药丸底双重 ≥4.5 对比。


### 11.4 药丸系统（丸中丸）

- 外层容器 `.seg` / `.pills`：padding 3px + `--outline-variant` 描边 + `--surface-container-low` 底 + 全圆角；内层 `.seg>button` / `.pill` 全圆角。

- 单选组用 `.seg-hl` 滑块（220ms）或 `.mtab-hl`（240ms）；多选项一律 `nowrap` + 横向滚动，**不要 wrap 后仍用绝对定位滑块**。

- 选中填充与墨色只允许用 `--primary-fill` / `--on-primary-fill`；禁止自定义强调描边/侧条。


### 11.5 Token 总表（自动导出：暗色 / 亮色计算值）

> 由 `:root` 计算值导出；运行时可能随主题色变化。新增 token 必须同步本表（终验会比对）。


#### `--sp*`（7）

| Token | 暗色 | 亮色 |
|---|---|---|
| `--sp-1` | `#ececec` | `#191919` |
| `--sp-2` | `#ececec` | `#191919` |
| `--sp-3` | `#ececec` | `#191919` |
| `--sp-4` | `#ececec` | `#191919` |
| `--sp-5` | `#ececec` | `#191919` |
| `--sp-6` | `#ececec` | `#191919` |
| `--sp-7` | `#ececec` | `#191919` |

#### `--r*`（6）

| Token | 暗色 | 亮色 |
|---|---|---|
| `--r-full` | `#ececec` | `#191919` |
| `--r-lg` | `#ececec` | `#191919` |
| `--r-md` | `#ececec` | `#191919` |
| `--r-sm` | `#ececec` | `#191919` |
| `--r-xl` | `#ececec` | `#191919` |
| `--r-xs` | `#ececec` | `#191919` |

#### `--surface*`（6） — 表面层级（背景→容器→最高）

| Token | 暗色 | 亮色 |
|---|---|---|
| `--surface` | `#0f0f13` | `#f6f6f9` |
| `--surface-container` | `#1b1b1f` | `#eaeaed` |
| `--surface-container-high` | `#222226` | `#e2e2e5` |
| `--surface-container-low` | `#16161a` | `#efeff2` |
| `--surface-high` | `#222226` | `#e2e2e5` |
| `--surface-highest` | `#29292d` | `#dbdbde` |

#### `--on*`（5） — 前景文字/图标

| Token | 暗色 | 亮色 |
|---|---|---|
| `--on-primary` | `#13181f` | `#06101f` |
| `--on-primary-container` | `#ebedef` | `#0b131e` |
| `--on-primary-fill` | `#13181f` | `#eff5ff` |
| `--on-surface` | `#ececec` | `#191919` |
| `--on-surface-variant` | `#a4a4a5` | `#626264` |

#### `--font*`（4）

| Token | 暗色 | 亮色 |
|---|---|---|
| `--font-display` | `#ececec` | `#191919` |
| `--font-mono` | `#ececec` | `#191919` |
| `--font-sans` | `#ececec` | `#191919` |
| `--font-ui` | `#ececec` | `#191919` |

#### `--z*`（4）

| Token | 暗色 | 亮色 |
|---|---|---|
| `--z-modal` | `#ececec` | `#191919` |
| `--z-rail` | `#ececec` | `#191919` |
| `--z-toast` | `#ececec` | `#191919` |
| `--z-topbar` | `#ececec` | `#191919` |

#### `--dur*`（3）

| Token | 暗色 | 亮色 |
|---|---|---|
| `--dur` | `#ececec` | `#191919` |
| `--dur-fast` | `#ececec` | `#191919` |
| `--dur-slow` | `#ececec` | `#191919` |

#### `--ease*`（3）

| Token | 暗色 | 亮色 |
|---|---|---|
| `--ease-decel` | `#ececec` | `#191919` |
| `--ease-emph` | `#ececec` | `#191919` |
| `--ease-standard` | `#ececec` | `#191919` |

#### `--primary*`（3） — 强调色（文本/链接/主按钮）

| Token | 暗色 | 亮色 |
|---|---|---|
| `--primary` | `#9ec5ff` | `#3385ff` |
| `--primary-container` | `#3a465a` | `#5a9cfe` |
| `--primary-fill` | `#9ec5ff` | `#296ccf` |

#### `--outline*`（2） — 描边/分隔线

| Token | 暗色 | 亮色 |
|---|---|---|
| `--outline` | `#727275` | `#939394` |
| `--outline-variant` | `#3b3b3e` | `#cacacc` |

#### `--prism*`（2） — 品牌三色

| Token | 暗色 | 亮色 |
|---|---|---|
| `--prism-amber` | `#ffc46b` | `#9a6200` |
| `--prism-violet` | `#b48cff` | `#6d3fd1` |

#### `--error*`（1） — 错误（轻微主题倾向）

| Token | 暗色 | 亮色 |
|---|---|---|
| `--error` | `#e76b74` | `#9c1b29` |

#### `--gap*`（1）

| Token | 暗色 | 亮色 |
|---|---|---|
| `--gap` | `#ececec` | `#191919` |

#### `--rail*`（1）

| Token | 暗色 | 亮色 |
|---|---|---|
| `--rail` | `#ececec` | `#191919` |

#### `--scrim*`（1） — 遮罩

| Token | 暗色 | 亮色 |
|---|---|---|
| `--scrim` | `#040408 / 0.62` | `#181822 / 0.28` |

#### `--success*`（1） — 成功（固定语义色）

| Token | 暗色 | 亮色 |
|---|---|---|
| `--success` | `#4ec47a` | `#17743a` |

#### `--topbar*`（1）

| Token | 暗色 | 亮色 |
|---|---|---|
| `--topbar-h` | `#ececec` | `#191919` |

#### `--warning*`（1） — 警告（轻微主题倾向）

| Token | 暗色 | 亮色 |
|---|---|---|
| `--warning` | `#efcc84` | `#795918` |

### 11.6 组件目录

- 组件与基元实时展板：`/ui#components`（不进导航，TITLES 直达）。

- 基元：`webui/ui.js`（`$`/`$$`/`esc`/`pill`/`statTile`/`emptyRow`/`skeleton`/`probeToast`/`smoothPath`/`segHTML`/`overlayDismissed`/`fmtBytesDec`/`fmtBytesBin`/`fmtAge`/`fmtUptime`）；主题引擎与布局在 `webui/ui/core.js`（含弹层开合与接线 `openOverlay`/`closeOverlay`/`wireOverlayDismiss`）。


### 11.7 审计与回归

- `bun tools/ui-audit.mjs [--keep-shots] [--update-baseline]`：真实 Chromium，3 主题 × 3 视口 × (15 路由 + 7 设置面板) + 15 结构卫生 = **213 检查**，违例退出码 1。`--pages` 可只跑指定页（设置面板随 `blueprints` 一起巡检）。

- 基线：`.omo/evidence/ui-audit/baseline.json` + 198 张 PNG（`--keep-shots`）。

---

Token 全表与自动校验：见 `docs/TOKENS.md`（`python3 tools/gen_tokens.py --check`）；平台化结构与工具索引见 `docs/UI-ASSETS.md`。
