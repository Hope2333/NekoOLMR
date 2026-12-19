/* 设置页：多级导航 + 规则应用 + 系统与存储（热生效，持久化 registry.settings）。 */
import { $, $$, positionMtabInd, DESIGNS, applyAudience, applyDesign, ACCENT_SWATCHES, PALETTES, applyBrandPos, applyNavMode, applyRailMode, applyThemeCfg, esc, jsonFetch, resetThemeCfg, state, syncSeg, themeCfg, toast, wireSeg, PRESETS, accentRamp, RAMP_KINDS, RAMP_COUNTS , detailVars, DETAIL_DEFAULT } from "../core.js";
import { SKINS, SKIN_IDS, skinById } from "../skins.js";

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
  if (name === "system") refreshSettings();
  if (name === "plugins") import("./nr.js").then((m) => m.refreshPlugins()).catch(() => {});
  if (name === "ext") renderExtPane();
  if (name === "apply") refreshApply();
  if (name === "global") import("./rules.js").then((m) => m.openRules()).catch(() => {});
  if (name === "rules") import("./rules.js").then((m) => m.refreshProviderRules()).catch(() => {});
  requestAnimationFrame(() => positionMtabInd());
}

function renderExtPane() {
  const host = $("#ext-tools-body");
  if (!host || host.childElementCount) return;
  host.innerHTML = `<div class="set-row"><span class="set-key"><b>工具（multi-tool）</b><small>mcp</small></span><span class="hint">六模态分组：图像理解 · 视频理解 · 文生图 · 图生图 · 文生视频 · 图生视频</span></div>`;
}

async function refreshSettings() {
  const host = $("#set-form");
  if (!host) return;
  try {
    const d = await jsonFetch("/api/ui/settings");
    settingsCache = d;
    host.innerHTML = (d.groups || [])
      .map(
        (g) => `<section class="set-sec"><h4>${esc(g.label)}</h4>
        ${(g.items || [])
          .map(
            (i) => `<label class="set-row" title="${esc(i.desc || "")}">
          <span class="set-key"><b>${esc(i.label)}</b><small class="mono">${esc(i.key)}</small></span>
          <input class="set-input" type="number" data-setkey="${esc(i.key)}" value="${i.value ?? ""}" min="${i.min}" max="${i.max}" step="${i.step}">
          <span class="hint">${esc(i.unit || "")} · 默认 ${i.default ?? "—"} · ${i.min}..${i.max}</span>
        </label>`
          )
          .join("")}
      </section>`
      )
      .join("");
  } catch {
    host.innerHTML = '<div class="hint">设置读取失败</div>';
  }
}

async function saveSettings() {
  const changes = {};
  document.querySelectorAll("[data-setkey]").forEach((el) => {
    changes[el.dataset.setkey] = el.value;
  });
  const out = $("#set-status");
  try {
    const d = await jsonFetch("/api/ui/settings", { method: "POST", body: JSON.stringify({ changes }) });
    const n = Object.keys(d.applied || {}).length;
    if (out) out.textContent = `已应用 ${n} 项（热生效，已写入 registry）`;
    toast("设置已保存");
    settingsCache = { ...(settingsCache || {}), values: d.values };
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
        <span class="set-act"><select class="sel" data-bp-pick>${options}</select>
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
  wireSeg($("#palette-seg"), (val) => { applyThemeCfg({ palette: val }); syncAppearance(); });
  wireAppearance();
  wireSeg($("#rail-seg"), (val) => applyRailMode(val));
  wireSeg($("#nav-seg"), (val) => applyNavMode(val));
  wireSeg($("#brand-seg"), (val) => applyBrandPos(val));
  $("#set-save")?.addEventListener("click", saveSettings);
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