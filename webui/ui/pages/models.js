/* NekoOLMR WebUI · pages/models.js — app.js 按 section 拆分；裸名互调，ES module 循环绑定安全。 */
import { $, $$, act, askConfirm, askText, closeOverlay, esc, fmtCtx, fmtInt, jsonFetch, openOverlay, pill, refreshOverview, skeleton, state, toast, wireOverlayDismiss } from "../core.js";
import { providerDisplayName, refreshRegistry, renderApis } from "./providers.js";
import { costMatchLabel } from "../chart-data.js";
/* --------------------------------------------------------------- models */

const MODALITY_LABEL = { text: "文本", image: "图像", video: "视频", audio: "音频", pdf: "PDF" };

/* 模型页多选（批量编辑）。保存在 state 外，避免 render 时被重置。 */
const stateModels = { sel: new Set() };

function providerIndex() {
  const map = new Map();
  const providers = state.providers?.providers || {};
  for (const [pid, provider] of Object.entries(providers)) {
    for (const [name, cfg] of Object.entries(provider.models || {})) {
      map.set(name, {
        provider: pid,
        cfg,
        overrides: Array.isArray(cfg.overrides) ? cfg.overrides : [],
      });
    }
  }
  return map;
}

function modelModalities(model, meta) {
  const cfg = meta?.cfg || state.registry?.registry?.models?.[model.id] || model.cfg || {};
  const input = cfg.modalities?.input;
  if (Array.isArray(input) && input.length) return input;
  if (cfg.kind === "vision") return ["text", "image"];
  if (cfg.kind === "image") return ["image"];
  if (cfg.kind === "text") return ["text"];
  if (model.cfg?.vision) return ["text", "image"];
  return [];
}

function modelMatches(model, meta) {
  if (state.providerFilter === "__local__"
    && model.cfg.backend !== "llama" && model.cfg.backend !== "static") return false;
  if (state.providerFilter === "router" && model.cfg.backend !== "router") return false;
  if (state.providerFilter && state.providerFilter !== "__local__" && state.providerFilter !== "router") {
    const pid = meta?.provider || model.cfg.provider;
    if (pid !== state.providerFilter) return false;
  }
  if (state.modalityFilter) {
    const mods = modelModalities(model, meta);
    if (state.modalityFilter === "multimodal") {
      if (mods.length < 2) return false;
    } else if (!mods.includes(state.modalityFilter)) return false;
  }
  if (state.overridesOnly && !(meta?.overrides?.length)) return false;
  if (!state.query) return true;
  const regCfg = state.registry?.registry?.models?.[model.id] || {};
  const haystack = [model.id, model.name, model.display_name, model.cfg.file, model.cfg.provider, model.cfg.backend,
    model.cfg.quant, regCfg.provider, regCfg.display_name, meta?.provider, meta?.cfg?.display_name]
    .filter(Boolean).join(" ").toLowerCase();
  return haystack.includes(state.query);
}

function statusRank(model) {
  if (model.runtime.online) return 0;
  if (model.cfg.backend === "router") return 1;
  if (model.runtime.running) return 2;
  if (model.runtime.static) return 3;
  return 4;
}

function modelSortCmp(a, b) {
  const dir = state.sortDir === "asc" ? 1 : -1;
  let cmp = 0;
  if (state.sort === "ctx") {
    cmp = (Number(a.context_length || a.cfg.ctx) || 0) - (Number(b.context_length || b.cfg.ctx) || 0);
  } else if (state.sort === "status") {
    cmp = statusRank(a) - statusRank(b);
  } else {
    cmp = String(a.name || a.id).localeCompare(String(b.name || b.id));
  }
  return cmp * dir || a.id.localeCompare(b.id);
}

function tableStatus(model, onlineRow) {
  if (model.plugin) return { tone: "plugin", text: "插件 · 在线", ms: null };
  if (model.runtime.online) {
    if (model.runtime.cooldown_seconds > 0) {
      return { tone: "warn", text: `冷却 ${Math.ceil(model.runtime.cooldown_seconds)}s`, ms: null };
    }
    const ms = onlineRow?.probe?.ok ? onlineRow.probe.ms : null;
    return { tone: "ok", text: "在线", ms };
  }
  if (model.runtime.static) return { tone: "ok", text: "本地 · 常驻", ms: null };
  if (model.cfg.backend === "router") return { tone: "mute", text: "自动", ms: null };
  if (model.runtime.running) return { tone: "ok", text: "本地 · 运行", ms: null };
  return { tone: "idle", text: "本地", ms: null };
}

function modelRow(model, meta, onlineRow) {
  const st = tableStatus(model, onlineRow);
  const mods = modelModalities(model, meta);
  const ov = meta?.overrides || [];
  const rawPid = meta?.provider || model.cfg.provider;
  const provider = model.cfg.backend === "online"
    ? (rawPid ? providerDisplayName(rawPid) : "—")
    : model.cfg.backend === "router" ? "router" : "—";
  const reasoning = meta?.cfg?.reasoning === true;
  const canStart = !model.runtime.online && !model.runtime.static && !model.runtime.running;
  const canStop = !model.runtime.online && !model.runtime.static && model.runtime.running;
  const acts = model.plugin ? [] : [
    canStart ? `<button class="mini" data-act="start" data-name="${esc(model.id)}" title="加载 ${esc(model.id)}">加载</button>` : "",
    canStop ? `<button class="mini danger" data-act="stop" data-name="${esc(model.id)}" title="卸载 ${esc(model.id)}">卸载</button>` : "",
    `<button class="mini" data-act="pin" data-name="${esc(model.id)}" title="将 ${esc(model.id)} 设为默认模型">默认</button>`,
    meta ? `<button class="mini" data-act="edit" data-name="${esc(model.id)}" title="查看并编辑该模型的覆盖字段">属性</button>` : "",
    !meta && !model.plugin ? `<button class="mini" data-act="rename" data-name="${esc(model.id)}" title="设置主显示名（不影响 ID 与路由）">显示名</button>` : "",
    ov.length ? `<button class="mini warn" data-restore="${esc(model.id)}" title="恢复继承：移除全部 ${ov.length} 项覆盖">恢复继承</button>` : "",
  ].filter(Boolean).join("");
  return `
      <tr data-model="${esc(model.id)}">
        <td class="chk"><input type="checkbox" data-models-sel="${esc(model.id)}"${stateModels.sel.has(model.id) ? " checked" : ""} aria-label="选择 ${esc(model.id)}"></td>
        <td class="mono model-name" title="${esc(model.id)}">${esc(model.display_name || model.name || model.id)}${(model.display_name || model.name) && (model.display_name || model.name) !== model.id ? `<small class="dim">${esc(model.id)}</small>` : ""}</td>
        <td class="mono provider-cell">${model.plugin ? `<span class="pill plugin" title="由 NekoRouter 插件侧载">${esc(model.provider_label || "插件")}</span>` : esc(provider)}</td>
        <td class="mono ctx-cell">${esc(fmtCtx(model.cfg.ctx || model.context_length))}</td>
        <td class="mods-cell">${mods.length ? esc(mods.map((m) => MODALITY_LABEL[m] || m).join(" / ")) : "—"}</td>
        <td>${reasoning ? pill("推理", "accent") : '<span class="muted">—</span>'}</td>
        <td class="ov-cell">${meta
          ? `<button type="button" class="pill accent ov-btn" data-act="edit" data-name="${esc(model.id)}" title="${esc(ov.length ? "覆盖：" + ov.join(", ") : "查看继承来源与逐字段编辑")}">${ov.length ? `覆盖 ${ov.length}` : "继承"}</button>`
          : '<span class="muted">—</span>'}</td>
        <td><span class="pill ${st.tone === "plugin" ? "plugin" : st.tone === "ok" ? "ok" : st.tone === "warn" ? "warn" : "mute"}"><span class="dot"></span>${esc(st.text)}${st.ms ? ` · ${fmtInt(st.ms)}ms` : ""}</span></td>
        <td class="row-acts">${acts}</td>
      </tr>`;
}

