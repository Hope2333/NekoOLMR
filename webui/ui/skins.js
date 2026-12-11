/* T15 参数化矢量皮肤引擎 v1 —— 零位图、零依赖。
 * 三层正交：图案层（SVG data URI repeat）/ 材质层（feTurbulence 烤 128px 瓦）/ 动效层（transform/opacity）。
 * 与颜色主题正交：图案/材质一律用 currentColor 着色（宿主 .skin-layer 设 color），
 * 不读任何颜色主题变量。参见 .omo/research/skin-engine-notes.md §5–§7。
 */

/* SVG 源码 → data URI。encodeURIComponent 一次处理 # < > & " 空格，单引号写属性免 %22。 */
export const toDataUri = (svg) =>
  "data:image/svg+xml," + encodeURIComponent(svg).replace(/%20/g, " ");

const SVG_OPEN = (w, h) =>
  `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}">`;
const r2 = (n) => Math.round(n * 100) / 100;

/* 六类图案生成器：入参 { scale, stroke, r }。全部裸瓦 tile + currentColor，靠 repeat 平铺。 */
export const PATTERNS = {
  /* 网格：瓦内画顶边+左边，平铺成网格 */
  grid: ({ scale = 24, stroke = 1 } = {}) =>
    `${SVG_OPEN(scale, scale)}<path d="M${scale} 0H0V${scale}" fill="none" stroke="currentColor" stroke-width="${stroke}"/></svg>`,

  /* 点阵：瓦心单圆 */
  dots: ({ scale = 20, r = 1.5 } = {}) =>
    `${SVG_OPEN(scale, scale)}<circle cx="${r2(scale / 2)}" cy="${r2(scale / 2)}" r="${r}" fill="currentColor"/></svg>`,

  /* 蜂巢：单六角 motif，宽:高 = 28:48，肩点在 7/24 高度处（比例推导见调研 Q4 样例 C） */
  hex: ({ scale = 28, stroke = 1 } = {}) => {
    const w = scale, h = r2(scale * 12 / 7), s7 = r2(h * 7 / 24), s17 = r2(h * 17 / 24), half = r2(w / 2);
    const d = `M${half} 0L${w} ${s7}V${s17}L${half} ${h}L0 ${s17}V${s7}Z`;
    return `${SVG_OPEN(w, h)}<path d="${d}" fill="none" stroke="currentColor" stroke-width="${stroke}"/></svg>`;
  },

  /* 波纹：单周期半波（二次贝塞尔），瓦宽=周期 */
  wave: ({ scale = 32, stroke = 1 } = {}) => {
    const w = scale, h = scale, mid = r2(h / 2);
    const d = `M0 ${mid}Q${r2(w / 4)} 0 ${r2(w / 2)} ${mid}T${w} ${mid}`;
    return `${SVG_OPEN(w, h)}<path d="${d}" fill="none" stroke="currentColor" stroke-width="${stroke}"/></svg>`;
  },

  /* 等高线：三条错相波线叠成 topo 走向 */
  contour: ({ scale = 40, stroke = 1 } = {}) => {
    const w = scale, h = scale;
    const line = (y0, ctrl) => `<path d="M0 ${r2(y0)}Q${r2(w / 2)} ${r2(ctrl)} ${w} ${r2(y0)}" fill="none" stroke="currentColor" stroke-width="${stroke}"/>`;
    return `${SVG_OPEN(w, h)}${line(h * 0.2, 0)}${line(h * 0.5, h)}${line(h * 0.8, h * 0.4)}</svg>`;
  },

  /* 电路：走线 + 焊点（via） */
  circuit: ({ scale = 36, stroke = 1, r = 2 } = {}) => {
    const w = scale, h = scale, m = r2(w / 2);
    return `${SVG_OPEN(w, h)}` +
      `<path d="M0 ${m}H${m}V0" fill="none" stroke="currentColor" stroke-width="${stroke}"/>` +
      `<path d="M${m} ${h}V${m}H${w}" fill="none" stroke="currentColor" stroke-width="${stroke}"/>` +
      `<circle cx="${m}" cy="${m}" r="${r}" fill="currentColor"/>` +
      `<circle cx="0" cy="${m}" r="${r}" fill="currentColor"/>` +
      `<circle cx="${w}" cy="${m}" r="${r}" fill="currentColor"/></svg>`;
  },
};

