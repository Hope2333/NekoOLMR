/* NekoOLMR WebUI · core.js — app.js 按 section 拆分；裸名互调，ES module 循环绑定安全。 */
import { $, $$, esc, pill, statTile, emptyRow, skeleton, probeToast, segHTML, overlayDismissed, fmtBytesDec, fmtBytesBin, fmtAge, fmtUptime, clampTipLeft, tipLeftFor } from "../ui.js";
import { refreshBlueprints } from "./pages/blueprints.js";
import { loadHistory, loadUsage, refreshLogs, renderBars, renderChart, renderMetricStats } from "./pages/metrics.js";
import { refreshProviders, renderModels } from "./pages/models.js";
import { refreshNet } from "./pages/net.js";
import { renderGpu, renderLadder, renderOnline, renderProbes, renderRecent, renderStats, renderTrendCard, renderTierHistory } from "./pages/overview.js";
import { renderLegacy, renderLegacyRecent } from "./pages/overview-legacy.js";
import { openRegModal, refreshRegistry } from "./pages/providers.js";
import { renderSessions, refreshNotifications } from "./pages/sessions.js";
import { refreshTeams } from "./pages/teams.js";
import { AUDIENCE_KEY, audienceGate, normalizeAudience, NOVICE_PAGES } from "./audience.js";
import { DESIGNS, DESIGN_DEFAULT, designById, designVars, resolveShell, shellVars, SHELLS } from "./designs.js";
import { escBlockMeta, isStaleMetrics, mergeBpSpec, shouldRestoreFocus, themeFromSearch, toggleGroupKey } from "./pure.js";
import { buildSkin, SKIN_IDS, SKIN_DEFAULT, skinById } from "./skins.js";
import { isZen, mountFocus, toggleZen } from "./focus.js";
import { mqMetricsQuery, mqRangeSecs, parseMqRange } from "./chart-data.js";
import { THEME_DEFAULT, DETAIL_DEFAULT, detailVars, ACCENT_STEPS, ACCENT_SWATCHES, PALETTES, PRESETS, RAMP_COUNTS, RAMP_KINDS, accentRamp, themeVars, _hx } from "./theme-math.js";
import { applyCanvasDock, bindCanvasDock, normalizeCanvasCfg } from "./canvas-dock.js";
import { createPalette, mountCommandPalette } from "./command-palette.js";
import { enableBentoDrag } from "./bento-grid.js";

/* canvas 停靠面板：注入 cfg 读取与持久化（需在全模块求值后调用，函数声明已提升） */
bindCanvasDock({
  getCfg: () => themeCfg().canvas,
  persist: (patch) => applyThemeCfg({ canvas: patch }, { persist: true }),
});

const TILE_DEFAULTS = ["calls", "cache", "sess", "p95", "probes"];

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
  media: ["生成", "图像 / 视频生成模型（Agnes · SenseNova · Gemini）"],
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
    // V3 磁贴集仅 5 个 KPI：过滤掉旧版残留键（gpu / tier / trend 等）
    const order = (Array.isArray(raw.order) && raw.order.length ? raw.order : [...TILE_DEFAULTS])
      .filter((k) => TILE_DEFAULTS.includes(k));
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
    if (shouldRestoreFocus(el, active, document.body)) prev?.focus?.();
  };
  if (reduceMotion()) { finish(); return; }
  el.dataset.closing = "1";
  setTimeout(finish, 140);
}

