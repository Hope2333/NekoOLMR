/* NekoOLMR WebUI · core.js — app.js 按 section 拆分；裸名互调，ES module 循环绑定安全。 */
import { $, $$, esc, pill, statTile, emptyRow, skeleton, probeToast } from "../ui.js";
import { refreshBlueprints } from "./pages/blueprints.js";
import { refreshLogs, renderBars, renderChart, renderMetricStats } from "./pages/metrics.js";
import { refreshProviders, renderModels } from "./pages/models.js";
import { refreshNet } from "./pages/net.js";
import { renderGpu, renderLadder, renderOnline, renderProbes, renderRecent, renderStats, renderTierHistory } from "./pages/overview.js";
import { openRegModal, refreshRegistry } from "./pages/providers.js";
import { renderSessions, refreshNotifications } from "./pages/sessions.js";
import { refreshTeams } from "./pages/teams.js";

const TILE_DEFAULTS = ["gpu", "tier", "calls", "cache", "sess", "p95", "probes", "trend"];

const state = {
  overview: null,
  metrics: null,
  metrics24h: null,
  nav: "overview",
  plugins: {},
  query: "",
  providerFilter: "",
  modalityFilter: "",
  overridesOnly: false,
  busy: new Set(),
  sort: "name",
  sortDir: "asc",
  providers: null,
  providersAt: 0,
  registry: null,
  registryAt: 0,
  tiles: loadTiles(),
};

const TITLES = {
  overview: ["总览", "NekoOLMR · 本地 + 在线统一路由"],
  models: ["模型", "全部注册档位与运行状态"],
  sessions: ["会话", "亲和与失败学习"],
  metrics: ["指标", "调用延迟与分布"],
  providers: ["提供者", "在线提供者 · 后端模型 · 模板与探活"],
  keys: ["钥匙", "API 钥匙 · 多帐号与轮询"],
  net: ["网络", "节点 / 出口 IP / 切换与刷新"],
  teams: ["团组", "组级策略 · GP 编组与透传 · 立即重试"],
  investigate: ["调查", "时间序列 · 表单 / 折线 / 对比 / 明细"],
  blueprints: ["设置", "规则设定 · 规则应用 · 全局规则 · 系统与存储"],
  analysis: ["分析", "按 模型 / 来源 / 后端 / 账号 / 状态 / 时间 展开"],
  nr: ["NekoRouter", "OpenCode 反代 · 高级网络（插件）"],
  components: ["组件展示", "设计基元 · 状态而非常态页（#components 直达）"],
  wsprobe: ["wsprobe", "本地模型 · GPU / T1 阶梯 / 本地后端"],
};

/* 总览磁贴布局：顺序 / 隐藏 / 展开态，持久化到 localStorage */

function loadTiles() {
  const empty = { order: [...TILE_DEFAULTS], hidden: new Set(), open: new Set(), closed: new Set() };
  try {
    const raw = JSON.parse(localStorage.getItem("nekoTiles") || "{}");
    const order = Array.isArray(raw.order) && raw.order.length ? raw.order : [...TILE_DEFAULTS];
    for (const k of TILE_DEFAULTS) if (!order.includes(k)) order.push(k);
    return {
      order,
      hidden: new Set(raw.hidden || []),
      open: new Set(raw.open || []),
      closed: new Set(raw.closed || []),
    };
  } catch {
    return empty;
  }
}

function saveTiles() {
  const t = state.tiles;
  localStorage.setItem("nekoTiles", JSON.stringify({
    order: t.order, hidden: [...t.hidden], open: [...t.open], closed: [...t.closed],
  }));
}

const reduceMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function toast(message, kind = "ok") {
  const host = $("#toast");
  if (!host) return;
  const node = document.createElement("div");
  node.className = "toast";
  node.dataset.kind = kind;
  node.innerHTML = '<span class="t-dot" aria-hidden="true"></span><span class="t-msg"></span><span class="t-progress" aria-hidden="true"></span>';
  node.querySelector(".t-msg").textContent = message;
  host.appendChild(node);
  while (host.children.length > 4) host.firstElementChild.remove();
  requestAnimationFrame(() => { node.dataset.show = "1"; });
  setTimeout(() => {
    delete node.dataset.show;
    node.dataset.leaving = "1";
    setTimeout(() => node.remove(), 240);
  }, 3600);
}

/* ---------- overlays: focus trap + restore + promise dialogs ---------- */

const overlayStack = [];
let dialogDone = null;

function focusables(root) {
  return [...root.querySelectorAll('a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])')]
    .filter((el) => el.offsetParent !== null);
}

function openOverlay(el, focusSel) {
  if (overlayStack.some((m) => m.el === el)) return;
  // 取消尚未完成的关闭动画（避免 140ms 内重开被 finish 自我隐藏、栈卡死）
  if (el.dataset.closing) {
    el.dataset.closeGen = String(Number(el.dataset.closeGen || 0) + 1);
    delete el.dataset.closing;
  }
  overlayStack.push({ el, prev: document.activeElement });
  el.hidden = false;
  document.body.style.overflow = "hidden";
  requestAnimationFrame(() => {
    const target = focusSel ? el.querySelector(focusSel) : null;
    (target || focusables(el)[0] || el).focus?.();
  });
}

