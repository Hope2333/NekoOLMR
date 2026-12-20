/* NekoOLMR WebUI · pages/net.js — 网络层：状态 / 节点 / 代理组 / 订阅 / 绑定 / 日志 / 提供者绕行。 */
import { $, clockLabel, esc, fmtInt, state, syncSeg, toast, pill, wireSeg } from "../core.js";
import { PROXY_MODES, PROXY_MODE_LABELS, normalizeProxyMode, providerProxyModeCfg, proxyModeHint, proxyModeRows } from "../proxy-mode.js";

/* --------------------------------------------------------------- net */

let probeCache = {};

function netFetch(url, options) {
  return fetch(url, options).then(async (resp) => {
    let body = null;
    try { body = await resp.json(); } catch { body = null; }
    return { ok: resp.ok, status: resp.status, body };
  });
}

function netNodeName(node) {
  return String((node && (node.name || node.group)) || "").trim();
}

function netErr(res, fallback) {
  return (res && res.body && res.body.error) || (res && res.status) || fallback || "未知错误";
}

let nodeShowAll = false;
let lastNodeList = [];
let lastNodeAvailable = false;
const NODE_ROW_CAP = 25;

function renderNodeTable(list, available) {
  const tbody = $("#net-node-body");
  lastNodeList = list;
  lastNodeAvailable = available;
  if (!available && !list.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="empty">网络层不可用 · 暂无节点</td></tr>';
    return;
  }
  if (!list.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="empty">暂无节点</td></tr>';
    return;
  }
  const totalRows = list.length;
  const shown = nodeShowAll ? list : list.slice(0, NODE_ROW_CAP);
  tbody.innerHTML = shown.map((node) => {
    const name = netNodeName(node);
    const probe = probeCache[name];
    const delay = Number(probe && probe.ms) || Number(node.delay_ms);
    const isAlive = probe ? Boolean(probe.ok) : Boolean(node.alive);
    const budget = node.budget_until ? clockLabel(node.budget_until) : "—";
    const isSelected = Boolean(node.selected);
    return `<tr>`
      + `<td>${esc(name)}${isSelected ? " " + pill("选中", "accent") : ""}</td>`
      + `<td>${esc(String(node.type || "—"))}</td>`
      + `<td>${Number.isFinite(delay) && delay > 0 ? Math.round(delay) + "ms" : "—"}</td>`
      + `<td>${isAlive ? "✔" : "✘"}</td>`
      + `<td>${esc(budget)}</td>`
      + `<td class="ta-r"><button class="mini" data-act="net-switch" data-node="${esc(name)}"${isSelected ? " disabled" : ""}>切换</button></td>`
      + `</tr>`;
  }).join("");
  const more = totalRows - shown.length;
  if (more > 0) {
    tbody.innerHTML += `<tr><td colspan="6" class="empty">还有 ${more} 个节点未显示 · 点上方「显示全部」展开</td></tr>`;
  }
  const btn = $("#net-node-toggle");
  if (btn) {
    btn.hidden = totalRows <= NODE_ROW_CAP;
    btn.textContent = nodeShowAll ? "收起" : `显示全部 (${totalRows})`;
  }
}

export function toggleNodesAll() {
  nodeShowAll = !nodeShowAll;
  renderNodeTable(lastNodeList, lastNodeAvailable);
  return nodeShowAll;
}

function renderGroups(body) {
  const tbody = $("#net-group-body");
  const groups = (body && Array.isArray(body.groups)) ? body.groups : [];
  if (!groups.length) {
    tbody.innerHTML = '<tr><td colspan="4" class="empty">暂无代理组</td></tr>';
    return;
  }
  tbody.innerHTML = groups.map((g) => {
    const options = Array.isArray(g.options) ? g.options : [];
    const opts = options.map((o) => `<option value="${esc(o)}"${o === g.now ? " selected" : ""}>${esc(o)}</option>`).join("");
    return `<tr>`
      + `<td>${esc(g.name)}</td>`
      + `<td>${esc(g.type || "—")}</td>`
      + `<td><select class="sel" data-gsel="${esc(g.name)}" aria-label="${esc(g.name)} 出口节点">${opts || '<option value="">—</option>'}</select></td>`
      + `<td class="ta-r"><button class="mini" data-gswitch="${esc(g.name)}">应用</button></td>`
      + `</tr>`;
  }).join("");
}

