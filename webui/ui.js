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
export function capsuleNote(text, id = "", extra = "") {
  return `<p class="capsule-note${extra ? " " + extra : ""}"${id ? ` id="${id}"` : ""}>${esc(text)}</p>`;
}

export function emptyRow(cols, text) {
  return `<tr><td colspan="${Number(cols) || 1}" class="empty">${esc(text)}</td></tr>`;
}

/** 骨架占位块（列表加载中）。skeleton(3, "card") → 3 个 .skeleton.card。 */
export function skeleton(lines = 3, mod = "") {
  const cls = mod ? `skeleton ${mod}` : "skeleton";
  return Array.from({ length: lines }, () => `<div class="${cls}"></div>`).join("");
}

/**
 * 探活结果统一文案：probeToast({ ok, total, failed }) → { message, level }。
 * failed 缺省时按 total - ok 推算；全成功 level="ok"，否则 level="error"。
 * 调用方自行 toast(result.message, result.level)，本文件不发请求、不持 toast。
 */
export function probeToast({ ok, total, failed } = {}) {
  const okN = Number(ok) || 0;
  const totalN = Number(total) || 0;
  const failedN = Number.isFinite(Number(failed)) ? Number(failed) : Math.max(0, totalN - okN);
  return totalN > 0 && failedN === 0
    ? { message: `批量探活 ${okN}/${totalN} 成功`, level: "ok" }
    : { message: `批量探活 ${okN}/${totalN} 成功，${failedN} 个探活失败`, level: "error" };
}

/** 平滑折线（monotone-ish 三次贝塞尔）：points=[[x,y],...] → SVG path d。 */
export function smoothPath(points) {
  if (!points || points.length < 2) return "";
  let d = `M ${points[0][0].toFixed(2)} ${points[0][1].toFixed(2)}`;
  for (let i = 0; i < points.length - 1; i += 1) {
    const p0 = points[Math.max(0, i - 1)];
    const p1 = points[i];
    const p2 = points[i + 1];
    const p3 = points[Math.min(points.length - 1, i + 2)];
    const c1x = p1[0] + (p2[0] - p0[0]) / 6;
    const c1y = p1[1] + (p2[1] - p0[1]) / 6;
    const c2x = p2[0] - (p3[0] - p1[0]) / 6;
    const c2y = p2[1] - (p3[1] - p1[1]) / 6;
    d += ` C ${c1x.toFixed(2)} ${c1y.toFixed(2)}, ${c2x.toFixed(2)} ${c2y.toFixed(2)}, ${p2[0].toFixed(2)} ${p2[1].toFixed(2)}`;
  }
  return d;
}

