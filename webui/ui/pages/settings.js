/* 设置页：多级导航 + 规则应用 + 系统与存储（热生效，持久化 registry.settings）。 */
import { $, ACCENT_SWATCHES, PALETTES, applyBrandPos, applyNavMode, applyRailMode, applyThemeCfg, esc, jsonFetch, resetThemeCfg, syncSeg, themeCfg, toast, wireSeg, PRESETS, accentRamp } from "../core.js";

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
  if (name === "apply") refreshApply();
  if (name === "global") import("./rules.js").then((m) => m.openRules()).catch(() => {});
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

function syncAppearance() {
  const cfg = themeCfg();
  syncSeg($("#theme-seg"), cfg.mode);
  syncSeg($("#palette-seg"), cfg.palette);
  const bl = $("#bg-light"); const bd = $("#bg-dark"); const ac = $("#accent-color");
  if (bl) bl.value = cfg.bgLight;
  if (bd) bd.value = cfg.bgDark;
  if (ac) ac.value = cfg.accent;
  renderSwatches();
  const sw = $("#accent-swatches");
  if (sw) {
    sw.querySelectorAll(".sw").forEach((b) => b.classList.toggle("is-on", b.dataset.color === cfg.accent));
  }
  syncSeg($("#rail-seg"), localStorage.getItem("olmr.railmode") || "both");
  syncSeg($("#nav-seg"), localStorage.getItem("olmr.navmode") || "both");
  syncSeg($("#brand-seg"), localStorage.getItem("olmr.brandpos") || "left");
  renderPresets(cfg);
  renderRamp(cfg.accent);
}

function renderPresets(cfg) {
  const host = $("#theme-presets");
  if (!host) return;
  host.innerHTML = PRESETS.map((p) => {
    const on = p.accent === cfg.accent && p.bgDark === cfg.bgDark && p.bgLight === cfg.bgLight && p.palette === cfg.palette;
    return `<button type="button" class="pill${on ? " is-on" : ""}" data-preset="${p.id}"
      title="${p.name}"><span class="dot" style="--c:${p.accent}"></span>${p.name}</button>`;
  }).join("");
}

function renderRamp(accent) {
  const host = $("#accent-ramp");
  if (!host) return;
  host.innerHTML = accentRamp(accent).map((s) => `<span style="background:${s.color}" title="${s.step} · ${s.color}"></span>`).join("");
}

function wireAppearance() {
  const live = (id, key) => {
    const el = $("#" + id);
    if (!el) return;
    el.addEventListener("input", () => applyThemeCfg({ [key]: el.value }, { persist: false }));
    el.addEventListener("change", () => applyThemeCfg({ [key]: el.value }));
  };
  live("bg-light", "bgLight");
  live("bg-dark", "bgDark");
  live("accent-color", "accent");
  $("#accent-swatches")?.addEventListener("click", (ev) => {
    const b = ev.target.closest(".sw");
    if (!b) return;
    const ac = $("#accent-color");
    if (ac) ac.value = b.dataset.color;
    applyThemeCfg({ accent: b.dataset.color });
    syncAppearance();
  });
  $("#theme-apply")?.addEventListener("click", () => {
    applyThemeCfg({
      bgLight: $("#bg-light")?.value,
      bgDark: $("#bg-dark")?.value,
      accent: $("#accent-color")?.value,
    });
    toast("主题已应用");
    syncAppearance();
  });
  $("#theme-presets")?.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-preset]");
    if (!b) return;
    const p = PRESETS.find((x) => x.id === b.dataset.preset);
    if (!p) return;
    const { id, name, ...rest } = p;
    applyThemeCfg(rest, { persist: true });
    syncAppearance();
    toast(`已应用预设：${name}`);
  });
  $("#theme-reset")?.addEventListener("click", () => {
    resetThemeCfg();
    syncAppearance();
    toast("主题已重置");
  });
}

function wireSettings() {
  document.querySelector(".set-nav")?.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-set]");
    if (b) showSetPane(b.dataset.set);
  });
  wireSeg($("#theme-seg"), (val) => applyThemeCfg({ mode: val }));
  wireSeg($("#palette-seg"), (val) => applyThemeCfg({ palette: val }));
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