function closeOverlay(el) {
  if (!el || el.hidden || el.dataset.closing) return;
  const idx = overlayStack.findIndex((m) => m.el === el);
  const prev = idx >= 0 ? overlayStack[idx].prev : null;
  if (idx >= 0) overlayStack.splice(idx, 1);
  const gen = String(Number(el.dataset.closeGen || 0) + 1);
  el.dataset.closeGen = gen;
  const finish = () => {
    if (el.dataset.closeGen !== gen) return;  // 已被 openOverlay 取消（重开）
    el.hidden = true;
    delete el.dataset.closing;
    if (!overlayStack.length) document.body.style.overflow = "";
    // 仅当焦点仍在被关闭元素内（或已无处可去）时才归还 prev；
    // 若期间打开了另一个 overlay 并已把焦点移入其中，不要抢走它。
    const active = document.activeElement;
    if (!active || active === document.body || el.contains(active)) prev?.focus?.();
  };
  if (reduceMotion()) { finish(); return; }
  el.dataset.closing = "1";
  setTimeout(finish, 140);
}

function finishDialog(value) {
  const done = dialogDone;
  dialogDone = null;
  closeOverlay($("#dialog"));
  done?.(value);
}

function prepareDialog(title, message) {
  const dlg = $("#dialog");
  $("#dialog-title").textContent = title;
  const text = $("#dialog-text");
  text.hidden = false;
  text.textContent = message;
  const row = dlg.querySelector(".dialog-input-row");
  if (row) row.hidden = true;
  $("#dialog-cancel").hidden = false;
  return dlg;
}

function askConfirm(message, opts = {}) {
  return new Promise((resolve) => {
    const dlg = prepareDialog(opts.title || "确认", message);
    const ok = $("#dialog-ok");
    ok.textContent = opts.okText || "确定";
    ok.className = `btn ${opts.danger ? "danger" : "primary"}`;
    dialogDone = resolve;
    openOverlay(dlg, "#dialog-cancel");
  });
}

function askText(title, value = "", placeholder = "") {
  return new Promise((resolve) => {
    const dlg = prepareDialog(title, "");
    $("#dialog-text").hidden = true;
    let row = dlg.querySelector(".dialog-input-row");
    if (!row) {
      row = document.createElement("div");
      row.className = "dialog-input-row";
      row.innerHTML = '<input id="dialog-input" type="text" autocomplete="off"/>';
      $("#dialog-text").insertAdjacentElement("afterend", row);
    }
    row.hidden = false;
    const input = row.querySelector("input");
    input.value = value;
    input.placeholder = placeholder;
    $("#dialog-ok").textContent = "确定";
    $("#dialog-ok").className = "btn primary";
    dialogDone = (okay) => {
      row.hidden = true;
      $("#dialog-text").hidden = false;
      resolve(okay ? input.value.trim() : null);
    };
    openOverlay(dlg, "#dialog-input");
    input.select?.();
  });
}

function trapKeys(ev) {
  const top = overlayStack[overlayStack.length - 1];
  if (!top) return;
  if (ev.key === "Escape") {
    ev.preventDefault();
    if (top.el.id === "dialog") finishDialog(false);
    else closeOverlay(top.el);
    return;
  }
  if (ev.key !== "Tab") return;
  const list = focusables(top.el);
  if (!list.length) return;
  const first = list[0];
  const last = list[list.length - 1];
  if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); }
  else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
}

function rel(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

function fmtInt(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return Number(value).toLocaleString("en-US");
}

function fmtCtx(value) {
  const n = Number(value);
  if (!n) return "—";
  // 优先级（用户规则）：2 的幂相关（能整除 Mi/Ki 且为整数）→ Mi/Ki 无小数；
  // 其次 10 的整数倍 → 十进制 K/M 无小数；一般数 → 十进制 K/M 取整无小数。
  if (n >= 1048576 && n % 1048576 === 0) return `${n / 1048576}Mi`;
  if (n >= 1024 && n % 1024 === 0) return `${n / 1024}Ki`;
  if (n % 1000 === 0) return n >= 1000000 ? `${n / 1000000}M` : `${n / 1000}K`;
  if (n >= 10000000) return `${Math.round(n / 1000000)}M`;
  if (n >= 1000) return `${Math.round(n / 1000)}K`;
  return `${n}`;
}

function clockLabel(ts) {
  const d = new Date(ts * 1000);
  return d.toTimeString().slice(0, 8);
}

async function jsonFetch(url, options) {
  const resp = await fetch(url, options);
  if (!resp.ok) throw new Error(`${resp.status} ${resp.statusText}`);
  return resp.json();
}

/* --------------------------------------------------------------- theme */

const THEMES = [
  { id: "light", label: "亮色" },
  { id: "dark", label: "暗色" },
  { id: "auto", label: "跟随系统" },
];

const THEME_KEY = "olmr.themecfg";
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
const PALETTES = [
  { id: "default", label: "默认" },
  { id: "vivid", label: "鲜艳" },
  { id: "contrast", label: "高对比" },
  { id: "grayA", label: "高级灰 A" },
  { id: "grayB", label: "高级灰 B" },
  { id: "grayC", label: "高级灰 C" },
];
const ACCENT_SWATCHES = ["#9ec5ff", "#b48cff", "#4ec47a", "#ffc46b", "#ff8fa3", "#7fd3e8", "#c8c8d4"];

/* 预设主题（保留旧「纯黑 / 高对比 / 灰度」配色习惯） */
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
/* 多阶主题色：按当前主题的可用明度区间映射（亮色 60→25、暗色 88→55），保证每一阶都可见可用 */
const ACCENT_RAMP_L = {
  dark: [88, 55],
  light: [60, 25],
};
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
  gray: { sat: 0.18, L: { dark: [92, 70], light: [80, 58] } },
};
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
/* 填充色上的文字：原样若已达标（AA 4.5）则保留，否则在「偏色黑 / 偏色白」中取对比更高者 */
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

