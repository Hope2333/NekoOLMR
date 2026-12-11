# T15 前置调研：参数化矢量皮肤引擎（skin-engine）

> 任务：为皮肤引擎 v1 做技术选型。**只读本调研**，只写本文件，不改产品代码。
> 依据 spec：`plans/design-system-revolution.md` L245–252（T15）。
> 仓库：`~/Projects/NekoOLMR`（`webui/ui/skins.js` 为目标落点，本调研不碰它）。
> 硬约束（来自 plan）：零位图、全程序生成、单皮肤 <10KB、无 npm/外部运行时依赖、
> 皮肤与颜色主题正交（叠加不覆盖）、reduced-motion 下强制无动画。
> 日期：2026-12-11。验证方式：MDN 页面已 webfetch 确认存在；其余标注「推理/未能验证」。

---

## 0. 结论速览（TL;DR）

推荐三层正交架构（都走 data URI，零位图）：
- **图案层** = SVG `<pattern>`/裸瓦 tile → `data:image/svg+xml` 作 `background-image`，`background-repeat: repeat`。
- **材质层** = `feTurbulence` 生成的**小瓦**（noise/paper）→ data URI，`repeat` 铺满；**不要**全屏单张 turbulence。
- **动效层** = 独立 `position:fixed` 全屏层，仅用 `transform`/`opacity`（合成层），**不碰** `background-position`。
- **reduced-motion** = `@media (prefers-reduced-motion: reduce) { animation: none; }`，保证 `animationName == "none"`。

推荐单瓦尺寸：**256×256px**（图案）/ **128×128px**（噪点瓦）。整张（图案+材质+动效层）预算 <10KB。

---

## 1. 六问逐答

### Q1 · data URI 内嵌 SVG 作 background-image 的性能上限
**结论**：掉帧主因不是「data URI」本身，而是 ①瓦片过大导致浏览器对每张瓦做光栅化/解码、②瓦片过小导致平铺密度高、③每帧重算。
- 推荐：**tile 256×256px、repeat**；单次解码成本 O(瓦面积)，浏览器缓存已解码瓦，平铺几乎零成本。
- 复杂度上限：单瓦路径数 <50、无 filter、无大文本；整张 SVG <2KB 解码 <1ms（**推理**，未在目标机实测；plan 约束 <10KB 已含安全边际）。
- 全屏铺满用 `repeat` 瓦，**不要** 100vw×100vh 单张大 SVG（重排/光栅化随视口变化重算，滚动掉帧）。
依据：MDN `<pattern>`、`Scaling SVG backgrounds`：
https://developer.mozilla.org/en-US/docs/Web/SVG/Reference/Element/pattern
https://developer.mozilla.org/en-US/docs/Web/CSS/Guides/Backgrounds_and_borders/Scaling_SVG_backgrounds

### Q2 · feTurbulence 全屏噪点 GPU 成本 + `background-attachment: fixed` 坑
**结论**：
- `feTurbulence` 是 **Perlin 噪声合成，CPU 光栅化、随面积超线性变贵**；全屏单张 `filter: url(#noise)` 是掉帧/首屏卡死的头号风险。**对策：把 turbulence 烤进 128×128 小瓦 → data URI → `repeat`**，让浏览器复用解码瓦，GPU 只做平铺（极便宜）。
- `numOctaves` 越大越贵（每倍噪声层级翻倍）；材质层用 `numOctaves=2`、`type=fractalNoise`、低 `baseFrequency` 即可，别开 4+。
- **`background-attachment: fixed` 移动端 Safari 坑**：iOS 上 `fixed` 背景在滚动时**每帧重绘背景**（重绘而非合成），且历史上对 `fixed` 支持不一致 → 滚动抖动 + 耗电。
  - 未能验证（具体 WebKit 版本/机制，未在本会话实测）；**依据**：MDN 标注该特性「some parts may have varying levels of support」。
  - **推荐 workaround（不依赖该 bug 修复）**：噪点层不用 `background-attachment: fixed`，改用**独立 `<div class="skin-noise">` + `position: fixed; inset:0;` + data URI `repeat`**。`position:fixed` 层天然不随滚动重绘，且是合成层，规避 Safari `fixed` 背景重绘。
依据：MDN `<feTurbulence>`（Perlin、自 2015、`numOctaves`/`baseFrequency`）：
https://developer.mozilla.org/en-US/docs/Web/SVG/Reference/Element/feTurbulence
MDN `background-attachment`（`fixed` = 相对视口固定）：
https://developer.mozilla.org/en-US/docs/Web/CSS/Reference/Properties/background-attachment