/* ---------------------------------------------------------------- 模型属性编辑器
   覆盖项不再只是一个数字：打开抽屉即可看清每一项的值、来源（继承/覆盖），
   逐字段编辑或恢复继承。写盘走 /api/ui/providers（update-model / restore-inherit）。 */
const ME_MODS = ["text", "image", "audio", "video", "pdf"];

function modelEntry(modelId) {
  const provs = state.providers?.providers || {};
  for (const [pid, p] of Object.entries(provs)) {
    const ent = (p.models || {})[modelId];
    if (ent) return { pid, ent, provider: p };
  }
  return null;
}

function openModelEditor(modelId) {
  const found = modelEntry(modelId);
  if (!found) {
    toast("本地/路由模型没有提供者继承信息，可直接在表格编辑");
    return;
  }
  const ent = found.ent || {};
  state.modelEdit = {
    model: modelId,
    pid: found.pid,
    base: ent,
    cfg: { ...(ent || {}) },
    ov: new Set(ent.overrides || []),
    draft: {
      display_name: ent.display_name || "",
      ctx: ent.ctx,
      max_output: ent.max_output,
      reasoning: ent.reasoning === true,
      tool_call: ent.tool_call === true,
      attachment: ent.attachment === true,
      modalities: {
        input: [...(((ent.modalities || {}).input) || ["text"])],
        output: [...(((ent.modalities || {}).output) || ["text"])],
      },
      cost: {
        ...(ent.cost || {}),
        /* time_tiers/holidays 深拷贝：抽屉内编辑不得直接改活 registry 缓存对象。 */
        ...(Array.isArray(ent.cost?.time_tiers)
          ? { time_tiers: ent.cost.time_tiers.map((t) => ({
              ...t,
              ...(Array.isArray(t.days) ? { days: [...t.days] } : {}),
              ...(t.prices && typeof t.prices === "object" ? { prices: { ...t.prices } } : {}),
            })) }
          : {}),
        ...(Array.isArray(ent.cost?.holidays) ? { holidays: [...ent.cost.holidays] } : {}),
      },
    },
  };
  renderModelEditor();
  openOverlay($("#model-editor"), "#model-editor-save");
}

function meField(key, label, control, hint) {
  const st = state.modelEdit;
  const ov = st.ov.has(key);
  return `<label class="me-row${ov ? " is-ov" : ""}">
    <span class="me-label">${esc(label)}${ov ? pill("覆盖", "accent me-badge") : ""}</span>
    <span class="me-ctl">${control}</span>
    <span class="me-actions">${ov ? `<button type="button" class="mini" data-me-restore="${esc(key)}" title="移除该字段覆盖，回退到 provider 基座">恢复继承</button>` : '<span class="hint">继承</span>'}</span>
    ${hint ? `<span class="me-hint hint">${esc(hint)}</span>` : ""}
  </label>`;
}

/* 时段分价：编辑 draft.cost.time_tiers（每条 start/end HH:MM 或 default:true）。 */
const ME_DAY_LABELS = ["一", "二", "三", "四", "五", "六", "日"];
const ME_PRICE_KEYS = ["input", "output", "cache_read", "cache_write"];
const ME_PRICE_LABELS = { input: "输入", output: "输出", cache_read: "命中", cache_write: "缓存写" };

function tierRowHtml(t, i) {
  const isDef = !!t.default;
  const daysOn = (d) => !isDef && (!Array.isArray(t.days) || t.days.includes(d));
  const dayChk = ME_DAY_LABELS.map((lab, d) => `
    <label class="me-tier-day"><input type="checkbox" data-me-tier="day" data-day="${d}" data-i="${i}"${daysOn(d) ? " checked" : ""}${isDef ? " disabled" : ""}>${lab}</label>`).join("");
  const priceIn = ME_PRICE_KEYS.map((k) => `
    <label class="me-tier-price"><span>${ME_PRICE_LABELS[k]}</span><input type="number" min="0" step="0.01" data-me-tier-price="${k}" data-i="${i}" value="${esc(t.prices?.[k] ?? "")}" placeholder="继承"></label>`).join("");
  return `<div class="me-tier-row${isDef ? " is-default" : ""}" data-idx="${i}">
    <div class="me-tier-top">
      <input type="text" data-me-tier="name" data-i="${i}" value="${esc(t.name ?? "")}" placeholder="高峰/空闲" aria-label="时段名">
      <label class="chk"><input type="checkbox" data-me-tier="default" data-i="${i}"${isDef ? " checked" : ""}> 兜底</label>
      <button type="button" class="btn mini" data-me-tier-del="${i}" aria-label="删除该时段">删除</button>
    </div>
    <div class="me-tier-time">
      <input type="time" data-me-tier="start" data-i="${i}" value="${esc((t.start ?? "").slice(0, 5))}" aria-label="开始"${isDef ? " disabled" : ""}>
      <span class="me-tier-sep">–</span>
      <input type="time" data-me-tier="end" data-i="${i}" value="${esc((t.end ?? "").slice(0, 5))}" aria-label="结束"${isDef ? " disabled" : ""}>
      <span class="me-tier-lbl">倍率</span>
      <input type="number" min="0.01" step="0.01" data-me-tier="multiplier" data-i="${i}" value="${esc(t.multiplier ?? "")}" placeholder="1" aria-label="倍率">
    </div>
    <div class="me-tier-days">${dayChk}<span class="hint">未选=每天</span></div>
    <div class="me-tier-prices">${priceIn}</div>
  </div>`;
}

