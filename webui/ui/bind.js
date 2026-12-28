/* NekoOLMR WebUI · bind.js — app.js 按 section 拆分；裸名互调，ES module 循环绑定安全。 */
import { wireAutoList } from "./list-view.js";
import { wireInvestigate } from "./pages/investigate.js";
import { $, $$, THEMES, TILE_DEFAULTS, TITLES, act, applyAudience, applyBrandPos, applyDesign, applyNavMode, applyOverviewStyle, applyRailMode, applyThemeCfg, askConfirm, askText, closeOverlay, createPoller, cycleTheme, esc, finishDialog, initDropdowns, isActivationKey, jsonFetch, overlayDismissed, overlayStack, ovStyle, positionRail, probeToast, refreshMetrics, refreshOverview, saveTiles, showPage, skeleton, state, testOnline, toast, trapKeys, refreshPluginState, themeCfg, themeFromSearch, toggleGroupKey } from "./core.js";
import { wireBlueprints, wireTeams } from "./pages/blueprints.js";
import { wireConfigModes } from "./pages/config-modes.js";
import { chartSeries, renderChart, saveChartSeries, wireLogs, wireUsage } from "./pages/metrics.js";
import { applyModelsBulk, clearModelFilters, openModelEditor, renderModels, renderModelsBulk, renameModelDisplay, restoreInherit, stateModels, unhideModels, wireModelEditor } from "./pages/models.js";
import { netAct, toggleNodesAll } from "./pages/net.js";
import { wireAnalysis } from "./pages/analysis.js";
import { renderStats } from "./pages/overview.js";
import { wireNotifications } from "./pages/sessions.js";
import { delReg, openProviderNames, openRegModal, refreshRegistry, regMeta, renderApis, renderBulkBar, stateApis, wireKeys, wireProviderNameModal, wireProvidersPage} from "./pages/providers.js";
import { wireRules } from "./pages/rules.js";
import { wireSettings } from "./pages/settings.js";
import { syncPluginNav, wireNr } from "./pages/nr.js";
/* --------------------------------------------------- 移动端「更多」抽屉 */

const MORE_NAV = ["teams", "blueprints", "net", "nr", "wsprobe"];

function moreOpen(open) {
  const sheet = $("#more-sheet");
  if (!sheet) return;
  sheet.hidden = !open;
  $(".rail-more")?.setAttribute("aria-expanded", String(open));
  if (!open) return;
  for (const nav of MORE_NAV) {
    const src = $(`.rail-btn[data-nav="${nav}"]`);
    const clone = $(`#more-grid [data-nav="${nav}"]`);
    if (!src || !clone) continue;
    clone.hidden = src.hidden;
    clone.setAttribute("aria-current", src.getAttribute("aria-current") === "page" ? "page" : "false");
  }
  $("#more-grid .more-item:not([hidden])")?.focus({ preventScroll: true });
}

function buildMoreSheet() {
  const grid = $("#more-grid");
  if (!grid) return;
  grid.innerHTML = MORE_NAV.map((nav) => {
    const src = $(`.rail-btn[data-nav="${nav}"]`);
    if (!src) return "";
    const label = TITLES[nav]?.[0] || nav;
    const icon = src.querySelector("svg")?.outerHTML || "";
    return `<button class="more-item" type="button" data-nav="${nav}"${src.hidden ? " hidden" : ""}>${icon}<span>${esc(label)}</span></button>`;
  }).join("");
}

function wireMoreSheet() {
  buildMoreSheet();
  $(".rail-more")?.addEventListener("click", () => moreOpen($("#more-sheet")?.hidden !== false));
  $("#more-sheet")?.addEventListener("click", (ev) => {
    if (ev.target.closest("[data-more-close]")) { moreOpen(false); return; }
    const item = ev.target.closest("#more-grid [data-nav]");
    if (item && !item.hidden) { moreOpen(false); showPage(item.dataset.nav); }
  });
  document.addEventListener("keydown", (ev) => {
    const sheet = $("#more-sheet");
    if (ev.key === "Escape" && sheet && !sheet.hidden) moreOpen(false);
  });
}

/* --------------------------------------------------------------- wiring */