function renderSubs(body) {
  const tbody = $("#net-sub-body");
  const sources = (body && Array.isArray(body.sources)) ? body.sources : [];
  const history = (body && Array.isArray(body.history)) ? body.history : [];
  const hint = $("#net-sub-hint");
  if (hint) {
    const last = history[history.length - 1];
    hint.textContent = last
      ? `最近刷新 ${clockLabel(Number(last.ts) || 0)} · ${last.source || "—"} · ${fmtInt(last.total || 0)} 节点${last.error ? " · 失败" : ""}`
      : "尚未刷新";
  }
  if (!sources.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty">未配置订阅源</td></tr>';
    return;
  }
  tbody.innerHTML = sources.map((s) => {
    const where = s.kind === "file" ? (s.path || "—") : (s.url || "—");
    return `<tr>`
      + `<td>${esc(s.id || "—")}</td>`
      + `<td>${esc(s.kind || "—")}</td>`
      + `<td class="mono-sm">${esc(where)}</td>`
      + `<td>${esc(String(s.priority ?? "—"))}</td>`
      + `<td class="ta-r"><button class="mini" data-subrefresh="${esc(s.id || "")}">立即刷新</button></td>`
      + `</tr>`;
  }).join("");
}

function renderBinds(body, nodeNames) {
  const tbody = $("#net-bind-body");
  const binds = (body && Array.isArray(body.bindings)) ? body.bindings : [];
  if (!binds.length) {
    tbody.innerHTML = '<tr><td colspan="4" class="empty">暂无 binding</td></tr>';
    return;
  }
  const opts = ['<option value="">DIRECT</option>']
    .concat(nodeNames.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`)).join("");
  tbody.innerHTML = binds.map((b) => {
    const cur = String(b.node || "");
    const sel = ['<option value="">DIRECT</option>']
      .concat(nodeNames.map((n) => `<option value="${esc(n)}"${n === cur ? " selected" : ""}>${esc(n)}</option>`)).join("");
    return `<tr>`
      + `<td>${esc(b.name)}</td>`
      + `<td>${esc(String(b.port || "—"))}</td>`
      + `<td><select class="sel" data-bsel="${esc(b.name)}" aria-label="${esc(b.name)} 出口">${sel || opts}</select></td>`
      + `<td class="ta-r"><button class="mini" data-bindsave="${esc(b.name)}">保存</button></td>`
      + `</tr>`;
  }).join("");
}

/* --------------------------------------------------------------- 提供者绕行（proxy_mode 四态） */

function bypassRegistry() {
  return (state.registry && state.registry.registry) || {};
}

/** 网络页「提供者绕行」卡：全局默认 seg + 在线提供者列表（与提供者编辑器同源）。 */
function renderBypass() {
  const body = $("#net-bypass-body");
  if (!body) return;
  const reg = bypassRegistry();
  const rows = proxyModeRows(reg);
  const g = normalizeProxyMode((reg.settings || {}).net_proxy_mode);
  syncSeg($("#net-bypass-seg"), g);
  $("#net-bypass-global-hint").textContent = proxyModeHint(g, "");
  $("#net-bypass-status").textContent = rows.length
    ? `${rows.length} 个在线提供者 · 保存即生效`
    : "暂无在线提供者";
  if (!rows.length) {
    body.innerHTML = '<tr><td colspan="5" class="empty">暂无在线提供者</td></tr>';
    return;
  }
  body.innerHTML = rows.map((r) => {
    const opts = PROXY_MODES.map((m) => `<option value="${m}"${m === (r.own || "inherit") ? " selected" : ""}>${esc(PROXY_MODE_LABELS[m])}</option>`).join("");
    const scope = r.scope === "provider" ? "提供者级" : "全局默认";
    return `<tr>`
      + `<td>${esc(r.name)}<span class="hint mono-sm"> ${esc(r.pid)}</span></td>`
      + `<td><span class="pill${r.mode === "inherit" ? "" : " ok"}" title="${esc(r.hint)}">${esc(PROXY_MODE_LABELS[r.mode])}</span> <span class="hint">${scope}</span></td>`
      + `<td class="mono-sm">${r.proxy ? esc(r.proxy) : '<span class="hint">未配置</span>'}</td>`
      + `<td>${esc(String(r.models))}</td>`
      + `<td class="ta-r"><select class="sel" data-pmode="${esc(r.pid)}" aria-label="${esc(r.name)} 绕行规则">${opts}</select></td>`
      + `</tr>`;
  }).join("");
}

/** P8：保存前重读 registry，避免两处编辑（网络页/提供者编辑器）互相覆盖。 */
async function reloadRegistry() {
  const res = await netFetch("/api/ui/registry");
  if (res.ok && res.body) state.registry = res.body;
  return bypassRegistry();
}

async function saveProviderBypass(pid, mode) {
  const reg = await reloadRegistry();
  const base = (reg.providers || {})[pid];
  if (!base) { toast(`提供者 ${pid} 已不存在，绕行规则未写入`, "error"); renderBypass(); return; }
  const res = await netFetch("/api/ui/providers", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ op: "update", name: pid, cfg: providerProxyModeCfg(base, mode) }),
  });
  if (res.ok) {
    toast(`${base.provider_display_name || base.display_name || pid} 绕行规则：${PROXY_MODE_LABELS[normalizeProxyMode(mode)]}`, "ok");
    await reloadRegistry();
  } else {
    toast(`保存失败：${netErr(res, "绕行规则写入失败")}`, "error");
    await reloadRegistry();
  }
  renderBypass();
}

async function saveGlobalBypass(mode) {
  const res = await netFetch("/api/ui/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ changes: { net_proxy_mode: mode } }),
  });
  if (res.ok) toast(`全局默认：${PROXY_MODE_LABELS[normalizeProxyMode(mode)]}`, "ok");
  else toast(`保存失败：${netErr(res, "设置写入失败")}`, "error");
  await reloadRegistry();
  renderBypass();
}

function wireBypass() {
  const seg = $("#net-bypass-seg");
  if (!seg || seg.dataset.wired) return;
  seg.dataset.wired = "1";
  wireSeg(seg, (val) => { saveGlobalBypass(val); });
  $("#net-bypass-body").addEventListener("change", (ev) => {
    const sel = ev.target.closest("select[data-pmode]");
    if (sel) saveProviderBypass(sel.dataset.pmode, sel.value);
  });
}

async function refreshBypass() {
  wireBypass();
  await reloadRegistry();
  renderBypass();
}

async function refreshNet() {
  let rs;
  try {
    rs = await Promise.all([
      netFetch("/api/net/status"),
      netFetch("/api/net/nodes"),
      netFetch("/api/net/groups"),
      netFetch("/api/net/subscriptions"),
      netFetch("/api/net/bindings"),
    ]);
  } catch (e) {  // 审计 R10 P2-5：网关重启/断连时不再裸抛 + 页面不死占「加载中」
    const m = $("#net-degraded-msg");
    if (m) m.textContent = `网络层读取失败：${e?.message || e}`;
    const deg = $("#net-degraded");
    if (deg) deg.hidden = false;
    return;
  }
  const [status, nodes, groups, subs, binds] = rs;

  const s = (status.ok && status.body) || {};
  const available = Boolean(s.available);
  $("#net-degraded").hidden = available;
  if (!available) {
    $("#net-degraded-msg").textContent = s.error
      || "mihomo 未运行或未就绪。可点上方「启动」或查看日志排查。";
  }

  await renderNrStrip();
  await refreshBypass();

  const total = Number(s.nodes?.total) || 0;
  const alive = Number(s.nodes?.alive) || 0;
  $("#net-nodes-value").innerHTML = available
    ? `${fmtInt(alive)}<small>/ ${fmtInt(total)}</small>`
    : "—";
  $("#net-nodes-foot").textContent = available ? "TCP 可达 / 全量" : "网络层不可用";

  const egress = s.egress || {};
  $("#net-egress-value").textContent = available ? (egress.ip || "—") : "—";
  $("#net-egress-foot").textContent = available && egress.ip
    ? `${egress.country || "—"}${Number.isFinite(Number(egress.ms)) ? ` · ${Math.round(Number(egress.ms))}ms` : ""}`
    : "—";

  $("#net-port-value").textContent = available ? (s.mixed_port || "—") : "—";
  $("#net-port-foot").textContent = available
    ? (s.running ? `运行中 · pid ${s.pid || "—"}` : "未运行")
    : "—";

  const selected = netNodeName(s.nodes && s.nodes.selected ? s.nodes.selected : s.selected);
  $("#net-selected-value").textContent = available ? (selected || "—") : "—";
  $("#net-selected-foot").textContent = selected ? "当前选中" : "未选择";

  $("#net-updated").textContent = available && s.updated_at
    ? `更新于 ${clockLabel(Date.parse(s.updated_at) / 1000)}`
    : "—";

  let list = [];
  const nb = nodes.body;
  if (nodes.ok) {
    if (Array.isArray(nb)) list = nb;
    else if (nb && Array.isArray(nb.nodes)) list = nb.nodes;
  } else if (nb && Array.isArray(nb.nodes)) {
    list = nb.nodes;
  }
  const nodeNames = list.map(netNodeName).filter(Boolean);

  const sel = $("#net-switch-node");
  const prev = sel.value;
  sel.innerHTML = '<option value="">—</option>';
  for (const name of nodeNames) {
    const opt = document.createElement("option");
    opt.value = name;
    opt.textContent = name;
    sel.appendChild(opt);
  }
  sel.value = nodeNames.includes(prev) ? prev : "";

  renderNodeTable(list, available);
  renderGroups(groups.body);
  renderSubs(subs.body);
  renderBinds(binds.body, nodeNames);
}

async function renderNrStrip() {
  const wrap = $("#net-nr");
  if (!wrap) return;
  try {
    const pl = await netFetch("/api/ui/plugins");
    const item = (pl.body?.plugins || []).find((p) => p.id === "nekorouter");
    const on = Boolean(item?.enabled);
    wrap.hidden = !on;
    if (!on) return;
    const st = await netFetch("/api/plugins/nekorouter/status");
    const cfg = st.body?.config || {};
    const models = cfg.models || [];
    $("#net-nr-state").textContent = on ? "已启用" : "停用";
    $("#net-nr-note").textContent = cfg.upstream?.base || "OpenCode/Zen 反代 · 高级网络";
    $("#net-nr-models").textContent = `上游模型 ${models.length} 个${st.body?.ms ? ` · ${st.body.ms}ms` : ""}`;
    $("#net-nr-toggle").textContent = "停用";
  } catch { /* 网络页核心功能不受影响 */ }
}

async function netAct(action, arg, extra) {
  let url;
  let body = {};
  if (action === "switch") {
    const node = arg || $("#net-switch-node").value;
    if (!node) { toast("请选择节点", "error"); return; }
    url = "/api/net/switch";
    body = { node };
    if (extra) body.group = extra;
  } else if (action === "refresh") {
    url = "/api/net/refresh";
  } else if (action === "ip") {
    url = "/api/net/ip";
  } else if (action === "probe") {
    url = "/api/net/probe";
    body = { timeout_ms: 6000 };
  } else if (action === "subscribe") {
    url = "/api/net/subscriptions/refresh";
    body = { source: arg || undefined };
  } else if (action === "binding") {
    url = "/api/net/bindings";
    body = { name: arg, node: extra || "" };
  } else if (action === "action") {
    url = "/api/net/action";
    body = { op: arg };
  } else if (action === "nr-test") {
    const res = await netFetch("/api/plugins/nekorouter/test", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    const b = res.body || {};
    toast(b.ok ? `上游测试 ok · ${b.count ?? 0} 模型 · ${b.ms}ms` : `上游测试失败：${netErr(res)}`, b.ok ? "ok" : "error");
    await renderNrStrip();
    return;
  } else if (action === "nr-toggle") {
    const res = await netFetch("/api/ui/plugins", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: "nekorouter", enabled: false }) });
    toast((res.body && res.body.ok !== false) ? "NekoRouter 插件已停用" : `停用失败：${netErr(res)}`, (res.body && res.body.ok !== false) ? "ok" : "error");
    try { const m = await import("./nr.js"); m.syncPluginNav(); } catch { /* rail 显隐下次刷新恢复 */ }
    await refreshNet();
    return;
  } else if (action === "nr-open") {
    location.hash = "#nr";
    return;
  } else if (action === "logs") {
    const res = await netFetch("/api/net/logs?tail=200");
    const pre = $("#net-log");
    const lines = (res.body && Array.isArray(res.body.lines)) ? res.body.lines : [];
    pre.textContent = lines.length ? lines.join("\n") : ((res.body && res.body.error) || "（空）");
    return;
  } else {
    return;
  }
  try {
    const res = await netFetch(url, {
      method: action === "logs" ? "GET" : "POST",
      headers: { "Content-Type": "application/json" },
      body: action === "logs" ? undefined : JSON.stringify(body),
    });
    if (!res.ok || (res.body && res.body.ok === false)) {
      toast(`失败：${netErr(res)}`, "error");
      return;
    }
    if (action === "switch") {
      toast(`已切换到 ${body.node}`);
    } else if (action === "refresh") {
      toast(`刷新完成 · ${fmtInt(res.body && res.body.alive)}/${fmtInt(res.body && res.body.total)} 存活`);
    } else if (action === "ip") {
      toast(`出口 IP ${(res.body && res.body.ip) || "—"}`);
    } else if (action === "probe") {
      const results = (res.body && res.body.results) || {};
      probeCache = results;
      const ok = Object.values(results).filter((r) => r && r.ok).length;
      toast(`探活完成 · ${fmtInt(ok)}/${fmtInt(Object.keys(results).length)} 可达`);
    } else if (action === "subscribe") {
      const b = res.body || {};
      toast(`订阅刷新${b.ok ? "完成" : "失败"} · ${fmtInt(b.total)} 节点${b.error ? ` · ${b.error}` : ""}`, b.ok ? "ok" : "error");
    } else if (action === "binding") {
      toast(`已保存 ${arg} → ${extra || "DIRECT"}`);
    } else if (action === "action") {
      toast(`网络层 ${arg} 完成`);
    }
  } catch (err) {
    toast(`失败：${err.message}`, "error");
  }
  if (action === "logs") return;
  try { await refreshNet(); } catch (err) { toast(`刷新失败：${err.message}`, "error"); }  // 审计 R7#3：补刷在 try 外会抛未捕获
}

export { netAct, netFetch, netNodeName, refreshBypass, refreshNet, renderBypass };