/* 主题数学与预设（纯函数，无 DOM —— 可被 bun test 直接导入）
 *
 * 约定：不读 window/document/localStorage；dark 由调用方判定后传入。
 * core.js 负责 DOM 应用（applyThemeCfg/_themeVars 包装），本模块只算颜色。
 */

const DETAIL_DEFAULT = { font: "system", scale: 13, lh: 1.6, radius: 20, density: "comfort", stroke: 1, motion: 1 };

const DENSITY_SCALE = { compact: 0.75, comfort: 1, cozy: 1.25 };
const FONT_STACKS = {
  system: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
  serif: 'Georgia, "Noto Serif SC", serif',
  mono: '"JetBrains Mono", "Fira Code", ui-monospace, monospace',
  rounded: '"SF Pro Rounded", "Nunito", "Quicksand", system-ui, sans-serif',
};

function detailVars(d = {}) {
  const c = { ...DETAIL_DEFAULT, ...d };
  const ds = DENSITY_SCALE[c.density] ?? 1;
  const r = Math.max(0, Math.min(20, Number(c.radius) || 0));
  const font = FONT_STACKS[c.font] ?? FONT_STACKS.system;
  const fs = Math.max(11, Math.min(16, Number(c.scale) || 13));
  const lh = Math.max(1.3, Math.min(2.0, Number(c.lh) || 1.6));
  const motion = Math.max(0, Math.min(2, Number(c.motion) ?? 1));
  const pagePads = { compact: "18px 20px 84px", comfort: "28px 32px 96px", cozy: "40px 46px 116px" };
  return {
    "--font-sans": font,
    "--font-display": font,
    "--font-ui": font,
    "--base-size": fs + "px",
    "--line-height": String(lh),
    "--r-xs": (r * 0.2).toFixed(1) + "px",
    "--r-sm": (r * 0.4).toFixed(1) + "px",
    "--r-md": (r * 0.7).toFixed(1) + "px",
    "--r-lg": r + "px",
    "--r-xl": (r * 1.3).toFixed(1) + "px",
    "--r-full": r === 0 ? "2px" : "999px",
    "--page-pad": pagePads[c.density] ?? pagePads.comfort,
    "--gap": Math.round(16 * ds) + "px",
    "--gap-s": Math.round(8 * ds) + "px",
    "--gap-xs": Math.round(4 * ds) + "px",
    "--ctl-h": Math.round(34 * ds) + "px",
    "--row-h": Math.round(44 * ds) + "px",
    "--stroke-w": c.stroke === 0 ? "0px" : c.stroke === 2 ? "2px" : "1px",
    "--motion-ms": Math.round(200 * motion) + "ms",
  };
}

const THEME_DEFAULT = {
  mode: "dark",
  palette: "default",
  locked: null,
  pureBlack: false,
  eink: false,
  bindBg: true,
  dark: { accent: "#9ec5ff", baseAccent: "#9ec5ff", bg: "#0f0f13" },
  light: { accent: "#3385ff", baseAccent: "#3385ff", bg: "#f6f6f9" },
  rampKind: "deep",
  rampCount: 10,
};

const ACCENT_SWATCHES = ["#9ec5ff", "#b48cff", "#4ec47a", "#ffc46b", "#ff8fa3", "#7fd3e8", "#c8c8d4"];

const PALETTES = [
  { id: "default", label: "默认" },
  { id: "vivid", label: "鲜艳" },
  { id: "contrast", label: "高对比" },
  { id: "grayA", label: "高级灰 A" },
  { id: "grayB", label: "高级灰 B" },
  { id: "grayC", label: "高级灰 C" },
];

const PRESETS = [
  { id: "legacy", name: "经典（不可变）", locked: true, palette: "default",
    dark: { accent: "#9ec5ff", baseAccent: "#9ec5ff", bg: "#0f0f13" }, light: { accent: "#3385ff", baseAccent: "#3385ff", bg: "#f6f6f9" } },
  { id: "prism", name: "棱镜", palette: "default",
    dark: { accent: "#9ec5ff", bg: "#0f0f13" }, light: { accent: "#3385ff", bg: "#f6f6f9" } },
  { id: "deepsea", name: "深海", palette: "default",
    dark: { accent: "#63b3ff", bg: "#08131c" }, light: { accent: "#63b3ff", bg: "#eef6fb" } },
  { id: "forest", name: "森林", palette: "default",
    dark: { accent: "#5cc98b", bg: "#0b1410" }, light: { accent: "#5cc98b", bg: "#f1f8f4" } },
  { id: "sunset", name: "日落", palette: "default",
    dark: { accent: "#ff9d76", bg: "#160f0d" }, light: { accent: "#ff9d76", bg: "#fdf3ef" } },
  { id: "violet", name: "紫罗兰", palette: "default",
    dark: { accent: "#b48cff", bg: "#0f0c17" }, light: { accent: "#b48cff", bg: "#f6f3fd" } },
  { id: "contrast", name: "高对比", palette: "contrast",
    dark: { accent: "#9ec5ff", bg: "#000000" }, light: { accent: "#3385ff", bg: "#ffffff" } },
  { id: "mono", name: "灰调", palette: "grayA",
    dark: { accent: "#c8c8d4", bg: "#101014" }, light: { accent: "#c8c8d4", bg: "#f5f5f7" } },
];

