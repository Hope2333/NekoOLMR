/* NekoOLMR 共享小件（公共元素函数化）
 *
 * 约定：只放**跨页面复用**的纯函数，不持有状态、不发请求。
 * app.js 保持 UI 状态与数据流，本文件只负责把参数变成标记片段。
 */

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

export const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (ch) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
  ));

/** 语义徽标：pill("限流", "warn") → <span class="pill warn">限流</span> */
export function pill(text, cls = "") {
  return `<span class="pill${cls ? ` ${cls}` : ""}">${esc(text)}</span>`;
}

/** 统计磁贴（总览/指标页共用）。 */
export function statTile({ label, value, unit = "", foot = "" }) {
  return `<div class="stat">
      <div class="label">${esc(label)}</div>
      <div class="value">${esc(value)}<small>${esc(unit)}</small></div>
      <div class="foot">${esc(foot)}</div>
    </div>`;
}

/** 表格空态占一行：emptyRow(5, "暂无调用") */
export function emptyRow(cols, text) {
  return `<tr><td colspan="${Number(cols) || 1}" class="empty">${esc(text)}</td></tr>`;
}

/** 骨架占位块（列表加载中）。 */
export function skeleton(lines = 3) {
  return Array.from({ length: lines }, () => '<div class="skeleton"></div>').join("");
}