let _themeState = null;

function themeCfg() {
  if (_themeState) return { ..._themeState, dark: { ..._themeState.dark }, light: { ..._themeState.light } };
  let raw = {};
  try { raw = JSON.parse(localStorage.getItem(THEME_KEY) || "{}") || {}; } catch { raw = {}; }
  const legacy = localStorage.getItem("neko-theme");
  const cfg = {
    mode: raw.mode,
    palette: raw.palette,
    locked: raw.locked || null,
    rampKind: RAMP_KINDS.some((x) => x.id === raw.rampKind) ? raw.rampKind : "deep",
    rampCount: RAMP_COUNTS.includes(raw.rampCount) ? raw.rampCount : 10,
    pureBlack: !!raw.pureBlack,
    eink: !!raw.eink,
    bindBg: raw.bindBg === undefined ? true : !!raw.bindBg,
    dark: { ...THEME_DEFAULT.dark, ...(raw.dark || {}) },
    light: { ...THEME_DEFAULT.light, ...(raw.light || {}) },
  };
  /* 旧格式迁移：accent / bgDark / bgLight */
  if (raw.accent) { cfg.dark.accent = raw.accent; cfg.light.accent = raw.accent; }
  if (raw.bgDark) cfg.dark.bg = raw.bgDark;
  if (raw.bgLight) cfg.light.bg = raw.bgLight;
  if (legacy === "light") cfg.mode = "light";
  if (legacy === "amoled") { cfg.mode = "dark"; cfg.dark.bg = "#000000"; }
  cfg.mode = ["light", "dark", "auto"].includes(cfg.mode) ? cfg.mode : "dark";
  for (const m of ["dark", "light"]) {
    cfg[m].accent = _hx(cfg[m].accent, THEME_DEFAULT[m].accent);
    cfg[m].baseAccent = _hx(cfg[m].baseAccent || cfg[m].accent, THEME_DEFAULT[m].baseAccent);
  }
  cfg.dark.bg = _hx(cfg.dark.bg, THEME_DEFAULT.dark.bg);
  cfg.light.bg = _hx(cfg.light.bg, THEME_DEFAULT.light.bg);
  if (!PALETTES.some((x) => x.id === cfg.palette)) cfg.palette = "default";
  if (!RAMP_KINDS.some((x) => x.id === cfg.rampKind)) cfg.rampKind = "deep";
  if (!RAMP_COUNTS.includes(cfg.rampCount)) cfg.rampCount = 10;
  _themeState = cfg;
  return { ...cfg, dark: { ...cfg.dark }, light: { ...cfg.light } };
}

function _effectiveTheme(cfg) {
  if (cfg.mode === "auto") return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  return cfg.mode === "light" ? "light" : "dark";
}