const ACCENT_STEPS = [50, 100, 200, 300, 400, 500, 600, 700, 800, 900];

const RAMP_KINDS = [
  { id: "deep", label: "深色系" },
  { id: "light", label: "浅色系" },
  { id: "gray", label: "灰色系" },
];

const RAMP_COUNTS = [5, 8, 10, 12, 16];

const RAMP_FAMILY = {
  /* 深色系：主题色的深浅（相对背景更深的一侧），用于填充 */
  deep: { sat: 1, L: { dark: [92, 50], light: [66, 32] } },
  /* 浅色系：背景被主题色染色的深浅（贴近背景一侧），用于面/底 */
  light: { sat: 1, mix: true },
  /* 灰色系：前代浅色润感（低饱和、高明度） */
  gray: { sat: 0.15, L: { dark: [92, 70], light: [80, 58] } },
};

function themeVars(cfg, dark) {
  const sub = dark ? cfg.dark : cfg.light;
  let bg = sub.bg;
  if (dark && cfg.pureBlack) bg = "#000000";
  if (!dark && cfg.eink) bg = "#ffffff";
  const toward = dark ? "#ffffff" : "#000000";
  const on = _mix(bg, toward, dark ? 0.92 : 0.90);
  const variant = _mix(bg, toward, dark ? 0.62 : 0.60);
  const outline = _mix(on, bg, 0.55);
  const outlineVar = _mix(on, bg, 0.80);
  const tint = (t) => _mix(bg, toward, t);
  /* 深/灰族：色阶点击直接改主题色（文字+填充一起变）；
     浅色族：文字用 baseAccent 锚（保可读），填充用 accent（淡彩） */
  const lightFamily = cfg.rampKind === "light";
  const textBase = lightFamily ? (sub.baseAccent || sub.accent) : sub.accent;
  const textSafe = _ensureInk(textBase, bg, 3, dark);
  const hsl = _toHsl(textSafe);
  let sat = hsl.s; let li = hsl.l * 100;
  if (!dark && cfg.eink) sat = 0; /* 墨水屏：全灰阶 */
  if (cfg.palette === "vivid") { sat = Math.min(1, sat * 1.35); li += dark ? 6 : -4; }
  else if (cfg.palette === "contrast") { sat = Math.min(1, sat * 1.15); li = dark ? 74 : 42; }
  else if (cfg.palette === "grayA") sat *= 0.45;
  else if (cfg.palette === "grayB") sat *= 0.22;
  else if (cfg.palette === "grayC") sat *= 0.10;
  /* 填充色：保留用户选中的明度（只做宽安全界），不让文字可读性钳制污染结构件 */
  const rawHsl = _toHsl(textBase);
  let rawSat = rawHsl.s; let rawL = rawHsl.l * 100;
  if (!dark && cfg.eink) rawSat = 0;
  if (cfg.palette === "vivid") { rawSat = Math.min(1, rawSat * 1.35); rawL += dark ? 3 : -2; }
  else if (cfg.palette === "contrast") rawSat = Math.min(1, rawSat * 1.15);
  else if (cfg.palette === "grayA") rawSat *= 0.45;
  else if (cfg.palette === "grayB") rawSat *= 0.22;
  else if (cfg.palette === "grayC") rawSat *= 0.10;
  rawL = Math.max(6, Math.min(94, rawL));
  const rawAccent = _fromHsl(rawHsl.h, rawSat, rawL / 100);
  /* 文字色：可读性优先（深主题下限 55、亮主题上限 60） */
  li = Math.max(dark ? 55 : 25, Math.min(dark ? 88 : 60, li));
  let accent = _fromHsl(hsl.h, sat, li / 100);
  if (dark && _lum(accent) < 0.28) accent = _mix(accent, "#ffffff", 0.35);
  if (!dark && _lum(accent) > 0.72) accent = _mix(accent, "#000000", 0.35);
  /* 语义指示灯：成功/中性固定不随主题；负面（警告/错误）仅保留轻微主题倾向，
     并强制与主题色保持 ≥24° 色相距离，避免暖色主题下与强调色混淆 */
  const hueDist = (a, b) => { const d = Math.abs(a - b) % 360; return d > 180 ? 360 - d : d; };
  const away = (hue, sign, min = 24) => (hueDist(hue, hsl.h) >= min ? hue : (hsl.h + sign * min + 360) % 360);
  const baseOk = dark ? "#4ec47a" : "#17743a";
  const warnHue = away(40, 1);
  const errHue = away(357, -1);
  const warnL = dark ? 72 : 34;
  const errL = dark ? 66 : 36;
  let warning = _mix(_fromHsl(warnHue, 0.88, warnL / 100), accent, 0.08);
  let error = _mix(_fromHsl(errHue, 0.78, errL / 100), accent, 0.06);
  for (const k of ["warning", "error"]) {
    let c = k === "warning" ? warning : error;
    let guard = 0;
    /* 表面与 14% 着色底（pill 背景）都要 ≥4.5 */
    while ((_contrast(c, bg) < 4.5 || _contrast(c, _mix(bg, c, 0.14)) < 4.5) && guard++ < 20) {
      c = _mix(c, dark ? "#ffffff" : "#000000", 0.08);
    }
    if (k === "warning") warning = c; else error = c;
  }
  const onPrimary = _bestInk(accent, _lum(accent) > 0.5 ? "#0a1622" : "#ffffff");
  const container = lightFamily
    ? _mix(sub.accent, bg, 0.10)
    : (dark ? _mix(bg, rawAccent, 0.30) : _mix(bg, rawAccent, 0.80));
  /* 选中填充（药丸/主按钮）：深/饱和填充固定偏白字，并把填充加深到白字≥4.5；浅填充则深字 */
  let fill = lightFamily ? sub.accent : rawAccent;
  let onFill;
  if (_lum(fill) < 0.42) {
    onFill = _mix(fill, "#ffffff", 0.92);
    for (let i = 0; i < 12 && _contrast(fill, onFill) < 4.5; i++) fill = _mix(fill, "#000000", 0.10);
  } else {
    onFill = _mix(fill, "#000000", 0.88);
    for (let i = 0; i < 12 && _contrast(fill, onFill) < 4.5; i++) fill = _mix(fill, "#ffffff", 0.10);
  }
  const vars = {
    "--surface": bg,
    "--surface-container-low": tint(0.03),
    "--surface-container": tint(0.05),
    "--surface-container-high": tint(0.08),
    "--surface-high": tint(0.08),
    "--surface-highest": tint(0.11),
    "--on-surface": on,
    "--on-surface-variant": cfg.palette === "contrast" ? _mix(bg, toward, dark ? 0.78 : 0.72) : variant,
    "--outline": cfg.palette === "contrast" ? _mix(on, bg, 0.42) : outline,
    "--outline-variant": cfg.palette === "contrast" ? _mix(on, bg, 0.66) : outlineVar,
    "--primary": accent,
    "--success": baseOk,
    "--warning": warning,
    "--error": error,
    "--on-primary": onPrimary,
    "--primary-container": container,
    "--on-primary-container": _bestInk(container, dark ? _mix(accent, "#ffffff", 0.55) : _mix(accent, "#000000", 0.55)),
    "--primary-fill": fill,
    "--on-primary-fill": onFill,
    "--scrim": dark ? "rgb(4 4 8 / 0.62)" : "rgb(24 24 34 / 0.28)",
  };
  return { dark, vars };
}


