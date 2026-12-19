/* NekoOLMR WebUI · pages/rules.js — app.js 按 section 拆分；裸名互调，ES module 循环绑定安全。 */
import { $, act, esc, jsonFetch, pill, toast } from "../core.js";
import { showSetPane } from "./settings.js";
/* --------------------------------------------------------------- rules (t18) */

const RULE_CLASSES = ["rate_limit", "server", "auth", "model_missing", "bad_request", "timeout", "moderation", "other"];
const RULE_ACTIONS = [
  ["default", "默认"],
  ["stop", "停止"],
  ["retry", "重试后退避"],
  ["strip_and_retry", "剥离工具重试"],
  ["next_provider", "换上游"],
  ["blacklist_model", "拉黑模型"],
  ["notify", "仅通知"],
];
const RULE_EVENTS = ["rate_exhausted", "auth_fail", "moderation", "upstream_error"];

function rulesMatrixHtml(current) {
  const on = ((current && current.retry && current.retry.on) || {});
  return RULE_CLASSES.map((cls) => {
    const seq = on[cls];
    const act = seq ? (seq.find((a) => a.kind !== "strip_and_retry") || seq[0] || { kind: "default" }).kind : "default";
    const hasStrip = !!(seq && seq.some((a) => a.kind === "strip_and_retry"));
    const wait = seq && seq.find((a) => (a.backoff_ms && a.backoff_ms[0]) || a.wait_ms);
    const waitVal = wait ? ((wait.backoff_ms && wait.backoff_ms[0]) || wait.wait_ms || 0) : "";
    const opts = RULE_ACTIONS.map(([v, label]) => `<option value="${v}"${v === act ? " selected" : ""}>${label}</option>`).join("");
    return `<div class="matrix-row" data-cls="${cls}">
      <span class="cls" title="${cls}">${cls}</span>
      <select class="sel" data-field="action" aria-label="${cls} 动作">${opts}</select>
      <input class="wait" type="number" min="0" step="100" placeholder="退避ms" data-field="wait" value="${waitVal}" aria-label="${cls} 退避毫秒">
      <label class="strip" title="额外剥离工具"><input type="checkbox" data-field="strip"${hasStrip ? " checked" : ""} aria-label="${cls} 剥离"></label>
    </div>`;
  }).join("");
}

function rulesLimitsHtml(current) {
  const l = (current && current.limits) || {};
  const r = (current && current.retry) || {};
  const num = (v, ph) => (v === 0 || v ? String(v) : "");
  return `<div class="limits-grid">
      <label>TPM 上限<input type="number" min="0" data-lim="tpm" value="${num(l.tpm)}" placeholder="0=不限"></label>
      <label>RPM 上限<input type="number" min="0" data-lim="rpm" value="${num(l.rpm)}" placeholder="0=不限"></label>
      <label>并发上限<input type="number" min="0" data-lim="concurrency" value="${num(l.concurrency)}" placeholder="0=不限"></label>
      <label>退避上限 ms<input type="number" min="0" data-lim="backoff_cap_ms" value="${num(r.backoff_cap_ms)}" placeholder="0=用默认"></label>
      <label>冷却上限 s<input type="number" min="0" data-lim="cooldown_cap_s" value="${num(r.cooldown_cap_s)}" placeholder="0=用默认"></label>
    </div>`;
}

function rulesNotifyHtml(current) {
  const n = (current && current.notify) || {};
  const evts = n.events || [];
  const checks = RULE_EVENTS.map((e) =>
    `<label><input type="checkbox" data-evt="${e}"${evts.includes(e) ? " checked" : ""}>${e}</label>`).join("");
  return `<div class="notify-row"><span class="hint">入收件箱事件（不勾=全部）</span>
      <div class="evts">${checks}</div>
    </div>
    <label class="notify-row" style="flex-direction:column;align-items:stretch;gap:4px">Webhook URL
      <input type="url" data-webhook value="${esc(n.webhook || "")}" placeholder="https://…">
    </label>`;
}