function _themeVars(cfg) {
  const dark = _effectiveTheme(cfg) !== "light";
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
  const hsl = _toHsl(textBase);
  let sat = hsl.s; let li = hsl.l * 100;
  if (!dark && cfg.eink) sat = 0; /* 墨水屏：全灰阶 */
  if (cfg.palette === "vivid") { sat = Math.min(1, sat * 1.35); li += dark ? 6 : -4; }
  else if (cfg.palette === "contrast") { sat = Math.min(1, sat * 1.15); li = dark ? 74 : 42; }
  else if (cfg.palette === "grayA") sat *= 0.45;
  else if (cfg.palette === "grayB") sat *= 0.22;
  else if (cfg.palette === "grayC") sat *= 0.10;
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
    : (dark ? _mix(bg, accent, 0.30) : _mix(bg, accent, 0.80));
  /* 选中填充（药丸/主按钮）：深/饱和填充固定偏白字，并把填充加深到白字≥4.5；浅填充则深字 */
  let fill = lightFamily ? sub.accent : accent;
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

let _schemeWatched = false;
function _watchScheme() {
  if (_schemeWatched) return;
  _schemeWatched = true;
  const mq = window.matchMedia("(prefers-color-scheme: dark)");
  mq.addEventListener?.("change", () => {
    if (themeCfg().mode === "auto") applyThemeCfg({}, { persist: false });
  });
}

function applyThemeCfg(patch = {}, opts = {}) {
  const base = themeCfg();
  const p = patch || {};
  const cfg = {
    mode: p.mode ?? base.mode,
    palette: p.palette !== undefined ? p.palette : base.palette,
    locked: p.locked !== undefined ? p.locked : base.locked,
    rampKind: p.rampKind !== undefined ? p.rampKind : base.rampKind,
    rampCount: p.rampCount !== undefined ? p.rampCount : base.rampCount,
    pureBlack: p.pureBlack !== undefined ? !!p.pureBlack : base.pureBlack,
    eink: p.eink !== undefined ? !!p.eink : base.eink,
    bindBg: p.bindBg !== undefined ? !!p.bindBg : base.bindBg,
    dark: { ...base.dark, ...(p.dark || {}) },
    light: { ...base.light, ...(p.light || {}) },
  };
  /* 旧格式兼容 */
  if (p.accent) { cfg.dark.accent = p.accent; cfg.light.accent = p.accent; }
  if (p.bgDark) cfg.dark.bg = p.bgDark;
  if (p.bgLight) cfg.light.bg = p.bgLight;
  /* 任何颜色/配色编辑都退出「不可变」状态（显式传 locked 的预设除外） */
  const edited = p.accent || p.bgDark || p.bgLight || p.dark || p.light || p.palette !== undefined;
  if (edited && p.locked === undefined) cfg.locked = null;
  cfg.mode = ["light", "dark", "auto"].includes(cfg.mode) ? cfg.mode : "dark";
  for (const m of ["dark", "light"]) {
    cfg[m].accent = _hx(cfg[m].accent, THEME_DEFAULT[m].accent);
    cfg[m].baseAccent = _hx(cfg[m].baseAccent || cfg[m].accent, THEME_DEFAULT[m].baseAccent);
  }
  cfg.dark.bg = _hx(cfg.dark.bg, THEME_DEFAULT.dark.bg);
  cfg.light.bg = _hx(cfg.light.bg, THEME_DEFAULT.light.bg);
  if (!PALETTES.some((x) => x.id === cfg.palette)) cfg.palette = "default";
  _themeState = cfg;
  _watchScheme();
  const eff = _effectiveTheme(cfg);
  const root = document.documentElement;
  root.dataset.theme = eff;
  root.dataset.themeMode = cfg.mode;
  delete root.dataset.amoled;
  const { vars } = _themeVars(cfg);
  for (const [k, v] of Object.entries(vars)) root.style.setProperty(k, v);
  const csm = document.querySelector('meta[name="color-scheme"]');
  if (csm) csm.setAttribute("content", eff === "light" ? "light dark" : "dark light");
  const label = cfg.mode === "auto" ? "跟随系统" : eff === "light" ? "亮色" : "暗色";
  const l = $("#theme-label"); if (l) l.textContent = label;
  const tg = $("#theme-toggle"); if (tg) tg.setAttribute("aria-label", `切换主题（当前：${label}）`);
  if (opts.persist !== false) {
    localStorage.setItem(THEME_KEY, JSON.stringify(cfg));
    localStorage.setItem("neko-theme", cfg.mode);
  }
  return cfg;
}

function resetThemeCfg() {
  _themeState = null;
  localStorage.removeItem(THEME_KEY);
  localStorage.removeItem("neko-theme");
  return applyThemeCfg(THEME_DEFAULT);
}

function applyTheme(id) {
  if (id === "amoled") return applyThemeCfg({ mode: "dark", dark: { bg: "#000000" } });
  const mode = ["light", "dark", "auto"].includes(id) ? id : "dark";
  return applyThemeCfg({ mode });
}

function cycleTheme() {
  const order = ["light", "dark", "auto"];
  const cur = order.indexOf(themeCfg().mode);
  applyTheme(order[(cur + 1) % order.length]);
}

/* ------------------------------------------------------------- dropdown */

let _ddPop = null;
let _ddBack = null;
let _ddCloser = null;
let _ddObs = null;

function _ddClose() {
  if (_ddPop) { _ddPop.remove(); _ddPop = null; }
  if (_ddBack) { _ddBack.remove(); _ddBack = null; }
  if (_ddCloser) { document.removeEventListener("pointerdown", _ddCloser, true); _ddCloser = null; }
}

function _ddIsOpen() { return !!_ddPop; }

function ddOpen(sel, btn) {
  _ddClose();
  const pop = document.createElement("div");
  pop.className = "dd-pop";
  pop.setAttribute("role", "listbox");
  const opts = [];
  const addOpt = (o) => {
    const i = opts.length; opts.push(o);
    const b = document.createElement("button");
    b.type = "button";
    b.className = "dd-opt" + (o.selected ? " is-on" : "");
    b.setAttribute("role", "option");
    b.dataset.i = String(i);
    if (o.disabled) b.disabled = true;
    b.textContent = o.textContent.trim();
    return b;
  };
  for (const ch of sel.children) {
    if (ch.tagName === "OPTGROUP") {
      const gl = document.createElement("div");
      gl.className = "dd-group";
      gl.textContent = ch.label || "";
      pop.appendChild(gl);
      for (const o of ch.children) pop.appendChild(addOpt(o));
    } else if (ch.tagName === "OPTION") {
      pop.appendChild(addOpt(ch));
    }
  }
  if (!opts.length) return;
  const mobile = window.matchMedia("(max-width: 600px)").matches;
  document.body.appendChild(pop);
  if (mobile) {
    pop.classList.add("sheet");
    const back = document.createElement("div");
    back.className = "dd-back";
    document.body.appendChild(back);
    _ddBack = back;
    back.addEventListener("click", _ddClose);
  } else {
    const r = btn.getBoundingClientRect();
    const w = Math.max(r.width, 180);
    pop.style.minWidth = w + "px";
    pop.style.left = Math.min(r.left, window.innerWidth - w - 8) + "px";
    pop.style.top = r.bottom + 6 + "px";
    requestAnimationFrame(() => {
      const pr = pop.getBoundingClientRect();
      if (pr.bottom > window.innerHeight - 8) {
        pop.style.top = Math.max(8, r.top - pr.height - 6) + "px";
      }
    });
  }
  _ddPop = pop;
  const choose = (i) => {
    const o = opts[i];
    if (!o) return;
    sel.selectedIndex = i;
    sel.dispatchEvent(new Event("change", { bubbles: true }));
    _ddClose();
    btn.focus();
  };
  pop.addEventListener("click", (e) => {
    const t = e.target.closest(".dd-opt");
    if (t) choose(Number(t.dataset.i));
  });
  pop.addEventListener("keydown", (e) => {
    const items = [...pop.querySelectorAll(".dd-opt:not(:disabled)")];
    const idx = items.indexOf(document.activeElement);
    if (e.key === "Escape") { e.preventDefault(); _ddClose(); btn.focus(); }
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      items[(idx + step + items.length) % items.length]?.focus();
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (document.activeElement?.classList.contains("dd-opt")) document.activeElement.click();
    }
  });
  _ddCloser = (e) => {
    if (!pop.contains(e.target) && e.target !== btn && !btn.contains(e.target)) _ddClose();
  };
  document.addEventListener("pointerdown", _ddCloser, true);
  const on = pop.querySelector(".dd-opt.is-on");
  (on || pop.querySelector(".dd-opt"))?.focus();
  on?.scrollIntoView({ block: "center" });
}