function wire() {
  wireAutoList();
  import("./pages/metrics.js").then((m) => m.wireHist()).catch(() => {});
  wireKeys();
  wireProvidersPage();
  $$(".rail-btn[data-nav]").forEach((btn) => {
    btn.addEventListener("click", () => showPage(btn.dataset.nav));
  });
  $$(".mtab[data-mtab]").forEach((tab) => {
    tab.addEventListener("click", () => showPage(tab.dataset.mtab));
  });
  $("#theme-toggle").addEventListener("click", cycleTheme);
  wireLogs();
  wireUsage();
  wireConfigModes();
  const seriesBox = $("#chart-series");
  if (seriesBox) {
    const set = chartSeries();
    saveChartSeries(set);
    seriesBox.addEventListener("click", (event) => {
      const chip = event.target.closest(".series-chip");
      if (!chip) return;
      const next = chartSeries();
      if (next.has(chip.dataset.series)) next.delete(chip.dataset.series);
      else next.add(chip.dataset.series);
      saveChartSeries(next);
      if (state.metrics) renderChart(state.metrics);
    });
  }
  $("#stats").addEventListener("click", (ev) => {
    const restore = ev.target.closest("[data-restore]");
    if (restore) {
      state.tiles.hidden.delete(restore.dataset.restore);
      saveTiles();
      if (state.overview) renderStats(state.overview);
      return;
    }
    if (ev.target.closest("[data-tile-reset]")) {
      state.tiles.order = [...TILE_DEFAULTS];
      state.tiles.hidden.clear();
      state.tiles.open.clear();
      state.tiles.closed.clear();
      saveTiles();
      if (state.overview) renderStats(state.overview);
      return;
    }
    const chev = ev.target.closest(".stat-chevron");
    if (chev) {
      const el = chev.closest(".stat");
      const k = el.dataset.key;
      const wasCollapsed = el.classList.contains("collapsed");
      if (wasCollapsed) { state.tiles.open.add(k); state.tiles.closed.delete(k); }
      else { state.tiles.closed.add(k); state.tiles.open.delete(k); }
      saveTiles();
      el.classList.toggle("collapsed", !wasCollapsed);
      const toggle = el.querySelector('[data-cmd="toggle"]');
      if (toggle) toggle.textContent = wasCollapsed ? "折叠" : "展开";
      return;
    }
    const menuBtn = ev.target.closest(".tool-btn");
    if (menuBtn) {
      const tools = menuBtn.closest(".stat-tools");
      const wasOpen = tools.classList.contains("open");
      $$(".stat-tools.open").forEach((n) => n.classList.remove("open"));
      if (!wasOpen) tools.classList.add("open");
      ev.stopPropagation();
      return;
    }
    const cmd = ev.target.closest(".stat-menu [data-cmd]");
    if (cmd) {
      const el = cmd.closest(".stat");
      const k = el.dataset.key;
      const c = cmd.dataset.cmd;
      const order = state.tiles.order;
      if (c === "up" || c === "down") {
        const visible = order.filter((x) => !state.tiles.hidden.has(x));
        const vi = visible.indexOf(k);
        const target = visible[vi + (c === "up" ? -1 : 1)];
        if (target) {
          const i = order.indexOf(k);
          const j = order.indexOf(target);
          [order[i], order[j]] = [order[j], order[i]];
        }
      } else if (c === "toggle") {
        const el = $(`#stats .stat[data-key="${k}"]`);
        if (el) {
          const wasCollapsed = el.classList.contains("collapsed");
          if (wasCollapsed) { state.tiles.open.add(k); state.tiles.closed.delete(k); }
          else { state.tiles.closed.add(k); state.tiles.open.delete(k); }
          el.classList.toggle("collapsed", !wasCollapsed);
        }
      } else if (c === "hide") {
        state.tiles.hidden.add(k);
      }
      saveTiles();
      if (state.overview) renderStats(state.overview);
    }
  });
  document.addEventListener("click", () => {
    $$(".stat-tools.open").forEach((n) => n.classList.remove("open"));
  });

  $$(".mtab[data-stab]").forEach((tab) => {
    tab.addEventListener("click", () => showPage(tab.dataset.stab));
  });
  wireAnalysis();
  wireInvestigate();
  $("#apis-add").addEventListener("click", () => openRegModal("add", "", false));
  $("#prov-name-open")?.addEventListener("click", () => openProviderNames());
  wireProviderNameModal();
  $("#net-refresh").addEventListener("click", () => netAct("subscribe"));
  $("#net-ip").addEventListener("click", () => netAct("ip"));
  $("#net-probe").addEventListener("click", () => netAct("probe"));
  $("#net-action-btn").addEventListener("click", () => netAct("action", $("#net-action-sel").value));
  $("#net-log-btn").addEventListener("click", () => netAct("logs"));
  $("#net-node-toggle").addEventListener("click", () => toggleNodesAll());
  $("#net-nr-test").addEventListener("click", () => netAct("nr-test"));
  $("#net-nr-open").addEventListener("click", () => netAct("nr-open"));
  $("#net-nr-toggle").addEventListener("click", () => netAct("nr-toggle"));
  $("#net-group-body").addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-gswitch]");
    if (!btn) return;
    const g = btn.dataset.gswitch;
    const sel = document.querySelector(`select[data-gsel="${g}"]`);
    netAct("switch", sel && sel.value, g);
  });
  $("#net-sub-body").addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-subrefresh]");
    if (btn) netAct("subscribe", btn.dataset.subrefresh);
  });
  $("#net-bind-body").addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-bindsave]");
    if (!btn) return;
    const name = btn.dataset.bindsave;
    const sel = document.querySelector(`select[data-bsel="${name}"]`);
    netAct("binding", name, sel && sel.value);
  });
  $("#net-switch-btn").addEventListener("click", () => netAct("switch"));
  $("#net-node-body").addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-act='net-switch']");
    if (!btn || btn.disabled) return;
    netAct("switch", btn.dataset.node);
  });
  $("#group-add").addEventListener("click", async () => {
    const inp = $("#group-new");
    const g = inp.value.trim();
    if (!g) { toast("输入组名", "error"); return; }
    if (!/^[\w\u4e00-\u9fa5-]{1,40}$/.test(g)) { toast("组名只允许 字/数/下划线/连字符", "error"); return; }
    try {
      await regMeta("add-online-group", g);
      toast(`在线组 ${g} 已创建`);
      inp.value = "";
      await refreshRegistry();
    } catch (err) { toast(`创建失败：${err.message}`, "error"); }
  });
  $("#page-providers").addEventListener("click", async (ev) => {
    const gd = ev.target.closest("button[data-gdel]");
    if (gd) {
      const g = gd.dataset.gdel;
      if (!(await askConfirm(`删除在线组「${g}」？引用它的在线模型将自动移出组（模型本身保留）。`, { okText: "删除组", danger: true }))) return;
      regMeta("remove-online-group", g).then(() => { toast(`在线组 ${g} 已删除`); return refreshRegistry(); })
        .catch((err) => toast(`删除失败：${err.message}`, "error"));
      return;
    }
    const td = ev.target.closest("button[data-tpldel]");
    if (td) {
      regMeta("remove-template", td.dataset.tpldel).then(() => { toast(`模板 ${td.dataset.tpldel} 已删除`); return refreshRegistry(); })
        .catch((err) => toast(`删除失败：${err.message}`, "error"));
      return;
    }
    const ged = ev.target.closest("button[data-gedit]");
    if (ged) {
      const old = ged.dataset.gedit;
      askText("编辑在线组 · 重命名", old, "新组名（字/数/_/-）").then(async (to) => {
        if (!to || to === old) return;
        try {
          await regMeta("rename-group", old, { to });
          toast(`组 ${old} 已改名为 ${to}`);
          await refreshRegistry();
        } catch (err) { toast(`改名失败：${err.message}`, "error"); }
      });
      return;
    }
    const gcl = ev.target.closest("button[data-gclone]");
    if (gcl) {
      const src = gcl.dataset.gclone;
      askText(`克隆在线组「${src}」→ 新组名`, `${src}-copy`, "新组名（字/数/_/-）").then(async (to) => {
        if (!to) return;
        const copy = await askConfirm(`同时把「${src}」内的模型也归入新组「${to}」？\n（取消 = 只克隆组定义，不含模型）`, { okText: "含模型", cancelText: "仅组定义" });
        try {
          await regMeta("clone-group", src, { to, copy_members: copy });
          toast(`已克隆组 ${src} → ${to}${copy ? "（含模型）" : ""}`);
          await refreshRegistry();
        } catch (err) { toast(`克隆失败：${err.message}`, "error"); }
      });
      return;
    }
    // 整条左侧（span.grp-toggle）可点击展开/收起
    const grp = ev.target.closest(".grp-toggle[data-grp]");
    if (grp) {
      const g = grp.dataset.grp;
      stateApis.groups.has(g) ? stateApis.groups.delete(g) : stateApis.groups.add(g);
      renderApis();
      return;
    }
    const btn = ev.target.closest("button[data-reg]");
    if (!btn) return;
    const name = btn.dataset.reg;
    const img = btn.dataset.img === "1";
    if (btn.dataset.op === "edit") openRegModal("edit", name, img);
    else if (btn.dataset.op === "del") delReg(name, img);
    else if (btn.dataset.op === "test") testOnline(name);
    else act(btn.dataset.op, name);
  });
  $("#page-providers").addEventListener("change", (ev) => {
    const cb = ev.target.closest("input[data-sel]");
    if (cb) {
      cb.checked ? stateApis.sel.add(cb.dataset.sel) : stateApis.sel.delete(cb.dataset.sel);
      renderBulkBar();
      return;
    }
    if (ev.target.id === "apis-selall") {
      stateApis.sel.clear();
      if (ev.target.checked) {
        // 只选当前筛选可见的模型，避免隐藏模型被批量删除
        const reg = state.registry?.registry || {};
        const q = stateApis.filter.trim().toLowerCase();
        const match = (n, c) => !q || `${n} ${c.backend || ""} ${c.note || ""} ${c.base_url || ""} ${c.group || ""}`.toLowerCase().includes(q);
        Object.entries(reg.models || {}).forEach(([n, c]) => { if (match(n, c)) stateApis.sel.add(n); });
      }
      renderApis();
    }
  });
  $("#apis-bulk-clear").addEventListener("click", () => {
    stateApis.sel.clear();
    renderApis();
  });
  $("#apis-filter").addEventListener("input", (ev) => {
    stateApis.filter = ev.target.value;
    renderApis();
  });
  $("#tool-mode").addEventListener("change", async (ev) => {
    const mode = ev.target.value;
    const res = await regMeta("set-tool-mode", "", { mode });
    if (res?.error) {
      toast(res.error, "error");
      return;
    }
    toast(mode === "inject" ? "已开启非文本工具注入" : mode === "passthrough" ? "已切为仅透传（模型不感知模态工具）" : "已关闭非文本工具", "ok");
    refreshRegistry();
  });
  $("#apis-bulk-probe").addEventListener("click", async () => {
    const names = [...stateApis.sel];
    let ok = 0;
    const txt = $("#apis-bulk-txt");
    for (let i = 0; i < names.length; i++) {
      const n = names[i];
      txt.textContent = `探活 ${i + 1}/${names.length} · ${n}`;
      try {
        const r = await jsonFetch("/api/ui/action", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action: "probe-online", name: n }),
        });
        const p = r?.probe || {};
        if (p.ok) { ok += 1; toast(`✓ ${n} · ${p.status} · ${p.ms}ms`); }
        else toast(`✗ ${n} · ${p.status || "—"} ${p.error || ""}`.trim(), "error");
      } catch { /* 单项失败不中断 */ }
    }
    const r2 = probeToast({ ok, total: names.length });
    toast(r2.message, r2.level);
    stateApis.sel.clear();
    await refreshRegistry();
    refreshOverview();
  });
  $("#apis-bulk-del").addEventListener("click", async () => {
    const names = [...stateApis.sel];
    if (!names.length) return;
    if (!(await askConfirm(`批量删除 ${names.length} 个模型？registry 会先自动备份。`, { okText: "批量删除", danger: true }))) return;
    let ok = 0, fail = 0;
    for (const n of names) {
      try {
        await jsonFetch("/api/ui/registry", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ op: "remove-model", name: n }),
        });
        ok += 1;
      } catch { fail += 1; }
    }
    toast(`批量删除 ${ok} 成功${fail ? ` · ${fail} 失败` : ""}`);
    stateApis.sel.clear();
    await refreshRegistry();
    refreshOverview();
  });
  $("#apis-bulk-group-btn").addEventListener("click", async () => {
    const names = [...stateApis.sel];
    const g = $("#apis-bulk-group").value;
    if (!names.length) return;
    if (!g) { toast("先在下拉里选一个在线组", "error"); return; }
    const reg = state.registry?.registry?.models || {};
    const online = names.filter((n) => (reg[n]?.backend === "online"));
    const skipped = names.length - online.length;
    if (!online.length) { toast("选中的没有在线模型（仅在线模型可归组）", "error"); return; }
    let ok = 0, fail = 0;
    for (const n of online) {
      const cfg = { ...(reg[n] || {}) };
      if (g === "__none__") delete cfg.group; else cfg.group = g;
      try {
        await jsonFetch("/api/ui/registry", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ op: "update-model", name: n, cfg }),
        });
        ok += 1;
      } catch { fail += 1; }
    }
    const gtxt = g === "__none__" ? "移出所有组" : `组「${g}」`;
    toast(`批量归组 ${ok}/${online.length} → ${gtxt}${skipped ? `（跳过 ${skipped} 非在线）` : ""}`);
    stateApis.sel.clear();
    await refreshRegistry();
    refreshOverview();
  });
  $("#modal").addEventListener("click", (ev) => {
    if (overlayDismissed(ev.target, ev.currentTarget, "[data-modal-close]")) closeOverlay($("#modal"));
  });

  $("#dialog-ok").addEventListener("click", () => finishDialog(true));
  $("#dialog-cancel").addEventListener("click", () => finishDialog(false));
  $("#dialog").addEventListener("click", (ev) => {
    if (ev.target === ev.currentTarget) finishDialog(false);
  });

  $("#model-search").addEventListener("input", (event) => {
    state.query = event.target.value.trim().toLowerCase();
    renderModels();
  });
  $("#model-provider").addEventListener("change", (event) => {
    state.providerFilter = event.target.value;
    renderModels();
  });
  $("#model-modality").addEventListener("change", (event) => {
    state.modalityFilter = event.target.value;
    renderModels();
  });
  $("#model-overrides-only").addEventListener("change", (event) => {
    state.overridesOnly = event.target.checked;
    renderModels();
  });
  $("#models-body").addEventListener("change", (event) => {
    const cb = event.target.closest("input[data-models-sel]");
    if (!cb) return;
    const id = cb.dataset.modelsSel;
    if (cb.checked) stateModels.sel.add(id);
    else stateModels.sel.delete(id);
    const visible = $$("#models-body input[data-models-sel]");
    const selall = $("#models-selall");
    if (selall) selall.checked = visible.length > 0 && visible.every((el) => el.checked);
    renderModelsBulk();
  });
  $("#models-selall").addEventListener("change", (event) => {
    const ids = $$("#models-body tr[data-model]").map((tr) => tr.dataset.model);
    if (event.target.checked) ids.forEach((id) => stateModels.sel.add(id));
    else ids.forEach((id) => stateModels.sel.delete(id));
    renderModels();
  });
  $("#edit-scope").addEventListener("change", renderModelsBulk);
  ["#bulk-ctx", "#bulk-max-output"].forEach((sel) => {
    $(sel).addEventListener("input", renderModelsBulk);
  });
  $("#bulk-reasoning").addEventListener("change", renderModelsBulk);
  $$("input[data-bulk-mod]").forEach((el) => el.addEventListener("change", renderModelsBulk));
  $("#models-bulk-apply").addEventListener("click", applyModelsBulk);
  $("#models-bulk-clear").addEventListener("click", () => {
    stateModels.sel.clear();
    renderModels();
  });
  $("#models-head-row").addEventListener("click", (event) => {
    const btn = event.target.closest("button.th-sort");
    if (!btn) return;
    const key = btn.dataset.sort;
    if (state.sort === key) state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
    else { state.sort = key; state.sortDir = "asc"; }
    renderModels();
  });

  $("#models-body").addEventListener("click", (event) => {
    if (event.target.closest("[data-clear-models]")) { clearModelFilters(); return; }
    const restore = event.target.closest("button[data-restore]");
    if (restore) { restoreInherit(restore.dataset.restore); return; }
    const btn = event.target.closest("button[data-act]");
    if (!btn) return;
    if (btn.dataset.act === "edit") {
      openModelEditor(btn.dataset.name);
      return;
    }
    if (btn.dataset.act === "rename") {
      renameModelDisplay(btn.dataset.name);
      return;
    }
    const map = { start: "start", stop: "stop", pin: "pin-default" };
    act(map[btn.dataset.act], btn.dataset.name);
  });

  $("#online-grid").addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-act]");
    if (!btn) return;
    act("probe-online", btn.dataset.name);
  });

  $$("[data-action]").forEach((btn) => {
    btn.addEventListener("click", () => act(btn.dataset.action));
  });

  window.addEventListener("hashchange", () => {
    const name = location.hash.replace("#", "");
    if (TITLES[name]) showPage(name);
  });

  document.addEventListener("keydown", (event) => {
    if (overlayStack.length) { trapKeys(event); return; }
    const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(event.target?.tagName || "");
    const grpEl = event.target?.closest?.(".grp-toggle[data-grp]");
    if (grpEl && isActivationKey(event.key)) {
      event.preventDefault();
      toggleGroupKey(event.target, event.key, stateApis.groups);
      renderApis();
      return;
    }
    if (event.key === "r" && (event.metaKey || event.ctrlKey)) return;
    if (event.key === "Escape") return;
    if (typing || event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === "1") showPage("overview");
    if (event.key === "2") showPage("models");
    if (event.key === "3") showPage("teams");
    if (event.key === "4") showPage("blueprints");
    if (event.key === "5") showPage("net");
    if (event.key === "6") showPage("sessions");
    if (event.key === "7") showPage("metrics");
  });

  window.addEventListener("resize", positionRail);
  wireTeams();
  wireNotifications();
  wireModelEditor();
  wireRules();
  $("#model-unhide")?.addEventListener("click", unhideModels);
  wireBlueprints();
  wireSettings();
  wireMoreSheet();
  wireNr();
}

