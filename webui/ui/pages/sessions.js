/* NekoOLMR WebUI · pages/sessions.js — app.js 按 section 拆分；裸名互调，ES module 循环绑定安全。 */
import { $, $$, emptyRow, esc, rel, jsonFetch } from "../core.js";
/* --------------------------------------------------------------- sessions */

function renderSessions(overview) {
  const sessions = overview.sessions || [];
  $("#session-hint").textContent = sessions.length ? `${sessions.length} 条亲和` : "暂无亲和记录";
  $("#session-body").innerHTML = sessions.length
    ? sessions.map((row) => `
      <tr>
        <td class="mono">${esc(row.sid)}</td>
        <td class="mono">${esc(row.backend)}</td>
        <td class="mono">${rel(row.age_seconds)}</td>
      </tr>`).join("")
    : emptyRow(3, "暂无会话亲和");

  const blacklist = overview.blacklist || [];
  $("#blacklist-hint").textContent = blacklist.length ? `${blacklist.length} 条记录` : "无";
  $("#blacklist-body").innerHTML = blacklist.length
    ? blacklist.map((row) => `
      <tr>
        <td class="mono">${esc(row.model || "—")}</td>
        <td class="mono">${esc(row.backend)}</td>
        <td class="mono">${rel(row.age_seconds)}</td>
      </tr>`).join("")
    : emptyRow(3, "没有 404 学习记录");
}

// Task 8：通知中心——event→筛选类别映射
const NTF_GROUP = {
  budget_exhausted: "error", auth_fail: "error", upstream_error: "error", moderation: "error",
  retry_exhausted: "retry", hedge_win: "retry",
  cooldown: "limit", rate_exhausted: "limit",
};
let ntfFilter = "all";

function ntfGroup(kind) {
  return NTF_GROUP[kind] || "error";
}

function renderNotifications(items) {
  const host = $("#ntf-body");
  if (!host) return;
  const shown = (items || []).filter((n) => ntfFilter === "all" || ntfGroup(n.kind) === ntfFilter);
  $("#ntf-hint").textContent = `${(items || []).length} 条事件 · 未读 ${(items || []).filter((n) => !n.read).length}`;
  host.innerHTML = shown.length
    ? shown.map((n) => `
      <tr>
        <td><span class="pill ${n.severity === "error" ? "pill-err" : n.severity === "warn" ? "pill-warn" : ""}">${esc(n.severity)}</span></td>
        <td class="mono">${esc(n.kind)}</td>
        <td class="mono">${esc(n.provider || "—")}${n.model ? " / " + esc(n.model) : ""}</td>
        <td class="mono">${esc(n.message || "")}</td>
        <td class="mono">${esc(n.ts ? n.ts.slice(11, 19) : "")}</td>
      </tr>`).join("")
    : emptyRow(5, "该筛选下暂无事件");
}

async function refreshNotifications() {
  try {
    const data = await jsonFetch("/api/ui/notifications?limit=100");
    renderNotifications(data.items || []);
  } catch {
    const host = $("#ntf-body");
    if (host) host.innerHTML = emptyRow(5, "通知读取失败");
  }
}

function wireNotifications() {
  const box = $("#ntf-filters");
  if (!box) return;
  box.addEventListener("click", (ev) => {
    const chip = ev.target.closest("[data-ntf]");
    if (!chip) return;
    ntfFilter = chip.dataset.ntf;
    $$(".chip", box).forEach((c) => c.classList.toggle("is-on", c === chip));
    refreshNotifications();
  });
}

export { renderSessions, renderNotifications, refreshNotifications, wireNotifications };