/* 把抽屉草稿里的时段行序列化为 registry 结构（default 行不写 start/end/days）。 */
function tierToCfg(t) {
  const out = {};
  const name = String(t.name ?? "").trim();
  if (name) out.name = name;
  if (t.default) {
    out.default = true;
  } else {
    const s = String(t.start ?? "").slice(0, 5);
    const e = String(t.end ?? "").slice(0, 5);
    if (s) out.start = s;
    if (e) out.end = e;
    if (Array.isArray(t.days) && t.days.length) out.days = [...t.days].sort((a, b) => a - b);
  }
  if (t.multiplier !== undefined && t.multiplier !== "" && Number.isFinite(Number(t.multiplier))) out.multiplier = Number(t.multiplier);
  const prices = {};
  for (const k of ME_PRICE_KEYS) {
    const v = t.prices?.[k];
    if (v !== undefined && v !== "" && Number.isFinite(Number(v))) prices[k] = Number(v);
  }
  if (Object.keys(prices).length) out.prices = prices;
  return out;
}

/* 前端校验（保存前）：非兜底行须有 HH:MM 起止且不等；兜底最多一个且不带起止；倍率 > 0。 */
function validateTimeTiers(tiers) {
  if (!Array.isArray(tiers) || !tiers.length) return null;
  const hhmm = (v) => /^([01]\d|2[0-3]):[0-5]\d$/.test(String(v ?? ""));
  let defs = 0;
  for (let i = 0; i < tiers.length; i++) {
    const t = tiers[i];
    const row = i + 1;
    if (t.default) {
      defs += 1;
      if (t.start || t.end) return `时段分价：第 ${row} 行兜底时段不得设开始/结束时间`;
    } else {
      if (!hhmm(String(t.start ?? "").slice(0, 5)) || !hhmm(String(t.end ?? "").slice(0, 5))) {
        return `时段分价：第 ${row} 行缺少开始/结束时间`;
      }
      if (String(t.start).slice(0, 5) === String(t.end).slice(0, 5)) return `时段分价：第 ${row} 行开始与结束时间不能相同`;
    }
    if (t.multiplier !== undefined && t.multiplier !== "" && !(Number(t.multiplier) > 0)) {
      return `时段分价：第 ${row} 行倍率须为正数`;
    }
  }
  if (defs > 1) return "时段分价：最多只能有一个兜底时段";
  return null;
}