### Q3 · 纯 CSS `background-position` 动画 vs `transform` 平移覆盖层
**结论**：**用 `transform`/`opacity` 覆盖层**，不要用 `background-position` 动画。
- `background-position` **不是可合成属性**：改它触发 **paint（重绘）**，每帧重绘背景 → 主线程负担，掉帧。
- `transform: translateX/Y` 与 `opacity` **走 compositor（合成层）**：不参与布局/重绘，主线程 0 成本，掉帧风险低。
- 「漂移/呼吸/扫描」三类动效全部可表达为对**独立覆盖层**的 `transform`（translate/scale）+ `opacity`（呼吸=opacity/微 scale）关键帧动画。
- 叠加注意：图案层 + 材质层 + 动效层三层各自独立 `will-change: transform, opacity`（只在动效层用，别全开），避免合成层内存膨胀。
依据：MDN `will-change`、`Compositing and blending`（**推理**：compositor-only 属性为 transform/opacity/filters，属常识级结论，未在本会话跑 profiler）：
https://developer.mozilla.org/en-US/docs/Web/CSS/will-change

### Q4 · 六类图案最小 SVG 方案（path vs `<pattern>`）+ 3 个可抄样例
**结论**：全部用「裸瓦 tile（可含 `<pattern>` 包装）」作 `background-image: url(data:...)` + `repeat`。`<pattern>` 仅在需要 `patternTransform`（旋转/缩放）时才包装，否则裸瓦更短。

| 图案 | 元素 | 方案 | 估行数（裸瓦） |
|---|---|---|---|
| grid | `<path>` 一条 L 形边 | 裸瓦 repeat | 3–4 |
| dots | `<circle>` 单点 | 裸瓦 repeat | 3–4 |
| hex | `<path>` 六边形 | `<pattern>` 或裸瓦（需错行才是蜂巢） | 5–7 |
| wave | `<path>` 半波 | 裸瓦 repeat | 5–6 |
| contour | `<path>` 嵌套/或 feTurbulence displacement | 裸瓦 repeat | 6–8 |
| circuit | `<path>` 走线 + `<circle>` 焊点 | 裸瓦 repeat | 6–9 |

**可抄样例 A（grid，3 行）**：
```svg
<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24">
  <path d="M24 0H0V24" fill="none" stroke="currentColor" stroke-width="1"/>
</svg>
```
（瓦内画顶边+左边，平铺成网格；`currentColor` 由宿主 CSS 注入，与颜色主题正交。）

**可抄样例 B（dots，3 行）**：
```svg
<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20">
  <circle cx="10" cy="10" r="1.5" fill="currentColor"/>
</svg>
```
（平铺成点阵；`r`/瓦尺寸做参数化 = 密度旋钮。）

**可抄样例 C（hex motif，5 行）**：
```svg
<svg xmlns="http://www.w3.org/2000/svg" width="28" height="48">
  <path d="M14 0L28 14V34L14 48L0 34V14Z"
        fill="none" stroke="currentColor" stroke-width="1"/>
</svg>
```
（单六角 motif；**注意**：直接平铺是六角阵列而非完美蜂巢，蜂巢需 `patternTransform` 错位交替行 —— 实现时包一层 `<pattern>` 并 `patternTransform="translate(0,24)"` 偏移，或双瓦。）

### Q5 · 真实产品参照：Linear / Vercel / GitHub / Stripe 纹理是位图还是矢量？
**结论（均为推理，未在本会话用 devtools 实测；如需硬证据再补）**：
- **Linear**：暗色底 + 顶部微弱 radial glow → **CSS/SVG 渐变（矢量）**，非位图。推理：其 hero 有「mesh gradient」质感，符合 CSS `radial-gradient`/SVG 渐变。
- **Vercel**：近纯黑扁平 + 偶发 conic/linear 渐变强调 + 细网格线 → **矢量**（CSS 渐变 / 1px border 网格）。推理。
- **GitHub**：`#0d1117` 扁平底 + 1px 边框，**几乎无纹理**；个别页用 CSS 渐变。推理。
- **Stripe**：标志性「aurora / 彩色 mesh gradient」→ **CSS 渐变 / SVG（矢量）**，非位图。推理。
- 共性：**头部产品背景纹理 = 矢量（CSS/SVG 渐变）或纯色，无人用全屏位图** → 与 plan「零位图」方向一致。
- 行动项：如需可引用的硬证据，用 devtools 开各站 `Elements→Computed→background-image` 抓一行即可（**未能验证**，本调研不做）。