/* 材质瓦：feTurbulence 烤进 128×128 小瓦 → data URI repeat，规避全屏 turbulence 的 CPU 光栅化。
 * numOctaves=2、stitchTiles 让瓦边无缝。fractalNoise=噪点；turbulence 低频=纸面纤维。 */
export const NOISE_TILE =
  `${SVG_OPEN(128, 128)}` +
  `<filter id="n"><feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" stitchTiles="stitch"/>` +
  `<feColorMatrix type="saturate" values="0"/></filter>` +
  `<rect width="128" height="128" filter="url(%23n)" opacity=".5"/></svg>`;

export const PAPER_TILE =
  `${SVG_OPEN(128, 128)}` +
  `<filter id="p"><feTurbulence type="turbulence" baseFrequency="0.04 0.9" numOctaves="2" stitchTiles="stitch"/>` +
  `<feColorMatrix type="saturate" values="0"/></filter>` +
  `<rect width="128" height="128" filter="url(%23p)" opacity=".35"/></svg>`;

const MATERIALS = { noise: NOISE_TILE, paper: PAPER_TILE };

/* 六套示范皮肤：id → { name, cfg }。cfg 与颜色正交，仅描述纹理+材质+动效。 */
export const SKINS = [
  { id: "hex",     name: "蜂巢",   cfg: { pattern: "hex",     scale: 28, stroke: 1,   material: "noise", opacity: 0.18, motion: "drift",   speed: 28 } },
  { id: "dots",    name: "点阵",   cfg: { pattern: "dots",    scale: 20, r: 1.5,      material: "none",  opacity: 0.22, motion: "none",    speed: 0 } },
  { id: "grid",    name: "网格",   cfg: { pattern: "grid",    scale: 24, stroke: 1,   material: "paper", opacity: 0.16, motion: "breathe", speed: 9 } },
  { id: "wave",    name: "波纹",   cfg: { pattern: "wave",    scale: 32, stroke: 1,   material: "none",  opacity: 0.15, motion: "scan",    speed: 14 } },
  { id: "circuit", name: "电路",   cfg: { pattern: "circuit", scale: 36, stroke: 1, r: 2, material: "none", opacity: 0.14, motion: "none",    speed: 0 } },
  { id: "contour", name: "等高线", cfg: { pattern: "contour", scale: 40, stroke: 1,   material: "noise", opacity: 0.15, motion: "breathe", speed: 11 } },
];

export const SKIN_IDS = ["none", ...SKINS.map((s) => s.id)];
export const skinById = (id) => SKINS.find((s) => s.id === id) || null;
export const SKIN_DEFAULT = "none";

/* 生成 4 个 CSS 变量：--skin-pattern / --skin-material / --skin-opacity / --skin-speed。
 * pattern/material 包成 url("data:...") 才是合法 CSS <url>（裸 data URI 会让 background 失效成 none）；
 * 为 'none' 时对应变量回退 'none'（CSS background:none 不铺）。 */
const asUrl = (svg) => (svg ? `url("${toDataUri(svg)}")` : "none");

export function buildSkin(cfg = {}) {
  const tile = PATTERNS[cfg.pattern]?.(cfg) || "";
  const mat = MATERIALS[cfg.material] || "";
  const speed = Number(cfg.speed) > 0 ? String(cfg.speed) : "0";
  return {
    "--skin-pattern":  tile ? asUrl(tile) : "none",
    "--skin-material": mat  ? asUrl(mat)  : "none",
    "--skin-opacity":  String(cfg.opacity ?? 0.5),
    "--skin-speed":    speed,
  };
}
