/* NekoOLMR WebUI · pages/net.js — app.js 按 section 拆分；裸名互调，ES module 循环绑定安全。 */
import { $, act, clockLabel, esc, fmtInt, pill, toast } from "../core.js";
/* --------------------------------------------------------------- net */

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

async function refreshNet() {
  const [status, nodes] = await Promise.all([
    netFetch("/api/net/status"),
    netFetch("/api/net/nodes"),
  ]);

  const s = (status.ok && status.body) || {};
  const available = Boolean(s.available);
  $("#net-degraded").hidden = available;
  if (!available) {
    $("#net-degraded-msg").textContent = s.error
      || "nekorouter-mihomo 未运行或未就绪。可在宿主机执行 systemctl --user status nekorouter-mihomo 排查。";
  }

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
  $("#net-port-foot").textContent = available ? (s.running ? `运行中 · pid ${s.pid || "—"}` : "未运行") : "—";

  const selected = netNodeName(s.nodes && s.nodes.selected ? s.nodes.selected : s.selected);
  $("#net-selected-value").textContent = available ? (selected || "—") : "—";
  $("#net-selected-foot").textContent = selected ? "当前选中" : "未选择";

  $("#net-updated").textContent = available && s.updated_at
    ? `更新于 ${clockLabel(s.updated_at)}`
    : "—";

  const sel = $("#net-switch-node");
  const prev = sel.value;
  sel.innerHTML = '<option value="">—</option>';
  let list = [];
  const nb = nodes.body;
  if (nodes.ok) {
    if (Array.isArray(nb)) list = nb;
    else if (nb && Array.isArray(nb.nodes)) list = nb.nodes;
  } else if (nb && Array.isArray(nb.nodes)) {
    list = nb.nodes; // 降级：503 但仍返回 {available:false,nodes:[]}
  }
  for (const node of list) {
    const name = netNodeName(node);
    if (!name) continue;
    const opt = document.createElement("option");
    opt.value = name;
    const delay = Number(node.delay_ms);
    opt.textContent = name + (Number.isFinite(delay) && delay > 0 ? `（${Math.round(delay)}ms）` : "");
    sel.appendChild(opt);
  }
  sel.value = list.some((n) => netNodeName(n) === prev) ? prev : "";

  const tbody = $("#net-node-body");
  if (!available && !list.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="empty">网络层不可用 · 暂无节点</td></tr>';
    return;
  }
  if (!list.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="empty">暂无节点</td></tr>';
    return;
  }
  tbody.innerHTML = list.map((node) => {
    const name = netNodeName(node);
    const delay = Number(node.delay_ms);
    const isAlive = Boolean(node.alive);
    const budget = node.budget_until ? clockLabel(node.budget_until) : "—";
    const isSelected = Boolean(node.selected);
    const type = esc(String(node.type || "—"));
    return `<tr>`
      + `<td>${esc(name)}${isSelected ? ' <span class="pill accent">选中</span>' : ""}</td>`
      + `<td>${type}</td>`
      + `<td>${Number.isFinite(delay) && delay > 0 ? Math.round(delay) + "ms" : "—"}</td>`
      + `<td>${isAlive ? "✔" : "✘"}</td>`
      + `<td>${esc(budget)}</td>`
      + `<td class="ta-r"><button class="mini" data-act="net-switch" data-node="${esc(name)}"${isSelected ? " disabled" : ""}>切换</button></td>`
      + `</tr>`;
  }).join("");
}

async function netAct(action, node) {
  let url;
  let body;
  if (action === "switch") {
    const target = node || $("#net-switch-node").value;
    if (!target) { toast("请选择节点", "error"); return; }
    url = "/api/net/switch";
    body = { node: target };
  } else if (action === "refresh") {
    url = "/api/net/refresh";
    body = {};
  } else if (action === "ip") {
    url = "/api/net/ip";
    body = {};
  } else {
    return;
  }
  try {
    const res = await netFetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok || (res.body && res.body.ok === false)) {
      toast(`失败：${(res.body && res.body.error) || res.status}`, "error");
      return;
    }
    if (action === "switch") toast(`已切换到 ${netNodeName(res.body && (res.body.node || res.body.selected)) || node}`);
    else if (action === "refresh") toast(`刷新完成 · ${fmtInt(res.body && res.body.alive)}/${fmtInt(res.body && res.body.total)} 存活`);
    else toast(`出口 IP ${(res.body && res.body.ip) || "—"}`);
  } catch (err) {
    toast(`失败：${err.message}`, "error");
  }
  await refreshNet();
}

export { netAct, netFetch, netNodeName, refreshNet };