function renderModelEditor() {
  const st = state.modelEdit;
  const body = $("#model-editor-body");
  if (!st || !body) return;
  const d = st.draft;
  const b = st.base || {};
  if (!Array.isArray(d.aliases)) {
    const src = Array.isArray(b.aliases) ? b.aliases : [];
    d.aliases = src.map((x) => ({ id: String(x.id || ""), name: String(x.name || "") }));
  }
  $("#model-editor-title").textContent = st.model;
  $("#model-editor-sub").textContent = `${st.pid} · ${b.backend || "online"}${b.upstream_model && b.upstream_model !== st.model ? ` · 上游 ${b.upstream_model}` : ""}`;
  const modsRow = (side, label) => `
    <div class="me-mods" data-me-mods="${side}">
      ${ME_MODS.map(
        (m) => `<label class="chk"><input type="checkbox" data-me-mod="${side}" value="${m}"${(d.modalities[side] || []).includes(m) ? " checked" : ""}> ${MODALITY_LABEL[m] || m}</label>`,
      ).join("")}
    </div>`;
  const textCtl = (key, placeholder = "") =>
    `<input type="text" data-me-text="${key}" value="${esc(d[key] ?? "")}" placeholder="${esc(placeholder ? "继承 " + placeholder : "")}">`;
  const numCtl = (key, step = 1024) =>
    `<input type="number" min="0" step="${step}" data-me="${key}" value="${esc(d[key] ?? "")}" placeholder="${esc("继承 " + (b[key] ?? "—"))}">`;
  const swCtl = (key, label) =>
    `<label class="chk"><input type="checkbox" data-me="${key}"${d[key] ? " checked" : ""}> ${label}</label>`;
  const COST_CURRENCIES = ["USD", "CNY", "EUR", "JPY", "HKD", "GBP"];
  const costCurrency = d.cost?.currency || "USD";
  const costPh = (key) => esc("继承 " + (b.cost?.[key] ?? "—"));
  const costNum = (v) => (v === undefined || v === null || v === "" ? "—" : String(v));
  body.innerHTML = `
    <section class="drawer-sec">
      <h4>路由（只读）</h4>
      <div class="me-static mono hint">backend=${esc(b.backend || "—")} · base=${esc(b.base_url || "—")} · ctx_source=${esc(b.ctx_source || "provider")}</div>
    </section>
    <section class="drawer-sec">
      <h4>窗口与输出</h4>
      ${meField("ctx", "上下文长度", numCtl("ctx"), d.ctx ? `当前 ${fmtCtx(d.ctx)}` : "")}
      ${meField("max_output", "最大输出", numCtl("max_output", 512), d.max_output ? `当前 ${fmtCtx(d.max_output)}` : "")}
    </section>
    <section class="drawer-sec">
      <h4>能力</h4>
      ${meField("modalities", "模态", `<div class="me-mods-wrap"><span class="hint">输入</span>${modsRow("input")}<span class="hint">输出</span>${modsRow("output")}</div>`)}
      ${meField("reasoning", "推理标记", swCtl("reasoning", "开启"), "影响客户端是否展示思考过程")}
      ${meField("tool_call", "工具调用", swCtl("tool_call", "允许"), "关闭后该模型不接收 tools")}
      ${meField("attachment", "附件", swCtl("attachment", "允许"), "允许图片/文件输入")}
    </section>
    <section class="drawer-sec">
      <h4>显示</h4>
      ${meField("display_name", "主显示名", textCtl("display_name", st.model), "仅影响界面与 /v1/models 的 name；不改 ID、不影响路由；留空 = 模型 ID")}
    </section>
    <section class="drawer-sec">
      <h4>成本（每百万 token）</h4>
      <div class="me-cost-ref">
        <input type="search" id="me-cost-query" value="${esc(st.model)}" placeholder="输入模型名查询官方价参考" aria-label="参考价查询模型名">
        <button type="button" class="btn mini" id="me-cost-lookup">查询</button>
      </div>
      <div id="me-cost-matches" class="me-cost-matches" hidden></div>
      <div class="me-cost-grid">
        <label class="me-cost-field"><span>输入</span><input type="number" min="0" step="0.01" data-me-cost="input" value="${esc(d.cost?.input ?? "")}" placeholder="${costPh("input")}"></label>
        <label class="me-cost-field"><span>输出</span><input type="number" min="0" step="0.01" data-me-cost="output" value="${esc(d.cost?.output ?? "")}" placeholder="${costPh("output")}"></label>
        <label class="me-cost-field"><span>命中</span><input type="number" min="0" step="0.01" data-me-cost="cache_read" value="${esc(d.cost?.cache_read ?? "")}" placeholder="${costPh("cache_read")}"></label>
        <label class="me-cost-field"><span>缓存写</span><input type="number" min="0" step="0.01" data-me-cost="cache_write" value="${esc(d.cost?.cache_write ?? "")}" placeholder="${costPh("cache_write")}"></label>
        <label class="me-cost-field"><span>币种</span>
          <select data-me-cost-currency>${COST_CURRENCIES.map((c) => `<option value="${esc(c)}"${c === costCurrency ? " selected" : ""}>${esc(c)}</option>`).join("")}</select>
        </label>
      </div>
      <div class="me-cny-form" id="me-cny-form">
        <div class="me-cny-hd">
          <span class="me-cny-title">CNY 原生价（¥ / 百万 token）</span>
          <span class="hint" id="me-cny-rate">1 USD = — CNY</span>
        </div>
        <div class="me-cost-grid">
          <label class="me-cost-field"><span>输入 ¥</span><input type="number" min="0" step="0.01" data-me-cny="input" value="${esc(d.cost?.currency === "CNY" ? (d.cost?.input ?? "") : "")}"></label>
          <label class="me-cost-field"><span>输出 ¥</span><input type="number" min="0" step="0.01" data-me-cny="output" value="${esc(d.cost?.currency === "CNY" ? (d.cost?.output ?? "") : "")}"></label>
          <label class="me-cost-field"><span>命中 ¥</span><input type="number" min="0" step="0.01" data-me-cny="cache_read" value="${esc(d.cost?.currency === "CNY" ? (d.cost?.cache_read ?? "") : "")}"></label>
          <label class="me-cost-field"><span>缓存写 ¥</span><input type="number" min="0" step="0.01" data-me-cny="cache_write" value="${esc(d.cost?.currency === "CNY" ? (d.cost?.cache_write ?? "") : "")}"></label>
        </div>
        <div class="me-cny-actions">
          <button type="button" class="btn mini" id="me-cny-convert">从参考价换算</button>
          <button type="button" class="btn mini primary" id="me-cny-apply">设为 CNY 成本</button>
        </div>
      </div>
      <div class="me-tier-block" id="me-cost-tiers-block">
        <div class="me-tier-hd">
          <span class="me-tier-title">时段分价（高峰/空闲）</span>
          <button type="button" class="btn mini" id="me-tier-add">+ 添加时段</button>
        </div>
        <p class="hint">命中时段用折扣或覆盖价；未命中且非节假日用兜底时段；按模型时区判断（缺省 Asia/Shanghai）</p>
        <div class="me-tier-list" id="me-cost-tiers"></div>
        <div class="me-tier-foot">
          <label class="me-cost-field"><span>时区</span><input type="text" data-me-cost-tz value="${esc(d.cost?.time_tz ?? "")}" placeholder="Asia/Shanghai"></label>
          <label class="me-cost-field"><span>节假日</span><input type="text" data-me-cost-holidays value="${esc((d.cost?.holidays || []).join(", "))}" placeholder="2026-01-01, 2026-02-17"></label>
        </div>
      </div>
    </section>
    <section class="drawer-sec">
      <h4>ID 别名</h4>
      <div class="me-alias-head">
        <span class="hint">别名 = 本模型的其它可用 ID（下游 ID → 本模型）；name 仅用于显示，可不唯一。</span>
        <button type="button" class="btn mini" id="me-alias-add">+ 添加别名</button>
      </div>
      <div class="me-alias-list" id="me-alias-list"></div>
    </section>
    <section class="drawer-sec">
      <h4>覆盖了什么</h4>
      <div class="hint" id="me-ov-list">${st.ov.size ? [...st.ov].map((k) => pill(k, "mono")).join(" ") : "无覆盖，全部继承 provider 基座"}</div>
    </section>`;
  body.querySelectorAll("[data-me-text]").forEach((el) => {
    el.addEventListener("change", () => {
      const v = el.value.trim();
      if (v) state.modelEdit.draft[el.dataset.meText] = v;
      else delete state.modelEdit.draft[el.dataset.meText];
    });
  });
  body.querySelectorAll("[data-me]").forEach((el) => {
    el.addEventListener("change", () => {
      const key = el.dataset.me;
      if (el.type === "checkbox") state.modelEdit.draft[key] = el.checked;
      else state.modelEdit.draft[key] = el.value === "" ? undefined : Number(el.value);
    });
  });
  body.querySelectorAll("[data-me-mod]").forEach((el) => {
    el.addEventListener("change", () => {
      const side = el.dataset.meMod;
      const set = new Set(state.modelEdit.draft.modalities[side] || []);
      el.checked ? set.add(el.value) : set.delete(el.value);
      state.modelEdit.draft.modalities[side] = [...set];
    });
  });
  body.querySelectorAll("[data-me-cost]").forEach((el) => {
    el.addEventListener("change", () => {
      const key = el.dataset.meCost;
      const v = el.value === "" ? undefined : Number(el.value);
      if (v === undefined) delete state.modelEdit.draft.cost[key];
      else state.modelEdit.draft.cost[key] = v;
    });
  });
  body.querySelector("[data-me-cost-currency]")?.addEventListener("change", (ev) => {
    const v = ev.target.value;
    if (v) state.modelEdit.draft.cost.currency = v;
    else delete state.modelEdit.draft.cost.currency;
  });
  /* 时段分价：时区 + 节假日。 */
  body.querySelector("[data-me-cost-tz]")?.addEventListener("change", (ev) => {
    const v = ev.target.value.trim();
    if (v) state.modelEdit.draft.cost.time_tz = v;
    else delete state.modelEdit.draft.cost.time_tz;
  });
  body.querySelector("[data-me-cost-holidays]")?.addEventListener("change", (ev) => {
    const arr = [...new Set(ev.target.value.split(/[,\s]+/).map((s) => s.trim()).filter(Boolean))];
    if (arr.length) state.modelEdit.draft.cost.holidays = arr;
    else delete state.modelEdit.draft.cost.holidays;
  });
  /* 时段分价：行列表。新增/删除行时只重绘 #me-cost-tiers，输入直接写 draft.cost.time_tiers。 */
  const tiersHost = body.querySelector("#me-cost-tiers");
  const renderTierRows = () => {
    if (!tiersHost) return;
    const tiers = d.cost.time_tiers || [];
    tiersHost.innerHTML = tiers.map((t, i) => tierRowHtml(t, i)).join("")
      || `<p class="hint">暂无时段分价，点「+ 添加时段」新增</p>`;
  };
  const tierAt = (el) => {
    const row = el.closest(".me-tier-row");
    return row ? (d.cost.time_tiers || [])[Number(row.dataset.idx)] : null;
  };
  const readDays = (row) => [...row.querySelectorAll('[data-me-tier="day"]')]
    .filter((el) => el.checked).map((el) => Number(el.dataset.day));
  tiersHost?.addEventListener("input", (ev) => {
    const priceEl = ev.target.closest("[data-me-tier-price]");
    if (priceEl) {
      const t = tierAt(priceEl);
      if (!t) return;
      const k = priceEl.dataset.meTierPrice;
      t.prices = t.prices || {};
      if (priceEl.value === "") delete t.prices[k];
      else if (Number.isFinite(Number(priceEl.value))) t.prices[k] = Number(priceEl.value);
      if (!Object.keys(t.prices).length) delete t.prices;
      return;
    }
    const el = ev.target.closest("[data-me-tier]");
    if (!el) return;
    const t = tierAt(el);
    if (!t) return;
    const f = el.dataset.meTier;
    if (f === "name") {
      const v = el.value.trim();
      if (v) t.name = v;
      else delete t.name;
    } else if (f === "start" || f === "end") {
      const v = String(el.value || "").slice(0, 5);
      if (v) t[f] = v;
      else delete t[f];
    } else if (f === "multiplier") {
      if (el.value === "") delete t.multiplier;
      else if (Number.isFinite(Number(el.value))) t.multiplier = Number(el.value);
    } else if (f === "day") {
      t.days = readDays(el.closest(".me-tier-row"));
    }
  });
  tiersHost?.addEventListener("change", (ev) => {
    const el = ev.target.closest('[data-me-tier="default"]');
    if (!el) return;
    const t = tierAt(el);
    const tiers = d.cost.time_tiers || [];
    if (!t) return;
    if (el.checked) {
      /* 互斥：勾选某行兜底时取消其他行（后端只允许一个 default）。 */
      tiers.forEach((x) => { if (x !== t) delete x.default; });
      t.default = true;
    } else {
      delete t.default;
    }
    renderTierRows();
  });
  tiersHost?.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-me-tier-del]");
    if (!b) return;
    (d.cost.time_tiers || []).splice(Number(b.dataset.meTierDel), 1);
    renderTierRows();
  });
  body.querySelector("#me-tier-add")?.addEventListener("click", () => {
    if (!Array.isArray(d.cost.time_tiers)) d.cost.time_tiers = [];
    d.cost.time_tiers.push({ name: "", start: "", end: "", days: [], prices: {} });
    renderTierRows();
    const rows = tiersHost?.querySelectorAll(".me-tier-row") || [];
    rows[rows.length - 1]?.querySelector('[data-me-tier="name"]')?.focus();
  });
  renderTierRows();
  /* 参考价查询：GET /api/ui/model-cost-db → 匹配列表 → 点「填入」写回成本草稿。 */
  const matchesBox = body.querySelector("#me-cost-matches");
  /* CNY 原生表单：直接填写人民币原生价（每百万 token），或从最近一次 USD 参考价按当前汇率换算。 */
  const cnyRateEl = body.querySelector("#me-cny-rate");
  let cnyRate = 0;
  const cnyInputs = () => body.querySelectorAll("[data-me-cny]");
  const setCnyForm = (vals) => {
    cnyInputs().forEach((el) => {
      const v = vals ? vals[el.dataset.meCny] : undefined;
      el.value = v === undefined || v === null ? "" : String(v);
    });
  };
  const readCnyForm = () => {
    const out = {};
    cnyInputs().forEach((el) => {
      if (el.value !== "") out[el.dataset.meCny] = Number(el.value);
    });
    return out;
  };
  jsonFetch("/api/ui/billing")
    .then((b) => {
      cnyRate = Number(b?.rates?.CNY) || 0;
      if (cnyRateEl && cnyRate) cnyRateEl.textContent = `1 USD = ${cnyRate} CNY（当前汇率）`;
    })
    .catch(() => {});
  body.querySelector("#me-cny-apply")?.addEventListener("click", () => {
    const vals = readCnyForm();
    if (!Object.keys(vals).length) {
      toast("先填写 CNY 原生价，或点「从参考价换算」", "error");
      return;
    }
    const c = state.modelEdit.draft.cost;
    c.currency = "CNY";
    for (const k of ["input", "output", "cache_read", "cache_write"]) {
      if (vals[k] !== undefined) c[k] = vals[k];
      const el = body.querySelector(`[data-me-cost="${k}"]`);
      if (el && vals[k] !== undefined) el.value = String(vals[k]);
    }
    const sel = body.querySelector("[data-me-cost-currency]");
    if (sel) sel.value = "CNY";
    toast("已设为 CNY 成本");
  });
  body.querySelector("#me-cny-convert")?.addEventListener("click", () => {
    const ms = matchesBox?._matches || [];
    const usd = ms.find((m) => !m.derived && (m.currency || "USD") === "USD");
    if (!usd) { toast("先查询参考价（需要 USD 条目）", "error"); return; }
    if (!cnyRate) { toast("汇率不可用，稍后再试", "error"); return; }
    const vals = {};
    for (const k of ["input", "output", "cache_read", "cache_write"]) {
      if (usd[k] !== undefined && usd[k] !== null) vals[k] = Math.round(Number(usd[k]) * cnyRate * 10000) / 10000;
    }
    setCnyForm(vals);
    toast(`已按 1 USD = ${cnyRate} CNY 换算`);
  });
  const renderCostMatches = (matches) => {
    if (!matchesBox) return;
    matchesBox.hidden = false;
    matchesBox._matches = matches;
    if (!matches.length) {
      matchesBox.innerHTML = `<p class="hint">无参考</p>`;
      return;
    }
    matchesBox.innerHTML = matches.map((m, i) => `
      <div class="me-cost-match">
        <div class="me-cost-match-hd">
          <b class="mono">${esc(m.id)}</b>
          <span class="pill accent">${esc(costMatchLabel(m.match))}</span>
          <span class="hint">${esc(m.source || "—")} · ${esc(m.currency || "USD")}${m.derived ? " · 汇率换算" : ""}</span>
        </div>
        <div class="me-cost-match-vals hint">入 ${esc(costNum(m.input))} · 出 ${esc(costNum(m.output))} · 命中 ${esc(costNum(m.cache_read))} · 缓存写 ${esc(costNum(m.cache_write))}</div>
        <button type="button" class="mini" data-me-cost-fill="${i}">填入</button>
      </div>`).join("");
  };
  const runCostLookup = async () => {
    const qEl = body.querySelector("#me-cost-query");
    const q = (qEl?.value || "").trim() || st.model;
    if (matchesBox) {
      matchesBox.hidden = false;
      matchesBox.innerHTML = `<p class="hint">查询中…</p>`;
    }
    try {
      const r = await jsonFetch(`/api/ui/model-cost-db?q=${encodeURIComponent(q)}&limit=10`);
      if (r?.billing?.usd_to_cny) {
        cnyRate = Number(r.billing.usd_to_cny) || cnyRate;
        if (cnyRateEl && cnyRate) cnyRateEl.textContent = `1 USD = ${cnyRate} CNY（当前汇率）`;
      }
      renderCostMatches(Array.isArray(r?.matches) ? r.matches : []);
    } catch (err) {
      if (matchesBox) matchesBox.innerHTML = `<p class="hint">查询失败</p>`;
      toast(`参考价查询失败：${err.message || err}`, "error");
    }
  };
  body.querySelector("#me-cost-lookup")?.addEventListener("click", runCostLookup);
  body.querySelector("#me-cost-query")?.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); runCostLookup(); }
  });
  matchesBox?.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-me-cost-fill]");
    if (!btn) return;
    const m = (matchesBox._matches || [])[Number(btn.dataset.meCostFill)];
    if (!m) return;
    const c = state.modelEdit.draft.cost;
    for (const k of ["currency", "input", "output", "cache_read", "cache_write"]) {
      if (m[k] !== undefined && m[k] !== null) c[k] = m[k];
    }
    for (const k of ["input", "output", "cache_read", "cache_write"]) {
      const el = body.querySelector(`[data-me-cost="${k}"]`);
      if (el && c[k] !== undefined && c[k] !== null) el.value = String(c[k]);
    }
    const sel = body.querySelector("[data-me-cost-currency]");
    if (sel && c.currency) sel.value = c.currency;
    if ((m.currency || "").toUpperCase() === "CNY") setCnyForm(m);
    toast(`已填入参考价 · ${m.id}${m.source ? `（${m.source}）` : ""}`);
  });
  const renderAliasRows = () => {
    const host = $("#me-alias-list");
    if (!host) return;
    host.innerHTML = (d.aliases || []).map((a, i) => `
      <div class="me-alias-row" data-alias-row="${i}">
        <label class="ctrl mini-ctl"><span>ID</span><input data-alias-id data-i="${i}" value="${esc(a.id)}" placeholder="deepseek-v4-flash"></label>
        <label class="ctrl mini-ctl"><span>显示名</span><input data-alias-name data-i="${i}" value="${esc(a.name)}" placeholder="DeepSeek V4.1 Flash"></label>
        <button type="button" class="btn mini" data-alias-del="${i}" aria-label="删除别名">删除</button>
      </div>`).join("") || `<p class="hint">暂无别名</p>`;
  };
  renderAliasRows();
  $("#me-alias-add")?.addEventListener("click", () => {
    d.aliases.push({ id: "", name: "" });
    renderAliasRows();
    $("#me-alias-list [data-alias-id]")?.focus();
  });
  body.addEventListener("input", (ev) => {
    const idEl = ev.target.closest("[data-alias-id]");
    const nmEl = ev.target.closest("[data-alias-name]");
    if (idEl) d.aliases[Number(idEl.dataset.i)].id = idEl.value;
    if (nmEl) d.aliases[Number(nmEl.dataset.i)].name = nmEl.value;
  });
  body.addEventListener("click", (ev) => {
    const del = ev.target.closest("[data-alias-del]");
    if (!del) return;
    d.aliases.splice(Number(del.dataset.aliasDel), 1);
    renderAliasRows();
  });
  body.querySelectorAll("[data-me-restore]").forEach((el) => {
    el.addEventListener("click", () => restoreModelField(el.dataset.meRestore));
  });
}