function boot() {
  const requested = themeFromSearch(location.search);
  applyThemeCfg(requested ? { mode: requested } : themeCfg());
  document.body.dataset.audience = localStorage.getItem("olmr.audience") || "expert";
  applyRailMode(localStorage.getItem("olmr.railmode") || "both");
  applyNavMode(localStorage.getItem("olmr.navmode") || "both");
  applyBrandPos(localStorage.getItem("olmr.brandpos") || "left");
  applyOverviewStyle(ovStyle());
  initDropdowns();
  wire();
  syncPluginNav();
  const initial = location.hash.replace("#", "").split("&")[0];
  const initialKey = initial === "apis" ? "providers" : initial;
  refreshPluginState().then(() => {
    const initial = TITLES[initialKey] ? initialKey : "overview";
    showPage(initial);
    // 新手模式安全默认：落在隐藏页（会话/指标/分析/网络等）则回总览
    applyAudience(document.body.dataset.audience, initial);
  });
  const statsHost = $("#stats");
  if (!state.overview && statsHost) {
    statsHost.dataset.skel = "1";
    statsHost.innerHTML = Array.from({ length: 6 }, () => '<div class="skeleton tile"></div>').join("");
  }
  requestAnimationFrame(positionRail);
  refreshOverview();
  refreshMetrics();
  // 轮询：成功按基础间隔（overview 4s / metrics 6s），失败指数退避 8→16→32→60s；
  // document.hidden 时暂停（与旧 setInterval 门控一致），回前台立即补刷一次。
  const overviewPoller = createPoller(() => refreshOverview(state.nav === "overview" || state.nav === "sessions"), 4000);
  const metricsPoller = createPoller(
    () => (state.nav === "sessions" ? true : refreshMetrics()),
    6000,
  );
  overviewPoller.start();
  metricsPoller.start();
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    refreshOverview();
    if (state.nav !== "sessions") refreshMetrics();
  });
}

boot();

/* CDP / 截图脚本用的调试钩子：applyDesign 与 applyThemeCfg 是模块内函数，
   不在 window 上，外部（ui-audit / 证据截图）无法直接驱动壳层切换。只读暴露，不落存储。 */
window.__neko = { applyDesign, applyThemeCfg };

export { boot, wire };
