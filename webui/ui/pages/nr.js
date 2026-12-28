/* NekoRouter 插件页：启停、状态、Zen 反代配置、上游模型。 */
import { $, esc, jsonFetch, toast, pill } from "../core.js";
import { emptyRow, statTile } from "../../ui.js";

let pluginOn = false;
let pluginCfg = null;
let pluginModels = [];

function pluginCard(p) {
  return `<div class="plugin-card" data-plugin-card="${esc(p.id)}">
    <div class="plugin-head">
      <div>
        <div class="plugin-name">${esc(p.name)} ${pill(`v${p.version}`, "muted")}</div>
        <div class="hint">${esc(p.description)}</div>
      </div>
      <label class="switch" title="${p.enabled ? "停用" : "启用"}"><input type="checkbox" data-plugin-switch="${esc(p.id)}"${p.enabled ? " checked" : ""}><i></i><span>${p.enabled ? "启用" : "停用"}</span></label>
    </div>
    <div class="hint">页面：<code>#${esc(p.page)}</code>${p.enabled ? ' · <a href="#' + esc(p.page) + '">打开</a>' : ""}</div>
  </div>`;
}

async function fetchPlugins() {
  const d = await jsonFetch("/api/ui/plugins");
  return d.plugins || [];
}

async function refreshPlugins() {
  const host = $("#plugins-body");
  if (!host) return;
  try {
    const list = await fetchPlugins();
    host.innerHTML = list.map(pluginCard).join("");
  } catch (err) {
    host.innerHTML = `<div class="hint">插件列表加载失败：${esc(String(err.message || err))}</div>`;
  }
}

async function syncPluginNav() {
  try {
    const list = await fetchPlugins();
    for (const p of list) {
      const btn = document.querySelector(`.rail-btn[data-plugin="${p.id}"]`);
      if (btn) btn.hidden = !p.enabled;
    }
  } catch {
    /* 离线时保持隐藏 */
  }
}

function renderNrTiles(conf) {
  const host = $("#nr-tiles");
  if (!host) return;
  const up = conf?.upstream || {};
  const models = conf?.models || [];
  host.innerHTML = [
    statTile({ label: "插件状态", value: pluginOn ? "已启用" : "未启用", foot: "启停即时生效" }),
    statTile({ label: "上游", value: up.base ? new URL(up.base).host : "—", foot: up.proxy || "直连" }),
    statTile({ label: "反代请求", value: String(conf?.requests ?? 0), unit: "次", foot: `错误 ${conf?.errors ?? 0} · 最近 ${conf?.last_status || "—"}` }),
    statTile({ label: "上游模型", value: String(models.length), unit: "个", foot: "点「测试上游」刷新" }),
  ].join("");
}

function renderNrForm(conf) {
  const host = $("#nr-form");
  if (!host) return;
  const c = conf || {};
  host.innerHTML = `
    <label class="frow"><span>上游 Base URL</span><input data-nrk="upstream_base" value="${esc(c.upstream_base || "")}" placeholder="https://opencode.ai/zen/v1"></label>
    <label class="frow"><span>代理</span><input data-nrk="proxy" value="${esc(c.proxy || "")}" placeholder="http://127.0.0.1:7890（留空=直连）"></label>
    <label class="frow"><span>API Key</span><input data-nrk="api_key" value="" placeholder="${c.api_key === "set" ? "已设置（留空不改）" : "public"}"></label>
    <label class="frow"><span>OpenCode 版本</span><input data-nrk="opencode_version" value="${esc(c.opencode_version || "")}" placeholder="1.18.30"></label>
    <label class="frow"><span>读超时（秒）</span><input data-nrk="timeout_s" type="number" min="1" max="3600" value="${esc(c.timeout_s ?? "")}"></label>`;
}

function renderNrModels(list) {
  const body = $("#nr-model-body");
  if (!body) return;
  pluginModels = list || [];
  if (!pluginModels.length) {
    body.innerHTML = emptyRow(4, "暂无模型 · 点「测试上游」拉取");
    return;
  }
  body.innerHTML = pluginModels
    .map(
      (m) => `<tr><td class="mono-sm">${esc(m.id)}</td><td>${esc(m.owned_by || "—")}</td>
      <td>${m.free ? pill("免费", "ok") : pill("付费", "mute")}</td>
      <td class="num">${m.ctx ? esc(m.ctx) : "—"}</td></tr>`,
    )
    .join("");
}

