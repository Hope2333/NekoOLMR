/* 设置页：多级导航 + 规则应用 + 系统与存储（热生效，持久化 registry.settings）。 */
import { $, $$, positionMtabInd, positionSegHl, DESIGNS, applyAudience, applyDesign, ACCENT_SWATCHES, PALETTES, applyBrandPos, applyNavMode, applyOverviewStyle, applyRailMode, applyThemeCfg, esc, jsonFetch, resetThemeCfg, state, syncSeg, themeCfg, toast, wireSeg, PRESETS, accentRamp, RAMP_KINDS, RAMP_COUNTS , detailVars, DETAIL_DEFAULT } from "../core.js";
import { SKINS, SKIN_IDS, skinById } from "../skins.js";
import { symbolForCurrency } from "../chart-data.js";
import { refreshAbout, refreshStorage, wireStorage } from "./storage.js";

let settingsCache = null;

function showSetPane(name) {
  document.querySelectorAll(".set-item").forEach((b) => {
    const on = b.dataset.set === name;
    b.classList.toggle("is-on", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
  });
  document.querySelectorAll(".set-pane").forEach((p) => {
    const on = p.dataset.setpane === name;
    p.classList.toggle("is-on", on);
    p.hidden = !on;
  });
  if (name === "appearance") {
    syncAppearance();
  }
  if (name === "system") {
    refreshSettings();
    refreshStorage();
    refreshAbout();
  }
  if (name === "plugins") import("./nr.js").then((m) => m.refreshPlugins()).catch(() => {});
  if (name === "ext") renderExtPane();
  if (name === "apply") refreshApply();
  if (name === "global") import("./rules.js").then((m) => m.openRules()).catch(() => {});
  if (name === "rules") import("./rules.js").then((m) => m.refreshProviderRules()).catch(() => {});
  requestAnimationFrame(() => positionMtabInd());
}

/* 扩展 pane：multi-tool 六模态（图像理解 / 视频理解 / 生成类）。
   key 一律取自 GET /api/ui/settings 的真实 items，不自造。 */
function mtItem(cache, key) {
  for (const g of cache?.groups || []) for (const i of g.items || []) if (i.key === key) return i;
  return null;
}

// 原图模式禁用全部体积控制；码率/压制比二选一，未选中滑条禁用。
function extImgDisables(mode, sizeMode) {
  const original = mode === "original";
  return { sizeMode: original, bitrate: original || sizeMode !== "bitrate", ratio: original || sizeMode !== "ratio" };
}

// 抽帧方式 fps|frames 未选中禁用；码率/压制比二选一，未选中滑条禁用。
function extVideoDisables(frameMode, sizeMode) {
  return {
    fps: frameMode !== "fps",
    frames: frameMode !== "frames",
    bitrate: sizeMode !== "bitrate",
    ratio: sizeMode !== "ratio",
  };
}

function mtSelectRow(item, cur, options) {
  const opts = options || item?.options || [];
  const val = cur ?? item?.value ?? item?.default ?? "";
  return `<label class="set-row" title="${esc(item?.desc || "")}">
    <span class="set-key"><b>${esc(item?.label || "")}</b><small class="mono">${esc(item?.key || "")}</small></span>
    <select class="sel" data-setkey="${esc(item?.key || "")}" aria-label="${esc(item?.label || "")}">
      ${opts.map((o) => `<option value="${esc(o)}"${String(o) === String(val) ? " selected" : ""}>${esc(o)}</option>`).join("")}
    </select>
    <span class="hint">${esc(item?.unit || "")}</span>
  </label>`;
}

function mtNumRow(item, cur) {
  const val = cur ?? item?.value ?? item?.default ?? "";
  return `<label class="set-row" title="${esc(item?.desc || "")}">
    <span class="set-key"><b>${esc(item?.label || "")}</b><small class="mono">${esc(item?.key || "")}</small></span>
    <input class="set-input" type="number" data-setkey="${esc(item?.key || "")}" value="${esc(val)}" min="${esc(item?.min ?? "")}" max="${esc(item?.max ?? "")}" step="${esc(item?.step ?? "")}" aria-label="${esc(item?.label || "")}">
    <span class="hint">${esc(item?.unit || "")} · 默认 ${esc(item?.default ?? "—")}</span>
  </label>`;
}

function mtRangeRow(item, cur, disabled) {
  const val = cur ?? item?.value ?? item?.default ?? 0;
  return `<label class="set-row" title="${esc(item?.desc || "")}">
    <span class="set-key"><b>${esc(item?.label || "")}</b><small class="mono">${esc(item?.key || "")}</small></span>
    <div class="ext-range${disabled ? " is-locked" : ""}">
      <input type="range" data-setkey="${esc(item?.key || "")}" value="${esc(val)}" min="${esc(item?.min ?? "")}" max="${esc(item?.max ?? "")}" step="${esc(item?.step ?? "")}" aria-label="${esc(item?.label || "")}"${disabled ? " disabled" : ""}>
      <output class="hint" data-range-out="${esc(item?.key || "")}">${esc(val)} ${esc(item?.unit || "")}</output>
    </div>
  </label>`;
}

function mtSegRow(item, cur, vals) {
  const val = cur ?? item?.value ?? item?.default ?? "";
  return `<div class="set-row" title="${esc(item?.desc || "")}">
    <span class="set-key"><b>${esc(item?.label || "")}</b><small class="mono">${esc(item?.key || "")}</small></span>
    <div class="seg" id="ext-seg-${esc(item?.key || "")}" role="tablist" aria-label="${esc(item?.label || "")}"><span class="seg-hl" aria-hidden="true"></span>
      ${vals.map(([v, t]) => `<button type="button" role="tab" data-val="${esc(v)}"${String(v) === String(val) ? ' class="is-on" aria-selected="true"' : ' aria-selected="false"'}>${esc(t)}</button>`).join("")}
    </div>
    <input type="hidden" data-setkey="${esc(item?.key || "")}" value="${esc(val)}">
  </div>`;
}

function mtCard(title, sub, body) {
  return `<section class="set-sec"><h3>${esc(title)}</h3>${sub ? `<p class="hint">${esc(sub)}</p>` : ""}${body}</section>`;
}

function mtModelOptions(item, registry) {
  const keys = registry?.image_models && typeof registry.image_models === "object" ? Object.keys(registry.image_models) : [];
  // 审计 R10 P2-6：与后端 _mt_image_model_ids 对齐（image_models ∪ models 中 kind==image）
  const extra = Object.entries(registry?.models || {})
    .filter(([, m]) => m && m.kind === "image")
    .map(([id]) => id);
  const uniq = [...new Set([...keys, ...extra])];
  return uniq.length ? ["inherit", ...uniq] : item?.options || [];
}

async function renderExtPane() {
  const host = $("#ext-tools-body");
  if (!host) return;
  if (!settingsCache) {
    host.innerHTML = '<div class="hint">读取设置中…</div>';
    try {
      settingsCache = await jsonFetch("/api/ui/settings");
    } catch {
      host.innerHTML = '<div class="hint">设置读取失败</div>';
      return;
    }
  }
  let reg = null;
  try {
    reg = (await jsonFetch("/api/ui/registry"))?.registry || null;
  } catch {
    reg = null;
  }
  const it = (k) => mtItem(settingsCache, k);
  const v = settingsCache.values || {};
  const img = extImgDisables(v.img_mode, v.img_size_mode);
  const vid = extVideoDisables(v.vid_frame_mode, v.vid_size_mode);
  const regImg = mtModelOptions(it("gen_img_model"), reg);
  host.innerHTML = `
    ${mtCard("图像理解", "上传图像经 multi-looker 转述；压制模式按码率 / 压制比二选一控制体积", `
      ${mtSegRow(it("img_mode"), v.img_mode, [["compressed", "压制"], ["original", "原图"]])}
      ${mtSelectRow(it("img_format"), v.img_format)}
      ${mtSelectRow(it("img_container"), v.img_container)}
      ${mtSelectRow(it("img_encoder"), v.img_encoder)}
      ${mtSegRow(it("img_size_mode"), v.img_size_mode, [["bitrate", "码率"], ["ratio", "压制比"]])}
      ${mtRangeRow(it("img_bitrate_kbps"), v.img_bitrate_kbps, img.bitrate)}
      ${mtRangeRow(it("img_ratio_pct"), v.img_ratio_pct, img.ratio)}
      ${mtNumRow(it("img_original_max_mib"), v.img_original_max_mib)}
      <p class="hint">选择「原图」时体积控制全部禁用，仅受原图体积上限约束</p>
    `)}
    ${mtCard("视频理解", "抽帧理解；无 ffmpeg 时降级为抽帧 JPEG", `
      ${mtSegRow(it("vid_frame_mode"), v.vid_frame_mode, [["fps", "按帧率"], ["frames", "按帧数"]])}
      ${mtRangeRow(it("vid_fps"), v.vid_fps, vid.fps)}
      ${mtRangeRow(it("vid_frames"), v.vid_frames, vid.frames)}
      ${mtSelectRow(it("vid_container"), v.vid_container)}
      ${mtSelectRow(it("vid_encoder"), v.vid_encoder)}
      ${mtSegRow(it("vid_size_mode"), v.vid_size_mode, [["bitrate", "码率"], ["ratio", "压制比"]])}
      ${mtRangeRow(it("vid_bitrate_kbps"), v.vid_bitrate_kbps, vid.bitrate)}
      ${mtRangeRow(it("vid_ratio_pct"), v.vid_ratio_pct, vid.ratio)}
      ${mtNumRow(it("vid_source_max_mib"), v.vid_source_max_mib)}
      ${mtNumRow(it("vid_process_timeout_s"), v.vid_process_timeout_s)}
      <p class="hint">无 ffmpeg 时容器 / 编码器不可用，自动降级为抽帧 JPEG</p>
    `)}
    ${mtCard("文生图", "文本生成图像；模型来自网关 image_models", `
      ${mtSelectRow(it("gen_img_model"), v.gen_img_model, regImg)}
      ${mtSelectRow(it("gen_img_size"), v.gen_img_size)}
      ${mtNumRow(it("gen_img_n"), v.gen_img_n)}
    `)}
    ${mtCard("图生图", "参考图编辑；尺寸 / 数量沿用文生图设置", `
      ${mtSelectRow(it("gen_edit_model"), v.gen_edit_model, regImg)}
    `)}
    ${mtCard("文生视频", "文本生成视频；视频模型暂无独立设置键，走网关生成端点", `
      ${mtNumRow(it("gen_vid_duration"), v.gen_vid_duration)}
      ${mtNumRow(it("gen_vid_fps"), v.gen_vid_fps)}
      ${mtSelectRow(it("gen_vid_resolution"), v.gen_vid_resolution)}
    `)}
    ${mtCard("图生视频", "暂无独立设置键；走网关 image edit 端点，模型见「图生图」", "")}
  `;
  syncExtControls();
}

function syncExtControls() {
  const host = $("#ext-tools-body");
  if (!host) return;
  const v = (k) => host.querySelector(`[data-setkey="${k}"]`)?.value;
  const img = extImgDisables(v("img_mode"), v("img_size_mode"));
  const vid = extVideoDisables(v("vid_frame_mode"), v("vid_size_mode"));
  const lockSeg = (key, on) => {
    const seg = host.querySelector(`#ext-seg-${key}`);
    if (!seg) return;
    seg.classList.toggle("is-locked", on);
    seg.querySelectorAll("button").forEach((b) => { b.disabled = on; });
  };
  const lockInput = (key, on) => {
    const el = host.querySelector(`[data-setkey="${key}"]`);
    if (!el) return;
    el.disabled = on;
    el.closest(".ext-range")?.classList.toggle("is-locked", on);
  };
  lockSeg("img_size_mode", img.sizeMode);
  lockInput("img_bitrate_kbps", img.bitrate);
  lockInput("img_ratio_pct", img.ratio);
  lockInput("vid_fps", vid.fps);
  lockInput("vid_frames", vid.frames);
  lockInput("vid_bitrate_kbps", vid.bitrate);
  lockInput("vid_ratio_pct", vid.ratio);
  // 动态生成的 .seg 在模板里直接带 is-on，但高亮层需在此定位（面板此时已可见）
  host.querySelectorAll(".seg").forEach((s) => { if (s.offsetParent !== null) positionSegHl(s); });
}

async function refreshSettings() {
  const host = $("#set-form");
  if (!host) return;
  try {
    const [d, bill] = await Promise.all([
      jsonFetch("/api/ui/settings"),
      jsonFetch("/api/ui/billing").catch(() => null),
    ]);
    settingsCache = d;
    host.innerHTML = (d.groups || [])
      .filter((g) => !String(g.id || "").startsWith("mt_"))  // 审计 R10 P1-1：mt_* 组归「扩展」pane，系统 pane 不再渲染成 number 假输入
      .map(
        (g) => `<section class="set-sec" data-group="${esc(g.id)}"><h4>${esc(g.label)}</h4>
        ${(g.items || [])
          .map(
            (i) => {
              const key = `<span class="set-key"><b>${esc(i.label)}</b><small class="mono">${esc(i.key)}</small></span>`;
              const foot = `<span class="hint">${esc(i.unit || "")} · 默认 ${esc(i.default ?? "—")}${i.type === "select" ? "" : ` · ${esc(i.min ?? "")}..${esc(i.max ?? "")}`}</span>`;
              if (i.type === "bool") {
                const on = i.value === true || i.value === "true" || i.value === 1;
                return `<div class="set-row" title="${esc(i.desc || "")}">${key}<label class="switch"><input type="checkbox" data-setkey="${esc(i.key)}"${on ? " checked" : ""}><i></i><span>${on ? "开" : "关"}</span></label><span class="hint">${esc(i.desc || i.unit || "")}</span></div>`;
              }
              if (i.type === "select") {
                const opts = (i.options || [])
                  .map((o) => {
                    const val = o && typeof o === "object" ? o.value : o;
                    const txt = o && typeof o === "object" ? o.label ?? o.value : o;
                    return `<option value="${esc(val)}"${String(val) === String(i.value) ? " selected" : ""}>${esc(txt)}</option>`;
                  })
                  .join("");
                return `<label class="set-row" title="${esc(i.desc || "")}">${key}<select class="sel" data-setkey="${esc(i.key)}" aria-label="${esc(i.label)}">${opts}</select>${foot}</label>`;
              }
              return `<label class="set-row" title="${esc(i.desc || "")}">${key}<input class="set-input" type="number" data-setkey="${esc(i.key)}" value="${esc(i.value ?? "")}" min="${esc(i.min ?? "")}" max="${esc(i.max ?? "")}" step="${esc(i.step ?? "")}">${foot}</label>`;
            }
          )
          .join("")}
      </section>`
      )
      .join("");
    wireBillingPreview(host, bill);
    host.querySelectorAll('input[type="checkbox"][data-setkey]').forEach((cb) => {
      const lbl = cb.parentElement?.querySelector("span");
      const upd = () => { if (lbl) lbl.textContent = cb.checked ? "开" : "关"; };
      cb.addEventListener("change", upd);
      upd();
    });
  } catch {
    host.innerHTML = '<div class="hint">设置读取失败</div>';
  }
}

function fxLocalTime(sec) {
  const n = Number(sec);
  if (!Number.isFinite(n) || n <= 0) return "—";
  try {
    return new Date(n * 1000).toLocaleString();
  } catch {
    return "—";
  }
}

/* 计费组末尾的汇率/预算预览：随输入实时刷新（defaults 回退）+ 汇率绑定状态/刷新按钮。 */
function wireBillingPreview(host, bill) {
  const sec = host.querySelector('[data-group="billing"]');
  if (!sec) return;
  const defaults = bill && bill.defaults;
  let pv = sec.querySelector("#billing-preview");
  if (!pv) {
    pv = document.createElement("div");
    pv.id = "billing-preview";
    pv.className = "billing-preview";
    sec.appendChild(pv);
  }
  pv.innerHTML = `
    <div class="billing-preview-main" id="billing-preview-main"></div>
    <div class="billing-fx-info" id="billing-fx-info"></div>
    <div class="billing-fx-actions"><button type="button" class="btn mini" id="billing-fx-refresh">刷新汇率</button></div>
    <p class="hint billing-tier-hint" id="billing-tier-hint">时段分价：按模型在「模型 → 编辑 → 成本 → 时段分价」配置（如 DeepSeek 高峰/空闲 + 节假日）；用量时段统计见 指标 → 平台用量。</p>`;
  const mainEl = pv.querySelector("#billing-preview-main");
  const fxEl = pv.querySelector("#billing-fx-info");
  const fx = (bill && bill.fx) || {};
  const src = String((bill && bill.fx_source) || fx.source || "");
  const srcLabel = src === "upstream"
    ? "外部上游（open.er-api.com）"
    : src === "custom" ? "自定义绑定" : (src || "未知");
  const fxLines = [`汇率来源：${srcLabel}`];
  if (src === "upstream") {
    const bits = [`抓取时间 ${fxLocalTime(fx.fetched_at)}`, fx.stale ? "已过期" : "新鲜"];
    if (fx.error) bits.push(`最近错误：${fx.error}`);
    fxLines.push(bits.join(" · "));
  }
  const srcMap = fx.sources && typeof fx.sources === "object" ? Object.entries(fx.sources) : [];
  if (srcMap.length) fxLines.push(`各币种来源：${srcMap.map(([k, v]) => `${k} ← ${v}`).join(" · ")}`);
  if (fxEl) fxEl.innerHTML = fxLines.map((t) => `<div>${esc(t)}</div>`).join("");
  const readNum = (key, fb) => {
    const el = sec.querySelector(`[data-setkey="${key}"]`);
    if (!el || el.value === "") return fb;
    const n = Number(el.value);
    return Number.isFinite(n) ? n : fb;
  };
  const update = () => {
    const cur = String(sec.querySelector('[data-setkey="billing_currency"]')?.value || (bill && bill.currency) || "USD").toUpperCase();
    const budget = readNum("billing_budget_monthly", 0) || 0;
    const upRates = (bill && bill.rates) || {};
    const upRate = (code) => {
      const n = Number(upRates[code]);
      return src === "upstream" && Number.isFinite(n) && n > 0 ? n : null;
    };
    const customRate = (code) => readNum(`fx_usd_${code.toLowerCase()}`, Number(defaults && defaults[code]) || 0) || null;
    const fxCny = upRate("CNY") ?? customRate("CNY") ?? 7.2;
    const curRate = cur === "USD" ? 1 : (upRate(cur) ?? customRate(cur));
    const sym = symbolForCurrency(cur);
    const budgetTxt = budget > 0 ? `${sym}${budget}` : `${sym}0（不限）`;
    const rateTxt = curRate != null ? ` · ${cur} 汇率 ${curRate}` : "";
    const srcTag = src === "upstream" ? "（外部上游）" : src === "custom" ? "（自定义）" : "";
    if (mainEl) mainEl.textContent = `1 USD = ${fxCny} CNY${srcTag}${rateTxt} · 当前结算货币 ${cur}（${sym}）· 月度预算 ${budgetTxt}`;
  };
  if (!sec.dataset.previewWired) {
    sec.dataset.previewWired = "1";
    sec.addEventListener("input", update);
    sec.addEventListener("change", update);
  }
  update();
  const refreshBtn = pv.querySelector("#billing-fx-refresh");
  refreshBtn?.addEventListener("click", async () => {
    refreshBtn.disabled = true;
    try {
      const resp = await fetch("/api/ui/billing/fx/refresh", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      const data = await resp.json().catch(() => null);
      if (!resp.ok) {
        const detail = data && data.detail && data.detail.error;
        throw new Error(detail || (data && data.error) || `HTTP ${resp.status}`);
      }
      toast("汇率已刷新");
      await refreshSettings();
    } catch (err) {
      toast(`刷新汇率失败：${err.message || err}`, "error");
      refreshBtn.disabled = false;
    }
  });
}

async function saveSettings(statusEl, root) {
  const scope = root || document;
  const changes = {};
  scope.querySelectorAll("[data-setkey]").forEach((el) => {
    changes[el.dataset.setkey] = el.type === "checkbox" ? el.checked : el.value;
  });
  const out = statusEl || $("#set-status");
  try {
    const d = await jsonFetch("/api/ui/settings", { method: "POST", body: JSON.stringify({ changes }) });
    const n = Object.keys(d.applied || {}).length;
    if (out) out.textContent = `已应用 ${n} 项（热生效，已写入 registry）`;
    toast("设置已保存");
    settingsCache = { ...(settingsCache || {}), values: d.values };
    syncExtControls();
    if (scope.querySelector && scope.querySelector('[data-group="billing"]')) await refreshSettings();
  } catch (err) {
    if (out) out.textContent = String(err.message || err);
    toast(`保存失败：${err.message}`, "error");
  }
}

async function refreshApply() {
  const host = $("#set-apply-body");
  if (!host) return;
  try {
    const [rules, teams, bps] = await Promise.all([
      jsonFetch("/api/ui/rules"),
      jsonFetch("/api/ui/teams"),
      jsonFetch("/api/ui/blueprints"),
    ]);
    const options = (bps.blueprints || [])
      .map((b) => `<option value="${esc(b.id)}">${esc(b.label || b.id)}</option>`)
      .join("");
    const rows = [];
    for (const p of rules.providers || []) {
      rows.push({ kind: "provider", id: p.id, label: p.label || p.id, blueprint: p.blueprint || "", meta: `${p.models_count || 0} 模型` });
    }
    const tv = teams.teams && typeof teams.teams === "object" ? Object.values(teams.teams) : [];
    for (const t of tv) {
      rows.push({ kind: "team", id: t.id, label: t.label || t.name || t.id, blueprint: t.blueprint || "", meta: t.kind || "" });
    }
    host.innerHTML = `<div class="set-table">
      <div class="set-trow is-head"><span>对象</span><span>类型</span><span>当前规则包</span><span>操作</span></div>
      ${rows
        .map(
          (r) => `<div class="set-trow">
        <span class="set-obj"><b>${esc(r.label)}</b><small class="mono">${esc(r.meta)}</small></span>
        <span class="pill">${r.kind === "provider" ? "提供者" : "团组"}</span>
        <span>${r.blueprint ? `<span class="pill accent">${esc(r.blueprint)}</span>` : '<span class="hint">未绑定</span>'}</span>
        <span class="set-act"><select class="sel" data-bp-pick aria-label="${esc(r.label)} 规则包">${options}</select>
        <button class="btn" type="button" data-bp-apply="${r.kind}" data-bp-id="${esc(r.id)}">应用</button></span>
      </div>`
        )
        .join("")}
    </div>`;
  } catch {
    host.innerHTML = '<div class="hint">读取失败</div>';
  }
}

async function applyBlueprint(kind, id, blueprintId) {
  try {
    const d = await jsonFetch("/api/ui/blueprints", {
      method: "POST",
      body: JSON.stringify({ op: `apply-${kind}`, blueprint: blueprintId, name: id }),
    });
    if (!d.ok) throw new Error(d.error || "应用失败");
    toast(`已应用到 ${id}（热生效）`);
    await refreshApply();
  } catch (err) {
    toast(`应用失败：${err.message}`, "error");
  }
}


function renderSwatches() {
  const host = $("#accent-swatches");
  if (!host || host.childElementCount) return;
  host.innerHTML = ACCENT_SWATCHES.map(
    (c) => `<button type="button" class="sw" data-color="${c}" style="background:${c}" aria-label="主题色 ${c}"></button>`,
  ).join("");
}

let editMode = "light";

function syncAppearance() {
  const cfg = themeCfg();
  const dsel = $("#design-sel");
  if (dsel) {
    if (!dsel.options.length) {
      const groups = [...new Set(DESIGNS.map((d) => d.group))];
      dsel.innerHTML = groups
        .map((g) => `<optgroup label="${g}">${DESIGNS.filter((d) => d.group === g)
          .map((d) => `<option value="${d.id}">${d.name}</option>`).join("")}</optgroup>`)
        .join("");
    }
    dsel.value = cfg.design;
    const dd = $("#design-desc");
    const cur = DESIGNS.find((d) => d.id === cfg.design);
    if (dd && cur) dd.textContent = cur.desc;
    dsel.title = (cur && cur.desc) || "";
  }
  /* 皮肤：none + 6 套示范，持久化到 themecfg.skin */
  const ssel = $("#skin-sel");
  if (ssel) {
    if (!ssel.options.length) {
      ssel.innerHTML = SKIN_IDS.map((id) => {
        const s = skinById(id);
        return `<option value="${id}">${id === "none" ? "关闭（none）" : esc(s.name)}</option>`;
      }).join("");
    }
    ssel.value = cfg.skin || "none";
    const sd = $("#skin-desc");
    const cur = skinById(cfg.skin);
    if (sd) sd.textContent = cur ? `${cur.name} · ${cur.cfg.pattern}/${cur.cfg.material}/${cur.cfg.motion}` : "无纹理";
    ssel.title = sd ? sd.textContent : "";
  }
  syncSeg($("#theme-seg"), cfg.mode);
  syncSeg($("#ovstyle-seg"), localStorage.getItem("olmr.ovStyle") || "prism-plus");
  syncSeg($("#palette-seg"), cfg.palette);
  syncSeg($("#edit-seg"), editMode);
  const sub = cfg[editMode] || cfg.dark;
  const bg = $("#bg-color"); if (bg) bg.value = sub.bg;
  const ac = $("#accent-color"); if (ac) ac.value = sub.accent;
  const bh = $("#bg-mode-hint");
  if (bh) bh.textContent = `当前编辑：${editMode === "light" ? "亮色" : "暗色"}`;
  renderSwatches();
  const sw = $("#accent-swatches");
  if (sw) sw.querySelectorAll(".sw").forEach((b) => b.classList.toggle("is-on", b.dataset.color === sub.accent));
  const effDark = document.documentElement.dataset.theme !== "light";
  const mark = (el, on, dis) => {
    if (!el) return;
    el.classList.toggle("is-on", !!on);
    el.setAttribute("aria-checked", on ? "true" : "false");
    el.disabled = !!dis;
  };
  const bindOn = cfg.bindBg !== false;
  const bindEl = $("#opt-bindbg");
  if (bindEl) { bindEl.checked = bindOn; bindEl.disabled = !!cfg.locked; }
  const bindLbl = $("#opt-bindbg-label");
  if (bindLbl) bindLbl.textContent = bindOn ? "开" : "关";
  /* 纯黑（暗）/ 墨水屏（亮）合并为一个开关：只显示当前主题对应的那个 */
  const specialOn = effDark ? !!cfg.pureBlack : !!cfg.eink;
  const spEl = $("#opt-special");
  if (spEl) { spEl.checked = specialOn; spEl.disabled = !!cfg.locked; }
  const spName = $("#opt-special-name");
  if (spName) spName.textContent = effDark ? "纯黑背景" : "墨水屏模式";
  const spHint = $("#opt-special-hint");
  if (spHint) spHint.textContent = effDark ? "仅暗色模式 · 默认关" : "仅亮色模式 · 灰阶 · 默认关";
  const spLbl = $("#opt-special-label");
  if (spLbl) spLbl.textContent = specialOn ? "开" : "关";
  const bgIn = $("#bg-color");
  if (bgIn) bgIn.disabled = !!cfg.locked || cfg.bindBg;
  const locked = !!cfg.locked;
  const lk = $("#theme-locked-hint"); if (lk) lk.hidden = !locked;
  for (const host of [$("#accent-color"), $("#palette-seg"), $("#edit-seg"), $("#ramp-kind"), $("#ramp-count")]) {
    if (!host) continue;
    host.disabled = locked;
    host.classList.toggle("is-locked", locked);
    host.querySelectorAll?.("button").forEach((b) => { b.disabled = locked; });
  }
  syncSeg($("#rail-seg"), localStorage.getItem("olmr.railmode") || "both");
  syncSeg($("#nav-seg"), localStorage.getItem("olmr.navmode") || "both");
  syncSeg($("#brand-seg"), localStorage.getItem("olmr.brandpos") || "left");
  syncSeg($("#audience-seg"), localStorage.getItem("olmr.audience") || "expert");
  /* 主题细节控件 */
  const db = $("#detail-body");
  if (db && !db.children.length) {
    const DET = [
      ["font", "字体族", "system|系统·无衬线,serif|衬线·serif,mono|等宽·mono,rounded|圆润·rounded", "select"],
      ["scale", "字号", "12|12px,13|13px,14|14px,15|15px", "select"],
      ["lh", "行高", "1.4|1.4,1.5|1.5,1.6|1.6,1.7|1.7,1.8|1.8", "select"],
      ["radius", "圆角", "0|直角,4|极小,8|小,12|中,16|较大,20|大（默认）", "select"],
      ["density", "密度", "compact|紧凑,comfort|舒适（默认）,cozy|宽松", "select"],
      ["stroke", "描边", "0|无边框,1|发丝线（默认）,2|加强", "select"],
      ["motion", "动效", "0|关闭,1|正常（默认）,2|表现", "select"],
    ];
    db.innerHTML = DET.map(([key, label, opts, kind]) => `
      <div class="set-row">
        <span class="set-key"><b>${label}</b><small>与颜色主题正交</small></span>
        <select class="sel" data-detail="${key}" aria-label="${label}">${opts.split(",").map(o => {
          const [v, t] = o.split("|");
          return `<option value="${v}">${t}</option>`;
        }).join("")}</select>
        <span class="hint">${label}即时生效</span>
      </div>`).join("");
  }
  /* 回填当前值 */
  const det = { ...DETAIL_DEFAULT, ...(themeCfg().details || {}) };
  $$("#detail-body [data-detail]").forEach(sel => {
    sel.value = String(det[sel.dataset.detail] ?? "");
  });
  renderPresets(cfg);
  renderRamp(sub.baseAccent || sub.accent, cfg, document.documentElement.dataset.theme !== "light");
}

function renderPresets(cfg) {
  const host = $("#theme-presets");
  if (!host) return;
  const same = (p) => p.dark && p.light
    && p.dark.accent === cfg.dark.accent && p.dark.bg === cfg.dark.bg
    && p.light.accent === cfg.light.accent && p.light.bg === cfg.light.bg
    && p.palette === cfg.palette
    && !!p.locked === !!cfg.locked;
  const matched = PRESETS.some(same);
  const html = PRESETS.map((p) => {
    const on = same(p);
    return `<button type="button" class="pill${on ? " is-on" : ""}" data-preset="${p.id}"
      title="${p.name}${p.locked ? "（不可变）" : ""}"><span class="dot" style="--c:${p.dark.accent}"></span>${p.name}</button>`;
  }).join("");
  /* 非预设配色：末尾临时挂一个不可选的「自定义」并置为选中 */
  host.innerHTML = matched ? html : `${html}<button type="button" class="pill is-on is-custom" disabled aria-disabled="true"
      title="当前配色不属于任何预设"><span class="dot" style="--c:${cfg.dark.accent}"></span>自定义</button>`;
}

function renderRamp(accent, cfg, dark) {
  const host = $("#accent-ramp");
  if (!host) return;
  const kind = cfg?.rampKind || "deep";
  const count = cfg?.rampCount || 10;
  const locked = !!cfg?.locked;
  host.classList.toggle("is-disabled", locked);
  host.setAttribute("aria-disabled", locked ? "true" : "false");
  host.innerHTML = accentRamp(accent, dark, kind, count)
    .map((s) => `<span data-color="${s.color}" style="background:${s.color}" title="${s.step} · ${s.color}"></span>`)
    .join("");
  const kd = $("#ramp-kind");
  if (kd) {
    kd.innerHTML = RAMP_KINDS.map((k) =>
      `<button type="button" class="pill${k.id === kind ? " is-on" : ""}" data-kind="${k.id}"${cfg?.locked ? " disabled" : ""}>${k.label}</button>`).join("");
  }
  const sel = $("#ramp-count");
  if (sel) {
    if (!sel.options.length) sel.innerHTML = RAMP_COUNTS.map((n) => `<option value="${n}">${n} 阶</option>`).join("");
    sel.value = String(count);
  }
}

function wireAppearance() {
  const live = (id, key) => {
    const el = $("#" + id);
    if (!el) return;
    const patch = (v) => (key === "accent"
      ? { [editMode]: { accent: v, baseAccent: v } }
      : { [editMode]: { [key]: v } });
    el.addEventListener("input", () => applyThemeCfg(patch(el.value), { persist: false }));
    el.addEventListener("change", () => { applyThemeCfg(patch(el.value)); syncAppearance(); });
  };
  live("bg-color", "bg");
  $("#opt-bindbg")?.addEventListener("change", () => {
    applyThemeCfg({ bindBg: !!$("#opt-bindbg").checked });
    syncAppearance();
  });
  $("#opt-special")?.addEventListener("change", () => {
    const darkNow = document.documentElement.dataset.theme !== "light";
    applyThemeCfg(darkNow ? { pureBlack: !!$("#opt-special").checked } : { eink: !!$("#opt-special").checked });
    syncAppearance();
  });
  $("#accent-ramp")?.addEventListener("click", (ev) => {
    const cfg = themeCfg();
    if (cfg.locked) return;
    const sp = ev.target.closest("span[data-color]");
    if (!sp) return;
    /* 色阶 = 高亮填充色（背景另有设定） */
    applyThemeCfg({ [editMode]: { accent: sp.dataset.color } });
    syncAppearance();
  });
  live("accent-color", "accent");
  $("#edit-seg")?.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-val]");
    if (!b || b.disabled) return;
    editMode = b.dataset.val === "dark" ? "dark" : "light";
    syncAppearance();
  });
  $("#accent-swatches")?.addEventListener("click", (ev) => {
    const b = ev.target.closest(".sw");
    if (!b || b.classList.contains("is-locked")) return;
    applyThemeCfg({ [editMode]: { accent: b.dataset.color, baseAccent: b.dataset.color } });
    syncAppearance();
  });
  $("#ramp-kind")?.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-kind]");
    if (!b || b.disabled) return;
    applyThemeCfg({ rampKind: b.dataset.kind });
    syncAppearance();
  });
  $("#ramp-count")?.addEventListener("change", () => {
    const n = parseInt($("#ramp-count")?.value || "10", 10);
    applyThemeCfg({ rampCount: n });
    syncAppearance();
  });
  $("#theme-apply")?.addEventListener("click", () => {
    applyThemeCfg({});
    toast("主题已应用");
    syncAppearance();
  });
  // 委托到 #detail-body 容器：detail 的 select 由 syncAppearance() 在外观 pane 首次
  // 展示时才填充，而本函数在启动期（bind.js）即执行、此时 select 尚不存在，逐个绑定会
  // 全部落空（值改后不生效）。委托到常驻容器则绑定一次即可，重填后依然有效。
  $("#detail-body")?.addEventListener("change", (ev) => {
    const sel = ev.target.closest("[data-detail]");
    if (!sel) return;
    const k = sel.dataset.detail;
    let v = sel.value;
    if (["scale", "lh", "radius"].includes(k)) v = parseFloat(v);
    applyThemeCfg({ details: { [k]: v } });
  });
  /* 交互模式（专家/新手）——T16：seg 切换即时生效并持久化，无需刷新 */
  $("#audience-seg")?.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-val]");
    if (!b || b.disabled) return;
    syncSeg($("#audience-seg"), b.dataset.val);
    applyAudience(b.dataset.val, state.nav);
    syncAppearance();
  });
  $("#theme-presets")?.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-preset]");
    if (!b) return;
    const p = PRESETS.find((x) => x.id === b.dataset.preset);
    if (!p) return;
    const withBase = (m) => ({ ...p[m], baseAccent: p[m].accent });
    applyThemeCfg({ palette: p.palette, dark: withBase("dark"), light: withBase("light"), locked: !!p.locked });
    syncAppearance();
    toast(p.locked ? `已应用不可变主题：${p.name}` : `已应用预设：${p.name}`);
  });
  $("#theme-reset")?.addEventListener("click", () => {
    resetThemeCfg();
    editMode = "light";
    syncAppearance();
    toast("主题已重置");
  });
}

