/* NekoOLMR WebUI · pages/providers.js — app.js 按 section 拆分；裸名互调，ES module 循环绑定安全。 */
import { $, askConfirm, askText, closeOverlay, emptyRow, esc, fmtCtx, jsonFetch, openOverlay, pill, refreshOverview, state, toast } from "../core.js";
import { PROXY_MODES, PROXY_MODE_LABELS, PROXY_MODE_NOTES, normalizeProxyMode, providerProxyModeCfg, proxyModeHint } from "../proxy-mode.js";
import { refreshProvidersData } from "./models.js";  // 审计 R10 P0-1：显示名保存后重渲（原调用未定义变量）
/* --------------------------------------------------------------- APIs 管理（registry 热编辑） */

const REG_FIELD_DEFS = {
  online: [
    ["base_url", "base_url", "text"],
    ["upstream_model", "upstream 模型名（可选）", "text"],
    ["key_path", "key 路径（~ 可用；多个用 ; 分隔自动轮转）", "text"],
    ["proxy", "proxy（如 http://127.0.0.1:7890）", "text"],
    ["proxy_mode", "提供者绕行（provider 级，作用于该提供者全部模型）", "select"],
    ["ctx", "ctx（token）", "number"],
    ["model_prefix", "model_prefix（逗号分隔）", "text"],
    ["alias", "别名（逗号分隔；调用时可用别名路由到此模型）", "text"],
    ["group", "在线组（可选）", "group"],
    ["note", "说明", "text"],
  ],
  llama: [
    ["path", "GGUF 路径（~ 可用）", "text"],
    ["ctx", "ctx（token）", "number"],
    ["device", "device（Vulkan1）", "text"],
    ["n_gpu_layers", "n_gpu_layers", "number"],
    ["threads", "threads", "number"],
    ["quant", "quant（标注用）", "text"],
    ["params", "params（标注用）", "text"],
    ["estimate", "显存估算（标注用）", "text"],
    ["mmproj", "mmproj（可选）", "text"],
    ["note", "说明", "text"],
  ],
  router: [
    ["tiers", "tiers（低→高，逗号分隔；必须已注册）", "text"],
    ["prefer", "prefer（优先级覆盖，逗号分隔，可选）", "text"],
    ["note", "说明（规则 = prefer 优先 + ctx 门槛门控）", "text"],
  ],
  image: [
    ["provider", "provider（sensenova-flash / agnes-3.0-flash / google-aistudio…）", "text"],
    ["base_url", "base_url（留空 = 借 provider 在线后端）", "text"],
    ["key_path", "key 文件路径（留空 = 借 provider）", "text"],
    ["proxy", "proxy（留空 = 借 provider）", "text"],
    ["ctx", "ctx（标注用）", "number"],
    ["note", "说明", "text"],
  ],
};

const REG_GROUP_TITLE = { router: "Router · 规则自动选档" };
const stateApis = { groups: new Set(), sel: new Set(), filter: "" };

function regGroupOf(cfg) {
  if (cfg.backend === "router" || cfg.backend === "auto") return "router";
  if (cfg.backend === "online") {
    if (cfg.group) return "online-group|" + String(cfg.group);
    let host = "unknown";
    try { host = new URL(String(cfg.base_url || "")).host || "unknown"; } catch { /* 保持 unknown */ }
    return "online|" + host;
  }
  return "local|" + String(cfg.backend || "static");
}