async function restoreModelField(field) {
  const st = state.modelEdit;
  if (!st) return;
  $("#model-editor-status").textContent = "恢复中…";
  try {
    await jsonFetch("/api/ui/providers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ op: "restore-inherit", model: st.model, fields: [field] }),
    });
    toast(`${field} 已恢复继承`);
    await refreshProvidersData();
    const again = modelEntry(st.model);
    if (again) {
      openModelEditor(st.model);
    } else {
      closeOverlay($("#model-editor"));
    }
  } catch (err) {
    $("#model-editor-status").textContent = `失败：${err.message || err}`;
  }
}

async function saveModelEditor() {
  const st = state.modelEdit;
  if (!st) return;
  const d = st.draft;
  const cfg = { ...(st.base || {}) };
  delete cfg.overrides;
  const dn = String(d.display_name ?? "").trim();
  if (dn) cfg.display_name = dn;
  else delete cfg.display_name;
  if (d.ctx !== undefined) cfg.ctx = d.ctx;
  if (d.max_output !== undefined) cfg.max_output = d.max_output;
  cfg.reasoning = !!d.reasoning;
  cfg.tool_call = !!d.tool_call;
  cfg.attachment = !!d.attachment;
  cfg.modalities = { input: d.modalities.input, output: d.modalities.output };
  const aliases = (d.aliases || [])
    .map((a) => ({ id: String(a.id || "").trim(), name: String(a.name || "").trim() }))
    .filter((a) => a.id);
  if (aliases.length) cfg.aliases = aliases;
  else delete cfg.aliases;
  const cost = {};
  for (const [k, v] of Object.entries(d.cost || {})) if (v !== undefined && v !== null && v !== "") cost[k] = v;
  /* 时段分价：前端先校验（HH:MM、唯一兜底、倍率>0），再序列化 time_tiers。 */
  const tierErr = validateTimeTiers(d.cost?.time_tiers);
  if (tierErr) {
    $("#model-editor-status").textContent = tierErr;
    return;
  }
  if (Array.isArray(d.cost?.time_tiers)) cost.time_tiers = d.cost.time_tiers.map(tierToCfg);
  cfg.cost = cost;
  $("#model-editor-status").textContent = "保存中…";
  try {
    await jsonFetch("/api/ui/providers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ op: "update-model", model: st.model, cfg }),
    });
    toast(`${st.model} 覆盖已保存`);
    closeOverlay($("#model-editor"));
    await Promise.all([refreshProvidersData(), refreshOverview()]);
  } catch (err) {
    $("#model-editor-status").textContent = `失败：${err.message || err}`;
  }
}