function ddify(sel) {
  if (!(sel instanceof HTMLSelectElement)) return;
  if (sel.multiple || Number(sel.size) > 1) return;
  if (sel.dataset.dd) return;
  sel.dataset.dd = "1";
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "dd-btn";
  btn.setAttribute("aria-haspopup", "listbox");
  btn.innerHTML = '<span class="dd-cur"></span><svg class="dd-chev" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';
  sel.parentNode.insertBefore(btn, sel.nextSibling);
  sel.classList.add("dd-native");
  const sync = () => {
    const o = sel.selectedOptions && sel.selectedOptions[0];
    btn.querySelector(".dd-cur").textContent = o ? o.textContent.trim() : "—";
    btn.disabled = sel.disabled;
    if (!btn.hasAttribute("aria-label")) btn.setAttribute("aria-label", sel.getAttribute("aria-label") || "选择");
  };
  sel.addEventListener("change", sync);
  new MutationObserver(sync).observe(sel, {
    childList: true, subtree: true, characterData: true,
    attributes: true, attributeFilter: ["disabled"],
  });
  btn.addEventListener("click", () => (_ddIsOpen() ? _ddClose() : ddOpen(sel, btn)));
  btn.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      ddOpen(sel, btn);
    }
  });
  sync();
}

function ddifyAll(root = document) {
  if (root instanceof HTMLSelectElement) ddify(root);
  if (root.querySelectorAll) root.querySelectorAll("select").forEach(ddify);
}

function initDropdowns() {
  if (_ddObs) return;
  ddifyAll(document);
  _ddObs = new MutationObserver(() => ddifyAll(document));
  _ddObs.observe(document.body, { childList: true, subtree: true });
}

/* --------------------------------------------------------------- nav */

/** 移动端收进「更多」抽屉的页面（保持底部导航 4 主项 + 更多） */
const MOBILE_MORE = new Set(["teams", "blueprints", "net", "nr", "wsprobe"]);

function positionRail() {
  const nav = $(".rail nav");
  const active = $('.rail-btn[aria-current="page"]');
  const ind = $(".rail-active");
  if (!nav || !ind) return;
  if (!active) { ind.style.opacity = "0"; return; }
  ind.style.opacity = "1";
  const nr = nav.getBoundingClientRect();
  const ar = active.getBoundingClientRect();
  if (window.matchMedia("(max-width: 600px)").matches) {
    ind.style.setProperty("--rail-x", `${ar.left - nr.left}px`);
    ind.style.width = `${ar.width}px`;
  } else {
    ind.style.setProperty("--rail-y", `${ar.top - nr.top}px`);
    ind.style.width = "";
  }
}

function showPage(name) {
  const apply = () => applyPage(name);
  // 移动端不用 view transition：Chromium 对 fixed + backdrop-filter 底栏有合成闪烁（菜单短暂消失）
  const mobile = window.matchMedia("(max-width:600px)").matches;
  if (!mobile && document.startViewTransition && !reduceMotion()) {
    try {
      const vt = document.startViewTransition(apply);
      // 快速连切时浏览器会跳过前一个转场，其 promise 以 AbortError 拒绝——吞掉，避免控制台噪声
      if (vt.ready) vt.ready.catch(() => {});
      if (vt.finished) vt.finished.catch(() => {});
      if (vt.updateCallbackDone) vt.updateCallbackDone.catch(() => {});
    } catch (e) { apply(); }
  } else apply();
}