async function regMeta(op, name, extra) {
  const body = Object.assign({ op, name }, extra || {});
  const res = await jsonFetch("/api/ui/registry", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return res;
}

function renderGroupsChips() {
  const reg = state.registry?.registry || {};
  const groups = reg.online_groups || [];
  const tpls = Object.keys(reg.templates || {});
  const el = $("#groups-chips");
  if (el) {
    el.innerHTML = groups.length
      ? groups.map((g) => `<span class="chip"><b>${esc(g)}</b><button class="mini warn" data-gdel="${esc(g)}">×</button></span>`).join(" ")
      : '<span class="hint">（暂无命名组，在线模型按 host 自动分组）</span>';
  }
  // 模板单独一行，避免与在线组 chip 混排、层级不清
  const row = $("#tpls-row");
  const tplEl = $("#tpls-chips");
  if (tplEl) {
    tplEl.innerHTML = tpls.length
      ? tpls.map((t) => `<span class="chip"><b>${esc(t)}</b><button class="mini warn" data-tpldel="${esc(t)}">×</button></span>`).join(" ")
      : "";
  }
  if (row) row.hidden = !tpls.length;
}

function accChip(name) {
  const reg = state.registry?.registry || {};
  for (const pv of Object.values(reg.providers || {})) {
    const accs = pv.accounts
    if (Array.isArray(accs) && accs.length && name in (pv.models || {})) {
      const labels = accs.map((a) => esc(String(a.name || "帐号"))).join(" / ")
      return ` <span class="pill" title="多帐号轮询：${labels}">${accs.length} 帐号</span>`
    }
  }
  return ""
}

function regRow(name, cfg, runtime) {
  const rt = runtime[name] || {};
  const isRouter = cfg.backend === "router" || cfg.backend === "auto";
  const isOnline = cfg.backend === "online";
  const pb = rt.probe;
  const probeTxt = pb ? (pb.ok ? `探活✓ ${pb.status} · ${pb.ms}ms` : `探活✗ ${pb.status || "—"}${pb.error ? " " + String(pb.error).slice(0, 40) : ""}`) : "";
  const status = isRouter
    ? "自动规则"
    : isOnline ? (probeTxt || "online") : rt.alive ? (rt.port ? `运行中 :${rt.port}` : "已加载") : "未启动";
  let desc = cfg.note || (cfg.path ? String(cfg.path).replace(/^~\//, "~/") : (cfg.base_url ? String(cfg.base_url).replace(/^https?:\/\//, "") : ""));
  if (isRouter) desc = `tiers ${Array.isArray(cfg.tiers) ? cfg.tiers.join(",") : "—"}${Array.isArray(cfg.prefer) && cfg.prefer.length ? " · prefer " + cfg.prefer.join(",") : ""}`;
  return `<tr>
    <td class="chk"><input type="checkbox" data-sel="${esc(name)}" aria-label="选择 ${esc(name)}"${stateApis.sel.has(name) ? " checked" : ""}></td>
    <td class="mono">${esc(name)}${name === regDefault() ? " " + pill("default", "accent") : ""}</td>
    <td>${isRouter ? "router" : esc(cfg.backend || "?")}</td>
    <td>${cfg.ctx ? esc(fmtCtx(cfg.ctx)) : "—"}</td>
    <td class="hint"><span class="apis-desc" title="${esc(desc || "")}">${esc(desc || "—")}</span>${accChip(name)}</td>
    <td>${esc(status)}</td>
    <td class="row-acts">
      ${!isRouter && !isOnline ? `<button class="mini" data-reg="${esc(name)}" data-op="start" aria-label="启动 ${esc(name)}">启动</button><button class="mini" data-reg="${esc(name)}" data-op="stop" aria-label="停止 ${esc(name)}">停止</button>` : ""}
      ${isOnline ? `<button class="mini" data-reg="${esc(name)}" data-op="test" aria-label="测试 ${esc(name)}">测试</button>` : ""}
      <button class="mini" data-reg="${esc(name)}" data-op="edit" aria-label="编辑 ${esc(name)}">编辑</button>
      <button class="mini warn" data-reg="${esc(name)}" data-op="del" aria-label="删除 ${esc(name)}">删除</button>
    </td></tr>`;
}

function regDefault() {
  return state.registry?.registry?.default;
}

function renderApis() {
  const reg = state.registry?.registry || {};
  const runtime = state.registry?.runtime || {};
  const q = stateApis.filter.trim().toLowerCase();
  const match = (n, c) => !q || `${n} ${c.backend || ""} ${c.note || ""} ${c.base_url || ""} ${c.group || ""}`.toLowerCase().includes(q);
  const groups = new Map();
  for (const [name, cfg] of Object.entries(reg.models || {})) {
    if (!match(name, cfg)) continue;
    const g = regGroupOf(cfg);
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push([name, cfg]);
  }
  const rank = (g) => (g === "router" ? 0 : g.startsWith("local") ? 1 : g.startsWith("online-group") ? 2 : 3);
  const order = [...groups.keys()].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
  const rows = order.map((g) => {
    let title = g.startsWith("online-group") ? "在线组 · " + g.slice("online-group|".length)
      : g.startsWith("online|") ? "在线 · " + providerDisplayName(g.slice(7)) : "本地 · " + g.slice(6);
    const named = g.startsWith("online-group");
    const gname = g.slice("online-group|".length);
    // 整条左侧（三角 + 文字 + 计数）可点击展开/收起
    let html = `<tr class="grp"><td colspan="7"><span class="grp-toggle" data-grp="${esc(g)}" role="button" tabindex="0" aria-expanded="${!stateApis.groups.has(g)}"><span class="grp-tri">${stateApis.groups.has(g) ? "▸" : "▾"}</span> ${esc(title)} <span class="hint">(${groups.get(g).length})</span></span>`;
    if (named) html += ` <span class="grp-acts"><button class="mini" data-gedit="${esc(gname)}" title="改名">编辑</button><button class="mini" data-gclone="${esc(gname)}" title="克隆此组">克隆</button><button class="mini warn" data-gdel="${esc(gname)}">删除组</button></span>`;
    html += `</td></tr>`;
    if (!stateApis.groups.has(g)) html += groups.get(g).map(([n, c]) => regRow(n, c, runtime)).join("");
    return html;
  });
  $("#apis-body").innerHTML = rows.join("") || emptyRow(7, "无后端模型");
  renderGroupsChips();
  $("#apis-selall").checked = stateApis.sel.size > 0 && stateApis.sel.size === Object.keys(reg.models || {}).length;
  renderBulkBar();
  const imgRows = Object.entries(reg.image_models || {}).map(([name, cfg]) => {
    const provider = cfg.provider || cfg.backend || "—";
    const keyState = cfg.key_path ? "自带 key" : (cfg.use_provider_key ? "借 provider" : "无 key");
    return `<tr>
      <td class="mono">${esc(name)}</td>
      <td>${esc(typeof provider === "string" ? providerDisplayName(provider) : String(provider))}</td>
      <td class="hint">${esc(cfg.note || "—")}</td>
      <td>${esc(keyState)}</td>
      <td class="row-acts">
        <button class="mini" data-reg="${esc(name)}" data-op="edit" data-img="1" aria-label="编辑 ${esc(name)}">编辑</button>
        <button class="mini warn" data-reg="${esc(name)}" data-op="del" data-img="1" aria-label="删除 ${esc(name)}">删除</button>
      </td></tr>`;
  });
  $("#apis-img-body").innerHTML = imgRows.join("") || '<tr><td colspan="5" class="empty">无图像模型</td></tr>';
}

function renderBulkBar() {
  const n = stateApis.sel.size;
  $("#apis-bulk")?.classList.toggle("has-sel", n > 0);
  $("#apis-bulk-txt").textContent = n ? `已选 ${n} · 可批量归组 / 探活 / 删除` : "勾选行后可批量操作";
  ["#apis-bulk-probe", "#apis-bulk-group-btn", "#apis-bulk-del", "#apis-bulk-clear", "#apis-bulk-group"].forEach((s) => {
    const el = $(s); if (el) el.disabled = n === 0;
  });
  const gsel = $("#apis-bulk-group");
  if (gsel) {
    const prev = gsel.value;
    const groups = state.registry?.registry?.online_groups || [];
    gsel.innerHTML = '<option value="">— 选择在线组 —</option>'
      + groups.map((g) => `<option value="${esc(g)}">${esc(g)}</option>`).join("")
      + '<option value="__none__">移出所有组</option>';
    if ([...gsel.options].some((o) => o.value === prev)) gsel.value = prev;
  }
}

function regSectionOf(img) {
  return img ? "image_models" : "models";
}

async function refreshRegistry() {
  try {
    state.registry = await jsonFetch("/api/ui/registry");
    state.registryAt = Date.now();
    const modeSel = $("#tool-mode");
    const mode = state.registry?.registry?.tool_mode || "inject";
    if (modeSel && modeSel.value !== mode) modeSel.value = mode;
    if (state.nav === "providers" || state.nav === "apis") {
      renderApis();
      refreshProviderCards().catch(() => {});
    }
  } catch {
    /* 保留旧数据 */
  }
}

const REG_SELECT_OPTS = {
  proxy_mode: PROXY_MODES.map((m) => [m, PROXY_MODE_LABELS[m]]),
};

const REG_FIELD_HTML5 = {
  base_url: { pattern: "https?://.+", title: "须以 http:// 或 https:// 开头" },
  proxy: { pattern: "(https?|socks5)://.+", title: "须以 http(s):// 或 socks5:// 开头" },
  ctx: { min: "1", title: "须为正整数" },
};

function regFieldHtml([k, label, kind], preVal) {
  if (kind === "select") {
    const optsDef = REG_SELECT_OPTS[k] || [];
    const val = optsDef.some(([v]) => v === preVal) ? preVal : (optsDef[0] || [""])[0];
    const opts = optsDef.map(([v, text]) => `<option value="${esc(v)}"${v === val ? " selected" : ""}>${esc(text)}</option>`).join("");
    const hint = k === "proxy_mode" ? `<span class="hint" data-pmode-hint>${esc(proxyModeHint(val, ""))}</span>` : "";
    return `<div class="frow"><label>${esc(label)}</label><select data-k="${k}" data-kind="select">${opts}</select>${hint}</div>`;
  }
  if (kind === "group") {
    const opts = (state.registry?.registry?.online_groups || []).map((g) => `<option value="${esc(g)}"></option>`).join("");
    return `<div class="frow"><label>${esc(label)}</label><input data-k="${k}" list="group-list" value="${esc(preVal)}"/><datalist id="group-list">${opts}</datalist></div>`;
  }
  const html5 = REG_FIELD_HTML5[k] || {};
  const attrs = Object.entries(html5).map(([a, v]) => `${a}="${esc(v)}"`).join(" ");
  const type = kind === "number" ? "number" : "text";
  const keyHintSpan = k === "key_path" ? '<span class="key-hint"></span>' : "";
  return `<div class="frow"><label>${esc(label)}</label><input data-k="${k}" data-kind="${kind}" type="${type}" value="${esc(preVal)}" ${attrs}/>${keyHintSpan}</div>`;
}

function openRegModal(kind, name, img) {
  const section = regSectionOf(img);
  const cfg = (state.registry?.registry?.[section] || {})[name] || {};
  const rawType = cfg.backend === "router" || cfg.backend === "auto" ? "router" : (cfg.backend || "online");
  const type = img ? "image" : rawType;
  const isEdit = kind === "edit";
  const form = $("#modal-form");
  const prefill = (k) => (Array.isArray(cfg[k]) ? cfg[k].join(",") : (cfg[k] ?? ""));
  const prots = Object.keys(state.registry?.registry?.providers || {});
  const nrOn = state.plugins?.nekorouter;
  const typeLabel = { online: "online（在线 HTTP）", llama: "llama（本地 GGUF）", router: "router（规则自动选档）", image: "image" };
  $("#modal-title").textContent = `${isEdit ? "编辑" : "添加"} ${section === "image_models" ? "图像模型" : "后端模型"}${name ? ` · ${name}` : ""}`;
  const tpls = Object.keys(state.registry?.registry?.templates || {});
  const tplPanel = (!img && !isEdit) ? `
    <div class="tpl-panel">
      <div class="tpl-row">
        <label>模板</label>
        <select id="tpl-select"><option value="">— 选择已存模板 —</option>${tpls.map((t) => `<option value="${esc(t)}">${esc(t)}</option>`).join("")}</select>
        <button type="button" class="mini" id="tpl-apply">采用</button>
        <button type="button" class="mini" id="tpl-save">存当前为模板</button>
      </div>
      <div class="tpl-row">
        <label>opencode 目录</label>
        <input id="oc-q" placeholder="搜索真实 ctx（如 gemini-2.5-flash / sensenova / kimi-k3）" size="34"/>
        <button type="button" class="mini" id="oc-search">检索填入</button>
      </div>
      <div class="tpl-row">
        <label>提供者</label>
        <select id="reg-provider-quick">
          <option value="">— 自定义（手填 base_url） —</option>
          ${prots.map((pid) => `<option value="${esc(pid)}">${esc(providerDisplayName(pid))}</option>`).join("")}
          ${nrOn ? '<option value="__nr__">NekoRouter · OpenCode Free（插件）</option>' : ""}
        </select>
        <span class="hint" id="reg-provider-note"></span>
      </div>
      <div id="tpl-preview" class="tpl-preview" hidden></div>
      <div id="oc-res" class="tpl-res" hidden></div>
    </div>` : "";
  form.innerHTML = `
    ${img ? "" : `
    <div class="frow"><label>类型</label>
      <select name="backend" data-fields>
        ${["online", "llama", "router"].map((t) => `<option value="${t}"${t === type ? " selected" : ""}>${typeLabel[t]}</option>`).join("")}
      </select>
    </div>`}
    ${tplPanel}
    <div class="frow"><label>名称</label><input name="name" value="${esc(name)}" ${isEdit ? "disabled" : ""} required/></div>
    <div class="frows" data-frows>${(REG_FIELD_DEFS[type] || []).map(([k, label, kind]) => regFieldHtml([k, label, kind], prefill(k))).join("")}</div>
    ${!img ? '<div class="fhint">后端键 <code>backend</code> 自动填为所选类型（router→router+kind:auto）；空值字段不写入。</div>' : ""}
    <div class="factions">
      <button type="button" class="btn" data-modal-close>取消</button>
      <button type="submit" class="btn primary">${isEdit ? "保存" : "添加"}</button>
    </div>`;
  // 绕行提示：always 需要 proxy（provider 基座或手填 proxy 均可）
  const currentProxy = () => {
    const provs = state.registry?.registry?.providers || {};
    const quick = $("#reg-provider-quick");
    const pid = (quick && quick.value && quick.value !== "__nr__") ? quick.value : (cfg.provider || "");
    return (pid && provs[pid]?.proxy) || cfg.proxy || "";
  };
  const syncProxyModeHint = () => {
    const sel = form.querySelector("select[data-k='proxy_mode']");
    const hint = form.querySelector("[data-pmode-hint]");
    if (sel && hint) hint.textContent = proxyModeHint(sel.value, currentProxy());
  };
  form.querySelector("select[data-k='proxy_mode']")?.addEventListener("change", syncProxyModeHint);
  syncProxyModeHint();
  const pq = $("#reg-provider-quick");
  if (pq) pq.addEventListener("change", async () => {
    const note = $("#reg-provider-note");
    const setF = (k, val) => { const el = form.querySelector(`[data-k="${k}"]`); if (el) el.value = val; };
    if (pq.value === "__nr__") {
      setF("base_url", "https://opencode.ai/zen/v1");
      setF("key_path", "");
      if (note) note.textContent = "Zen 反代：免费模型 key=public；模型见下";
      try {
        const st = await jsonFetch("/api/plugins/nekorouter/status");
        const ms = st.config?.models || [];
        const box = $("#oc-res");
        if (box && ms.length) {
          box.hidden = false;
          box.innerHTML = ms.slice(0, 12).map((m) => `<button type="button" class="mini tpl-item" data-nrmodel="${esc(m.id)}" title="${esc(m.name || m.id)}">${esc(m.name || m.id)}</button>`).join("");
        }
      } catch { /* 插件停用则忽略 */ }
    } else if (pq.value) {
      const pv = state.registry?.registry?.providers?.[pq.value] || {};
      setF("base_url", pv.base_url || "");
      setF("key_path", pv.key_path || "");
      if (note) note.textContent = `已带入 ${pq.value} 的 base_url / key_path`;
    } else if (note) {
      note.textContent = "";
    }
  });
  form.addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-nrmodel]");
    if (!b) return;
    const m = b.dataset.nrmodel;
    const nm = form.querySelector("input[data-k=name]");
    if (nm && !nm.value) nm.value = m;
    const um = form.querySelector("input[data-k=upstream_model]");
    if (um) um.value = m;
  });
  const collectFields = () => {
    const out = {};
    form.querySelectorAll("input[data-k], select[data-k]").forEach((i) => {
      const k = i.dataset.k;
      if (i.tagName === "SELECT") {
        if (i.value) out[k] = i.value;
        return;
      }
      const v = i.value.trim();
      if (v === "") return;
      out[k] = i.dataset.kind === "number" ? Number(v) : v;
    });
    return out;
  };
  if (!img) {
    form.querySelector("[data-fields]").addEventListener("change", (ev) => {
      const t = ev.target.value;
      const box = form.querySelector("[data-frows]");
      if (!box) return;
      // 先快照用户在当前字段里已输入的值，切类型后把同名键回填（减少误解：切换不丢失同名项）
      const keep = {};
      box.querySelectorAll("input[data-k], select[data-k]").forEach((i) => { if (i.value.trim()) keep[i.dataset.k] = i.value; });
      box.innerHTML = (REG_FIELD_DEFS[t] || []).map(([k, label, kind]) => regFieldHtml([k, label, kind], keep[k] ?? prefill(k))).join("");
    });
  }
  if (tplPanel) {
    const applyTemplate = (fields, backendType, nameHint) => {
      if (backendType) { const sel = form.querySelector("select[name=backend]"); if (sel && ["online", "llama", "router"].includes(backendType)) sel.value = backendType; }
      form.querySelectorAll("input[data-k]").forEach((i) => { if (fields[i.dataset.k] !== undefined) i.value = Array.isArray(fields[i.dataset.k]) ? fields[i.dataset.k].join(",") : String(fields[i.dataset.k]); });
      // 新增时补名称（编辑时名称字段 disabled，不覆盖）：模板名或上游模型名
      const nameInput = form.querySelector('input[name="name"]');
      if (nameHint && nameInput && !nameInput.disabled && !nameInput.value.trim()) nameInput.value = nameHint;
      // key_path 填入后刷新提示（运行时调用，checkKeyPath 已初始化）
      if (fields.key_path !== undefined && typeof checkKeyPath === "function") checkKeyPath();
      toast("已填入");
    };
    $("#tpl-apply").addEventListener("click", () => {
      const sel = $("#tpl-select");
      const t = sel.value;
      if (!t) { toast("先选一个模板", "error"); return; }
      const tpl = (state.registry?.registry?.templates || {})[t];
      if (!tpl) return;
      applyTemplate(tpl.fields || {}, tpl.type, t);
    });
    const renderTplPreview = () => {
      const sel = $("#tpl-select");
      const t = sel.value;
      const box = $("#tpl-preview");
      if (!box) return;
      if (!t) { box.hidden = true; box.innerHTML = ""; return; }
      const tpl = (state.registry?.registry?.templates || {})[t];
      if (!tpl) { box.hidden = true; return; }
      const f = tpl.fields || {};
      const rows = [
        ["base_url", f.base_url], ["upstream_model", f.upstream_model],
        ["key_path", f.key_path], ["proxy", f.proxy], ["ctx", f.ctx],
        ["model_prefix", f.model_prefix], ["在线组", f.group], ["note", f.note],
      ].filter(([, v]) => v !== undefined && v !== "");
      box.innerHTML = `<div class="tpl-preview-title">模板「${esc(t)}」将填 ${rows.length} 项${tpl.note ? ` · ${esc(tpl.note)}` : ""}</div>`
        + rows.map(([k, v]) => `<div class="tpl-preview-row"><span class="k">${esc(k)}</span><span class="v">${esc(String(v))}</span></div>`).join("");
      box.hidden = rows.length === 0;
    };
    $("#tpl-select").addEventListener("change", renderTplPreview);
    renderTplPreview();
    $("#tpl-save").addEventListener("click", async () => {
      const n = await askText("模板名称", "", "如 google-gemini-flash");
      if (!n) return;
      const fields = collectFields();
      fields.name = form.querySelector("input[name=name]")?.value.trim() || "";
      const backend = form.querySelector("select[name=backend]")?.value || "online";
      try {
        await regMeta("save-template", n.trim(), { type: img ? "image" : backend, fields, note: form.querySelector("input[data-k=note]")?.value || "" });
        toast(`模板 ${n.trim()} 已保存`);
        refreshRegistry();
      } catch (err) { toast(`保存模板失败：${err.message}`, "error"); }
    });
    const searchCatalog = async () => {
      const q = $("#oc-q").value.trim();
      if (!q) { toast("输入要检索的模型/provider", "error"); return; }
      $("#oc-res").hidden = false;
      $("#oc-res").innerHTML = '<span class="hint">检索中…</span>';
      try {
        const d = await jsonFetch(`/api/ui/opencode-catalog?q=${encodeURIComponent(q)}&limit=8`);
        if (!d.items.length) { $("#oc-res").innerHTML = '<span class="hint">无匹配</span>'; return; }
        $("#oc-res").innerHTML = d.items.map((i) =>
          `<button type="button" class="mini tpl-item" data-provider="${esc(i.provider)}" data-model="${esc(i.model)}" data-ctx="${i.ctx ?? ""}" data-note="${esc(i.provider)}·${esc(i.model_name)} ${esc(i.note)}" data-keyenv="${esc((i.key_env || []).join("/"))}" data-keyhint="${esc(i.key_hint || "")}">${esc(i.provider)}/${esc(i.model)} <span class="hint">ctx=${i.ctx ? fmtCtx(i.ctx) : "?"} out=${i.output ? fmtCtx(i.output) : "?"}${i.key_hint ? " · key已备" : ""}</span></button>`
        ).join(" ");
        // 按 catalog provider 名推断已有端点/密钥（基于当前 registry providers 的 base_url）
        const inferProviderCfg = (prov, model) => {
          const p = prov.toLowerCase(), m = model.toLowerCase();
          const regs = state.registry?.registry?.providers || {};
          const hint = [
            ["sensenova", "sensenova"], ["agnes", "agnes"],
            ["google", "generativelanguage"], ["gemini", "generativelanguage"], ["gemma", "generativelanguage"],
          ];
          let pid = hint.find(([k]) => p.includes(k) || m.includes(k))?.[1];
          if (!pid) pid = Object.keys(regs).find((id) => id.toLowerCase().includes(p) || p.includes(id.split("-")[0]));
          const found = pid ? Object.values(regs).find((x) => String(x?.id || "").toLowerCase() === pid || JSON.stringify(x).toLowerCase().includes(pid)) : null;
          if (found) return { base_url: found.base_url || "", key_path: found.key_path || "" };
          return {};
        };
        $("#oc-res").querySelectorAll(".tpl-item").forEach((b) => b.addEventListener("click", () => {
          const typeSel = form.querySelector("select[name=backend]");
          if (typeSel && typeSel.value !== "online") typeSel.value = "online";
          const inferred = inferProviderCfg(b.dataset.provider || "", b.dataset.model);
          const merged = {
            base_url: inferred.base_url || undefined,
            upstream_model: b.dataset.model,
            ctx: b.dataset.ctx || undefined,
            key_path: inferred.key_path || b.dataset.keyhint || undefined,
            note: `${b.dataset.note}（key env: ${b.dataset.keyenv || "?"}）`.trim(),
          };
          if (!inferred.base_url) merged.note += " · ⚠ 需手填 base_url（此 provider 尚无已知端点）";
          applyTemplate(merged, "online", b.dataset.model);
        }));
      } catch (err) { $("#oc-res").innerHTML = `<span class="hint">检索失败：${esc(err.message)}</span>`; }
    };
    $("#oc-search").addEventListener("click", searchCatalog);
    $("#oc-q")?.addEventListener("keydown", (ev) => { if (ev.key === "Enter") searchCatalog(); });
  }
  const keyInput = form.querySelector('input[data-k="key_path"]');
  const keyHint = keyInput?.parentElement.querySelector(".key-hint");
  const checkKeyPath = async () => {
    if (!keyInput || !keyHint) return true;
    const v = keyInput.value.trim();
    if (!v) { keyHint.textContent = ""; keyHint.className = "key-hint"; return true; }
    // 分号/逗号分隔多 key 路径：逐个检查，显示 N/M 可用 + 轮转说明
    const paths = [...new Set(v.split(/[;,]/).map((p) => p.trim()).filter(Boolean))];
    try {
      const results = await Promise.all(paths.map((p) => jsonFetch(`/api/ui/check-key?path=${encodeURIComponent(p)}`).catch(() => ({ exists: false }))));
      const ok = results.filter((r) => r.exists).length;
      if (paths.length === 1) {
        if (ok) { keyHint.textContent = `✓ key 文件存在（${results[0].bytes ?? "?"}B ${results[0].mode || ""}）`; keyHint.className = "key-hint ok"; return true; }
        keyHint.textContent = "⚠ key 文件不存在（保存前请确认路径，否则鉴权会静默失败）";
        keyHint.className = "key-hint warn";
        return false;
      }
      keyHint.textContent = ok ? `✓ ${ok}/${paths.length} key 可用 · 429/401 自动轮转` : `⚠ ${paths.length} 个 key 路径全部不可用`;
      keyHint.className = ok === paths.length ? "key-hint ok" : "key-hint warn";
      return ok > 0;
    } catch { keyHint.textContent = ""; keyHint.className = "key-hint"; return true; }
  };
  keyInput?.addEventListener("change", checkKeyPath);
  keyInput?.addEventListener("blur", checkKeyPath);
  form.onsubmit = async (ev) => {
    ev.preventDefault();
    const nameVal = (form.querySelector("input[name=name]")?.value || "").trim();
    const backendType = img ? null : (form.querySelector("select[name=backend]")?.value || "online");
    const out = collectFields();
    // proxy_mode 是 provider 级字段：不进模型 cfg（模型 cfg 走 update-model，provider 基座另写，同源见网络页）
    const proxyMode = out.proxy_mode;
    delete out.proxy_mode;
    if (out.alias && typeof out.alias === "string") {
      out.alias = out.alias.split(",").map((s) => s.trim()).filter(Boolean);
    }
    if (backendType === "router") {
      out.backend = "router";
      out.kind = "auto";
      out.tiers = String(out.tiers || "").split(",").map((s) => s.trim()).filter(Boolean);
      if (out.prefer) out.prefer = String(out.prefer).split(",").map((s) => s.trim()).filter(Boolean);
      else delete out.prefer;
    } else if (backendType === "llama") {
      out.backend = "llama";
    } else {
      out.backend = "online";
    }
    if (img) delete out.backend;
    if (out.key_path && keyHint && keyHint.classList.contains("warn")) {
      const goOn = await askConfirm(`key 文件「${out.key_path}」当前不存在，保存后鉴权会静默失败。仍要保存吗？`, { okText: "仍要保存" });
      if (!goOn) return;
    }
    const op = `${isEdit ? "update" : "add"}-${img ? "image-" : ""}model`;
    try {
      const res = await jsonFetch("/api/ui/registry", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ op, name: nameVal, cfg: out }),
      });
      toast(`${res.op} ${res.name} ok${res.backup ? "（已备份）" : ""}`);
      closeOverlay($("#modal"));
      await refreshRegistry();
      if (proxyMode && backendType === "online") await saveProviderProxyMode(nameVal, out, proxyMode);
      refreshOverview();
    } catch (err) {
      toast(`保存失败：${err.message}`, "error");
    }
  };
  openOverlay($("#modal"), "input[name=name]");
}