async function refreshNr() {
  const off = $("#nr-disabled");
  const on = $("#nr-body");
  if (!off || !on) return;
  let enabled = false;
  try {
    const list = await fetchPlugins();
    enabled = Boolean(list.find((p) => p.id === "nekorouter")?.enabled);
  } catch {
    enabled = false;
  }
  pluginOn = enabled;
  off.hidden = enabled;
  on.hidden = !enabled;
  if (!enabled) return;
  const endpoint = `${location.origin}/zen/v1`;
  const ep = $("#nr-endpoint");
  if (ep) ep.textContent = endpoint;
  try {
    const d = await jsonFetch("/api/plugins/nekorouter/status");
    pluginCfg = d.config || {};
    renderNrTiles(pluginCfg);
    renderNrForm(pluginCfg.upstream ? {
      upstream_base: pluginCfg.upstream.base,
      proxy: pluginCfg.upstream.proxy,
      api_key: pluginCfg.upstream.api_key,
      opencode_version: pluginCfg.upstream.opencode_version,
      timeout_s: pluginCfg.upstream.timeout_s,
    } : null);
    renderNrModels(pluginCfg.models);
    const hint = $("#nr-models-hint");
    if (hint) hint.textContent = pluginCfg.models_ts ? `缓存于 ${new Date(pluginCfg.models_ts * 1000).toLocaleTimeString()}` : "尚未拉取上游模型";
  } catch (err) {
    toast(`插件状态读取失败：${err.message || err}`, "error");
  }
}

async function togglePlugin(id, enabled) {
  try {
    await jsonFetch("/api/ui/plugins", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ id, enabled }),
    });
    toast(`${enabled ? "已启用" : "已停用"}插件 ${id}`, "ok");
  } catch (err) {
    toast(`操作失败：${err.message || err}`, "error");
  }
  await syncPluginNav();
  await refreshNr();
  await refreshPlugins();
}

async function saveNrConfig() {
  const patch = {};
  for (const inp of document.querySelectorAll("[data-nrk]")) {
    const key = inp.dataset.nrk;
    const val = inp.value.trim();
    if (key === "api_key") {
      if (val) patch[key] = val;
      continue;
    }
    if (val === String(inp.defaultValue ?? "").trim()) continue;
    patch[key] = key === "timeout_s" ? Number(val) : val;
  }
  if (!Object.keys(patch).length) {
    toast("配置未变更", "ok");
    return;
  }
  try {
    await jsonFetch("/api/plugins/nekorouter/config", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(patch),
    });
    toast("配置已保存", "ok");
    await refreshNr();
  } catch (err) {
    toast(`保存失败：${err.message || err}`, "error");
  }
}

async function testNr() {
  const btn = $("#nr-test");
  if (btn) btn.disabled = true;
  const status = $("#nr-status");
  if (status) status.textContent = "测试中…";
  try {
    const r = await jsonFetch("/api/plugins/nekorouter/test", { method: "POST", headers: { "Content-Type": "application/json" } });
    if (!r.ok) throw new Error(r.error || `HTTP ${r.status}`);
    renderNrModels(r.models || []);
    if (status) status.textContent = `上游 ${r.count} 个模型 · ${r.ms}ms`;
    toast(`上游可用：${r.count} 个模型（${r.ms}ms）`, "ok");
  } catch (err) {
    if (status) status.textContent = "测试失败";
    toast(`上游测试失败：${err.message || err}`, "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

function wireNr() {
  $("#nr-enable")?.addEventListener("click", () => togglePlugin("nekorouter", true));
  $("#nr-disable")?.addEventListener("click", () => togglePlugin("nekorouter", false));
  $("#nr-save")?.addEventListener("click", saveNrConfig);
  $("#nr-test")?.addEventListener("click", testNr);
  $("#plugins-body")?.addEventListener("change", (ev) => {
    const sw = ev.target.closest("input[data-plugin-switch]");
    if (!sw) return;
    togglePlugin(sw.dataset.pluginSwitch, sw.checked);
  });
}

export { refreshNr, refreshPlugins, syncPluginNav, wireNr };