const PAGE_PLUGIN = { nr: "nekorouter", wsprobe: "wsprobe" };

function applyPage(name) {
  const bootHash = location.hash; // replaceState 前捕获，深链 #providers&new 才生效
  if (name === "apis") name = "providers"; // 旧深链兼容
  const pid = PAGE_PLUGIN[name];
  if (pid && state.plugins && state.plugins[pid] === false) {
    toast(`插件 ${pid} 未启用，已返回总览`, "warn");
    name = "overview";
  }
  state.nav = name;
  $$(".page").forEach((page) => {
    if (page.id === `page-${name}`) page.dataset.active = "1";
    else delete page.dataset.active;
  });
  const railKey = name === "providers" || name === "keys" ? "models"
    : name === "metrics" || name === "analysis" || name === "investigate" ? "sessions" : name;
  $$(".rail-btn[data-nav]").forEach((btn) => {
    if (btn.dataset.nav === railKey) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });
  const moreBtn = $(".rail-more");
  const isMobile = window.matchMedia("(max-width:600px)").matches;
  const dual = isMobile && MOBILE_MORE.has(railKey);
  if (moreBtn) {
    moreBtn.classList.toggle("is-dual", dual);
    const cur = moreBtn.querySelector(".more-cur");
    const dualWrap = moreBtn.querySelector(".more-dual");
    if (dual) {
      const srcBtn = $$('.rail-btn[data-nav]').find((b) => b.dataset.nav === railKey);
      if (cur) cur.innerHTML = srcBtn?.querySelector("svg")?.outerHTML || "";
      if (dualWrap) dualWrap.hidden = false;
      moreBtn.setAttribute("aria-label", `更多 · ${TITLES[railKey]?.[0] || railKey}`);
      $$('.rail-btn[data-nav]').forEach((b) => b.removeAttribute("aria-current"));
      moreBtn.setAttribute("aria-current", "page");
    } else {
      if (cur) cur.innerHTML = "";
      if (dualWrap) dualWrap.hidden = true;
      moreBtn.removeAttribute("aria-current");
      moreBtn.setAttribute("aria-label", "更多导航");
    }
  }
  const tabs = $("#models-tabs");
  if (tabs) tabs.hidden = !(name === "models" || name === "providers" || name === "keys");
  const SESS_PAGES = ["sessions", "metrics", "analysis", "investigate"];
  const sessTabs = $("#sess-tabs");
  if (sessTabs) {
    const inGroup = SESS_PAGES.includes(name);
    sessTabs.hidden = !inGroup;
    $$(".mtab[data-stab]").forEach((tab) => {
      const on = inGroup && tab.dataset.stab === name;
      tab.classList.toggle("is-on", on);
      tab.setAttribute("aria-selected", on ? "true" : "false");
    });
  }
  $$(".mtab[data-mtab]").forEach((tab) => {
    const cur = name === "providers" ? "providers" : name === "keys" ? "keys" : "models";
    const on = tab.dataset.mtab === cur;
    const tabOn = on && (name === "models" || name === "providers" || name === "keys");
    tab.classList.toggle("is-on", tabOn);
    tab.setAttribute("aria-selected", tabOn ? "true" : "false");
  });
  syncModelsTabs();
  positionMtabInd();
  const [title, sub] = TITLES[name] || TITLES.overview;
  $("#page-title").textContent = title;
  $("#page-sub").textContent = sub;
  if (location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
  positionRail();
  if (name === "blueprints") {
    refreshBlueprints();
    import("./pages/settings.js")
      .then((m) => {
        const cur = document.querySelector(".set-item.is-on")?.dataset.set || "rules";
        if (cur === "system") m.refreshSettings();
        else if (cur === "apply") m.refreshApply();
      })
      .catch(() => {});
  }
  if (name === "analysis") {
    import("./pages/analysis.js").then((m) => m.refreshAnalysis()).catch(() => {});
  }
  if (name === "metrics") {
    const chart = $("#chart");
    if (chart) delete chart.dataset.drawn;
    refreshMetrics();
    refreshLogs();
  }
  if (name === "models") {
    renderModels();
    refreshProviders();
  }
  if (name === "net") refreshNet();
  if (name === "wsprobe") import("./pages/wsprobe.js").then((m) => m.refreshWsprobe()).catch(() => {});
  if (name === "nr") import("./pages/nr.js").then((m) => m.refreshNr()).catch(() => {});
  if (name === "components") import("./pages/components.js").then((m) => m.refreshComponents()).catch(() => {});
  if (name === "teams") refreshTeams();
  if (name === "sessions") refreshNotifications();
  if (name === "keys") {
    import("./pages/providers.js").then((m) => m.refreshKeys());
  }
  if (name === "providers") {
    refreshRegistry();
    // 深链 #providers&new = 打开「添加提供者模型」模态（取证/直达）
    if (bootHash.endsWith("&new")) setTimeout(() => openRegModal("add", "", false), 350);
  }
  if (name === "investigate") {
    import("./pages/investigate.js").then((m) => m.refreshInvestigate()).catch(() => {});
  }
  syncModelsTabs();
  positionMtabInd();
}

/* ------------------------------------------- 模型 / 提供者切换器滚动联动 */

const MTAB_STICKY_AT = 12;
const mtabsCompact = window.matchMedia("(max-width: 600px)");

function positionMtabInd() {
  $$(".mtabs, .mtabs-top").forEach((box) => {
    if (box.hidden || box.offsetParent === null) return; // 不可见时不定位（避免 0 位偏移）
    const hl = box.querySelector(".mtab-hl");
    const on = box.querySelector(".mtab.is-on");
    if (!hl || !on) return;
    const first = !hl.offsetWidth; // 首次显示：直接落位，不播放滑动
    if (first) hl.style.transition = "none";
    hl.style.left = `${on.offsetLeft}px`;
    hl.style.width = `${on.offsetWidth}px`;
    if (first) requestAnimationFrame(() => { hl.style.transition = ""; });
  });
}

/* 通用分段药丸（设置/分析等复用；与 mtabs 同一视觉与滑动动画） */
function positionSegHl(seg) {
  const hl = seg.querySelector(".seg-hl");
  const on = seg.querySelector("button.is-on");
  if (!hl || !on) return;
  const first = !hl.offsetWidth;
  if (first) hl.style.transition = "none";
  hl.style.left = `${on.offsetLeft}px`;
  hl.style.width = `${on.offsetWidth}px`;
  if (first) requestAnimationFrame(() => { hl.style.transition = ""; });
}

function syncSeg(seg, val) {
  if (!seg) return;
  seg.querySelectorAll("button[data-val]").forEach((b) => {
    const on = b.dataset.val === val;
    b.classList.toggle("is-on", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
  });
  positionSegHl(seg);
}

function wireSeg(seg, cb) {
  if (!seg) return;
  seg.addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-val]");
    if (!b) return;
    syncSeg(seg, b.dataset.val);
    cb?.(b.dataset.val);
  });
}

