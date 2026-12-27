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

/**
 * 分段切换器标记（自动带 seg-hl + data-val + aria-selected）。
 * segHTML({ id, cls, ariaLabel, role, options:[{val,label}], value }) → <div class="seg">…</div>
 */
export function segHTML({ id = "", cls = "", ariaLabel = "", role = "group", options = [], value = "" } = {}) {
  const buttons = options.map((o) => {
    const on = String(o.val) === String(value);
    return `<button type="button" data-val="${esc(o.val)}"${on ? ' class="is-on" aria-selected="true"' : ' aria-selected="false"'}>${esc(o.label)}</button>`;
  }).join("");
  return `<div class="seg${cls ? ` ${cls}` : ""}"${id ? ` id="${esc(id)}"` : ""} role="${role === "tablist" ? "tablist" : "group"}" aria-label="${esc(ariaLabel)}"><span class="seg-hl" aria-hidden="true"></span>${buttons}</div>`;
}

/** 弹层关闭判定：点击落在 backdrop（target === el）或关闭键（closest(closeSel)）上。 */
export function overlayDismissed(target, el, closeSel) {
  return target === el || (!!closeSel && !!target?.closest?.(closeSel));
}

const BYTE_UNITS = ["B", "KB", "MB", "GB", "TB", "PB"];

/** 十进制（1000 进制）容量，单位取到 PB；存储口径。 */
export function fmtBytesDec(n) {
  const v = Number(n);
  if (!Number.isFinite(v) || v <= 0) return "0 B";
  let i = 0;
  let x = v;
  while (x >= 1000 && i < BYTE_UNITS.length - 1) {
    x /= 1000;
    i += 1;
  }
  const dec = i === 0 ? 0 : x < 10 ? 2 : 1;
  return `${x.toFixed(dec)} ${BYTE_UNITS[i]}`;
}

/** 二进制（1024 进制）容量，单位 KiB/MiB/GiB；内存口径。 */
export function fmtBytesBin(n) {
  const v = Number(n) || 0;
  if (v >= 1073741824) return `${(v / 1073741824).toFixed(2)} GiB`;
  if (v >= 1048576) return `${(v / 1048576).toFixed(1)} MiB`;
  if (v >= 1024) return `${(v / 1024).toFixed(1)} KiB`;
  return `${v} B`;
}

/** unix 秒时间戳 → 距今「刚刚 / N 分钟前 / N 小时前 / N 天前」；空值给「—」。nowSec 可注入。 */
export function fmtAge(ts, nowSec) {
  const v = Number(ts);
  if (!Number.isFinite(v) || v <= 0) return "—";
  const now = Number.isFinite(Number(nowSec)) ? Number(nowSec) : Date.now() / 1000;
  const s = Math.max(0, Math.floor(now - v));
  if (s < 60) return "刚刚";
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`;
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`;
  return `${Math.floor(s / 86400)} 天前`;
}

/** 运行时长秒 → "3d 4h 5m" / "2h 5m" / "5m 3s" / "8s"。 */
export function fmtUptime(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d) return `${d}d ${h}h ${m}m`;
  if (h) return `${h}h ${m}m`;
  if (m) return `${m}m ${s % 60}s`;
  return `${s}s`;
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

/**
 * 悬浮信息条水平夹紧（图表 hover tooltip 共用；避开过左/过右出界）：
 * tip 需为 `position:absolute` + `transform: translate(-50%, …)` 的居中锚点写法。
 * 返回应写入 `tip.style.left` 的像素值：锚点尽量居中，但左右边缘不越出容器。
 * - tipWidth ≤ 0 / containerW ≤ 0（隐形或未布局）→ 原样返回锚点；
 * - tip 宽于容器 → 贴容器左缘（配合 CSS max-width 不横向溢出）。
 */
export function clampTipLeft(tipWidth, anchorPx, containerW) {
  const w = Number(tipWidth) || 0;
  const W = Number(containerW) || 0;
  const a = Number(anchorPx) || 0;
  if (w <= 0 || W <= 0) return a;
  const half = w / 2;
  const maxLeft = Math.max(half, W - half);
  return Math.min(Math.max(a, Math.min(half, maxLeft)), maxLeft);
}

/** 悬浮信息条夹紧的 DOM 便利包装：读 tip.offsetWidth，返回 left(px)。 */
export function tipLeftFor(tip, anchorPx, containerW) {
  return clampTipLeft(tip ? tip.offsetWidth : 0, anchorPx, containerW);
}