function wireSettings() {
  document.querySelector(".set-nav")?.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-set]");
    if (b) showSetPane(b.dataset.set);
  });
  $("#design-sel")?.addEventListener("change", (e) => {
    applyDesign(e.target.value);
  });
  $("#skin-sel")?.addEventListener("change", (e) => {
    applyThemeCfg({ skin: e.target.value });
    syncAppearance();
  });
  wireSeg($("#theme-seg"), (val) => { applyThemeCfg({ mode: val }); editMode = document.documentElement.dataset.theme === "light" ? "light" : "dark"; syncAppearance(); });
  wireSeg($("#ovstyle-seg"), (val) => applyOverviewStyle(val));
  wireSeg($("#palette-seg"), (val) => { applyThemeCfg({ palette: val }); syncAppearance(); });
  wireAppearance();
  wireStorage();
  wireSeg($("#rail-seg"), (val) => applyRailMode(val));
  wireSeg($("#nav-seg"), (val) => applyNavMode(val));
  wireSeg($("#brand-seg"), (val) => applyBrandPos(val));
  $("#set-save")?.addEventListener("click", () => saveSettings($("#set-status"), $("#set-form")));
  // 扩展 pane：段控 / 滑条 / 保存（与系统 pane 同一保存端点，作用域隔离避免 data-setkey 串味）
  const extHost = $("#ext-tools-body");
  extHost?.addEventListener("click", (ev) => {
    const b = ev.target.closest(".seg [data-val]");
    if (!b || b.disabled) return;
    const seg = b.closest(".seg");
    const key = seg.id.replace(/^ext-seg-/, "");
    const hidden = extHost.querySelector(`[data-setkey="${key}"]`);
    if (hidden) hidden.value = b.dataset.val;
    syncSeg(seg, b.dataset.val);
    syncExtControls();
  });
  extHost?.addEventListener("input", (ev) => {
    const el = ev.target.closest("input[type=range][data-setkey]");
    if (!el) return;
    const out = extHost.querySelector(`[data-range-out="${el.dataset.setkey}"]`);
    if (out) {
      const item = mtItem(settingsCache, el.dataset.setkey);
      out.textContent = `${el.value} ${item?.unit || ""}`.trim();
    }
  });
  $("#ext-save")?.addEventListener("click", () => saveSettings($("#ext-status"), $("#ext-tools-body")));
  $("#set-apply-body")?.addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-bp-apply]");
    if (!btn) return;
    const sel = btn.closest(".set-trow")?.querySelector("[data-bp-pick]");
    if (!sel || !sel.value) {
      toast("选择规则包", "error");
      return;
    }
    await applyBlueprint(btn.dataset.bpApply, btn.dataset.bpId, sel.value);
  });
}

export { applyBlueprint, refreshApply, refreshSettings, saveSettings, showSetPane, syncAppearance, wireSettings };