async function refreshProvidersData() {
  try {
    state.providers = await jsonFetch("/api/ui/providers");
  } catch {
    /* 保留旧数据 */
  }
  renderModels();
  if (state.nav === "providers") renderApis();
}

function wireModelEditor() {
  wireOverlayDismiss($("#model-editor"), "[data-model-close]");
  $("#model-editor-save")?.addEventListener("click", saveModelEditor);
}

function syncProviderOptions() {
  const sel = $("#model-provider");
  if (!sel) return;
  const current = sel.value;
  const known = new Set([...sel.options].map((o) => o.value));
  const pids = Object.keys(state.providers?.providers || {}).sort();
  for (const pid of pids) {
    if (known.has(pid)) continue;
    const opt = document.createElement("option");
    opt.value = pid;
    opt.textContent = pid;
    sel.appendChild(opt);
  }
  sel.value = current;
}

function syncSortIndicators() {
  $$("#models-head-row .th-sort").forEach((btn) => {
    const active = btn.dataset.sort === state.sort;
    btn.dataset.active = active ? "1" : "0";
    btn.setAttribute("aria-sort", active ? (state.sortDir === "asc" ? "ascending" : "descending") : "none");
    const ind = btn.querySelector(".sort-ind");
    if (ind) ind.textContent = active ? (state.sortDir === "asc" ? "▲" : "▼") : "";
  });
}