/** 弹层关闭接线：backdrop 点击 + 关闭键选择器一次做完；el 为空安全返回。 */
function wireOverlayDismiss(el, closeSel) {
  if (!el) return;
  el.addEventListener("click", (ev) => {
    if (overlayDismissed(ev.target, el, closeSel)) closeOverlay(el);
  });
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

/* 主显示名绑定：按最近一次 overview.models（model_card.name 已含 display_name→id 回退）查显示名。 */
function modelDisplayName(id) {
  const key = String(id ?? "");
  if (!key) return "";
  const list = state.overview && Array.isArray(state.overview.models) ? state.overview.models : [];
  const hit = list.find((m) => String(m.id) === key);
  return (hit && (hit.name || hit.display_name)) || key;
}

function clockLabel(ts) {
  const d = new Date(ts * 1000);
  return d.toTimeString().slice(0, 8);
}

async function jsonFetch(url, options) {
  const opts = options ? { ...options } : {};
  if (opts.body !== undefined && opts.body !== null) {
    const hdrs = opts.headers ? { ...opts.headers } : {};
    if (!Object.keys(hdrs).some((k) => k.toLowerCase() === "content-type")) {
      hdrs["Content-Type"] = "application/json";
    }
    opts.headers = hdrs;
  }
  const resp = await fetch(url, opts);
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


/* 预设主题（保留旧「纯黑 / 高对比 / 灰度」配色习惯） */
/* 多阶主题色：按当前主题的可用明度区间映射（亮色 60→25、暗色 88→55），保证每一阶都可见可用 */
const ACCENT_RAMP_L = {
  dark: [88, 55],
  light: [60, 25],
};
/* 填充色上的文字：原样若已达标（AA 4.5）则保留，否则在「偏色黑 / 偏色白」中取对比更高者 */
let _themeState = null;

function themeCfg() {
  if (_themeState) return { ..._themeState, dark: { ..._themeState.dark }, light: { ..._themeState.light }, canvas: { ..._themeState.canvas } };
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
    design: DESIGNS.some((d) => d.id === raw.design) ? raw.design : DESIGN_DEFAULT,
    skin: SKIN_IDS.includes(raw.skin) ? raw.skin : SKIN_DEFAULT,
    details: raw.details && typeof raw.details === "object" ? raw.details : {},
    canvas: normalizeCanvasCfg(raw.canvas),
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
  return themeVars(cfg, _effectiveTheme(cfg) !== "light");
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

/* 壳层专属 chrome（T9 terminal-dense / T10 palette）：statusline / keyhint / 搜索条 / 命令面板。
 * 一次注入按壳显隐（CSS [data-shell] 选择器控制），命令面板两壳共用一份实例。 */
let _shellChrome = null;

function _isTyping(el) {
  if (!el) return false;
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable;
}

function _commandList() {
  const nav = Object.keys(TITLES).map((id) => ({
    id: `nav:${id}`, label: TITLES[id][0], group: "页面",
    action: () => showPage(id),
  }));
  return [
    ...nav,
    { id: "action:theme", label: "切换主题", group: "动作", action: () => cycleTheme() },
    { id: "action:probe", label: "刷新探活", group: "动作", action: () => refreshOverview() },
  ];
}

function mountShellChrome() {
  if (_shellChrome) return _shellChrome;
  const main = document.querySelector(".main");
  if (!main) return null;

  const statusline = document.createElement("div");
  statusline.className = "statusline";
  statusline.id = "statusline";
  statusline.setAttribute("role", "status");
  statusline.innerHTML =
    `<span class="sl-brand">olmr</span><span class="sl-sep">~</span><span class="sl-port">8100</span>` +
    `<span class="sl-sep">·</span><span class="sl-models">45 models</span>` +
    `<span class="sl-sep">·</span><span class="sl-up">up 2h</span>`;

  const paletteBar = document.createElement("div");
  paletteBar.className = "palette-bar";
  paletteBar.innerHTML =
    `<div class="palette-search">` +
      `<svg class="palette-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/></svg>` +
      `<input class="palette-input" type="text" placeholder="搜索模型 / 页面 / 动作…" aria-label="搜索模型 / 页面 / 动作" autocomplete="off" spellcheck="false" />` +
    `</div>` +
    `<div class="palette-results" role="listbox" aria-label="搜索结果" hidden></div>`;

  const keyhint = document.createElement("div");
  keyhint.className = "keyhint";
  keyhint.innerHTML =
    `<span><kbd>⌘K</kbd> 命令</span><span><kbd>g</kbd> 跳转</span><span><kbd>?</kbd> 帮助</span>`;

  const inspector = document.createElement("aside");
  inspector.className = "inspector";
  inspector.id = "inspector";
  inspector.setAttribute("aria-label", "检查器");
  inspector.innerHTML =
    `<div class="insp-head">INSPECTOR</div>` +
    `<div class="insp-body">` +
      `<div class="insp-row"><span class="insp-k">页面</span><span class="insp-v" id="insp-page">—</span></div>` +
      `<div class="insp-row"><span class="insp-k">连接</span><span class="insp-v" id="insp-link">—</span></div>` +
      `<div class="insp-row"><span class="insp-k">GPU</span><span class="insp-v" id="insp-gpu">—</span></div>` +
    `</div>`;

  main.prepend(statusline);
  main.prepend(paletteBar);
  main.append(keyhint);
  main.append(inspector);

  const modal = mountCommandPalette({ commands: _commandList(), onRun: (c) => c.action?.() });

  const barInput = paletteBar.querySelector(".palette-input");
  const barResults = paletteBar.querySelector(".palette-results");
  const hideBar = () => { barResults.hidden = true; };
  const showBar = () => { barResults.hidden = false; barPal.render(); };
  const barPal = createPalette({
    input: barInput, results: barResults, list: _commandList(), grouped: true,
    onRun: (c) => { hideBar(); barInput.blur(); c.action?.(); },
    onEscape: () => { hideBar(); barInput.blur(); },
  });
  barInput.addEventListener("focus", () => { if (barInput.value.trim()) showBar(); });
  barInput.addEventListener("input", showBar);
  document.addEventListener("pointerdown", (e) => {
    if (!paletteBar.contains(e.target)) hideBar();
  });

  document.addEventListener("keydown", (e) => {
    const shell = document.documentElement.dataset.shell;
    const mod = e.metaKey || e.ctrlKey;
    if (mod && (e.key === "k" || e.key === "K")) {
      e.preventDefault();
      if (shell === "palette") { barInput.focus(); showBar(); }
      else modal.toggle();
      return;
    }
    if (shell === "palette" && e.key === "/" && !_isTyping(e.target)) {
      e.preventDefault();
      barInput.focus();
      showBar();
      return;
    }
    if (shell === "palette" && e.key === "Escape") { hideBar(); barInput.blur(); }
    if (shell === "focus") {
      if (mod && (e.key === "." || e.code === "Period")) {
        e.preventDefault();
        toggleZen();
        return;
      }
      if (e.key === "Escape" && isZen() && !_isTyping(e.target)) {
        e.preventDefault();
        toggleZen();
      }
    }
  });

  _shellChrome = { statusline, paletteBar, keyhint, inspector, modal, barInput, barPal };
  return _shellChrome;
}

/* 壳层切换枢纽：五槽拓扑 → CSS 变量 + data-shell。非法壳名回退 rail 并告警。 */
function applyShell(shell) {
  const { id, fallback } = resolveShell(shell);
  if (fallback) console.warn(`[shell] 未知壳名 ${JSON.stringify(shell)}，已回退 rail`);
  const root = document.documentElement;
  root.dataset.shell = id;
  const vars = shellVars(id);
  for (const [k, v] of Object.entries(vars)) root.style.setProperty(k, v);
  // 壳切换即同步两级导航：atlas 重建 TOC/面包屑，切走自动清理（renderAtlasToc 幂等清旧节点）
  renderAtlasToc(document.querySelector('.page[data-active="1"]'));
  // canvas 停靠状态跟随壳切换（非 canvas 时清掉专属类与内联样式）
  applyCanvasDock();
  // bento 便当格：仅总览页启用（函数内部校验 shell 与页签，非 bento 壳 / 其他页自动忽略）
  enableBentoDrag(document.getElementById("page-overview"));
  // 壳专属 chrome（statusline / keyhint / 搜索条 / 命令面板 / 检查器）一次注入、按壳显隐
  mountShellChrome();
  // focus 壳：极简 breadcrumb + 左上热区（仅 focus 壳注入，切壳自动不生效）
  mountFocus({ titles: TITLES });
  // 切出 focus 壳时清理专注态与专属节点（mountFocus 仅在 focus 壳注入，从不主动移除）
  if (id !== "focus") {
    document.body.classList.remove("focus-zen");
    document.querySelector(".focus-zone")?.remove();
    document.querySelector(".focus-crumb")?.remove();
  }

  // 检查器读数随壳切换/页面刷新（terminal-dense 才可见）
  const _inspPage = document.getElementById("insp-page");
  if (_inspPage) _inspPage.textContent = (TITLES[state.nav] || TITLES.overview)[0];
  const _inspLink = document.getElementById("insp-link");
  if (_inspLink) _inspLink.textContent = document.getElementById("link-txt")?.textContent || "—";
  const _inspGpu = document.getElementById("insp-gpu");
  if (_inspGpu) _inspGpu.textContent = document.getElementById("gpu-txt")?.textContent || "—";
  return id;
}

/* T15 皮肤三层节点（创建一次，aria-hidden）：fixed inset:0 z-index:0，位于内容之下。
 * data-skin 挂 <html> 承载纹理皮肤 id；'none' 时 CSS 隐藏三层。
 * 仅写 4 个 --skin-* 变量与 data-motion，不读任何颜色主题变量（图案用 currentColor 着色）。 */
function _ensureSkinNodes() {
  let box = document.getElementById("skin-layers");
  if (box) return box;
  box = document.createElement("div");
  box.id = "skin-layers";
  box.setAttribute("aria-hidden", "true");
  const mk = (cls) => {
    const el = document.createElement("div");
    el.className = cls;
    return el;
  };
  box.appendChild(mk("skin-layer"));
  box.appendChild(mk("skin-noise"));
  box.appendChild(mk("skin-motion"));
  document.body.prepend(box);
  return box;
}

function _applySkin(root, cfg) {
  const skin = skinById(cfg.skin);
  const vars = buildSkin(skin ? skin.cfg : { pattern: "none", material: "none" });
  for (const [k, v] of Object.entries(vars)) root.style.setProperty(k, v);
  root.dataset.skin = cfg.skin;
  const box = _ensureSkinNodes();
  const motion = box.querySelector(".skin-motion");
  if (motion) motion.dataset.motion = skin?.cfg?.motion || "none";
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
    design: p.design !== undefined ? p.design : base.design,
    skin: p.skin !== undefined ? p.skin : base.skin,
    details: { ...base.details, ...(p.details || {}) },
    canvas: normalizeCanvasCfg({ ...base.canvas, ...(p.canvas || {}) }),
    dark: { ...base.dark, ...(p.dark || {}) },
    light: { ...base.light, ...(p.light || {}) },
  };
  if (!DESIGNS.some((d) => d.id === cfg.design)) cfg.design = DESIGN_DEFAULT;
  if (!SKIN_IDS.includes(cfg.skin)) cfg.skin = SKIN_DEFAULT;
  /* 切换设计语言：带入该设计的强调色与底色，并退出特殊模式叠加 */
  if (p.design && p.design !== base.design) {
    const d = designById(cfg.design);
    cfg.dark.accent = d.accentDark; cfg.dark.baseAccent = d.accentDark;
    cfg.light.accent = d.accentLight; cfg.light.baseAccent = d.accentLight;
    if (cfg.bindBg) { cfg.dark.bg = d.bgDark; cfg.light.bg = d.bgLight; }
    cfg.pureBlack = false; cfg.eink = false;
  }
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
  const dsn = designById(cfg.design);
  /* 设计语言先铺底，主题细节后覆盖：用户在「主题细节」的显式选择（圆角/密度/字体等）
     必须赢过设计语言的同名 token，否则改了不生效 */
  Object.assign(vars, designVars(dsn));
  Object.assign(vars, detailVars({ ...(dsn.details || {}), ...(cfg.details || {}) }));
  for (const [k, v] of Object.entries(vars)) root.style.setProperty(k, v);
  root.dataset.design = dsn.id;
  const det = cfg.details || {};
  root.dataset.nav = det.nav || "inherit";
  applyShell(dsn.shell);
  _applySkin(root, cfg);
  root.dataset.card = dsn.card || "solid";
  root.dataset.head = dsn.head || "normal";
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

function applyDesign(id) {
  return applyThemeCfg({ design: id });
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

/* 切页入场顺序化：移除 .page-enter 强制回流再添加，让子元素阶梯动画重新触发。
 * 仅在无 view-transition 的回退路径（移动端 / 不支持 / reduce-motion）调用，
 * 桌面 view-transition 路径由 ::view-transition 负责整页过渡，避免快照空白闪烁。 */
function retriggerPageEnter() {
  const active = document.querySelector('.page[data-active="1"]');
  if (!active) return;
  active.classList.remove("page-enter");
  void active.offsetWidth; // 强制回流，确保移除→添加之间动画重新开始
  active.classList.add("page-enter");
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
    } catch (e) { apply(); retriggerPageEnter(); }
  } else {
    apply();
    retriggerPageEnter();
  }
}

const PAGE_PLUGIN = { nr: "nekorouter", wsprobe: "wsprobe" };

/* ------------------------------------------- atlas 壳：两级导航（内容地图 TOC + 面包屑） */

/** 幂等清掉旧 TOC / 面包屑节点（切走壳时也靠这步清理）。 */
function clearAtlasNav() {
  $$(".atlas-toc, .atlas-crumb").forEach((el) => el.remove());
}

/** 从页面标题/卡片头派生目录条目，给无 id 的目标补一个稳定 id。 */
function atlasSections(pageEl) {
  const targets = pageEl ? [...pageEl.querySelectorAll("h2, .card-head h3, .section-title h2")] : [];
  return targets.map((el, i) => {
    if (!el.id) el.id = `atlas-sec-${i}`;
    return { id: el.id, text: (el.textContent || "").trim() || `区块 ${i + 1}`, el };
  });
}

function scrollAtlasTo(id) {
  const el = document.getElementById(id);
  if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
}

/** atlas 壳的两级导航：内容地图（TOC）+ 面包屑。仅在 atlas 壳注入，切走即清。
 * 壳名取 SHELLS 里的中文名「目录」——面包屑面向用户，与导航按钮文案一致。 */
function renderAtlasToc(pageEl) {
  clearAtlasNav();
  if (document.documentElement.dataset.shell !== "atlas") return; // 非 atlas：旧节点已清，直接返回
  const sections = atlasSections(pageEl);
  const shellName = SHELLS.find((s) => s.id === "atlas")?.name || "atlas";
  const pageName = (TITLES[state.nav] || TITLES.overview)[0];

  // 面包屑：壳名 · 页名 · 首个区块名（每个条目可点回对应层级）
  const crumb = document.createElement("nav");
  crumb.className = "atlas-crumb";
  crumb.setAttribute("aria-label", "面包屑");
  const mk = (label, targetId) => {
    const a = document.createElement(targetId ? "a" : "span");
    a.textContent = label;
    a.className = "atlas-crumb-item";
    if (targetId) {
      a.href = `#${targetId}`;
      a.addEventListener("click", (e) => { e.preventDefault(); scrollAtlasTo(targetId); });
    }
    return a;
  };
  crumb.append(mk(shellName));
  crumb.append(mk(pageName));
  if (sections[0]) crumb.append(mk(sections[0].text, sections[0].id));
  pageEl?.prepend(crumb);

  // 内容地图：可折叠目录（手机端折叠为顶栏下拉，靠 <details> 原生行为）
  const toc = document.createElement("nav");
  toc.className = "atlas-toc";
  toc.setAttribute("aria-label", "内容地图");
  const det = document.createElement("details");
  const sum = document.createElement("summary");
  sum.textContent = "目录";
  det.append(sum);
  const list = document.createElement("ul");
  sections.forEach((s) => {
    const li = document.createElement("li");
    const a = document.createElement("a");
    a.href = `#${s.id}`;
    a.textContent = s.text;
    a.addEventListener("click", (e) => { e.preventDefault(); scrollAtlasTo(s.id); det.open = false; });
    li.append(a);
    list.append(li);
  });
  det.append(list);
  toc.append(det);
  crumb.after(toc);
}

/* 交互模式（专家/新手）——T16。设置 dataset + 持久化；新手落在隐藏页则回总览。
 * 纯逻辑在 audience.js（NOVICE_PAGES / isNovicePage / audienceGate），此处只做 DOM 副作用。 */
function applyAudience(mode, curPage) {
  const m = normalizeAudience(mode);
  document.body.dataset.audience = m;
  try { localStorage.setItem(AUDIENCE_KEY, m); } catch {}
  const page = curPage ?? state.nav ?? "overview";
  const target = audienceGate(m, page);
  if (target !== page) showPage(target);
  return target;
}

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
    else {
      delete page.dataset.active;
      page.classList.remove("page-enter"); // 切走的页清掉入场类，回来时再按需重触发
    }
  });
  const railKey = name === "providers" || name === "keys" || name === "media" ? "models"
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
  if (tabs) tabs.hidden = !(name === "models" || name === "providers" || name === "keys" || name === "media");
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
    const cur = name === "providers" ? "providers" : name === "keys" ? "keys" : name === "media" ? "media" : "models";
    const on = tab.dataset.mtab === cur;
    const tabOn = on && (name === "models" || name === "providers" || name === "keys" || name === "media");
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
    const histChart = $("#hist-chart");
    if (histChart) delete histChart.dataset.drawn;
    refreshMetrics();
    refreshLogs();
    loadHistory();
    loadUsage();
  }
  if (name === "models") {
    renderModels();
    refreshProviders();
  }
  if (name === "media") import("./pages/media.js").then((m) => m.refreshMedia()).catch(() => {});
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
  renderAtlasToc(document.querySelector('.page[data-active="1"]'));
  positionAllSegs();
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
/* 兜底：容器缺 .seg-hl 时自动注入高亮层（首个子节点），避免激活按钮落透明底低对比 */
function ensureSegHl(seg) {
  if (!seg) return null;
  let hl = seg.querySelector(":scope > .seg-hl");
  if (!hl) {
    hl = document.createElement("span");
    hl.className = "seg-hl";
    hl.setAttribute("aria-hidden", "true");
    seg.insertBefore(hl, seg.firstChild);
  }
  return hl;
}
function positionSegHl(seg) {
  if (!seg) return;
  const hl = ensureSegHl(seg);
  const on = seg.querySelector("button.is-on");
  if (!hl || !on) return;
  const first = !hl.offsetWidth;
  if (first) hl.style.transition = "none";
  hl.style.left = `${on.offsetLeft}px`;
  hl.style.width = `${on.offsetWidth}px`;
  if (first) requestAnimationFrame(() => { hl.style.transition = ""; });
}