/** 提供者编辑器里的绕行模式：写 provider 基座（与网络页同一端点，P8）。 */
async function saveProviderProxyMode(modelName, cfgOut, mode) {
  const reg = (state.registry && state.registry.registry) || {};
  const provs = reg.providers || {};
  const pid = (reg.models && reg.models[modelName] && reg.models[modelName].provider)
    || Object.entries(provs).find(([, pv]) => pv.base_url === cfgOut.base_url && String(pv.key_path || "") === String(cfgOut.key_path || ""))?.[0]
    || null;
  if (!pid || !provs[pid]) {
    toast("未识别提供者：绕行规则未写入（可在网络页设置）", "error");
    return;
  }
  try {
    await jsonFetch("/api/ui/providers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ op: "update", name: pid, cfg: providerProxyModeCfg(provs[pid], mode) }),
    });
    toast(`${provs[pid].provider_display_name || pid} 绕行规则：${PROXY_MODE_LABELS[normalizeProxyMode(mode)]}`, "ok");
    await refreshRegistry();
  } catch (err) {
    toast(`绕行规则保存失败：${err.message}`, "error");
  }
}

async function delReg(name, img) {
  const okDel = await askConfirm(`删除 ${name}？registry 会先自动备份。`, { okText: "删除", danger: true });
  if (!okDel) return;
  const op = img ? "remove-image-model" : "remove-model";
  try {
    const res = await jsonFetch("/api/ui/registry", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ op, name }),
    });
    toast(`${op} ${name} ok（备份 ${res.backup.split("/").pop()}）`);
    stateApis.sel.delete(name);  // 清理幽灵选择项，避免批量操作命中已删模型
    await refreshRegistry();
    refreshOverview();
  } catch (err) {
    toast(`删除失败：${err.message}`, "error");
  }
}