let _modelHealthPending = false; // 单飞：并发调用复用在途请求结果，避免重复请求（审计 R13 P2-10）
async function refreshModelHealth() {
  const el = $("#model-health");
  const btn = $("#model-unhide");
  if (!el || _modelHealthPending) return;
  _modelHealthPending = true;
  try {
    const r = await fetch("/api/ui/model-health");
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const h = await r.json();
    const hidden = h.hidden || [];
    el.textContent = hidden.length ? `已隐藏 ${hidden.length} 个失败模型` : "";
    el.title = hidden.length
      ? `连续失败 ≥${h.hide_after} 次（${Math.round((h.ttl_seconds || 0) / 60)} 分钟内）自动隐藏：${hidden.join("、")}`
      : "";
    if (btn) btn.hidden = !hidden.length;
  } catch {
    el.textContent = "";
    if (btn) btn.hidden = true;
  } finally {
    _modelHealthPending = false;
  }
}

async function unhideModels() {
  try {
    const r = await fetch("/api/ui/model-health", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ op: "reset" }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    toast("已恢复全部隐藏模型");
    await Promise.all([refreshOverview(), refreshModelHealth()]);
  } catch (err) {
    toast(`恢复失败：${err.message}`, "error");
  }
}


/* 模型表骨架行：仅首次加载（overview 未到、表体为空）时占位。 */
function modelsSkeletonRows() {
  return Array.from({ length: 6 }, () => `<tr><td colspan="9">${skeleton(1)}</td></tr>`).join("");
}

function renderModels() {
  const overview = state.overview;
  const host = $("#models-body");
  if (!host) return;
  refreshModelHealth(); // 刷新隐藏模型健康面板（#model-health/#model-unhide；单飞防并发）
  if (!overview) return;
  const pidx = providerIndex();
  const onlineIdx = new Map((overview.online || []).map((o) => [o.name, o]));
  const all = overview.models;
  for (const id of [...stateModels.sel]) {
    if (!all.some((m) => m.id === id)) stateModels.sel.delete(id);
  }
  const models = all.filter((m) => modelMatches(m, pidx.get(m.id))).sort(modelSortCmp);
  syncProviderOptions();
  syncSortIndicators();
  const count = $("#model-count");
  if (count) count.textContent = `${models.length} / ${all.length}`;
  if (!models.length) {
    host.innerHTML = `<tr><td colspan="9" class="empty models-empty">无匹配模型
      <button type="button" class="mini" data-clear-models>清除筛选</button></td></tr>`;
    renderModelsBulk();
    return;
  }
  host.innerHTML = models.map((m) => modelRow(m, pidx.get(m.id), onlineIdx.get(m.id))).join("");
  const selall = $("#models-selall");
  if (selall) selall.checked = models.length > 0 && models.every((m) => stateModels.sel.has(m.id));
  renderModelsBulk();
}

/* -------------------------------------------------- 模型批量编辑（t11） */

function bulkScope() {
  return $("#edit-scope input:checked")?.value || "child";
}

function bulkFields() {
  const out = {};
  const ctx = ($("#bulk-ctx")?.value || "").trim();
  const maxOutput = ($("#bulk-max-output")?.value || "").trim();
  if (ctx) out.ctx = Number(ctx);
  if (maxOutput) out.max_output = Number(maxOutput);
  const reasoning = $("#bulk-reasoning")?.value || "";
  if (reasoning) out.reasoning = reasoning === "true";
  const mods = $$("input[data-bulk-mod]").filter((el) => el.checked).map((el) => el.dataset.bulkMod);
  if (mods.length) out.modalities = { input: mods, output: mods };
  return out;
}

/* 父模式只允许「同一 provider 的在线子模型」：跨 provider / 含本地模型 → null。 */
function bulkParentPid() {
  const ids = [...stateModels.sel];
  if (!ids.length) return null;
  const idx = providerIndex();
  const metas = ids.map((id) => idx.get(id));
  if (metas.some((m) => !m)) return null;
  const pids = new Set(metas.map((m) => m.provider));
  return pids.size === 1 ? [...pids][0] : null;
}

function bulkCoveredCount(fields, metas) {
  return metas.filter((meta) => fields.some((f) => (meta?.overrides || []).includes(f))).length;
}

function renderModelsBulk() {
  const bar = $("#models-bulk");
  if (!bar) return;
  const n = stateModels.sel.size;
  bar.hidden = n === 0;
  if (!n) return;
  $("#models-bulk-txt").textContent = `已选 ${n}`;
  const pid = bulkParentPid();
  const parentRadio = $('#edit-scope input[value="parent"]');
  if (parentRadio) parentRadio.disabled = !pid;
  if (!pid && bulkScope() === "parent") {
    const childRadio = $('#edit-scope input[value="child"]');
    if (childRadio) childRadio.checked = true;
  }
  const hint = $("#models-bulk-hint");
  if (hint) hint.textContent = pid ? "" : "父模式需同一 provider 的模型（本地模型不可用）";
  const preview = $("#models-bulk-preview");
  if (!preview) return;
  const fields = Object.keys(bulkFields());
  if (!fields.length) {
    preview.textContent = "选择字段后显示影响范围";
    return;
  }
  const idx = providerIndex();
  let total = 0;
  let covered = 0;
  if (bulkScope() === "parent") {
    const provider = state.providers?.providers?.[pid];
    if (!provider) {
      preview.textContent = "父模式需同一 provider 的模型";
      return;
    }
    const children = Object.values(provider.models || {});
    total = children.length;
    covered = bulkCoveredCount(fields, children);
  } else {
    const metas = [...stateModels.sel].map((id) => idx.get(id));
    total = n;
    covered = bulkCoveredCount(fields, metas);
  }
  preview.textContent = `将影响 ${total} 个模型（其中 ${covered} 个已覆盖）`;
}