function _hx(v, fb) {
  const m = /^#?([0-9a-fA-F]{6})$/.exec(String(v || "").trim());
  return m ? "#" + m[1].toLowerCase() : fb;
}

function _rgb(hex) {
  const h = hex.slice(1);
  return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
}

function _hex(r, g, b) {
  const c = (n) => Math.max(0, Math.min(255, Math.round(n))).toString(16).padStart(2, "0");
  return "#" + c(r) + c(g) + c(b);
}

function _mix(a, b, t) {
  const [r1, g1, b1] = _rgb(a); const [r2, g2, b2] = _rgb(b);
  return _hex(r1 + (r2 - r1) * t, g1 + (g2 - g1) * t, b1 + (b2 - b1) * t);
}

function _lum(hex) {
  const [r, g, b] = _rgb(hex).map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function _contrast(a, b) {
  const l1 = _lum(a); const l2 = _lum(b);
  const hi = Math.max(l1, l2); const lo = Math.min(l1, l2);
  return (hi + 0.05) / (lo + 0.05);
}

/* 文本色对比兜底：朝黑/白迭代，直到与背景达到 min 对比 */
function _ensureInk(color, bg, min = 3, dark = true, step = 12) {
  let c = color;
  for (let i = 0; i < 12 && _contrast(c, bg) < min; i++) {
    c = _mix(c, dark ? "#ffffff" : "#000000", step / 100);
  }
  return c;
}

function _bestInk(fill, keep) {
  const dark = _mix(fill, "#000000", 0.88);
  const light = _mix(fill, "#ffffff", 0.90);
  /* 极性优先：深色/饱和填充 → 白字；浅色填充 → 深字（保证「纯色填充翻转白字」） */
  const prefer = _lum(fill) < 0.42 ? light : dark;
  const other = prefer === light ? dark : light;
  let best = _contrast(fill, prefer) >= _contrast(fill, other) ? prefer : other;
  if (_contrast(fill, best) < 4.5) {
    for (const c of ["#000000", "#ffffff"]) if (_contrast(fill, c) > _contrast(fill, best)) best = c;
  }
  return best;
}


function _toHsl(hex) {
  const [r0, g0, b0] = _rgb(hex).map((v) => v / 255);
  const mx = Math.max(r0, g0, b0); const mn = Math.min(r0, g0, b0);
  const l = (mx + mn) / 2; let h = 0; let s = 0;
  if (mx !== mn) {
    const d = mx - mn;
    s = l > 0.5 ? d / (2 - mx - mn) : d / (mx + mn);
    h = mx === r0 ? (g0 - b0) / d + (g0 < b0 ? 6 : 0) : mx === g0 ? (b0 - r0) / d + 2 : (r0 - g0) / d + 4;
    h *= 60;
  }
  return { h, s, l };
}

function _fromHsl(h, s, l) {
  const c = (1 - Math.abs(2 * l - 1)) * s; const x = c * (1 - Math.abs(((h / 60) % 2) - 1)); const m = l - c / 2;
  let r = 0; let g = 0; let b = 0;
  if (h < 60) [r, g, b] = [c, x, 0];
  else if (h < 120) [r, g, b] = [x, c, 0];
  else if (h < 180) [r, g, b] = [0, c, x];
  else if (h < 240) [r, g, b] = [0, x, c];
  else if (h < 300) [r, g, b] = [x, 0, c];
  else [r, g, b] = [c, 0, x];
  return _hex((r + m) * 255, (g + m) * 255, (b + m) * 255);
}


function accentRamp(hex, dark = true, kind = "deep", count = 10) {
  const c = _hx(hex, THEME_DEFAULT.dark.accent);
  const { h, s } = _toHsl(c);
  const fam = RAMP_FAMILY[kind] || RAMP_FAMILY.deep;
  const n = Math.max(1, Math.min(16, count | 0 || 10));
  const bg = dark ? "#0f0f13" : "#f6f6f9";
  const out = [];
  for (let i = 0; i < n; i++) {
    const t = n === 1 ? 0 : i / (n - 1);
    let color;
    if (fam.mix) {
      /* 浅色系：背景 → 主题色 的染色梯度（两端都在背景一侧） */
      color = _mix(bg, _fromHsl(h, Math.max(0.12, s), dark ? 0.62 : 0.5), 0.06 + 0.34 * t);
    } else {
      const [l0, l1] = fam.L[dark ? "dark" : "light"];
      color = _fromHsl(h, Math.max(0, Math.min(1, s * fam.sat)), (l0 + (l1 - l0) * t) / 100);
      /* 灰色系保留可读性守卫（润感淡彩）；深色系展示真实深浅，不压回 */
      if (kind === "gray") {
        if (dark && _lum(color) < 0.28) color = _mix(color, "#ffffff", 0.35);
        if (!dark && _lum(color) > 0.72) color = _mix(color, "#000000", 0.35);
      }
    }
    const step = Math.round((50 + (900 - 50) * t) / 10) * 10;
    out.push({ step, color });
  }
  return out;
}

export {
  THEME_DEFAULT,
  DETAIL_DEFAULT,
  detailVars,
  ACCENT_SWATCHES,
  PALETTES,
  PRESETS,
  ACCENT_STEPS,
  RAMP_KINDS,
  RAMP_COUNTS,
  RAMP_FAMILY,
  accentRamp,
  themeVars,
  _hx,
  _rgb,
  _hex,
  _mix,
  _lum,
  _contrast,
  _bestInk,
  _toHsl,
  _fromHsl,
};