/* 重定位所有可见药丸组（resize / 字体加载 / 页面切换后调用） */
function positionAllSegs() {
  $$(".seg").forEach((seg) => {
    if (seg.hidden || seg.offsetParent === null) return;
    positionSegHl(seg);
  });
  positionMtabInd();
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
  ensureSegHl(seg);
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
/* 药丸高亮层重定位：视口变化 + 字体就绪（字宽变化会让高亮错位） */
window.addEventListener("resize", positionAllSegs);
if (document.fonts && document.fonts.ready) {
  document.fonts.ready.then(() => positionAllSegs()).catch(() => {});
}

/* --------------------------------------------------------------- data loop */

function setLink(ok) {
  const pill = $("#link-pill");
  pill.className = `pill ${ok ? "ok" : "err"}`;
  $("#link-txt").textContent = ok ? "已连接" : "离线";
}

let _overviewSeq = 0;  // 在途保护：旧响应后到时丢弃，避免慢响应回写旧数据
/* 把当前 billing 口径写入隐藏锚点 #ui-billing（dataset），供 overview 磁贴按 symbol 展示。 */
function syncBillingEl() {
  const el = typeof document !== "undefined" ? document.getElementById("ui-billing") : null;
  if (!el) return;
  const b = (state.metrics24h && state.metrics24h.billing) || {};
  if (b.currency) el.dataset.currency = b.currency;
  if (b.symbol) el.dataset.symbol = b.symbol;
  else if (b.currency) delete el.dataset.symbol;
}

async function refreshOverview(render = true) {
  const seq = ++_overviewSeq;
  try {
    const data = await jsonFetch("/api/ui/overview");
    if (seq !== _overviewSeq) return;  // 已有更新的请求发出，丢弃本次陈旧响应
    state.overview = data;
    if (data.metrics24h) state.metrics24h = { ...data.metrics24h, ts: Date.now() };
    syncBillingEl();
    setLink(true);
    // 轮询门控：非 overview/sessions 页只更新 state.overview，不重渲隐藏的总览/会话页
    if (render) {
      renderOverviewStyle(data);
      renderSessions(data);
      if (!state.metrics) renderOverviewRecent(null);
    }
    if (state.nav === "models") renderModels();
    if (!state.metrics24h || Date.now() - state.metrics24h.ts > 60000) {
      jsonFetch("/api/ui/metrics?window=86400")
        .then((d) => {
          state.metrics24h = { ...d, ts: Date.now() };
          syncBillingEl();
          if (state.nav === "overview" && state.overview) {
            renderOverviewStyle(state.overview);
          }
        })
        .catch(() => {});
    }
    if ((state.nav === "providers" || state.nav === "apis") && Date.now() - state.registryAt > 30000) refreshRegistry();
    return true;
  } catch (err) {
    setLink(false);
    return false; // 轮询器据此进入指数退避
  }
}

function mqRange() {
  return parseMqRange(localStorage.getItem("olmr.mqRange") || "null");
}

function saveMqRange(range) {
  localStorage.setItem("olmr.mqRange", JSON.stringify(range));
}

/** 兼容旧调用：当前查询的整窗秒数（custom 取区间跨度）。 */
function metricsWindow() {
  const range = mqRange();
  const { since, until } = mqRangeSecs(range);
  return Math.max(30, Math.round(until - since));
}

let _metricsSeq = 0;
let _mqCustomFallback = false;
async function refreshMetrics() {
  const seq = ++_metricsSeq;
  try {
    const range = mqRange();
    let data = await jsonFetch(`/api/ui/metrics?${mqMetricsQuery(range)}`);
    if (range.mode === "custom") {
      // 后端未落地 since/until 时 window_seconds 不会等于区间跨度 → 退回整窗并提示一次
      const want = Math.round(mqRangeSecs(range).until - mqRangeSecs(range).since);
      const got = Number(data?.window_seconds || 0);
      if (!got || Math.abs(got - want) > Math.max(60, want * 0.05)) {
        data = await jsonFetch(`/api/ui/metrics?window=${want}`);
        if (!_mqCustomFallback) {
          _mqCustomFallback = true;
          toast("指标接口暂不支持自定义区间，已按整窗查询", "warn");
        }
      }
    }
    if (isStaleMetrics(seq, _metricsSeq)) return; // 慢响应后到，丢弃避免覆盖新窗口数据
    state.metrics = data;
    renderOverviewRecent(data);
    if (state.nav === "metrics") {
      renderChart(data);
      renderBars(data);
      renderMetricStats(data);
    }
    if (state.nav === "overview") {
      renderOverviewStyle(state.overview || { t1: { decision: {} }, probes: {} });
    }
    return true;
  } catch (err) {
    /* keep last known values */
    return false; // 轮询器据此进入指数退避
  }
}

/* --------------------------------------------------------- 总览样式（Prism / Prism+）

 * 两套版式共用同一份 /api/ui/overview + /api/ui/metrics 数据：Prism+ 走 V3 渲染
 * （#ov-plus 内的 #stats / #trend-card / #probe-card / #online-grid / #recent-body），
 * Prism 走旧版渲染（#ov-legacy 内的 ovl-* 前缀节点，见 pages/overview-legacy.js）。
 * 选择存 localStorage["olmr.ovStyle"]，默认 prism-plus；切换即时生效、无需刷新。 */
const OVSTYLE_KEY = "olmr.ovStyle";
function ovStyle() {
  return localStorage.getItem(OVSTYLE_KEY) === "prism" ? "prism" : "prism-plus";
}

function renderOverviewStyle(data) {
  if (!data) return;
  if (ovStyle() === "prism") {
    renderLegacy(data);
    return;
  }
  renderGpu(data.gpu);
  renderStats(data);
  renderTrendCard(data);
  renderProbes(data);
  renderOnline(data);
}

function renderOverviewRecent(metrics) {
  if (ovStyle() === "prism") renderLegacyRecent(metrics);
  else renderRecent(metrics);
}

function applyOverviewStyle(v) {
  const style = v === "prism" ? "prism" : "prism-plus";
  try { localStorage.setItem(OVSTYLE_KEY, style); } catch { /* ignore */ }
  const plus = document.getElementById("ov-plus");
  const leg = document.getElementById("ov-legacy");
  if (plus) plus.hidden = style === "prism";
  if (leg) leg.hidden = style !== "prism";
  if (state.overview) renderOverviewStyle(state.overview);
  if (state.metrics) renderOverviewRecent(state.metrics);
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

export { detailVars, DETAIL_DEFAULT,
  MOBILE_MORE, THEMES, TILE_DEFAULTS, TITLES, act, applyAudience, applyOverviewStyle, applyPage, applyShell, applyTheme, applyThemeCfg, askConfirm, askText, clockLabel, closeOverlay, cycleTheme, ddifyAll, dialogDone, finishDialog, fmtCtx, fmtInt, focusables, initDropdowns, jsonFetch, loadTiles, metricsWindow, modelDisplayName, mqRange, openOverlay, overlayStack, ovStyle, positionMtabInd, positionRail, prepareDialog, reduceMotion, refreshMetrics, refreshOverview, refreshPluginState, rel, renderAtlasToc, resetThemeCfg, saveMqRange, saveTiles, setLink, showPage, state, testOnline, themeCfg, toast, trapKeys, wireOverlayDismiss };
export { $, $$, esc, pill, statTile, emptyRow, skeleton, probeToast, applyRailMode, applyNavMode, applyBrandPos, syncSeg, wireSeg, positionSegHl, positionAllSegs, ensureSegHl, segHTML, overlayDismissed, fmtBytesDec, fmtBytesBin, fmtAge, fmtUptime, clampTipLeft, tipLeftFor };
export { NOVICE_PAGES, isNovicePage, audienceGate, normalizeAudience } from "./audience.js";
export { ACCENT_STEPS, ACCENT_SWATCHES, PALETTES, PRESETS, RAMP_COUNTS, RAMP_KINDS, accentRamp };
export { DESIGNS, applyDesign };
export { createPoller, nextDelay, POLL_MAX_MS } from "./poller.js";
export { ACTIVATION_KEYS, isActivationKey, wireActivation } from "./a11y.js";
export { escBlockMeta, isStaleMetrics, mergeBpSpec, shouldRestoreFocus, themeFromSearch, toggleGroupKey } from "./pure.js";