/* --------------------------------------------------- t937：分组 / 提供者视图 */

/** 钥匙页与提供者页共享的视图态（由 GET /api/ui/keys 与 /api/ui/providers 填充）。 */
const stateKeys = { rows: [], providers: [], groups: [] };

/** 提供者元素归一：兼容新对象形状与旧字符串 id 列表（后端契约未落地时保守回退）。 */
export function normalizeProviderEntry(p, fallbackId = "") {
  if (typeof p === "string") return { id: p, label: p, group: "", enabled: true, builtin: false };
  const id = String((p && p.id) || fallbackId || "");
  const label = String((p && (p.label || p.provider_display_name || p.display_name)) || id);
  return {
    id,
    label,
    group: String((p && (p.provider_group || p.group)) || ""),
    enabled: !(p && p.enabled === false),
    builtin: Boolean(p && p.builtin),
  };
}

export function normalizeProviders(list, keysRows = []) {
  const out = new Map();
  for (const p of Array.isArray(list) ? list : []) {
    const e = normalizeProviderEntry(p);
    if (e.id) out.set(e.id, e);
  }
  // 旧形状兜底：providers 只给字符串时，用 keys 行里的 provider 补齐
  for (const k of keysRows || []) {
    if (k && k.provider && !out.has(k.provider)) out.set(k.provider, normalizeProviderEntry(k.provider));
  }
  return [...out.values()].sort((a, b) => a.label.localeCompare(b.label) || a.id.localeCompare(b.id));
}