### Q6 · 转义坑清单（SVG data URI）
**结论**：
- `#` → **必须** `%23`（否则被当 URL fragment 截断）。
- `<` `>` → 建议 `%3C` `%3E`（在 CSS `url("")` 引号内其实可留，但跨 JS 拼接/模板串易翻车，统一编码最稳）。
- `&` → `%26`（若 SVG 里有 `&`，如 `xlink:href`，未转义会破坏 XML）。
- `"` → 换成单引号 `'` 写属性（免 `%22`，更可读）；若必须保留则 `%22`。
- 空格 → 可保留（引号 url 内合法）或 `%20`；用 `encodeURIComponent` 全编码时它自动变 `%20`。
- **最稳 recipe**：`'data:image/svg+xml,' + encodeURIComponent(svg)`（`# < > & " 空格` 一次全处理），需要可读性再把 `%20`→` `、`%3C`→`<`、`%3E`→`>` 选择性 decode 回。
- 生成器里 SVG 一律 `single-quote` 属性 + `encodeURIComponent`，可完全避免手挑坑。

---

## 2. 五种矢量材质方案对比（mask / gradient / @property / background-clip / SVG pattern）

| 方案 | 机制 | GPU/重绘成本 | 与颜色主题正交 | 适用层 | 备注 |
|---|---|---|---|---|---|
| **CSS gradient**（linear/radial/conic） | 多叠 `background-image` 渐变 | 低（GPU 合成，平铺/铺满皆轻） | 渐变 stop 用 `currentColor`/变量色 | 底色/光晕/aurora | 零 data URI；首选「发光/aurora」 |
| **SVG `<pattern>` / 裸瓦** | data URI `repeat` | 低（解码瓦缓存 + 平铺） | `stroke/fill=currentColor` 注入 | 图案层（hex/grid/wave/dots/contour/circuit） | 本调研主方案 |
| **CSS `mask`**（`mask-image: url(data:...)`） | 用矢量/渐变裁 alpha | 中（多一次 mask 合成 + 每元素重算） | mask 用当前图案 | 形状化露出（如卡片镂空） | 慎用：全屏 mask 重算贵；仅小范围 |
| **`background-clip`**（`text`/`border-box`/`padding-box`） | 把背景裁到文字/内边距 | 中（`background-clip:text` 每元素 raster） | 配渐变做金属字 | 文字质感/边框内纹理 | 非全屏，按需 |
| **`@property`**（注册可动画 CSS 变量） | 让自定义属性**可插值动画** | 取决于被驱动的属性 | 驱动图案参数/相位 | 相位/角度类动效（如 `--skin-phase`） | 让「漂移/扫描」用变量插值而非 JS 逐帧；`syntax:'<number>'` 才可插值 |

**选型**：图案层=SVG pattern；光晕/aurora=gradient；相位动画=@property 驱动 + transform/opacity 覆盖层；mask/clip 仅按需局部用。

---

## 3. GPU 成本总账（从低到高）
1. `transform`/`opacity` 合成层 → **最低**（主线程 0，合成器跑）。
2. gradient 铺满/平铺 → **低**（GPU 生成，无解码）。
3. SVG 小瓦 data URI `repeat` → **低**（一次解码 + 平铺复用）。
4. `background-clip:text` / 局部 `mask-image` → **中**（每元素 raster）。
5. `feTurbulence` 全屏 / 大 filter → **高**（CPU 光栅化超线性；**禁止**全屏直用，必须烤瓦）。
6. `background-attachment: fixed` 全屏背景 + 滚动 → **高**（Safari 每帧重绘，**改用 `position:fixed` 层**）。

预算落点：动效用 1、图案用 3、噪点用 3（烤瓦）；避免 5/6。

---

## 4. reduced-motion 处理
- 动效层全部关键帧动画，`@media (prefers-reduced-motion: reduce) { .skin-motion { animation: none; } }` → `animationName === "none"`（plan 验收口径）。
- `@property` 驱动的相位动画同样放进该 media 内停用；静态图案/材质**保留**（reduced-motion 只关运动，不关纹理）。
- `--skin-speed` 设 `0` 时也应直接 `animation: none`，双保险。
- 注意：`position:fixed` 噪点层**不是**动画，reduced-motion 下**保留**（它不动，无违规）。

---

## 5. 参数化 schema 建议
与颜色主题正交：图案/材质用 `currentColor` 或独立 `--skin-*` 变量，**不读**颜色主题变量。
```
skin = {
  pattern: 'hex'|'grid'|'wave'|'dots'|'contour'|'circuit'|'none',
  patternScale: number,        // 瓦边长 24..256
  patternStroke: number,       // 线宽 0.5..2
  opacity: number,             // --skin-opacity 0..1
  material: 'noise'|'paper'|'none',
  materialOpacity: number,
  motion: 'drift'|'breathe'|'scan'|'none',
  speed: number,               // --skin-speed, 0=关
}
```
导出 CSS 变量：`--skin-pattern`（data URI）/`--skin-opacity`/`--skin-speed`/`--skin-material`（data URI）。
JS 侧：`skins.js` 暴露 `buildSkin(cfg) → { cssVars, dataUris }`，宿主 `document.documentElement.style` 注入；`data-skin` 属性标记当前皮肤。