async function applyModelsBulk() {
  if (!stateModels.sel.size) return;
  const fields = bulkFields();
  const keys = Object.keys(fields);
  if (!keys.length) {
    toast("至少选择一个字段再应用", "error");
    return;
  }
  for (const name of ["ctx", "max_output"]) {
    if (name in fields && (!Number.isInteger(fields[name]) || fields[name] <= 0)) {
      toast(`${name} 须为正整数`, "error");
      return;
    }
  }
  const idx = providerIndex();
  if (bulkScope() === "parent") {
    const pid = bulkParentPid();
    const provider = state.providers?.providers?.[pid];
    if (!pid || !provider) {
      toast("父模式需同一 provider 的模型", "error");
      return;
    }
    const cfg = { ...provider };
    delete cfg.id;
    delete cfg.models;
    delete cfg.health;
    const children = Object.values(provider.models || {});
    const covered = bulkCoveredCount(keys, children);
    const ok = await askConfirm(
      `将写入提供者「${pid}」默认字段（${keys.join(", ")}）：影响 ${children.length} 个模型，`
      + `其中 ${covered} 个已覆盖该字段（保留原覆盖值）。`,
      { okText: "应用到父级" },
    );
    if (!ok) return;
    try {
      await jsonFetch("/api/ui/providers", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ op: "update", name: pid, cfg: Object.assign(cfg, fields) }),
      });
      toast(`已更新父级 ${pid} · 影响 ${children.length} 个模型`);
      stateModels.sel.clear();
    } catch (err) {
      toast(`批量编辑失败：${err.message}`, "error");
      return;
    }
  } else {
    const items = [...stateModels.sel].map((id) => ({ id, meta: idx.get(id) })).filter((x) => x.meta);
    if (!items.length) {
      toast("选中行没有 provider 子模型，无法写覆盖", "error");
      return;
    }
    const ok = await askConfirm(
      `将为 ${items.length} 个模型写入覆盖（${keys.join(", ")}）？`,
      { okText: "应用覆盖" },
    );
    if (!ok) return;
    let done = 0;
    const errs = [];
    const failed = new Set();
    for (const { id, meta } of items) {
      const cfg = { ...meta.cfg };
      delete cfg.overrides;
      Object.assign(cfg, fields);
      try {
        await jsonFetch("/api/ui/providers", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ op: "update-model", name: id, cfg }),
        });
        done += 1;
      } catch (err) {
        failed.add(id);
        errs.push(`${id}: ${err.message}`);
      }
    }
    toast(`批量覆盖 ${done}/${items.length} 成功${failed.size ? ` · ${failed.size} 失败` : ""}`,
      failed.size ? "error" : "ok");
    if (errs.length) toast(errs.slice(0, 3).join("；"), "error");
    stateModels.sel.clear();
    failed.forEach((id) => stateModels.sel.add(id));
  }
  await Promise.all([refreshProviders(true), refreshOverview(), refreshRegistry()]);
  renderModels();
}

async function refreshProviders(force = false) {
  if (!force && state.providers && Date.now() - state.providersAt < 30000) return;
  const host = $("#models-body");
  if (host && !host.children.length) host.innerHTML = modelsSkeletonRows();
  try {
    state.providers = await jsonFetch("/api/ui/providers");
    state.providersAt = Date.now();
  } catch (err) {
    state.providersError = err.message;
    toast(`提供者读取失败：${err.message}`, "error");  // 审计 R7#2：原状态无人读取，静默失败
  }
  if (state.nav === "models") renderModels();
}

function clearModelFilters() {
  state.query = "";
  state.providerFilter = "";
  state.modalityFilter = "";
  state.overridesOnly = false;
  const search = $("#model-search");
  if (search) search.value = "";
  const prov = $("#model-provider");
  if (prov) prov.value = "";
  const mod = $("#model-modality");
  if (mod) mod.value = "";
  const ov = $("#model-overrides-only");
  if (ov) ov.checked = false;
  renderModels();
}

/* 主显示名（display_name）：仅影响界面与 /v1/models 的 name；不改 ID、不影响路由。空 = 回退模型 ID。 */
async function renameModelDisplay(id) {
  let models = state.registry?.registry?.models;
  if (!models || !models[id]) {
    try {
      const r = await jsonFetch("/api/ui/registry");
      state.registry = r;
      models = r?.registry?.models || {};
    } catch { /* 回落：以空 cfg 提交（update-model 会按当前模型合并） */ }
  }
  const cur = models?.[id]?.display_name || "";
  const v = await askText("主显示名", cur, "留空 = 模型 ID（不改 ID、不影响路由）");
  if (v === null || v === undefined) return;
  const dn = String(v).trim();
  const cfg = { ...(models?.[id] || {}) };
  delete cfg.overrides;
  if (dn) cfg.display_name = dn;
  else delete cfg.display_name;
  try {
    await jsonFetch("/api/ui/registry", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ op: "update-model", name: id, cfg }),
    });
    toast(dn ? `已设置主显示名 · ${id} → ${dn}` : `已恢复主显示名默认（${id}）`);
    await Promise.all([refreshOverview(), refreshRegistry()]);
  } catch (err) {
    toast(`保存显示名失败：${err.message}`, "error");
  }
}

async function restoreInherit(name) {
  if (state.busy.has(name)) return;
  const meta = providerIndex().get(name);
  const n = meta?.overrides?.length || 0;
  if (!n) return;
  const ok = await askConfirm(
    `恢复继承将移除 ${name} 的全部 ${n} 项覆盖（${meta.overrides.join(", ")}），并回退到 provider 基座。`,
    { okText: "恢复继承", danger: true },
  );
  if (!ok) return;
  state.busy.add(name);
  renderModels();
  try {
    await jsonFetch("/api/ui/providers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ op: "restore-inherit", model: name }),
    });
    toast(`已恢复继承 · ${name}`);
    await Promise.all([refreshProviders(true), refreshOverview(), refreshRegistry()]);
  } catch (err) {
    toast(`恢复继承失败：${err.message}`, "error");
  } finally {
    state.busy.delete(name);
    renderModels();
  }
}

export { ME_MODS, MODALITY_LABEL, applyModelsBulk, bulkCoveredCount, bulkFields, bulkParentPid, bulkScope, clearModelFilters, meField, modelEntry, modelMatches, modelModalities, modelRow, modelSortCmp, modelsSkeletonRows, openModelEditor, providerIndex, refreshModelHealth, refreshProviders, refreshProvidersData, renameModelDisplay, renderModelEditor, renderModels, renderModelsBulk, restoreInherit, restoreModelField, saveModelEditor, stateModels, statusRank, syncProviderOptions, syncSortIndicators, tableStatus, unhideModels, wireModelEditor };