export function normalizeGroups(groups) {
  return (Array.isArray(groups) ? groups : []).map((g) => (typeof g === "string"
    ? { id: g, name: g }
    : { id: String((g && (g.id ?? g.name)) || ""), name: String((g && (g.name ?? g.id)) || "") }))
    .filter((g) => g.id);
}

/** option 文本：别名优先；label==id（无别名）才显示 id。 */
export function providerOptionLabel(p) {
  return p && p.label && p.label !== p.id ? p.label : String((p && p.id) || "");
}

/** 下拉分组：groups 原序 + 未分组（id=""）末尾；空组不进下拉。 */
export function groupProviderOptions(groups, providers) {
  const gs = normalizeGroups(groups);
  const byGroup = new Map(gs.map((g) => [g.id, []]));
  const loose = [];
  for (const p of normalizeProviders(providers)) {
    const item = { id: p.id, label: providerOptionLabel(p) };
    (byGroup.get(p.group) || loose).push(item);
  }
  const out = gs.map((g) => ({ id: g.id, name: g.name, providers: byGroup.get(g.id) }))
    .filter((g) => g.providers.length);
  if (loose.length) out.push({ id: "", name: "未分组", providers: loose });
  return out;
}

export function providerOptgroupsHtml(groups, providers, selected = "") {
  return groupProviderOptions(groups, providers).map((g) => `<optgroup label="${esc(g.name)}">${
    g.providers.map((p) => `<option value="${esc(p.id)}"${p.id === selected ? " selected" : ""}>${esc(p.label)}</option>`).join("")
  }</optgroup>`).join("");
}

/** 提供者卡片：合并 GET /api/ui/providers 的基座字段与 /api/ui/keys 的元信息。 */
export function providerCards(providersView, keysProviders) {
  const meta = new Map(normalizeProviders(keysProviders).map((p) => [p.id, p]));
  const out = [];
  for (const [pid, raw] of Object.entries(providersView || {})) {
    const r = raw || {};
    const card = normalizeProviderEntry({
      id: pid,
      provider_display_name: r.provider_display_name || r.display_name,
      provider_group: r.provider_group,
      enabled: r.enabled,
      builtin: r.builtin,
    }, pid);
    const k = meta.get(pid);
    if (k) {
      if (!card.group) card.group = k.group;
      if (r.enabled === undefined) card.enabled = k.enabled;
      if (r.builtin === undefined) card.builtin = k.builtin;
    }
    card.raw = r;
    card.model_count = Object.keys(r.models || {}).length;
    out.push(card);
  }
  return out.sort((a, b) => a.label.localeCompare(b.label) || a.id.localeCompare(b.id));
}

/** 编辑用 cfg：update 是整对象替换，去掉只读/计算字段，保留 accounts/retry 等基座字段。 */
export function providerCfgForUpdate(raw) {
  const cfg = { ...(raw || {}) };
  for (const k of ["models", "health", "overrides", "builtin", "id", "count", "model_count"]) delete cfg[k];
  return cfg;
}