---

## 6. 最小实现路径（MVP，对应 plan 验收）
1. 写 `webui/ui/skins.js`：`PATTERNS = {grid, dots, hex, wave, contour, circuit}`，每个返回瓦 SVG 串；`toDataUri(svg)` 用 `encodeURIComponent`。
2. `buildSkin(cfg)`：拼 `--skin-pattern` / `--skin-material` / `--skin-opacity` / `--skin-speed` 四个变量 + 返回。
3. `app.css`：`.skin-layer{position:fixed;inset:0;pointer-events:none;background:var(--skin-pattern) repeat;}` + `.skin-noise` 同；`.skin-motion{will-change:transform,opacity}` + `drift/breathe/scan` 三个 `@keyframes`（纯 transform/opacity）+ `@media (prefers-reduced-motion: reduce){animation:none}`。
4. 验收（plan L250）：切皮肤后 `.card` 计算样式 `background-image` 含 `data:image/svg+xml`；reduced-motion 下 `getComputedStyle(el).animationName==='none'`；单测 `buildSkin` 输出非空且 <10KB；audit 0 溢出。
5. 4–6 套示范皮肤 = `PATTERNS` 不同 `cfg` 组合（hex+noise+drift、dots+none、grid+paper+breathe、wave+scan、circuit+none、contour+noise+breathe）。

---

## 7. 生成器 API 草图（≤30 行）
```js
// webui/ui/skins.js
export const toDataUri = svg =>
  'data:image/svg+xml,' + encodeURIComponent(svg).replace(/%20/g, ' ');

// 瓦生成器：入参 cfg { scale, stroke, color='currentColor' }
const P = {
  grid:  ({scale=24, stroke=1}) =>
    `<svg xmlns="http://www.w3.org/2000/svg" width="${scale}" height="${scale}">`+
    `<path d="M${scale} 0H0V${scale}" fill="none" stroke="currentColor" stroke-width="${stroke}"/></svg>`,
  dots:  ({scale=20, r=1.5}) =>
    `<svg xmlns="http://www.w3.org/2000/svg" width="${scale}" height="${scale}">`+
    `<circle cx="${scale/2}" cy="${scale/2}" r="${r}" fill="currentColor"/></svg>`,
  // hex / wave / contour / circuit 同构，省略（见 §1 Q4 样例 C 与表）
};

export function buildSkin(cfg) {
  const tile = P[cfg.pattern]?.(cfg) ?? '';
  const noise = cfg.material === 'noise' ? NOISE_TILE : '';   // feTurbulence 128 瓦
  return {
    '--skin-pattern':      tile  ? toDataUri(tile)  : 'none',
    '--skin-material':     noise ? toDataUri(noise) : 'none',
    '--skin-opacity':      String(cfg.opacity ?? .5),
    '--skin-speed':        String(cfg.speed ?? 0),   // 0 → CSS 关动效
  };
}
// 宿主：Object.assign(document.documentElement.style, buildSkin(cfg));
```
`NOISE_TILE`（feTurbulence 烤瓦，**推理样例**）：
```js
const NOISE_TILE =
`<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128">`+
`<filter id="n"><feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" stitchTiles="stitch"/>`+
`<feColorMatrix type="saturate" values="0"/></filter>`+
`<rect width="128" height="128" filter="url(#n)" opacity=".5"/></svg>`;
```

---

## 8. 未能验证清单（诚实标记，禁止编造数字）
- Q1 具体「解码 <1ms」「平铺帧成本」：**未在目标机 profiler 实测**，标推理；plan <10KB 已留安全边际。
- Q2 Safari `background-attachment:fixed` 的具体 WebKit 版本/机制：**未实测**，按文档「varying support」+ 通用重绘坑处理；workaround（`position:fixed` 层）不依赖修复。
- Q3 compositor 结论：常识级（transform/opacity 合成层），**未跑 Chrome DevTools 动画面板**验证目标机。
- Q5 各产品纹理实现：**推理**（未 devtools 抓）；如需硬证据补一行 devtools 抓 `background-image`。
- 行动：实现 T15 时在本机 Chrome DevTools（Performance + Layers 面板）跑一次 drift/scan 动效，确认 Layers 里图案/噪点层是「Composited」、主线程 0 重绘，再定稿。
