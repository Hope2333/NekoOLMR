/* NekoOLMR WebUI · list-view.js — 列表组件（R14）：列表式（表格）与卡片式自适应。
 *
 * 规则：容器宽度不足以完整显示表格（< data-list-min）时首选卡片式；
 * 卡片式用 td[data-label]（从 thead 表头自动标注）在 CSS ::before 里显示字段名。
 * 纯函数 listViewMode / headerLabels 可单测；wireAutoList 挂 ResizeObserver + MutationObserver，
 * 表体任何重渲染（Models/Media 的 innerHTML 替换）都自动重新标注并切换。
 */

/** 宽度判定：容器宽 <= 0（隐藏页）或非法值 → table；小于表格最小宽 → cards。 */
export function listViewMode(containerW, minTableW) {
  const w = Number(containerW) || 0;
  const min = Number(minTableW) || 0;
  if (w <= 0 || min <= 0) return "table";
  return w < min ? "cards" : "table";
}

/** 从 tbody 行里取它的前 N 列表头文字（剔除排序指示符与复选框）。 */
export function headerLabels(table) {
  if (!table) return [];
  const ths = [...table.querySelectorAll("thead th")];
  return ths.map((th) => {
    const clone = th.cloneNode(true);
    clone.querySelectorAll(".sort-ind, input[type=checkbox]").forEach((el) => el.remove());
    return (clone.textContent || "").replace(/\s+/g, " ").trim();
  });
}

/** 给 tbody 每格标注 data-label；跳过空态/骨架行（colspan）、勾选列与空表头。 */
export function labelTable(table) {
  if (!table) return 0;
  const labels = headerLabels(table);
  let n = 0;
  for (const tr of table.querySelectorAll("tbody tr")) {
    const tds = [...tr.querySelectorAll(":scope > td")];
    if (!tds.length || (tds.length === 1 && tds[0].colSpan > 1)) continue;
    tds.forEach((td, i) => {
      const label = labels[i] || "";
      if (td.classList.contains("chk") || !label) {
        delete td.dataset.label;
        return;
      }
      if (td.dataset.label !== label) td.dataset.label = label;
      n++;
    });
  }
  return n;
}

/** 对单个 [data-list-auto] 包装器做一次「标注 + 判宽 + 切类」。 */
export function applyListView(wrapper, minTableW) {
  if (!wrapper) return "table";
  const table = wrapper.querySelector("table");
  if (table) labelTable(table);
  const min = Number(minTableW || wrapper.dataset.listMin) || 960;
  const mode = listViewMode(wrapper.clientWidth || 0, min);
  wrapper.classList.toggle("is-cards", mode === "cards");
  return mode;
}

/** 挂载全部 [data-list-auto]：ResizeObserver（宽度） + MutationObserver（表体重渲染）。 */
export function wireAutoList(root) {
  const scope = root || (typeof document !== "undefined" ? document : null);
  if (!scope) return 0;
  const wrappers = [...scope.querySelectorAll("[data-list-auto]")];
  for (const wrapper of wrappers) {
    if (wrapper.__autoList) {
      applyListView(wrapper);
      continue;
    }
    wrapper.__autoList = true;
    const apply = () => applyListView(wrapper);
    const tbody = wrapper.querySelector("table tbody");
    if (tbody && typeof MutationObserver !== "undefined") {
      new MutationObserver(apply).observe(tbody, { childList: true, subtree: true });
    }
    if (typeof ResizeObserver !== "undefined") {
      new ResizeObserver(apply).observe(wrapper);
    } else if (typeof window !== "undefined") {
      window.addEventListener("resize", apply);
    }
    apply();
  }
  return wrappers.length;
}