async function provApi(payload) {
  return jsonFetch("/api/ui/providers", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
}

export function renderProviderList() {
  const body = $("#prov-body");
  if (!body) return;
  const cards = providerCards(state.providers?.providers, stateKeys.providers);
  const q = ($("#prov-search")?.value || "").trim().toLowerCase();
  const shown = cards.filter((c) => !q
    || `${c.label} ${c.id} ${c.group} ${c.raw?.base_url || ""}`.toLowerCase().includes(q));
  body.innerHTML = shown.map((c) => {
    const groupName = stateKeys.groups.find((g) => g.id === c.group)?.name || c.group || "未分组";
    return `<tr>
      <td><span class="prov-name">${esc(c.label)}${c.label !== c.id ? `<code class="mono-sm">${esc(c.id)}</code>` : ""}</span></td>
      <td>${c.builtin ? '<span class="pill">内置</span>' : '<span class="pill">自定义</span>'}</td>
      <td>${esc(groupName)}</td>
      <td class="mono-sm">${esc(c.raw?.base_url || "—")}</td>
      <td>${c.model_count}</td>
      <td>${c.enabled ? pill("启用", "ok") : pill("禁用", "warn")}</td>
      <td class="ta-r">
        <button class="mini" type="button" data-ptoggle="${esc(c.id)}">${c.enabled ? "禁用" : "启用"}</button>
        <button class="mini" type="button" data-pedit="${esc(c.id)}">编辑</button>
        <button class="mini" type="button" data-pmodels="${esc(c.id)}">模型 ${c.model_count}</button>
        <button class="mini danger" type="button" data-pdel="${esc(c.id)}"${c.builtin ? ' disabled title="内置提供者不可删除，可禁用"' : ""}>删除</button>
      </td>
    </tr>`;
  }).join("") || emptyRow(7, "无提供者");
}

export async function refreshProviderCards() {
  try {
    state.providers = await jsonFetch("/api/ui/providers");
  } catch { /* 保留旧数据 */ }
  try {
    const d = await jsonFetch("/api/ui/keys");
    stateKeys.rows = d.keys || [];
    stateKeys.providers = normalizeProviders(d.providers, d.keys || []);
    stateKeys.groups = normalizeGroups(d.groups);
  } catch { /* 旧形状 / 离线兜底 */ }
  renderProviderList();
}

export function openProviderEditor(pid = "") {
  const ov = $("#prov-edit-modal");
  if (!ov) return;
  const isEdit = Boolean(pid);
  const raw = isEdit ? (state.providers?.providers || {})[pid] || {} : {};
  const meta = isEdit
    ? providerCards(state.providers?.providers, stateKeys.providers).find((c) => c.id === pid) || normalizeProviderEntry({ id: pid }, pid)
    : null;
  $("#pem-title").textContent = isEdit ? "编辑提供者" : "注册提供者";
  $("#pem-id").textContent = isEdit ? pid : "新建";
  const idInp = $("#pem-pid");
  idInp.value = pid;
  idInp.disabled = isEdit;
  idInp.required = !isEdit;
  $("#pem-name").value = raw.provider_display_name || raw.display_name || "";
  $("#pem-base").value = raw.base_url || "";
  $("#pem-key").value = raw.key_path || "";
  $("#pem-proxy").value = raw.proxy || "";
  $("#pem-proxy-mode").innerHTML = '<option value="">— 默认（inherit）—</option>'
    + PROXY_MODES.map((m) => `<option value="${m}"${(raw.proxy_mode || "") === m ? " selected" : ""}>${esc(PROXY_MODE_LABELS[m] || m)}</option>`).join("");
  $("#pem-group").innerHTML = '<option value="">未分组</option>'
    + stateKeys.groups.map((g) => `<option value="${esc(g.id)}"${(meta?.group || "") === g.id ? " selected" : ""}>${esc(g.name)}</option>`).join("");
  $("#pem-enabled").checked = isEdit ? meta.enabled !== false : true;
  $("#pem-status").textContent = "";
  ov.dataset.mode = isEdit ? "edit" : "add";
  ov.dataset.provider = pid;
  openOverlay(ov, isEdit ? "#pem-name" : "#pem-pid");
}

async function saveProviderEditor() {
  const ov = $("#prov-edit-modal");
  if (!ov) return;
  const isEdit = ov.dataset.mode === "edit";
  const pid = isEdit ? ov.dataset.provider : $("#pem-pid").value.trim();
  const status = $("#pem-status");
  if (!pid) { status.textContent = "提供者 ID 必填"; return; }
  const raw = isEdit ? (state.providers?.providers || {})[pid] || {} : {};
  const cfg = isEdit ? providerCfgForUpdate(raw) : { backend: "online" };
  const display = $("#pem-name").value.trim();
  if (display) cfg.provider_display_name = display; else delete cfg.provider_display_name;
  cfg.base_url = $("#pem-base").value.trim();
  cfg.key_path = $("#pem-key").value.trim();
  cfg.proxy = $("#pem-proxy").value.trim();
  const mode = $("#pem-proxy-mode").value;
  if (mode) cfg.proxy_mode = mode; else delete cfg.proxy_mode;
  cfg.provider_group = $("#pem-group").value;
  cfg.enabled = $("#pem-enabled").checked;
  try {
    const r = await provApi({ op: isEdit ? "update" : "add", name: pid, cfg });
    if (!r || r.error) {
      const msg = (r && r.error) || "保存失败";
      status.textContent = `失败：${msg}`;
      toast(msg, "error");
      return;
    }
    toast(isEdit ? `提供者 ${pid} 已保存` : `提供者 ${pid} 已注册`);
    closeOverlay(ov);
    await refreshProviderCards();
    await refreshRegistry();
  } catch (err) {
    status.textContent = `失败：${err.message}`;
    toast(`保存失败：${err.message}`, "error");
  }
}

function renderGroupManager() {
  const host = $("#pgm-rows");
  if (!host) return;
  host.innerHTML = stateKeys.groups.map((g) => `<div class="gm-row">
      <code class="mono">${esc(g.id)}</code>
      <input class="ctrl" type="text" data-pgm="${esc(g.id)}" value="${esc(g.name)}" aria-label="分组名 ${esc(g.name)}" maxlength="40">
      <button class="mini" type="button" data-pgm-save="${esc(g.id)}">保存</button>
      <button class="mini danger" type="button" data-pgm-del="${esc(g.id)}">删除</button>
    </div>`).join("") || '<p class="hint">尚无分组；在下方新增。</p>';
  const prev = $("#pgm-preview");
  if (prev) {
    prev.innerHTML = `<span class="hint">下拉预览</span> <select class="ctrl" aria-label="分组下拉预览">${
      providerOptgroupsHtml(stateKeys.groups, stateKeys.providers) || '<option value="">（无提供者）</option>'
    }</select>`;
  }
}

export function openProviderGroups() {
  const ov = $("#prov-groups-modal");
  if (!ov) return;
  $("#pgm-new").value = "";
  $("#pgm-status").textContent = "";
  renderGroupManager();
  openOverlay(ov, "#pgm-new");
}

function wireProviderGroups() {
  const ov = $("#prov-groups-modal");
  if (!ov) return;
  ov.addEventListener("click", async (ev) => {
    if (ev.target === ov || ev.target.closest("[data-pgm-close]")) { closeOverlay(ov); return; }
    const status = $("#pgm-status");
    if (ev.target.closest("#pgm-add")) {
      const name = $("#pgm-new").value.trim();
      if (!name) return toast("输入分组名", "warn");
      try {
        const r = await provApi({ op: "add-group", name });
        if (r && r.error) { status.textContent = `失败：${r.error}`; return toast(r.error, "error"); }
        toast(`分组 ${name} 已添加`);
        $("#pgm-new").value = "";
        await refreshProviderCards();
        renderGroupManager();
      } catch (err) { status.textContent = `失败：${err.message}`; toast(`添加失败：${err.message}`, "error"); }
      return;
    }
    const save = ev.target.closest("[data-pgm-save]");
    if (save) {
      const id = save.dataset.pgmSave;
      const old = stateKeys.groups.find((g) => g.id === id);
      const inp = ov.querySelector(`[data-pgm="${CSS.escape(id)}"]`);
      const name = (inp?.value || "").trim();
      if (!name) return toast("分组名不能为空", "warn");
      if (old && name === old.name) return;
      try {
        const r = await provApi({ op: "rename-group", id, name });
        if (r && r.error) { status.textContent = `失败：${r.error}`; return toast(r.error, "error"); }
        toast(`分组已改名为 ${name}`);
        await refreshProviderCards();
        renderGroupManager();
      } catch (err) { status.textContent = `失败：${err.message}`; toast(`改名失败：${err.message}`, "error"); }
      return;
    }
    const del = ev.target.closest("[data-pgm-del]");
    if (del) {
      const id = del.dataset.pgmDel;
      if (!(await askConfirm(`删除分组「${id}」？组内提供者将变为未分组。`, { okText: "删除分组", danger: true }))) return;
      try {
        const r = await provApi({ op: "remove-group", id });
        if (r && r.error) { status.textContent = `失败：${r.error}`; return toast(r.error, "error"); }
        toast("分组已删除");
        await refreshProviderCards();
        renderGroupManager();
      } catch (err) { status.textContent = `失败：${err.message}`; toast(`删除失败：${err.message}`, "error"); }
    }
  });
}

export function openProviderModels(pid) {
  const ov = $("#prov-models-modal");
  if (!ov) return;
  const raw = (state.providers?.providers || {})[pid] || {};
  const models = raw.models || {};
  $("#pmm-title").textContent = "提供者模型";
  $("#pmm-sub").textContent = `${providerDisplayName(pid)} · ${pid}`;
  $("#pmm-rows").innerHTML = Object.entries(models).map(([mid, m]) => `<div class="pmm-row">
      <code class="mono">${esc(mid)}</code>
      <span>${esc(m.provider_display || m.display_name || "—")}</span>
      <span class="hint">ctx ${esc(fmtCtx(m.ctx))}</span>
      <button class="mini" type="button" data-pmm-edit="${esc(mid)}">编辑</button>
    </div>`).join("") || '<p class="hint">该提供者暂无模型</p>';
  ov.dataset.provider = pid;
  openOverlay(ov, "[data-pmm-close]");
}

async function toggleProvider(pid) {
  const card = providerCards(state.providers?.providers, stateKeys.providers).find((c) => c.id === pid);
  const enabled = !(card && card.enabled !== false);
  try {
    const r = await provApi({ op: "set-enabled", name: pid, enabled });
    if (r && r.error) return toast(r.error, "error");
    toast(`提供者 ${pid} 已${enabled ? "启用" : "禁用"}`);
    await refreshProviderCards();
  } catch (err) { toast(`操作失败：${err.message}`, "error"); }
}

async function removeProvider(pid) {
  const card = providerCards(state.providers?.providers, stateKeys.providers).find((c) => c.id === pid);
  if (card && card.builtin) return toast("内置提供者不可删除，可禁用", "warn");
  if (!(await askConfirm(`删除提供者「${pid}」及其全部模型？`, { okText: "删除", danger: true }))) return;
  try {
    const r = await provApi({ op: "remove", name: pid, cascade: true });
    if (r && r.error) return toast(r.error, "error");
    toast(`提供者 ${pid} 已删除`);
    await refreshProviderCards();
    await refreshRegistry();
  } catch (err) { toast(`删除失败：${err.message}`, "error"); }
}

export function wireProvidersPage() {
  $("#prov-search")?.addEventListener("input", () => renderProviderList());
  $("#prov-add")?.addEventListener("click", () => openProviderEditor(""));
  $("#prov-groups-open")?.addEventListener("click", () => openProviderGroups());
  $("#prov-body")?.addEventListener("click", (ev) => {
    const t = ev.target.closest("[data-ptoggle],[data-pedit],[data-pmodels],[data-pdel]");
    if (!t) return;
    if (t.dataset.ptoggle) return toggleProvider(t.dataset.ptoggle);
    if (t.dataset.pedit) return openProviderEditor(t.dataset.pedit);
    if (t.dataset.pmodels) return openProviderModels(t.dataset.pmodels);
    if (t.dataset.pdel) return removeProvider(t.dataset.pdel);
  });
  const ov = $("#prov-edit-modal");
  if (ov) {
    ov.addEventListener("click", (ev) => {
      if (ev.target === ov || ev.target.closest("[data-pem-close]")) closeOverlay(ov);
    });
    $("#pem-save")?.addEventListener("click", saveProviderEditor);
    $("#pem-form")?.addEventListener("submit", (ev) => { ev.preventDefault(); saveProviderEditor(); });
  }
  wireProviderGroups();
  const pm = $("#prov-models-modal");
  if (pm) {
    pm.addEventListener("click", (ev) => {
      if (ev.target === pm || ev.target.closest("[data-pmm-close]")) { closeOverlay(pm); return; }
      const b = ev.target.closest("[data-pmm-edit]");
      if (!b) return;
      closeOverlay(pm);
      openRegModal("edit", b.dataset.pmmEdit, false);
    });
  }
}

/* ktest/kdel 按钮 dataset 编解码（审计 P2 #10：帐号名含 | 时 split("|") 错位）。
 * 各段 encodeURIComponent 后无 |，拼 `enc(p)|enc(a)`，读端 split("|") + 逐段解码即可安全还原；
 * 编码产物不含引号/<>/，可直接嵌 HTML 属性。纯函数，导出供 tests/ui/keypair.test.js 测。 */
export function keyBtnAttr(provider, account) {
  return `${encodeURIComponent(String(provider ?? ""))}|${encodeURIComponent(String(account ?? ""))}`;
}
export function parseKeyBtnAttr(dataset) {
  const [ep, ea] = String(dataset ?? "").split("|");
  const dec = (s) => { if (!s) return ""; try { return decodeURIComponent(s); } catch { return s; } };
  return [dec(ep), dec(ea)];
}

export async function refreshKeys() {
  const body = $("#keys-body");
  const sel = $("#keys-provider");
  if (!body) return;
  let rows = [];
  try {
    const data = await jsonFetch("/api/ui/keys");
    rows = data.keys || [];
    stateKeys.rows = rows;
    stateKeys.providers = normalizeProviders(data.providers, rows);
    stateKeys.groups = normalizeGroups(data.groups);
  } catch {
    rows = [];
  }
  if (sel) {
    const cur = sel.value;
    sel.innerHTML = `<option value="">全部提供者</option>` + providerOptgroupsHtml(stateKeys.groups, stateKeys.providers, cur);
    if (cur === "" || stateKeys.providers.some((p) => p.id === cur)) sel.value = cur;
  }
  const filt = sel ? sel.value : "";
  const shown = filt ? rows.filter((k) => k.provider === filt) : rows;
  body.innerHTML = shown.map((k) => {
    const label = k.provider_label || providerDisplayName(k.provider);
    const idHint = label !== k.provider ? ` <code class="mono-sm">${esc(k.provider)}</code>` : "";
    const pair = keyBtnAttr(k.provider, k.account);
    return `<tr>
      <td>${esc(label)}${idHint}</td>
      <td>${esc(k.account)}</td>
      <td class="mono-sm">${esc(k.key_path || "—")}</td>
      <td>${k.exists ? pill("在", "ok") : pill("缺", "err")}</td>
      <td>${Number(k.models) || 0}</td>
      <td class="ta-r">
        <button class="mini" type="button" data-ktest="${pair}">测试</button>
        <button class="mini" type="button" data-kedit="${pair}">编辑</button>
        <button class="mini danger" type="button" data-kdel="${pair}">删除</button>
      </td>
    </tr>`;
  }).join("") || emptyRow(6, "无钥匙");
}

export function openProviderNames() {
  const ov = $("#prov-name-modal"), host = $("#pnm-rows");
  if (!ov || !host) return;
  const provs = (state.registry && state.registry.registry && state.registry.registry.providers) || {};
  const ids = Object.keys(provs);
  host.innerHTML = ids.map((pid) => {
    const cfg = provs[pid] || {};
    return `<div class="pn-row">
      <code class="mono">${esc(pid)}</code>
      <input class="inp" type="text" data-pnm="${esc(pid)}" value="${esc(cfg.provider_display_name || "")}" placeholder="默认显示 ${esc(pid)}">
      <button type="button" class="btn mini" data-pnm-save="${esc(pid)}">保存</button>
    </div>`;
  }).join("");
  openOverlay(ov, "#pnm-rows input");  // 审计 R10 P2-1：走 overlay 栈（焦点陷阱/Esc/滚动锁）
}

export function wireProviderNameModal() {
  const ov = $("#prov-name-modal");
  if (!ov) return;
  ov.addEventListener("click", async (event) => {
    if (event.target === ov || event.target.closest("[data-pnm-close]")) { closeOverlay(ov); return; }
    const btn = event.target.closest("[data-pnm-save]");
    if (!btn) return;
    const pid = btn.dataset.pnmSave;
    const input = ov.querySelector(`[data-pnm="${CSS.escape(pid)}"]`);
    try {
      const r = await jsonFetch("/api/ui/providers", { method: "POST", body: JSON.stringify({ op: "set-provider-display", name: pid, display_name: (input?.value || "").trim() }) });
      if (r && r.ok === false) { toast("保存失败"); return; }
    } catch (err) { toast(`保存失败：${err.message}`, "error"); return; }  // 审计 R7#4：网络异常不冒泡
    await refreshProvidersData(); openProviderNames(); toast("已保存");
  });
}

export function providerDisplayName(pid) {
  const p = (state.registry && state.registry.registry && state.registry.registry.providers)
    || (state.providers && state.providers.providers) || {};
  const row = p[pid];
  return (row && (row.provider_display_name || row.display_name)) || pid;
}

export function openKeyAccountModal(mode, providerId = "", account = "") {
  const ov = $("#key-account-modal");
  if (!ov) return;
  const isEdit = mode === "edit";
  const row = isEdit ? stateKeys.rows.find((k) => k.provider === providerId && k.account === account) : null;
  const pid = providerId || (row && row.provider) || $("#keys-provider")?.value || stateKeys.providers[0]?.id || "";
  $("#kam-title").textContent = isEdit ? "编辑帐号" : "添加帐号";
  $("#kam-sub").textContent = isEdit ? `${providerDisplayName(pid)} · ${pid}` : "key 文件只在仓外（~/.secrets）";
  const sel = $("#kam-provider");
  sel.innerHTML = providerOptgroupsHtml(stateKeys.groups, stateKeys.providers, pid);
  sel.value = pid;
  sel.disabled = isEdit;
  $("#kam-name").value = isEdit ? account : "";
  $("#kam-keypath").value = (row && row.key_path) || "";
  $("#kam-status").textContent = "";
  ov.dataset.mode = isEdit ? "edit" : "add";
  ov.dataset.provider = pid;
  ov.dataset.account = isEdit ? account : "";
  openOverlay(ov, isEdit ? "#kam-name" : "#kam-provider");
}

async function saveKeyAccount() {
  const ov = $("#key-account-modal");
  if (!ov) return;
  const isEdit = ov.dataset.mode === "edit";
  const pid = isEdit ? ov.dataset.provider : $("#kam-provider").value;
  const name = $("#kam-name").value.trim();
  const kp = $("#kam-keypath").value.trim();
  const status = $("#kam-status");
  if (!pid) return toast("先选择提供者", "warn");
  if (!name) return toast("帐号名必填", "warn");
  if (!kp) return toast("key 文件路径必填", "warn");
  const body = isEdit
    ? { op: "update-account", provider: pid, name: ov.dataset.account, key_path: kp }
    : { op: "add-account", provider: pid, name, key_path: kp };
  if (isEdit && name !== ov.dataset.account) body.new_name = name;
  try {
    const r = await jsonFetch("/api/ui/keys", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r || r.ok === false || r.error) {
      const msg = (r && r.error) || "保存失败";
      status.textContent = `失败：${msg}`;
      return toast(msg, "error");
    }
    toast(isEdit ? `帐号 ${name} 已更新` : `帐号 ${name} 已加入 ${providerDisplayName(pid)}`, "ok");
    closeOverlay(ov);
    await refreshKeys();
  } catch (err) {
    status.textContent = `失败：${err.message}`;
    toast(`保存失败：${err.message}`, "error");
  }
}

export function wireKeys() {
  const add = $("#keys-add");
  if (add) add.addEventListener("click", () => openKeyAccountModal("add", $("#keys-provider")?.value || ""));
  $("#keys-provider")?.addEventListener("change", () => refreshKeys());  // 审计 R10 P2-2：按选中提供者筛选（"全部提供者"= ""）
  const ov = $("#key-account-modal");
  if (ov) {
    ov.addEventListener("click", (ev) => {
      if (ev.target === ov || ev.target.closest("[data-kam-close]")) closeOverlay(ov);
    });
    $("#kam-save")?.addEventListener("click", saveKeyAccount);
    $("#kam-form")?.addEventListener("submit", (ev) => { ev.preventDefault(); saveKeyAccount(); });
  }
  const body = $("#keys-body");
  if (body) body.addEventListener("click", async (ev) => {
    const btn = ev.target.closest("button[data-ktest],button[data-kedit],button[data-kdel]");
    if (!btn) return;
    const [pid, acc] = parseKeyBtnAttr(btn.dataset.ktest || btn.dataset.kedit || btn.dataset.kdel || "");
    if (btn.dataset.kedit) {
      openKeyAccountModal("edit", pid, acc);
      return;
    }
    if (btn.dataset.ktest) {
      try {
        const r = await jsonFetch("/api/ui/keys", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op: "test", provider: pid, account: acc }) });
        toast(r.ok ? `测试通过（${r.count} 模型）` : `测试失败：${r.error || r.status}`, r.ok ? "ok" : "error");
      } catch (err) { toast(`测试失败：${err.message}`, "error"); }
    } else {
      if (!(await askConfirm(`删除 ${pid} 的帐号 ${acc}？`, { okText: "删除", danger: true }))) return;
      try {
        const r = await jsonFetch("/api/ui/keys", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op: "remove-account", provider: pid, name: acc }) });
        if (!r || !r.ok) return toast((r && r.error) || "删除失败", "error");
        toast("已删除", "ok");
        refreshKeys();
      } catch (err) { toast(`删除失败：${err.message}`, "error"); }
    }
  });
}

export { REG_FIELD_DEFS, REG_FIELD_HTML5, REG_GROUP_TITLE, delReg, openRegModal, refreshRegistry, regDefault, regFieldHtml, regGroupOf, regMeta, regRow, regSectionOf, renderApis, renderBulkBar, renderGroupsChips, stateApis };

/* 提供者显示名（仅展示层，不改 ID） */