/* 导航显示模式：both（图标+文字）/ icon（仅图标）/ text（仅文字） */
const RAIL_MODE_CLASS = { icon: "rail-icon-only", text: "rail-text-only" };
const NAV_MODE_CLASS = { icon: "nav-icon-only", text: "nav-text-only" };

/* 主导航（rail）：仅影响左侧/底部按钮的图标与文字 */
function applyRailMode(mode) {
  const key = RAIL_MODE_CLASS[mode] ? mode : "both";
  document.body.classList.remove("rail-icon-only", "rail-text-only");
  if (RAIL_MODE_CLASS[key]) document.body.classList.add(RAIL_MODE_CLASS[key]);
  try { localStorage.setItem("olmr.railmode", key); } catch { /* ignore */ }
  requestAnimationFrame(() => positionMtabInd());
}

/* 子/药丸导航（.mtab）：仅影响页内胶囊标签，与 rail、logo 互不影响 */
function applyNavMode(mode) {
  const key = NAV_MODE_CLASS[mode] ? mode : "both";
  document.body.classList.remove("nav-icon-only", "nav-text-only");
  if (NAV_MODE_CLASS[key]) document.body.classList.add(NAV_MODE_CLASS[key]);
  try { localStorage.setItem("olmr.navmode", key); } catch { /* ignore */ }
  requestAnimationFrame(() => positionMtabInd());
}

/* Logo 位置：左（留在 rail）/ 上 / 右（移入顶栏） */
function applyBrandPos(pos) {
  const key = pos === "top" || pos === "right" ? pos : "left";
  const brand = document.querySelector(".brand");
  const topbar = document.querySelector(".topbar-inner");
  const rail = document.querySelector(".rail");
  if (!brand || !topbar || !rail) return;
  if (key === "left") {
    if (brand.parentElement !== rail) rail.insertBefore(brand, rail.firstChild);
    brand.classList.remove("brand-in-topbar");
    document.body.classList.remove("brand-right");
  } else {
    if (brand.parentElement !== topbar) topbar.insertBefore(brand, topbar.firstChild);
    brand.classList.add("brand-in-topbar");
    document.body.classList.toggle("brand-right", key === "right");
  }
  try { localStorage.setItem("olmr.brandpos", key); } catch { /* ignore */ }
  requestAnimationFrame(() => positionMtabInd());
}

const MTAB_GROUPS = [
  { tabs: "#models-tabs", top: "#models-tabs-top" },
  { tabs: "#sess-tabs", top: "#sess-tabs-top" },
];

/* 滚动时把页内子标签合并进标题栏（模型组 / 会话组共用同一模式） */
function syncModelsTabs() {
  const compact = mtabsCompact.matches;
  for (const g of MTAB_GROUPS) {
    const tabs = $(g.tabs);
    const top = $(g.top);
    if (!tabs || !top) continue;
    const onTabPage = !tabs.hidden;
    const stuck = onTabPage && !compact && window.scrollY > MTAB_STICKY_AT;
    tabs.classList.toggle("is-stuck", stuck);
    tabs.inert = stuck;
    top.hidden = !onTabPage;
    top.inert = !stuck;
    top.classList.toggle("is-visible", stuck);
    top.setAttribute("aria-hidden", stuck ? "false" : "true");
  }
}

