/* NekoOLMR WebUI · pages/sessions.js — app.js 按 section 拆分；裸名互调，ES module 循环绑定安全。 */
import { $, emptyRow, esc, rel } from "../core.js";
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

export { renderSessions };
