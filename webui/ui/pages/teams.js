/* NekoOLMR WebUI · pages/teams.js — app.js 按 section 拆分；裸名互调，ES module 循环绑定安全。 */
import { $, act, esc, fmtCtx, jsonFetch, pill, skeleton } from "../core.js";
/* --------------------------------------------------------------- teams */

async function refreshTeams() {
  const grid = $("#teams-grid");
  if (!grid) return;
  if (!grid.children.length) grid.innerHTML = skeleton(3, "card");
  let data;
  try {
    data = await jsonFetch("/api/ui/teams");
  } catch (err) {
    grid.innerHTML = `<div class="stat"><span class="label">团组</span><span class="value">加载失败</span><span class="foot">${esc(err.message)}</span></div>`;
    return;
  }
  const teams = Object.values(data.teams || {}).sort((a, b) => {
    const ag = a.kind === "gp" ? 1 : 0, bg = b.kind === "gp" ? 1 : 0;
    return ag - bg || String(a.id).localeCompare(String(b.id));
  });
  if (!teams.length) {
    grid.innerHTML = `<div class="stat"><span class="label">团组</span><span class="value">暂无</span><span class="foot">用上方 GP 编组提议创建</span></div>`;
    return;
  }
  grid.innerHTML = teams.map(teamCard).join("");
}

const CTX_PRESETS = [
  { label: "短对话", range: [8192, 32768], hint: "单轮/短上下文任务" },
  { label: "长文", range: [32768, 262144], hint: "长文档、代码库问答" },
  { label: "超长", range: [262144, 1048576], hint: "整库/长会话" },
  { label: "不限", range: [0, 0], hint: "不设区间" },
];

const SRC_TEAM = { team: "团组", provider: "提供者", global: "全局", default: "内置默认" };

function teamCard(t) {
  const members = (t.members || [])
    .map((m) => (typeof m === "string" ? m : (m.ref || "")))
    .map((r) => r.split(":").pop()).filter(Boolean);
  const ctxMin = Number(t.ctx_min || 0);
  const ctxPref = Number(t.ctx_pref || 0);
  const rng = Array.isArray(t.ctx_range) ? t.ctx_range : [0, 0];
  const ctxLo = Number(rng[0] || 0);
  const ctxHi = Number(rng[1] || 0);
  const retry = t.retry ? Object.keys(t.retry).length : 0;
  const limits = t.limits ? Object.keys(t.limits).length : 0;
  return `<article class="team-card card" data-team="${esc(t.id)}">
  <header class="team-head">
    <span class="team-id">
      <strong>${esc(t.name || t.id)}</strong>
      <span class="pill ${t.kind === "gp" ? "accent" : "mute"}">${esc(t.kind)}</span>
      ${t.manual ? `<span class="pill mute" title="手动锁定，GP 刷新不覆盖">手动</span>` : ""}
      ${t.blueprint ? `<span class="pill accent" title="由蓝图应用：${esc(t.blueprint)}">蓝图 ${esc(t.blueprint)}</span>` : ""}
      ${t.rule_sources ? `<span class="pill mute" title="规则生效层（team > provider > global > default）">规则 ${SRC_TEAM[t.rule_sources.retry] || "内置默认"}</span>` : ""}
    </span>
    <label class="switch"><input type="checkbox" data-field="passthrough"${t.passthrough ? " checked" : ""}><i></i><span>透传</span></label>
  </header>
  <div class="team-row team-range">
    <span class="l">ctx 区间</span>
    <span class="range-pair">
      <input type="range" min="0" max="1048576" step="1024" value="${ctxLo}" data-field="ctx_range_lo" aria-label="区间下界">
      <input type="range" min="0" max="1048576" step="1024" value="${ctxHi}" data-field="ctx_range_hi" aria-label="区间上界（0 = 不限）">
    </span>
    <output>${ctxLo ? fmtCtx(ctxLo) : "0"} – ${ctxHi ? fmtCtx(ctxHi) : "不限"}</output>
  </div>
  <div class="team-chips">${CTX_PRESETS.map((p) => `<button type="button" class="mini" data-preset="${p.range[0]}-${p.range[1]}" title="${esc(p.hint)}">${esc(p.label)}</button>`).join("")}</div>
  <label class="team-row"><span class="l">ctx 偏好</span><input type="range" min="0" max="100" step="1" value="${ctxPref}" data-field="ctx_pref"><output>${ctxPref}%</output></label>
  <div class="team-hint">下界是硬门槛（成员 ctx 必须 ≥），上界是软偏好（区间内成员优先，区间外兜底）</div>
  <div class="team-meta">成员 ${members.length}${retry ? ` · 重试规则 ${retry}` : ""}${limits ? ` · 限流 ${limits}` : ""}</div>
  ${members.length ? `<div class="team-members">${members.map(esc).join(" · ")}</div>` : ""}
  <footer class="team-foot">
    <button type="button" class="mini" data-act="probe">立即重试</button>
    <button type="button" class="mini" data-act="manual">锁定手动</button>
    <span class="hint team-probe-out"></span>
  </footer>
</article>`;
}

export { CTX_PRESETS, SRC_TEAM, refreshTeams, teamCard };