async function openRules() {
  // 导航已切到“全局规则”分区；此处只渲染，避免异步 import 回切覆盖用户刚点的其它分区
  let current = {};
  let failed = false;
  try {
    const r = await jsonFetch("/api/ui/policy", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op: "get-global" }) });
    current = r.policy_global || {};
  } catch {
    failed = true;
    toast("规则读取失败，以下为默认值", "error");
  }
  $("#matrix-body").innerHTML = rulesMatrixHtml(current);
  if (failed) {
    $("#matrix-body").insertAdjacentHTML("afterbegin", '<div class="hint" role="alert" style="color:var(--error);margin-bottom:8px">规则读取失败，以下为默认值</div>');
  }
  $("#limits-body").innerHTML = rulesLimitsHtml(current);
  $("#notify-body").innerHTML = rulesNotifyHtml(current);
  const d = (current && current.degeneracy) || {};
  const sensEl = $("#degeneracy-sens");
  if (sensEl) {
    const sens = d.sensitivity ?? 0.75;
    sensEl.value = String(sens);
    $("#degeneracy-sens-val").textContent = Number(sens).toFixed(2);
  }
  await refreshProviderRules();
}

async function refreshProviderRules() {
  const host = $("#provider-rules-body");
  let data = null;
  try { data = await jsonFetch("/api/ui/rules"); } catch { /* 降级为空 */ }
  if (!data) { host.innerHTML = `<p class="hint">规则读取失败</p>`; return; }
  const SRC_LABELS = { team: "团组", provider: "提供者", global: "全局", default: "内置默认" };
  $("#rules-client-note").textContent = data.client_note || "";
  const presets = data.presets || {};
  const opts = (cur) => ["", ...Object.keys(presets)].map((k) =>
    `<option value="${esc(k)}"${k === cur ? " selected" : ""}>${k ? esc(presets[k].label) : "自定义 / 未设置"}</option>`).join("");
  host.innerHTML = (data.providers || []).map((p) => {
    const r = p.retry || {};
    const bits = [];
    if (r.max !== undefined) bits.push(`max=${r.max < 0 ? "∞" : r.max}`);
    if (r.ignore_retry_after) bits.push("忽略 Retry-After");
    if (r.hedge) bits.push(`对冲 n=${r.hedge.n}/${r.hedge.delay_ms}ms`);
    const onCls = r.on ? Object.keys(r.on).join("/") : "";
    if (onCls) bits.push(onCls);
    const lim = p.limits || {};
    const limBits = Object.keys(lim).filter((k) => lim[k]).map((k) => `${k}=${lim[k]}`).join(" ");
    return `<div class="prov-row" data-prov="${esc(p.id)}">
      <div class="prov-main">
        <span class="prov-name">${esc(p.label || p.id)}</span>
        ${p.blueprint ? `<span class="pill accent" title="由蓝图应用：${esc(p.blueprint)}">蓝图 ${esc(p.blueprint)}</span>` : ""}
        <span class="hint">${p.models_count} 模型${limBits ? ` · ${esc(limBits)}` : ""}</span>
      </div>
      <div class="prov-src mono">${["retry", "limits"].map((f) => `${f === "retry" ? "重试" : "限流"}来自${SRC_LABELS[(p.sources || {})[f]] || "内置默认"}${(p.child_overrides || {})[f] ? `（${esc(String((p.child_overrides || {})[f]))} 个子模型覆盖）` : ""}`).join(" · ")}</div>
      <div class="prov-sum mono">${esc(bits.join(" · ") || "—")}</div>
      <div class="prov-acts">
        <select class="sel" data-prov-preset aria-label="${esc(p.id)} 规则预设">${opts(p.preset)}</select>
        <button type="button" class="mini" data-prov-clear>清空</button>
      </div>
    </div>`;
  }).join("");
}