window.addEventListener("scroll", syncModelsTabs, { passive: true });
window.addEventListener("resize", syncModelsTabs);

/* --------------------------------------------------------------- data loop */

function setLink(ok) {
  const pill = $("#link-pill");
  pill.className = `pill ${ok ? "ok" : "err"}`;
  $("#link-txt").textContent = ok ? "已连接" : "离线";
}

let _overviewSeq = 0;  // 在途保护：旧响应后到时丢弃，避免慢响应回写旧数据
async function refreshOverview() {
  const seq = ++_overviewSeq;
  try {
    const data = await jsonFetch("/api/ui/overview");
    if (seq !== _overviewSeq) return;  // 已有更新的请求发出，丢弃本次陈旧响应
    state.overview = data;
    if (data.metrics24h) state.metrics24h = { ...data.metrics24h, ts: Date.now() };
    setLink(true);
    renderGpu(data.gpu);
    renderStats(data);
    renderProbes(data);
    renderOnline(data);
    renderSessions(data);
    if (state.nav === "models") renderModels();
    if (!state.metrics) renderRecent(null);
    if (!state.metrics24h || Date.now() - state.metrics24h.ts > 60000) {
      jsonFetch("/api/ui/metrics?window=86400")
        .then((d) => {
          state.metrics24h = { ...d, ts: Date.now() };
          if (state.nav === "overview" && state.overview) renderStats(state.overview);
        })
        .catch(() => {});
    }
    if ((state.nav === "providers" || state.nav === "apis") && Date.now() - state.registryAt > 30000) refreshRegistry();
  } catch (err) {
    setLink(false);
  }
}

function metricsWindow() {
  const n = Number(localStorage.getItem("olmr.metricsWindow") || 900);
  return Number.isFinite(n) && n >= 30 ? n : 900;
}

let _metricsSeq = 0;
async function refreshMetrics() {
  const seq = ++_metricsSeq;
  try {
    const win = metricsWindow();
    const data = await jsonFetch(`/api/ui/metrics?window=${win}`);
    if (seq !== _metricsSeq) return; // 慢响应后到，丢弃避免覆盖新窗口数据
    state.metrics = data;
    renderRecent(data);
    if (state.nav === "metrics") {
      renderChart(data);
      renderBars(data);
      renderMetricStats(data);
    }
    if (state.nav === "overview") {
      renderStats(state.overview || { t1: { decision: {} }, probes: {} });
      renderOnline(state.overview || {});
    }
  } catch (err) {
    /* keep last known values */
  }
}

/* --------------------------------------------------------------- actions */

async function testOnline(name) {
  toast(`测试 ${name} …`);
  try {
    const r = await jsonFetch("/api/ui/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "probe-online", name }),
    });
    const s = r?.probe || r?.result || r || {};
    if (s.ok) toast(`✓ ${name} · ${s.status} · ${s.ms}ms`);
    else toast(`✗ ${name} · ${s.status || "—"} ${s.error || ""}`.trim(), "error");
    await refreshRegistry();
  } catch (err) {
    toast(`测试失败：${err.message}`, "error");
  }
}

async function act(action, name) {
  const key = name || action;
  if (state.busy.has(key)) return;
  state.busy.add(key);
  renderModels();
  try {
    const result = await jsonFetch("/api/ui/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, name }),
    });
    if (result.ok === false) toast(result.warning || "操作未完全生效", "error");
    else if (action === "clear-metrics") toast("指标已清空");
    else toast(`${action} · ${name || ""}`.trim());
    await refreshOverview();
    if (action === "clear-metrics") await refreshMetrics();
  } catch (err) {
    toast(`操作失败：${err.message}`, "error");
  } finally {
    state.busy.delete(key);
    renderModels();
  }
}

/** 插件启用状态（/api/ui/plugins）；禁用的插件页不显示。 */
async function refreshPluginState() {
  try {
    const d = await jsonFetch("/api/ui/plugins");
    state.plugins = {};
    for (const p of d.plugins || []) state.plugins[p.id] = Boolean(p.enabled);
  } catch {
    state.plugins = {};
  }
  document.body.classList.toggle("no-local", state.plugins.wsprobe === false);
}

export {
  ACCENT_STEPS, ACCENT_SWATCHES, MOBILE_MORE, PALETTES, PRESETS, RAMP_COUNTS, RAMP_KINDS, THEMES, accentRamp, TILE_DEFAULTS, TITLES, act, applyPage, applyTheme, applyThemeCfg, askConfirm, askText, clockLabel, closeOverlay, cycleTheme, ddifyAll, dialogDone, finishDialog, fmtCtx, fmtInt, focusables, initDropdowns, jsonFetch, loadTiles, metricsWindow, openOverlay, overlayStack, positionRail, prepareDialog, reduceMotion, refreshMetrics, refreshOverview, rel, resetThemeCfg, saveTiles, setLink, showPage, state, testOnline, themeCfg, toast, trapKeys, refreshPluginState };
export { $, $$, esc, pill, statTile, emptyRow, skeleton, probeToast, applyRailMode, applyNavMode, applyBrandPos, syncSeg, wireSeg, positionSegHl };
