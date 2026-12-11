/* NekoOLMR WebUI · canvas-dock.js — canvas 壳的「真·可停靠悬浮面板」。
 *
 * 纯函数（无 DOM，可单测）：
 *   normalizeCanvasCfg / clampDock / isMobileViewport / dockClasses
 * DOM 副作用：
 *   applyCanvasDock() —— 由 core.js 的 applyShell 在 data-shell="canvas" 后调用。
 *   通过 bindCanvasDock() 注入 cfg 读取与持久化，避免与 core.js 形成静态循环依赖。
 */

export const CANVAS_DEFAULT = Object.freeze({
  dock: "float", size: 268, thick: 56, collapsed: false, x: null, y: null,
});

const DOCKS = ["float", "left", "right", "top", "bottom"];
const SIZE_MIN = 200;
const SIZE_MAX = 420;
const THICK_MIN = 44;
const THICK_MAX = 88;
const MOBILE_MAX = 600;
const DOCK_CLASSES = ["cd-dock", "cd-float", "cd-left", "cd-right", "cd-top", "cd-bottom", "cd-collapsed"];

function finiteNumber(v) {
  if (v === null || v === undefined || v === "" || typeof v === "boolean") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

function clamp(n, lo, hi) {
  return Math.min(hi, Math.max(lo, n));
}

/** 合并默认值 / 校验 dock 枚举 / clamp 尺寸 / collapsed 布尔化 / x,y 归一。 */
export function normalizeCanvasCfg(raw) {
  const r = raw && typeof raw === "object" ? raw : {};
  const size = finiteNumber(r.size);
  const thick = finiteNumber(r.thick);
  const x = finiteNumber(r.x);
  const y = finiteNumber(r.y);
  return {
    dock: DOCKS.includes(r.dock) ? r.dock : CANVAS_DEFAULT.dock,
    size: Math.round(clamp(size ?? CANVAS_DEFAULT.size, SIZE_MIN, SIZE_MAX)),
    thick: Math.round(clamp(thick ?? CANVAS_DEFAULT.thick, THICK_MIN, THICK_MAX)),
    collapsed: Boolean(r.collapsed),
    x: x === null ? null : Math.round(x),
    y: y === null ? null : Math.round(y),
  };
}

/** 浮岛坐标夹紧：把 size×size 的保守包络限制在 vw×vh 内。非浮岛贴边，无自由坐标。 */
export function clampDock(dock, x, y, size, thick, vw, vh) {
  if (dock !== "float") return { x: null, y: null };
  const w = Number.isFinite(Number(vw)) ? Math.max(0, Number(vw)) : 0;
  const h = Number.isFinite(Number(vh)) ? Math.max(0, Number(vh)) : 0;
  const s = Math.round(clamp(Number.isFinite(Number(size)) ? Number(size) : CANVAS_DEFAULT.size, SIZE_MIN, SIZE_MAX));
  const t = Math.round(clamp(Number.isFinite(Number(thick)) ? Number(thick) : CANVAS_DEFAULT.thick, THICK_MIN, THICK_MAX));
  const maxX = Math.max(0, w - s);
  const maxY = Math.max(0, h - s);
  const px = Number.isFinite(Number(x)) && x !== null ? Number(x) : 16;
  const py = Number.isFinite(Number(y)) && y !== null ? Number(y) : Math.max(0, h - s - 16);
  return { x: Math.round(clamp(px, 0, maxX)), y: Math.round(clamp(py, 0, maxY)) };
}

/** 手机视口判定：<=600 视为手机（与既有 CSS 断点一致）。 */
export function isMobileViewport(w) {
  const n = Number(w);
  return Number.isFinite(n) && n <= MOBILE_MAX;
}

/** dock 状态类名：["cd-dock","cd-left"] / ["cd-dock","cd-float"] (+ "cd-collapsed")。 */
export function dockClasses(cfg) {
  const c = normalizeCanvasCfg(cfg);
  const out = ["cd-dock", c.dock === "float" ? "cd-float" : `cd-${c.dock}`];
  if (c.collapsed) out.push("cd-collapsed");
  return out;
}

/* ---------------------------------------------------------------- DOM 侧 */

let _getCfg = null;
let _persist = null;
let _fab = null;
let _sheet = null;
let _drag = null;
let _wiredWindow = false;

/** core.js 注入：读取当前 canvas cfg + 持久化局部 patch。 */
export function bindCanvasDock(deps = {}) {
  _getCfg = typeof deps.getCfg === "function" ? deps.getCfg : null;
  _persist = typeof deps.persist === "function" ? deps.persist : null;
}

function readCfg() {
  const raw = _getCfg ? _getCfg() : null;
  return normalizeCanvasCfg(raw);
}

function persist(patch) {
  if (_persist) _persist(patch);
}

function clearDockState(rail) {
  rail.removeAttribute("data-cd-dock");
  rail.classList.remove(...DOCK_CLASSES);
  rail.style.removeProperty("--cd-size");
  rail.style.removeProperty("--cd-thick");
  rail.style.removeProperty("left");
  rail.style.removeProperty("top");
  rail.style.removeProperty("right");
  rail.style.removeProperty("bottom");
  rail.style.removeProperty("display");
  rail.querySelector(":scope > .cd-handle")?.remove();
  cleanupMobile();
}

function cleanupMobile() {
  if (_fab) { _fab.hidden = true; _fab.setAttribute("aria-expanded", "false"); }
  if (_sheet) _sheet.hidden = true;
}

function ensureHandle(rail) {
  let handle = rail.querySelector(":scope > .cd-handle");
  if (handle) return handle;
  handle = document.createElement("button");
  handle.type = "button";
  handle.className = "cd-handle";
  handle.setAttribute("aria-label", "展开画布工具栏");
  handle.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 12h16M4 6h16M4 18h16"/></svg>';
  handle.addEventListener("click", (ev) => {
    ev.stopPropagation();
    persist({ collapsed: false });
  });
  rail.append(handle);
  return handle;
}

function ensureFab() {
  if (typeof document === "undefined" || !document.body) return;
  if (!_fab) {
    _fab = document.createElement("button");
    _fab.type = "button";
    _fab.className = "cd-fab";
    _fab.setAttribute("aria-label", "打开导航面板");
    _fab.setAttribute("aria-expanded", "false");
    _fab.innerHTML = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16"/></svg>';
    document.body.append(_fab);
    _fab.addEventListener("click", () => {
      buildSheetGrid();
      _sheet.hidden = false;
      _fab.setAttribute("aria-expanded", "true");
    });
  }
  if (!_sheet) {
    _sheet = document.createElement("div");
    _sheet.className = "cd-sheet";
    _sheet.hidden = true;
    _sheet.innerHTML = '<div class="cd-sheet-panel" role="dialog" aria-modal="true" aria-label="导航">'
      + '<div class="cd-sheet-head"><span>导航</span><button type="button" class="cd-sheet-close" aria-label="关闭">'
      + '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>'
      + '</button></div><div class="cd-sheet-grid"></div></div>';
    document.body.append(_sheet);
    _sheet.addEventListener("click", (ev) => {
      if (ev.target === _sheet || ev.target.closest(".cd-sheet-close")) {
        _sheet.hidden = true;
        _fab?.setAttribute("aria-expanded", "false");
      }
    });
  }
}

function buildSheetGrid() {
  if (!_sheet) return;
  const grid = _sheet.querySelector(".cd-sheet-grid");
  if (!grid) return;
  grid.replaceChildren();
  for (const src of document.querySelectorAll('.rail .rail-btn[data-nav]')) {
    if (src.hidden) continue;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "cd-sheet-btn";
    const icon = src.querySelector("svg");
    if (icon) btn.append(icon.cloneNode(true));
    const label = document.createElement("span");
    label.textContent = src.querySelector("span")?.textContent?.trim() || src.dataset.nav;
    btn.append(label);
    btn.addEventListener("click", () => {
      src.click();
      _sheet.hidden = true;
      _fab?.setAttribute("aria-expanded", "false");
    });
    grid.append(btn);
  }
}

function ensureDrag(rail) {
  if (rail.dataset.cdDragBound === "1") return;
  rail.dataset.cdDragBound = "1";
  rail.addEventListener("pointerdown", (ev) => {
    if (document.documentElement.dataset.shell !== "canvas") return;
    if (ev.button !== 0 || ev.target.closest(".cd-handle")) return;
    const cfg = readCfg();
    if (cfg.dock !== "float" || cfg.collapsed || isMobileViewport(window.innerWidth)) return;
    const rect = rail.getBoundingClientRect();
    _drag = { id: ev.pointerId, sx: ev.clientX, sy: ev.clientY, bx: rect.left, by: rect.top, moved: false, cfg, last: null };
    try { rail.setPointerCapture?.(ev.pointerId); } catch { /* 合成事件无活动指针 */ }
  });
  rail.addEventListener("pointermove", (ev) => {
    if (!_drag || ev.pointerId !== _drag.id) return;
    const dx = ev.clientX - _drag.sx;
    const dy = ev.clientY - _drag.sy;
    if (!_drag.moved && Math.hypot(dx, dy) < 4) return;
    _drag.moved = true;
    rail.classList.add("cd-dragging");
    document.documentElement.classList.add("cd-drag-root");
    const pos = clampDock("float", _drag.bx + dx, _drag.by + dy, _drag.cfg.size, _drag.cfg.thick, window.innerWidth, window.innerHeight);
    rail.style.left = `${pos.x}px`;
    rail.style.top = `${pos.y}px`;
    rail.style.right = "auto";
    rail.style.bottom = "auto";
    _drag.last = pos;
    ev.preventDefault();
  });
  const endDrag = (ev) => {
    if (!_drag || ev.pointerId !== _drag.id) return;
    const d = _drag;
    _drag = null;
    rail.classList.remove("cd-dragging");
    document.documentElement.classList.remove("cd-drag-root");
    try { rail.releasePointerCapture?.(ev.pointerId); } catch { /* 同上 */ }
    if (d.moved) {
      rail.dataset.cdDraggedAt = String(Date.now());
      if (d.last) persist({ x: d.last.x, y: d.last.y });
    }
  };
  rail.addEventListener("pointerup", endDrag);
  rail.addEventListener("pointercancel", endDrag);
  /* 拖动结束后的合成 click 不得触发导航按钮 */
  rail.addEventListener("click", (ev) => {
    const at = Number(rail.dataset.cdDraggedAt || 0);
    if (at && Date.now() - at < 350) {
      ev.preventDefault();
      ev.stopPropagation();
    }
  }, true);
  if (!_wiredWindow) {
    _wiredWindow = true;
    window.addEventListener("resize", () => {
      if (document.documentElement.dataset.shell === "canvas") {
        requestAnimationFrame(() => applyCanvasDock());
      }
    });
  }
}

/** 读当前 canvas cfg，把 dock 状态落到 .rail；手机退化为 FAB + 全屏 sheet。 */
export function applyCanvasDock() {
  if (typeof document === "undefined") return;
  const rail = document.querySelector(".rail");
  if (!rail) return;
  const isCanvas = document.documentElement.dataset.shell === "canvas";
  if (!isCanvas) {
    clearDockState(rail);
    return;
  }
  const cfg = readCfg();
  const mobile = isMobileViewport(window.innerWidth);
  if (mobile) {
    clearDockState(rail);
    rail.style.display = "none";
    ensureFab();
    if (_fab) _fab.hidden = false;
    if (_sheet) _sheet.hidden = true;
    return;
  }
  cleanupMobile();
  rail.style.display = "";
  ensureDrag(rail);
  rail.classList.remove(...DOCK_CLASSES);
  rail.removeAttribute("data-cd-dock");
  rail.dataset.cdDock = cfg.dock;
  rail.classList.add(...dockClasses(cfg));
  rail.style.setProperty("--cd-size", `${cfg.size}px`);
  rail.style.setProperty("--cd-thick", `${cfg.thick}px`);
  if (cfg.dock === "float") {
    const pos = clampDock(cfg.dock, cfg.x, cfg.y, cfg.size, cfg.thick, window.innerWidth, window.innerHeight);
    rail.style.left = `${pos.x}px`;
    rail.style.top = `${pos.y}px`;
    rail.style.right = "auto";
    rail.style.bottom = "auto";
  } else {
    rail.style.removeProperty("left");
    rail.style.removeProperty("top");
    rail.style.removeProperty("right");
    rail.style.removeProperty("bottom");
  }
  ensureHandle(rail);
}