function rulesCollect() {
  const on = {};
  document.querySelectorAll("#matrix-body .matrix-row").forEach((row) => {
    const cls = row.dataset.cls;
    const action = row.querySelector('[data-field="action"]').value;
    const wait = Number(row.querySelector('[data-field="wait"]').value) || 0;
    const strip = row.querySelector('[data-field="strip"]').checked;
    if (action === "default" && !strip && !wait) return;
    const seq = [];
    if (action === "retry" || action === "default") seq.push(wait ? { kind: "retry", backoff_ms: [wait] } : { kind: "retry" });
    else seq.push({ kind: action });
    if (strip) seq.push({ kind: "strip_and_retry" });
    on[cls] = seq;
  });
  const limits = {};
  document.querySelectorAll("[data-lim]").forEach((inp) => {
    const v = inp.value === "" ? 0 : Number(inp.value);
    const k = inp.dataset.lim;
    if (k === "backoff_cap_ms" || k === "cooldown_cap_s") limits["cap_" + k] = v;
    else limits[k] = v;
  });
  const events = [...document.querySelectorAll('[data-evt]:checked')].map((i) => i.dataset.evt);
  const webhook = (document.querySelector("[data-webhook]") || {}).value || "";
  const sensEl = $("#degeneracy-sens");
  const sensitivity = sensEl ? Number(sensEl.value) : 0.75;
  return { on, limits, events, webhook, sensitivity };
}

async function rulesApply() {
  const { on, limits, events, webhook, sensitivity } = rulesCollect();
  const retry = {};
  if (Object.keys(on).length) retry.on = on;
  if (limits.cap_backoff_cap_ms) retry.backoff_cap_ms = limits.cap_backoff_cap_ms;
  if (limits.cap_cooldown_cap_s) retry.cooldown_cap_s = limits.cap_cooldown_cap_s;
  const lim = {};
  ["tpm", "rpm", "concurrency"].forEach((k) => { if (limits[k]) lim[k] = limits[k]; });
  const notify = {};
  if (events.length) notify.events = events;
  if (webhook) notify.webhook = webhook;
  const global = {};
  if (Object.keys(retry).length) global.retry = retry;
  if (Object.keys(lim).length) global.limits = lim;
  if (Object.keys(notify).length) global.notify = notify;
  if (Number.isFinite(sensitivity)) global.degeneracy = { sensitivity };
  try {
    await jsonFetch("/api/ui/policy", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op: "set-global", global }) });
    toast("全局规则已应用（热生效，不重启）");
  } catch (err) {
    toast(`应用失败：${err.message}`, "error");
    return;
  }
}

async function rulesReset() {
  try {
    await jsonFetch("/api/ui/policy", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op: "reset-global" }) });
    toast("已恢复默认");
  } catch (err) {
    toast(`恢复失败：${err.message}`, "error");
    return;
  }
  openRules();
}

function wireRules() {
  $("#provider-rules-body").addEventListener("change", async (ev) => {
    const sel = ev.target.closest("[data-prov-preset]");
    if (!sel) return;
    const row = sel.closest(".prov-row");
    const provider = row?.dataset.prov;
    const preset = sel.value;
    if (!provider) return;
    try {
      if (!preset) {
        await jsonFetch("/api/ui/rules", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op: "clear-provider", provider }) });
        toast("已清空该提供者规则");
      } else {
        await jsonFetch("/api/ui/rules", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op: "apply", provider, preset }) });
        toast(`已应用预设：${preset}（热生效）`);
      }
      await refreshProviderRules();
    } catch { toast("规则保存失败", "error"); }
  });
  $("#provider-rules-body").addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-prov-clear]");
    if (!btn) return;
    const provider = btn.closest(".prov-row")?.dataset.prov;
    if (!provider) return;
    try {
      await jsonFetch("/api/ui/rules", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op: "clear-provider", provider }) });
      toast("已清空该提供者规则");
      await refreshProviderRules();
    } catch { toast("规则保存失败", "error"); }
  });
  $("#degeneracy-sens")?.addEventListener("input", (ev) => {
    $("#degeneracy-sens-val").textContent = Number(ev.target.value).toFixed(2);
  });
  $("#rules-open")?.addEventListener("click", openRules);
  $("#rules-apply").addEventListener("click", rulesApply);
  $("#rules-reset").addEventListener("click", rulesReset);
}

export { RULE_ACTIONS, RULE_CLASSES, RULE_EVENTS, openRules, refreshProviderRules, rulesApply, rulesCollect, rulesLimitsHtml, rulesMatrixHtml, rulesNotifyHtml, rulesReset, wireRules };
