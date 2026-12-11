/* focus 壳：专注模式（T14）。纯函数 toggleZen 可测；DOM 注入集中在 mountFocus，
 * 仅 data-shell=focus 时由 core.js 调用，切壳即清理。 */

const FOCUS_CLASS = "focus-zen";

/** 纯函数：切换 body 的 focus-zen 类。入参可以是元素或 classList，便于测试。 */
export function toggleZen(target = typeof document !== "undefined" ? document.body : null) {
  const list = target && typeof target.toggle === "function" ? target : target?.classList;
  if (!list) return false;
  const on = !list.contains(FOCUS_CLASS);
  list.toggle(FOCUS_CLASS, on);
  return on;
}

/** 专注模式当前是否开启。 */
export function isZen(target = typeof document !== "undefined" ? document.body : null) {
  return !!target?.classList?.contains(FOCUS_CLASS);
}

/** focus 壳挂载：极简 breadcrumb（当前页 + 计数）+ 左上 24px 热区（zen 时唤出 nav）。 */
export function mountFocus({ titles, onZen } = {}) {
  const shell = document.documentElement.dataset.shell;
  if (shell !== "focus") return null;
  const main = document.querySelector(".main");
  if (!main) return null;

  const active = document.querySelector(".page[data-active]");
  const id = active?.id?.replace(/^page-/, "") || "overview";
  const title = titles?.[id]?.[0] || document.getElementById("page-title")?.textContent || "总览";
  const cards = active ? active.querySelectorAll(".card, .stats > *, .stat-card, .panel").length : 0;

  let crumb = main.querySelector(".focus-crumb");
  if (!crumb) {
    crumb = document.createElement("div");
    crumb.className = "focus-crumb";
    const topbarInner = main.querySelector(".topbar-inner");
    (topbarInner || main.querySelector(".topbar") || main).prepend(crumb);
  }
  crumb.innerHTML = "";
  const strong = document.createElement("strong");
  strong.textContent = title;
  const count = document.createElement("span");
  count.textContent = cards > 0 ? ` · ${cards}` : "";
  crumb.append(strong, count);

  let zone = document.querySelector(".focus-zone");
  if (!zone) {
    zone = document.createElement("button");
    zone.type = "button";
    zone.className = "focus-zone";
    zone.setAttribute("aria-label", "退出专注模式");
    zone.addEventListener("click", () => {
      if (document.body.classList.contains(FOCUS_CLASS)) {
        toggleZen();
        onZen?.(false);
      }
    });
    document.body.appendChild(zone);
  }

  return { crumb, zone };
}
