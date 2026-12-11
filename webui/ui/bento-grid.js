/* T11 便当格（bento）：纯函数 + DOM 侧拖拽重排。
 *
 * 纯函数（无 DOM，可单测）：
 *   moveItem(order, from, to)  数组重排，越界 / 同索引安全（返回新数组，不改原数组）。
 *   readBentoOrder() / saveBentoOrder(ids)  localStorage `olmr.bento.order` 读写。
 *
 * DOM 侧：
 *   enableBentoDrag(host)  仅在 data-shell=bento 时把 host 变成 12 列便当网格，
 *   给每个直接子块挂 HTML5 DnD（dragstart/dragover/drop）+ 触屏上下移按钮，
 *   顺序持久化 localStorage；drop 后仅重排 DOM（appendChild 移位），不重建内容。
 */

const ORDER_KEY = "olmr.bento.order";

/** 数组重排：把 from 位的元素移到 to 位。越界 / 同索引 → 原样返回副本。 */
export function moveItem(order, from, to) {
  const src = Array.isArray(order) ? [...order] : [];
  const n = src.length;
  if (!n) return src;
  if (!Number.isInteger(from) || !Number.isInteger(to)) return src;
  if (from < 0 || from >= n || to < 0 || to >= n || from === to) return src;
  const out = src;
  const [moved] = out.splice(from, 1);
  out.splice(to, 0, moved);
  return out;
}

/** 读持久化顺序；非法 / 非数组 → null（调用方回退 DOM 现状）。 */
export function readBentoOrder() {
  try {
    const raw = localStorage.getItem(ORDER_KEY);
    if (!raw) return null;
    const arr = JSON.parse(raw);
    return Array.isArray(arr) && arr.every((x) => typeof x === "string") ? arr : null;
  } catch {
    return null;
  }
}

/** 持久化顺序（字符串 id 数组）。 */
export function saveBentoOrder(ids) {
  try {
    if (!Array.isArray(ids)) return;
    localStorage.setItem(ORDER_KEY, JSON.stringify(ids.filter((x) => typeof x === "string")));
  } catch {
    /* 隐私模式 / 配额：静默，不影响当次重排 */
  }
}

/** 块标识：优先 data-bento-id，回退 index 稳定占位。 */
function blockId(el, i) {
  return el?.dataset?.bentoId || `blk-${i}`;
}

/** 把保存的顺序映射到当前子块；只重排双方都认得的块，多余的按原相对次序补尾。 */
function applyOrder(host, order) {
  if (!host || !Array.isArray(order) || !order.length) return;
  const blocks = [...host.children].filter((el) => el.classList.contains("bento-card"));
  if (!blocks.length) return;
  const byId = new Map(blocks.map((el, i) => [blockId(el, i), el]));
  const seen = new Set();
  const next = [];
  for (const id of order) {
    const el = byId.get(id);
    if (el && !seen.has(id)) { next.push(el); seen.add(id); }
  }
  for (const el of blocks) {
    const id = blockId(el, blocks.indexOf(el));
    if (!seen.has(id)) next.push(el);
  }
  // 依序 appendChild（已存在节点 = 移到末尾），得到 next 顺序
  for (const el of next) host.appendChild(el);
}

const SPAN_DEFAULT = "bento-span-12";
const SPANS = ["bento-span-3", "bento-span-4", "bento-span-6", "bento-span-8", "bento-span-12"];

function setSpan(el, span) {
  el.classList.remove(...SPANS);
  el.classList.add(SPANS.includes(span) ? span : SPAN_DEFAULT);
}

/** 触屏 / 键盘可达：上下移按钮（≤600 由 CSS 显示）。 */
function moveBlock(host, el, delta) {
  const blocks = [...host.children].filter((n) => n.classList.contains("bento-card"));
  const from = blocks.indexOf(el);
  const to = from + delta;
  if (from < 0 || to < 0 || to >= blocks.length) return;
  const reordered = moveItem(blocks, from, to);
  for (const n of reordered) host.appendChild(n);
  saveBentoOrder(reordered.map((n, i) => blockId(n, i)));
}

/** 给单个块挂 DnD + 排序按钮。 */
function wireBlock(host, el) {
  if (el.dataset.bentoWired) return;
  el.dataset.bentoWired = "1";
  el.classList.add("bento-card");
  el.draggable = true; // HTML5 DnD 开关；≤600 由 CSS 关掉抓取态、按钮兜底
  if (!el.dataset.bentoId) el.dataset.bentoId = blockId(el, [...host.children].indexOf(el));

  // 排序按钮（触屏 / 键盘可达；桌面靠 DnD，按钮由 CSS 在 ≤600 才显示）
  const bar = document.createElement("div");
  bar.className = "bento-move";
  bar.setAttribute("role", "group");
  bar.setAttribute("aria-label", "调整卡片顺序");
  const up = document.createElement("button");
  up.type = "button";
  up.textContent = "↑";
  up.title = "上移";
  up.setAttribute("aria-label", "上移");
  const down = document.createElement("button");
  down.type = "button";
  down.textContent = "↓";
  down.title = "下移";
  down.setAttribute("aria-label", "下移");
  up.addEventListener("click", (e) => { e.stopPropagation(); moveBlock(host, el, -1); });
  down.addEventListener("click", (e) => { e.stopPropagation(); moveBlock(host, el, +1); });
  bar.append(up, down);
  el.appendChild(bar);

  // HTML5 DnD（触屏由 CSS 禁用 draggable 的抓取态，按钮兜底）
  el.addEventListener("dragstart", (e) => {
    if (document.documentElement.dataset.shell !== "bento") return;
    el.classList.add("bento-dragging");
    try { e.dataTransfer.setData("text/plain", el.dataset.bentoId); } catch { /* 无效 */ }
    e.dataTransfer.effectAllowed = "move";
  });
  el.addEventListener("dragend", () => el.classList.remove("bento-dragging"));
  el.addEventListener("dragover", (e) => {
    if (document.documentElement.dataset.shell !== "bento") return;
    const dragging = host.querySelector(".bento-dragging");
    if (!dragging || dragging === el) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    // 悬停即实时预览：把拖拽块挪到目标块前/后
    const rect = el.getBoundingClientRect();
    const after = (e.clientY - rect.top) > rect.height / 2;
    if (after) host.insertBefore(dragging, el.nextSibling);
    else host.insertBefore(dragging, el);
  });
  el.addEventListener("drop", (e) => {
    e.preventDefault();
    el.classList.remove("bento-dragging");
    const blocks = [...host.children].filter((n) => n.classList.contains("bento-card"));
    saveBentoOrder(blocks.map((n, i) => blockId(n, i)));
  });
}

/** 把 host（总览页 section）变成便当网格并挂拖拽。非 bento 壳 / 非 host 直接忽略。 */
export function enableBentoDrag(host) {
  if (!host || document.documentElement.dataset.shell !== "bento") return false;
  host.classList.add("bento-grid");
  const blocks = [...host.children].filter((el) => !el.classList.contains("section-title"));
  blocks.forEach((el, i) => {
    setSpan(el, "bento-span-12");
    el.dataset.bentoId = el.dataset.bentoId || `blk-${i}`;
    wireBlock(host, el);
  });
  // 磁贴按角色给跨度：探活/在线后端并排，其余通栏
  const byId = (id) => host.querySelector(`[data-bento-id="${id}"]`);
  if (byId("probes")) setSpan(byId("probes"), "bento-span-6");
  if (byId("online")) setSpan(byId("online"), "bento-span-6");
  const order = readBentoOrder();
  if (order) applyOrder(host, order);
  return true;
}
