import { $, $$, esc, pill, statTile, emptyRow, skeleton, probeToast } from "./ui.js";

const TILE_DEFAULTS = ["gpu", "tier", "calls", "cache", "sess", "p95", "probes", "trend"];

const state = {
  overview: null,
  metrics: null,
  metrics24h: null,
  nav: "overview",
  query: "",
  providerFilter: "",
  modalityFilter: "",
  overridesOnly: false,
  busy: new Set(),
  sort: "name",
  sortDir: "asc",
  providers: null,
  providersAt: 0,
  registry: null,
  registryAt: 0,
  tiles: loadTiles(),
};

const TITLES = {
  overview: ["总览", "NekoOLMR · 本地 + 在线统一路由"],
  models: ["模型", "全部注册档位与运行状态"],
  sessions: ["会话", "亲和与失败学习"],
  metrics: ["指标", "调用延迟与分布"],
  providers: ["提供者", "在线提供者 · 后端模型 · 模板与探活"],
  net: ["网络", "节点 / 出口 IP / 切换与刷新"],
  teams: ["团组", "组级策略 · GP 编组与透传 · 立即重试"],
  blueprints: ["蓝图", "可复用规则包 · 加量提速 / 预算 / 限流 / ctx 区间"],
};

/* 总览磁贴布局：顺序 / 隐藏 / 展开态，持久化到 localStorage */

function loadTiles() {
  const empty = { order: [...TILE_DEFAULTS], hidden: new Set(), open: new Set(), closed: new Set() };
  try {
    const raw = JSON.parse(localStorage.getItem("nekoTiles") || "{}");
    const order = Array.isArray(raw.order) && raw.order.length ? raw.order : [...TILE_DEFAULTS];
    for (const k of TILE_DEFAULTS) if (!order.includes(k)) order.push(k);
    return {
      order,
      hidden: new Set(raw.hidden || []),
      open: new Set(raw.open || []),
      closed: new Set(raw.closed || []),
    };
  } catch {
    return empty;
  }
}

function saveTiles() {
  const t = state.tiles;
  localStorage.setItem("nekoTiles", JSON.stringify({
    order: t.order, hidden: [...t.hidden], open: [...t.open], closed: [...t.closed],
  }));
}

const reduceMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function toast(message, kind = "ok") {
  const host = $("#toast");
  if (!host) return;
  const node = document.createElement("div");
  node.className = "toast";
  node.dataset.kind = kind;
  node.innerHTML = '<span class="t-dot" aria-hidden="true"></span><span class="t-msg"></span><span class="t-progress" aria-hidden="true"></span>';
  node.querySelector(".t-msg").textContent = message;
  host.appendChild(node);
  while (host.children.length > 4) host.firstElementChild.remove();
  requestAnimationFrame(() => { node.dataset.show = "1"; });
  setTimeout(() => {
    delete node.dataset.show;
    node.dataset.leaving = "1";
    setTimeout(() => node.remove(), 240);
  }, 3600);
}

/* ---------- overlays: focus trap + restore + promise dialogs ---------- */

const overlayStack = [];
let dialogDone = null;

function focusables(root) {
  return [...root.querySelectorAll('a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])')]
    .filter((el) => el.offsetParent !== null);
}

function openOverlay(el, focusSel) {
  if (overlayStack.some((m) => m.el === el)) return;
  overlayStack.push({ el, prev: document.activeElement });
  el.hidden = false;
  document.body.style.overflow = "hidden";
  requestAnimationFrame(() => {
    const target = focusSel ? el.querySelector(focusSel) : null;
    (target || focusables(el)[0] || el).focus?.();
  });
}

function closeOverlay(el) {
  if (!el || el.hidden || el.dataset.closing) return;
  const idx = overlayStack.findIndex((m) => m.el === el);
  const prev = idx >= 0 ? overlayStack[idx].prev : null;
  if (idx >= 0) overlayStack.splice(idx, 1);
  const finish = () => {
    el.hidden = true;
    delete el.dataset.closing;
    if (!overlayStack.length) document.body.style.overflow = "";
    prev?.focus?.();
  };
  if (reduceMotion()) { finish(); return; }
  el.dataset.closing = "1";
  setTimeout(finish, 140);
}

function finishDialog(value) {
  const done = dialogDone;
  dialogDone = null;
  closeOverlay($("#dialog"));
  done?.(value);
}

function prepareDialog(title, message) {
  const dlg = $("#dialog");
  $("#dialog-title").textContent = title;
  const text = $("#dialog-text");
  text.hidden = false;
  text.textContent = message;
  const row = dlg.querySelector(".dialog-input-row");
  if (row) row.hidden = true;
  $("#dialog-cancel").hidden = false;
  return dlg;
}

function askConfirm(message, opts = {}) {
  return new Promise((resolve) => {
    const dlg = prepareDialog(opts.title || "确认", message);
    const ok = $("#dialog-ok");
    ok.textContent = opts.okText || "确定";
    ok.className = `btn ${opts.danger ? "danger" : "primary"}`;
    dialogDone = resolve;
    openOverlay(dlg, "#dialog-cancel");
  });
}

function askText(title, value = "", placeholder = "") {
  return new Promise((resolve) => {
    const dlg = prepareDialog(title, "");
    $("#dialog-text").hidden = true;
    let row = dlg.querySelector(".dialog-input-row");
    if (!row) {
      row = document.createElement("div");
      row.className = "dialog-input-row";
      row.innerHTML = '<input id="dialog-input" type="text" autocomplete="off"/>';
      $("#dialog-text").insertAdjacentElement("afterend", row);
    }
    row.hidden = false;
    const input = row.querySelector("input");
    input.value = value;
    input.placeholder = placeholder;
    $("#dialog-ok").textContent = "确定";
    $("#dialog-ok").className = "btn primary";
    dialogDone = (okay) => {
      row.hidden = true;
      $("#dialog-text").hidden = false;
      resolve(okay ? input.value.trim() : null);
    };
    openOverlay(dlg, "#dialog-input");
    input.select?.();
  });
}

function trapKeys(ev) {
  const top = overlayStack[overlayStack.length - 1];
  if (!top) return;
  if (ev.key === "Escape") {
    ev.preventDefault();
    if (top.el.id === "dialog") finishDialog(false);
    else closeOverlay(top.el);
    return;
  }
  if (ev.key !== "Tab") return;
  const list = focusables(top.el);
  if (!list.length) return;
  const first = list[0];
  const last = list[list.length - 1];
  if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); }
  else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
}

function rel(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

function fmtInt(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return Number(value).toLocaleString("en-US");
}

function fmtCtx(value) {
  const n = Number(value);
  if (!n) return "—";
  // 优先级（用户规则）：2 的幂相关（能整除 Mi/Ki 且为整数）→ Mi/Ki 无小数；
  // 其次 10 的整数倍 → 十进制 K/M 无小数；一般数 → 十进制 K/M 取整无小数。
  if (n >= 1048576 && n % 1048576 === 0) return `${n / 1048576}Mi`;
  if (n >= 1024 && n % 1024 === 0) return `${n / 1024}Ki`;
  if (n % 1000 === 0) return n >= 1000000 ? `${n / 1000000}M` : `${n / 1000}K`;
  if (n >= 10000000) return `${Math.round(n / 1000000)}M`;
  if (n >= 1000) return `${Math.round(n / 1000)}K`;
  return `${n}`;
}

function clockLabel(ts) {
  const d = new Date(ts * 1000);
  return d.toTimeString().slice(0, 8);
}

async function jsonFetch(url, options) {
  const resp = await fetch(url, options);
  if (!resp.ok) throw new Error(`${resp.status} ${resp.statusText}`);
  return resp.json();
}

/* --------------------------------------------------------------- theme */

const THEMES = [
  { id: "dark", label: "暗色" },
  { id: "light", label: "亮色" },
  { id: "amoled", label: "纯黑" },
];

function applyTheme(id) {
  const root = document.documentElement;
  const theme = THEMES.find((t) => t.id === id) || THEMES[0];
  root.dataset.theme = theme.id === "amoled" ? "dark" : theme.id;
  if (theme.id === "amoled") root.dataset.amoled = "1"; else delete root.dataset.amoled;
  $("#theme-label").textContent = theme.label;
  $("#theme-toggle").setAttribute("aria-label", `切换主题（当前：${theme.label}）`);
  localStorage.setItem("neko-theme", theme.id);
}

function cycleTheme() {
  const current = localStorage.getItem("neko-theme") || "dark";
  const index = THEMES.findIndex((t) => t.id === current);
  applyTheme(THEMES[(index + 1) % THEMES.length].id);
}

/* --------------------------------------------------------------- nav */

function positionRail() {
  const nav = $(".rail nav");
  const active = $('.rail-btn[aria-current="page"]');
  const ind = $(".rail-active");
  if (!nav || !ind) return;
  if (!active) { ind.style.opacity = "0"; return; }
  ind.style.opacity = "1";
  const nr = nav.getBoundingClientRect();
  const ar = active.getBoundingClientRect();
  if (window.matchMedia("(max-width: 600px)").matches) {
    ind.style.setProperty("--rail-x", `${ar.left - nr.left}px`);
    ind.style.width = `${ar.width}px`;
  } else {
    ind.style.setProperty("--rail-y", `${ar.top - nr.top}px`);
    ind.style.width = "";
  }
}

function showPage(name) {
  const apply = () => applyPage(name);
  if (document.startViewTransition && !reduceMotion()) document.startViewTransition(apply);
  else apply();
}

function applyPage(name) {
  const bootHash = location.hash; // replaceState 前捕获，深链 #providers&new 才生效
  if (name === "apis") name = "providers"; // 旧深链兼容
  state.nav = name;
  $$(".page").forEach((page) => {
    if (page.id === `page-${name}`) page.dataset.active = "1";
    else delete page.dataset.active;
  });
  const railKey = name === "providers" ? "models" : name;
  $$(".rail-btn[data-nav]").forEach((btn) => {
    if (btn.dataset.nav === railKey) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });
  const tabs = $("#models-tabs");
  if (tabs) tabs.hidden = !(name === "models" || name === "providers");
  if (tabs) tabs.classList.toggle("is-stuck", window.scrollY > 8);
  $$(".mtab[data-mtab]").forEach((tab) => {
    const on = tab.dataset.mtab === (name === "providers" ? "providers" : "models");
    tab.classList.toggle("is-on", on && (name === "models" || name === "providers"));
    tab.setAttribute("aria-selected", on && (name === "models" || name === "providers") ? "true" : "false");
  });
  const [title, sub] = TITLES[name] || TITLES.overview;
  $("#page-title").textContent = title;
  $("#page-sub").textContent = sub;
  if (location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
  positionRail();
  if (name === "blueprints") {
    refreshBlueprints();
  }
  if (name === "metrics") {
    const chart = $("#chart");
    if (chart) delete chart.dataset.drawn;
    refreshMetrics();
    refreshLogs();
  }
  if (name === "models") {
    renderModels();
    refreshProviders();
  }
  if (name === "net") refreshNet();
  if (name === "teams") refreshTeams();
  if (name === "providers") {
    refreshRegistry();
    // 深链 #providers&new = 打开「添加提供者模型」模态（取证/直达）
    if (bootHash.endsWith("&new")) setTimeout(() => openRegModal("add", "", false), 350);
  }
}

/* --------------------------------------------------------------- overview */

function renderGpu(gpu) {
  const bar = $("#gpu-bar");
  const txt = $("#gpu-txt");
  if (!gpu || !gpu.available) {
    bar.style.width = "0%";
    txt.textContent = "GPU 不可用";
    return;
  }
  const usedPct = gpu.total_mib ? (gpu.used_mib / gpu.total_mib) * 100 : 0;
  bar.style.width = `${Math.min(100, usedPct).toFixed(1)}%`;
  bar.style.background = usedPct > 88 ? "var(--error)" : usedPct > 70 ? "var(--warning)" : "var(--primary)";
  txt.textContent = `${fmtInt(gpu.free_mib)} MiB 空闲 · ${Math.round(usedPct)}%`;
}

function tileDefs(overview) {
  const metrics = state.metrics?.summary;
  const decision = overview.t1.decision;
  const probes = Object.values(overview.probes || {});
  const healthy = probes.filter((p) => p.ok).length;
  const m24 = state.metrics24h;
  return {
    gpu: {
      label: "GPU 空闲显存",
      value: overview.gpu?.available ? fmtInt(overview.gpu.free_mib) : "—",
      unit: "MiB",
      foot: overview.gpu?.available ? `${overview.gpu.name} · ${overview.gpu.util_pct}% util` : "nvidia-smi 不可用",
    },
    tier: {
      label: "当前 T1 档位",
      value: (decision.tier || "—").replace("bonsai-", ""),
      unit: "",
      foot: `${rel(overview.uptime_seconds)} uptime · 默认 ${overview.default}`,
    },
    calls: {
      label: "调用（窗口内）",
      value: metrics ? fmtInt(metrics.total) : "—",
      unit: "次",
      foot: metrics ? `错误 ${metrics.errors} · ${Object.keys(metrics.by_backend || {}).length} 个后端` : "采集静默中",
    },
    p95: {
      label: "P95 延迟",
      value: metrics ? fmtInt(metrics.p95_ms) : "—",
      unit: "ms",
      foot: metrics ? `p50 ${fmtInt(metrics.p50_ms)}ms · avg ${fmtInt(metrics.avg_ms)}ms` : "—",
    },
    cache: {
      label: "缓存命中",
      value: state.metrics?.cache ? `${((state.metrics.cache.hit_ratio || 0) * 100).toFixed(0)}` : "—",
      unit: "%",
      foot: state.metrics?.cache
        ? `${fmtInt(state.metrics.cache.cached_tokens)} / ${fmtInt(state.metrics.cache.prompt_tokens)} prompt tokens`
        : "窗口内无数据",
    },
    sess: {
      label: "活跃会话",
      value: state.metrics?.sessions ? String(state.metrics.sessions.active ?? 0) : "—",
      unit: "",
      foot: state.metrics?.sessions
        ? `追踪 ${state.metrics.sessions.tracked} · 最大 ctx ${fmtCtx(state.metrics.sessions.max_ctx || 0)}`
        : "窗口内无数据",
    },
    probes: {
      label: "服务探活",
      value: `${healthy}/${probes.length}`,
      unit: "在线",
      foot: probes.length ? probes.map((p) => (p.ok ? "ok" : "down")).join(" · ") : "—",
    },
    trend: {
      label: "调用趋势 · 24h",
      value: m24 ? fmtInt(m24.summary?.total ?? 0) : "—",
      unit: "次",
      foot: m24 ? `错误 ${fmtInt(m24.summary?.errors ?? 0)} · p95 ${fmtInt(m24.summary?.p95_ms ?? 0)}ms` : "24h 数据载入中",
      chart: true,
      wide: true,
    },
  };
}

function trendSpark() {
  const m24 = state.metrics24h;
  if (!m24 || !(m24.calls || []).length) return '<span class="hint spark-empty">暂无 24h 调用</span>';
  const W = 240, H = 48, BUCKETS = 48;
  const now = Date.now() / 1000;
  const counts = new Array(BUCKETS).fill(0);
  const errs = new Array(BUCKETS).fill(0);
  const ms = Array.from({ length: BUCKETS }, () => []);
  const span = BUCKETS * 30 * 60;
  for (const c of m24.calls) {
    const idx = Math.floor((c.ts - (now - span)) / (span / BUCKETS));
    if (idx < 0 || idx >= BUCKETS) continue;
    counts[idx] += 1;
    if (c.status >= 400) errs[idx] += 1;
    if (typeof c.ms === "number") ms[idx].push(c.ms);
  }
  const p95 = ms.map((arr) => {
    if (!arr.length) return null;
    arr.sort((a, b) => a - b);
    return arr[Math.min(arr.length - 1, Math.floor(arr.length * 0.95))];
  });
  const maxC = Math.max(1, ...counts);
  const maxP = Math.max(1, ...p95.filter((v) => v != null));
  const x = (i) => (i / (BUCKETS - 1)) * W;
  const areaPts = counts.map((c, i) => [x(i), H - 6 - (c / maxC) * (H - 14)]);
  const p95Pts = p95.map((v, i) => (v == null ? null : [x(i), H - 6 - (v / maxP) * (H - 14)]));
  const area = "M0," + H + " " + areaPts.map(([px, py]) => `L${px.toFixed(1)},${py.toFixed(1)}`).join(" ") + ` L${W},${H} Z`;
  const p95Path = p95Pts.filter(Boolean).map(([px, py]) => `${px.toFixed(1)},${py.toFixed(1)}`).join(" ");
  const dots = p95Pts.map((p, i) => (p ? (errs[i] ? `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="2" fill="var(--error)"/>` : "") : "")).join("");
  return `
    <svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">
      <path d="${area}" fill="var(--primary)" opacity="0.18"/>
      <path d="M${areaPts.map(([px, py]) => `${px.toFixed(1)},${py.toFixed(1)}`).join(" L")}" fill="none" stroke="var(--primary)" stroke-width="1.5" vector-effect="non-scaling-stroke"/>
      ${p95Path ? `<path d="M${p95Path.split(" ").map((pt, i) => (i ? `L${pt}` : pt)).join(" ")}" fill="none" stroke="var(--warning)" stroke-width="1.5" vector-effect="non-scaling-stroke"/>` : ""}
      ${dots}
    </svg>`;
}

function tileCollapsed(key, defs) {
  return state.tiles.closed.has(key);
}

function buildTileEl(k, d, defs) {
  const el = document.createElement("div");
  el.className = "stat" + (d.wide ? " wide" : "");
  el.dataset.key = k;
  el.innerHTML = `
    <div class="stat-body">
      <div class="label"><span class="l-txt">${esc(d.label)}</span><span class="l-spark">${d.chart ? trendSpark() : ""}</span></div>
      <div class="value"><span class="v-main">${esc(d.value)}</span>${d.unit ? `<small>${esc(d.unit)}</small>` : ""}</div>
      ${d.chart ? "" : `<div class="foot">${esc(d.foot)}</div>`}
    </div>
    ${d.chart ? "" : '<button class="stat-chevron" title="折叠 / 展开">▾</button>'}
    <div class="stat-tools">
      <button class="tool-btn" title="磁贴管理">⋯</button>
      <div class="stat-menu">
        <button data-cmd="up">↑ 上移</button>
        <button data-cmd="down">↓ 下移</button>
        <button data-cmd="toggle">折叠</button>
        <button data-cmd="hide">隐藏磁贴</button>
      </div>
    </div>`;
  syncTileEl(el, k, d, defs);
  return el;
}

function syncTileEl(el, k, d, defs) {
  el.classList.toggle("collapsed", tileCollapsed(k, defs));
  const toggle = el.querySelector('[data-cmd="toggle"]');
  if (toggle) toggle.textContent = tileCollapsed(k, defs) ? "展开" : "折叠";
}

function animateNumber(el, next) {
  const prev = el.dataset.raw ?? "";
  el.dataset.raw = next;
  const clean = /^[\d,]+$/.test(String(next));
  const a = Number(String(prev).replace(/,/g, ""));
  const b = Number(String(next).replace(/,/g, ""));
  if (!clean || reduceMotion() || prev === next || !Number.isFinite(a) || !Number.isFinite(b) || a === b) {
    el.textContent = next;
    return;
  }
  const t0 = performance.now();
  const dur = 300;
  const step = (t) => {
    const k = Math.min(1, (t - t0) / dur);
    const e = 1 - Math.pow(1 - k, 3);
    el.textContent = Math.round(a + (b - a) * e).toLocaleString("en-US");
    if (k < 1) requestAnimationFrame(step);
    else el.textContent = next;
  };
  requestAnimationFrame(step);
}

function updateTileEl(el, k, d, defs) {
  el.querySelector(".l-txt").textContent = d.label;
  if (d.chart) el.querySelector(".l-spark").innerHTML = trendSpark();
  animateNumber(el.querySelector(".v-main"), d.value);
  const small = el.querySelector(".value small");
  if (small) small.textContent = d.unit || "";
  const foot = el.querySelector(".stat-body .foot");
  if (foot) foot.textContent = d.foot || "";
  syncTileEl(el, k, d, defs);
}

/* keyed diff：只更新文案与类名，不重建 DOM —— 4s 轮询重渲染不会毁掉 hover 的 ⋯ 菜单 */
function renderStats(overview) {
  const defs = tileDefs(overview);
  const t = state.tiles;
  const host = $("#stats");
  if (host.dataset.skel) { host.innerHTML = ""; delete host.dataset.skel; }
  const visible = t.order.filter((k) => defs[k] && !t.hidden.has(k));
  const existing = new Map($$("#stats .stat").map((el) => [el.dataset.key, el]));
  visible.forEach((k) => {
    const d = defs[k];
    const el = existing.get(k);
    if (el) updateTileEl(el, k, d, defs);
    else host.appendChild(buildTileEl(k, d, defs));
  });
  for (const [k, el] of existing) if (!visible.includes(k)) el.remove();
  const hiddenKeys = t.order.filter((k) => defs[k] && t.hidden.has(k));
  let chips = host.querySelector(".tile-chips");
  if (hiddenKeys.length) {
    if (!chips) {
      chips = document.createElement("div");
      chips.className = "tile-chips";
      host.appendChild(chips);
    }
    chips.innerHTML = hiddenKeys.map((k) => `<button class="tile-chip" data-restore="${k}">＋ ${esc(defs[k].label)}</button>`).join("") + '<button class="tile-chip" data-tile-reset>重置布局</button>';
  } else if (chips) chips.remove();
}

function renderLadder(overview) {
  const { ladder, decision } = overview.t1;
  const free = decision.free_mib;
  const margin = 512;
  $("#tier-current").textContent = decision.tier;
  const pressure = decision.running >= 2 ? ` · 并行 ${decision.running} 已降档` : "";
  $("#tier-hint").textContent = `可用 ${fmtInt(free)} MiB${pressure} · 需留 ${margin} MiB 余量`;
  $("#ladder").innerHTML = ladder.map((tier) => {
    const fit = free >= tier.estimate_mib + margin;
    const active = tier.active ? "data-active" : "";
    return `
      <div class="tier" ${active} data-fit="${fit ? 1 : 0}">
        <span class="name">
          ${active ? '<svg class="tick" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="m3 8.5 3.2 3.2L13 4.8"/></svg>' : '<span style="width:14px"></span>'}
          ${esc(tier.name)}
        </span>
        <span class="meta">ctx ${fmtCtx(tier.ctx)}</span>
        <span class="need">需 ${fmtInt(tier.estimate_mib + margin)} MiB</span>
        <span class="meta">${fit ? "可容纳" : "余量不足"}</span>
      </div>`;
  }).join("");
}

function renderTierHistory(overview) {
  const body = $("#tier-history-body");
  if (!body) return;
  const rows = (overview.t1 && overview.t1.history) || [];
  const hint = $("#tier-history-hint");
  const last = rows.length ? rows[rows.length - 1] : null;
  if (hint) hint.textContent = last ? `${rows.length} 次切换 · 最近 ${rel(Date.now() / 1000 - last.ts)} 前` : "仅记录档位变化 · 最多 120 条";
  if (!rows.length) {
    body.innerHTML = emptyRow(5, "暂无档位切换");
    return;
  }
  body.innerHTML = rows.slice().reverse().map((row) => {
    const moved = row.from ? `${String(row.from).replace("bonsai-", "")} → ${String(row.tier).replace("bonsai-", "")}` : String(row.tier).replace("bonsai-", "");
    return `<tr>
      <td class="mono">${esc(clockLabel(row.ts))}</td>
      <td><span class="pill accent">${esc(moved)}</span></td>
      <td class="mono">${fmtInt(row.free_mib)} MiB</td>
      <td class="mono">${esc(String(row.running ?? "—"))}</td>
      <td class="reason">${esc((row.reasons || []).slice(-1)[0] || "—")}</td>
    </tr>`;
  }).join("");
}

function renderProbes(overview) {
  const probes = overview.probes || {};
  const entries = Object.entries(probes);
  if (!entries.length) {
    $("#probes").innerHTML = '<div class="empty">未配置探活目标</div>';
    return;
  }
  $("#probes").innerHTML = entries.map(([name, probe]) => {
    const status = Number(probe.status ?? 0);
    const reachable = Boolean(probe.ok);
    const gated = status === 401 || status === 403;
    const wrongPath = status === 404;
    const tone = reachable ? (gated || wrongPath ? "warn" : "ok") : "err";
    const label = reachable ? (gated ? "需鉴权" : wrongPath ? "端点不符" : "正常") : "不可达";
    const detail = reachable
      ? `${fmtInt(probe.ms)} ms · ${status || "—"}`
      : `${esc(probe.error || `HTTP ${probe.status ?? "?"}`)}`;
    return `
      <div class="probe">
        <span class="status-dot ${tone}"></span>
        <div>
          <div class="name">${esc(name)}</div>
          <div class="ms">${detail}</div>
        </div>
        <div class="spacer"></div>
        <span class="pill ${tone}"><span class="dot"></span>${label}</span>
      </div>`;
  }).join("");
}

function renderOnline(overview) {
  const grid = $("#online-grid");
  if (!grid) return;
  const list = overview.online || [];
  if (!list.length) {
    grid.innerHTML = '<div class="empty">registry 中没有在线后端</div>';
    return;
  }
  grid.innerHTML = list.map((o) => {
    const tone = o.state === "ok" ? "ok" : o.state === "degraded" ? "err" : o.state === "cooling" ? "warn" : "idle";
    const label = o.state === "ok" ? "正常"
      : o.state === "degraded" ? "降级"
      : o.state === "cooling" ? `冷却 ${Math.ceil(o.cooldown_seconds)}s`
      : "未使用";
    const p = o.probe;
    const probeTxt = !p ? "未探活" : p.ok ? `可达 ${fmtInt(p.ms)}ms` : `${p.status ? "HTTP " + p.status : "失败"}`;
    const probeTone = !p ? "mute" : p.ok ? (p.status === 401 || p.status === 403 ? "warn" : "") : "err";
    const needsKey = Boolean(p) && (p.status === 401 || p.status === 403);
    const keyTxt = o.has_key ? "key ✓" : needsKey ? "缺 key" : "免鉴权";
    return `
      <div class="online">
        <div class="head">
          <span class="status-dot ${tone}"></span>
          <div style="min-width:0;flex:1">
            <div class="title" title="${esc(o.name)}">${esc(o.name)}</div>
            <div class="host" title="${esc(o.host || "")}">${esc(o.host || "—")}</div>
          </div>
          <span class="pill ${tone === "idle" ? "mute" : tone}"><span class="dot"></span>${esc(label)}</span>
        </div>
        <div class="nums">
          <div><span class="k">1h 调用</span><span class="v">${fmtInt(o.calls)}</span></div>
          <div><span class="k">错误 / 429</span><span class="v">${fmtInt(o.errors)} / ${fmtInt(o.rate_limits)}</span></div>
          <div><span class="k">p95</span><span class="v">${o.p95_ms ? fmtInt(o.p95_ms) + " ms" : "—"}</span></div>
        </div>
        <div class="foot">
          <span class="pill plain">${keyTxt}</span>
          <span class="hint">${esc(probeTxt)}</span>
          <div class="spacer"></div>
          <button class="btn" data-act="probe-online" data-name="${esc(o.name)}">探活</button>
        </div>
      </div>`;
  }).join("");
}

function renderRecent(metrics) {
  const body = $("#recent-body");
  const rows = (metrics?.calls || []).slice(-14).reverse();
  if (!rows.length) {
    body.innerHTML = emptyRow(5, "暂无调用");
    $("#recent-hint").textContent = "窗口内无记录";
    return;
  }
  $("#recent-hint").textContent = `${rows.length} / ${metrics.summary.total} 条`;
  body.innerHTML = rows.map((row) => {
    const bad = row.status >= 400;
    return `
      <tr class="${bad ? "row-err" : ""}">
        <td class="mono">${clockLabel(row.ts)}</td>
        <td class="mono">${esc(row.model || "—")}</td>
        <td class="mono">${esc(row.backend)}</td>
        <td><span class="pill ${bad ? "err" : "ok"}"><span class="dot"></span>${esc(row.status)}</span></td>
        <td class="mono">${fmtInt(row.ms)} ms</td>
      </tr>`;
  }).join("");
}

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
  const haystack = [model.id, model.cfg.file, model.cfg.provider, model.cfg.backend,
    model.cfg.quant, regCfg.provider, meta?.provider]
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
    cmp = a.id.localeCompare(b.id);
  }
  return cmp * dir || a.id.localeCompare(b.id);
}

function tableStatus(model, onlineRow) {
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
  const provider = model.cfg.backend === "online"
    ? (meta?.provider || model.cfg.provider || "—")
    : model.cfg.backend === "router" ? "router" : "—";
  const reasoning = meta?.cfg?.reasoning === true;
  const canStart = !model.runtime.online && !model.runtime.static && !model.runtime.running;
  const canStop = !model.runtime.online && !model.runtime.static && model.runtime.running;
  const acts = [
    canStart ? `<button class="mini" data-act="start" data-name="${esc(model.id)}" title="加载 ${esc(model.id)}">加载</button>` : "",
    canStop ? `<button class="mini danger" data-act="stop" data-name="${esc(model.id)}" title="卸载 ${esc(model.id)}">卸载</button>` : "",
    `<button class="mini" data-act="pin" data-name="${esc(model.id)}" title="将 ${esc(model.id)} 设为默认模型">默认</button>`,
    meta ? `<button class="mini" data-act="edit" data-name="${esc(model.id)}" title="查看并编辑该模型的覆盖字段">属性</button>` : "",
    ov.length ? `<button class="mini warn" data-restore="${esc(model.id)}" title="恢复继承：移除全部 ${ov.length} 项覆盖">恢复继承</button>` : "",
  ].filter(Boolean).join("");
  return `
      <tr data-model="${esc(model.id)}">
        <td class="chk"><input type="checkbox" data-models-sel="${esc(model.id)}"${stateModels.sel.has(model.id) ? " checked" : ""} aria-label="选择 ${esc(model.id)}"></td>
        <td class="mono model-name" title="${esc(model.id)}">${esc(model.id)}</td>
        <td class="mono provider-cell">${esc(provider)}</td>
        <td class="mono ctx-cell">${esc(fmtCtx(model.cfg.ctx || model.context_length))}</td>
        <td class="mods-cell">${mods.length ? esc(mods.map((m) => MODALITY_LABEL[m] || m).join(" / ")) : "—"}</td>
        <td>${reasoning ? '<span class="pill accent">推理</span>' : '<span class="muted">—</span>'}</td>
        <td class="ov-cell">${meta
          ? `<button type="button" class="pill accent ov-btn" data-act="edit" data-name="${esc(model.id)}" title="${esc(ov.length ? "覆盖：" + ov.join(", ") : "查看继承来源与逐字段编辑")}">${ov.length ? `覆盖 ${ov.length}` : "继承"}</button>`
          : '<span class="muted">—</span>'}</td>
        <td><span class="pill ${st.tone === "ok" ? "ok" : st.tone === "warn" ? "warn" : "mute"}"><span class="dot"></span>${esc(st.text)}${st.ms ? ` · ${fmtInt(st.ms)}ms` : ""}</span></td>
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
      ctx: ent.ctx,
      max_output: ent.max_output,
      reasoning: ent.reasoning === true,
      tool_call: ent.tool_call === true,
      attachment: ent.attachment === true,
      modalities: {
        input: [...(((ent.modalities || {}).input) || ["text"])],
        output: [...(((ent.modalities || {}).output) || ["text"])],
      },
      cost: { ...(ent.cost || {}) },
    },
  };
  renderModelEditor();
  openOverlay($("#model-editor"), "#model-editor-save");
}

function meField(key, label, control, hint) {
  const st = state.modelEdit;
  const ov = st.ov.has(key);
  return `<label class="me-row${ov ? " is-ov" : ""}">
    <span class="me-label">${esc(label)}${ov ? '<i class="pill accent me-badge">覆盖</i>' : ""}</span>
    <span class="me-ctl">${control}</span>
    <span class="me-actions">${ov ? `<button type="button" class="mini" data-me-restore="${esc(key)}" title="移除该字段覆盖，回退到 provider 基座">恢复继承</button>` : '<span class="hint">继承</span>'}</span>
    ${hint ? `<span class="me-hint hint">${esc(hint)}</span>` : ""}
  </label>`;
}

function renderModelEditor() {
  const st = state.modelEdit;
  const body = $("#model-editor-body");
  if (!st || !body) return;
  const d = st.draft;
  const b = st.base || {};
  $("#model-editor-title").textContent = st.model;
  $("#model-editor-sub").textContent = `${st.pid} · ${b.backend || "online"}${b.upstream_model && b.upstream_model !== st.model ? ` · 上游 ${b.upstream_model}` : ""}`;
  const modsRow = (side, label) => `
    <div class="me-mods" data-me-mods="${side}">
      ${ME_MODS.map(
        (m) => `<label class="chk"><input type="checkbox" data-me-mod="${side}" value="${m}"${(d.modalities[side] || []).includes(m) ? " checked" : ""}> ${MODALITY_LABEL[m] || m}</label>`,
      ).join("")}
    </div>`;
  const numCtl = (key, step = 1024) =>
    `<input type="number" min="0" step="${step}" data-me="${key}" value="${d[key] ?? ""}" placeholder="继承 ${b[key] ?? "—"}">`;
  const swCtl = (key, label) =>
    `<label class="chk"><input type="checkbox" data-me="${key}"${d[key] ? " checked" : ""}> ${label}</label>`;
  const costCtl = (key, label) =>
    `<label class="ctrl mini-ctl"><span>${label}</span><input type="number" min="0" step="0.01" data-me-cost="${key}" value="${d.cost?.[key] ?? ""}" placeholder="继承 ${b.cost?.[key] ?? "—"}"></label>`;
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
      <h4>成本（每百万 token）</h4>
      <div class="me-row"><span class="me-label">价格</span><span class="me-ctl me-cost">${costCtl("input", "输入")}${costCtl("output", "输出")}</span><span class="me-actions"></span></div>
    </section>
    <section class="drawer-sec">
      <h4>覆盖了什么</h4>
      <div class="hint" id="me-ov-list">${st.ov.size ? [...st.ov].map((k) => `<span class="pill mono">${esc(k)}</span>`).join(" ") : "无覆盖，全部继承 provider 基座"}</div>
    </section>`;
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
  if (d.ctx !== undefined) cfg.ctx = d.ctx;
  if (d.max_output !== undefined) cfg.max_output = d.max_output;
  cfg.reasoning = !!d.reasoning;
  cfg.tool_call = !!d.tool_call;
  cfg.attachment = !!d.attachment;
  cfg.modalities = { input: d.modalities.input, output: d.modalities.output };
  const cost = {};
  for (const [k, v] of Object.entries(d.cost || {})) if (v !== undefined && v !== null) cost[k] = v;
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
    await refreshProvidersData();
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
  $$("[data-model-close]").forEach((el) => el.addEventListener("click", () => closeOverlay($("#model-editor"))));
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

async function refreshModelHealth() {
  const el = $("#model-health");
  const btn = $("#model-unhide");
  if (!el) return;
  try {
    const h = await (await fetch("/api/ui/model-health")).json();
    const hidden = h.hidden || [];
    el.textContent = hidden.length ? `已隐藏 ${hidden.length} 个失败模型` : "";
    el.title = hidden.length
      ? `连续失败 ≥${h.hide_after} 次（${Math.round((h.ttl_seconds || 0) / 60)} 分钟内）自动隐藏：${hidden.join("、")}`
      : "";
    if (btn) btn.hidden = !hidden.length;
  } catch {
    el.textContent = "";
    if (btn) btn.hidden = true;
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
    await refreshOverview();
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

/* --------------------------------------------------------------- sessions */

function renderSessions(overview) {
  const sessions = overview.sessions || [];
  $("#session-hint").textContent = sessions.length ? `${sessions.length} 条亲和` : "暂无亲和记录";
  $("#session-body").innerHTML = sessions.length
    ? sessions.map((row) => `
      <tr>
        <td class="mono">${esc(row.sid)}</td>
        <td class="mono">${esc(row.backend)}</td>
        <td class="mono">${rel(row.age_seconds)}</td>
      </tr>`).join("")
    : emptyRow(3, "暂无会话亲和");

  const blacklist = overview.blacklist || [];
  $("#blacklist-hint").textContent = blacklist.length ? `${blacklist.length} 条记录` : "无";
  $("#blacklist-body").innerHTML = blacklist.length
    ? blacklist.map((row) => `
      <tr>
        <td class="mono">${esc(row.model || "—")}</td>
        <td class="mono">${esc(row.backend)}</td>
        <td class="mono">${rel(row.age_seconds)}</td>
      </tr>`).join("")
    : emptyRow(3, "没有 404 学习记录");
}

/* --------------------------------------------------------------- metrics */

function bucketize(calls, seconds, size) {
  const now = Math.floor(Date.now() / 1000);
  const start = now - seconds;
  const count = Math.ceil(seconds / size);
  const buckets = Array.from({ length: count }, (_, i) => ({
    t: start + i * size,
    lat: [],
    err: 0,
    n: 0,
  }));
  for (const call of calls) {
    const index = Math.floor((call.ts - start) / size);
    if (index < 0 || index >= count) continue;
    buckets[index].lat.push(call.ms);
    buckets[index].n += 1;
    if (call.status >= 400) buckets[index].err += 1;
  }
  return buckets.map((bucket) => {
    const sorted = bucket.lat.sort((a, b) => a - b);
    const p95 = sorted.length ? sorted[Math.min(sorted.length - 1, Math.round((sorted.length - 1) * 0.95))] : 0;
    return { ...bucket, p95 };
  });
}

function smoothPath(points) {
  if (points.length < 2) return "";
  let d = `M ${points[0][0].toFixed(2)} ${points[0][1].toFixed(2)}`;
  for (let i = 0; i < points.length - 1; i += 1) {
    const p0 = points[Math.max(0, i - 1)];
    const p1 = points[i];
    const p2 = points[i + 1];
    const p3 = points[Math.min(points.length - 1, i + 2)];
    const c1x = p1[0] + (p2[0] - p0[0]) / 6;
    const c1y = p1[1] + (p2[1] - p0[1]) / 6;
    const c2x = p2[0] - (p3[0] - p1[0]) / 6;
    const c2y = p2[1] - (p3[1] - p1[1]) / 6;
    d += ` C ${c1x.toFixed(2)} ${c1y.toFixed(2)}, ${c2x.toFixed(2)} ${c2y.toFixed(2)}, ${p2[0].toFixed(2)} ${p2[1].toFixed(2)}`;
  }
  return d;
}

function chartSeries() {
  try {
    const raw = JSON.parse(localStorage.getItem("olmr.chartSeries") || "null");
    if (Array.isArray(raw) && raw.length) return new Set(raw);
  } catch (err) {
    /* ignore */
  }
  return new Set(["latency", "errors"]);
}

function saveChartSeries(set) {
  localStorage.setItem("olmr.chartSeries", JSON.stringify([...set]));
  $$("#chart-series .series-chip").forEach((chip) => {
    const on = set.has(chip.dataset.series);
    chip.classList.toggle("is-on", on);
    chip.setAttribute("aria-pressed", on ? "true" : "false");
  });
}

function windowLabel(seconds) {
  if (seconds >= 86400) return `-${Math.round(seconds / 86400)}d`;
  if (seconds >= 3600) return `-${Math.round(seconds / 3600)}h`;
  return `-${Math.max(1, Math.round(seconds / 60))}m`;
}

function renderChart(metrics) {
  const svg = $("#chart");
  const width = Math.max(320, Math.round(svg.clientWidth || 720));
  const height = Math.round(svg.getBoundingClientRect().height || 190);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  const padTop = 26;
  const padBottom = 18;
  const series = chartSeries();
  const winSec = metrics?.window_seconds || metricsWindow();
  const buckets = bucketize(metrics?.calls || [], winSec, 15);
  const values = buckets.map((b) => b.p95);
  const peak = Math.max(60, ...values) * 1.18;
  const peakCalls = Math.max(1, ...buckets.map((b) => b.n));
  const stepX = width / Math.max(1, buckets.length - 1);
  const y = (value) => padTop + (1 - value / peak) * (height - padTop - padBottom);
  const yCalls = (value) => padTop + (1 - value / peakCalls) * (height - padTop - padBottom);
  const points = buckets.map((bucket, i) => [i * stepX, y(bucket.p95)]);
  const line = series.has("latency") ? smoothPath(points) : "";
  const area = line ? `${line} L ${width} ${height - padBottom} L 0 ${height - padBottom} Z` : "";
  const callsLine = series.has("calls")
    ? buckets.map((bucket, i) => `${i === 0 ? "M" : "L"} ${i * stepX.toFixed(1)} ${yCalls(bucket.n).toFixed(1)}`).join(" ")
    : "";
  const errors = series.has("errors")
    ? buckets.map((bucket, i) => [i * stepX, bucket.err]).filter(([, n]) => n > 0)
    : [];

  if (!series.size) {
    svg.innerHTML = `<text x="${width / 2}" y="${height / 2}" fill="var(--on-surface-variant)" font-size="12" text-anchor="middle" font-family="var(--font-mono)">选择至少一个系列</text>`;
    return;
  }
  if (!line && !callsLine) {
    svg.innerHTML = `<text x="${width / 2}" y="${height / 2}" fill="var(--on-surface-variant)" font-size="12" text-anchor="middle" font-family="var(--font-mono)">窗口内无调用</text>`;
    $("#p95-value").textContent = "—";
    return;
  }

  const grid = [0.25, 0.5, 0.75].map((f) => {
    const gy = padTop + f * (height - padTop - padBottom);
    return `<line x1="0" x2="${width}" y1="${gy}" y2="${gy}" stroke="var(--outline-variant)" stroke-width="0.5" opacity="0.5"/>`;
  }).join("");

  svg.innerHTML = `
    <defs>
      <linearGradient id="fill" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="var(--primary)" stop-opacity="0.22"/>
        <stop offset="100%" stop-color="var(--primary)" stop-opacity="0.02"/>
      </linearGradient>
    </defs>
    ${grid}
    ${line ? `<path d="${area}" fill="url(#fill)"/>` : ""}
    ${line ? `<path d="${line}" fill="none" stroke="var(--primary)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>` : ""}
    ${callsLine ? `<path d="${callsLine}" fill="none" stroke="var(--prism-violet)" stroke-width="1.5" stroke-dasharray="4 3" opacity="0.85"/>` : ""}
    ${errors.map(([x, n]) => `<circle cx="${x}" cy="${padTop + 2}" r="${Math.min(4, 2 + Math.log2(n + 1))}" fill="var(--error)"/>`).join("")}
    <line x1="0" x2="${width}" y1="${height - padBottom}" y2="${height - padBottom}" stroke="var(--outline)" stroke-width="1"/>
    <text x="0" y="${height - 3}" fill="var(--on-surface-variant)" font-size="10" font-family="var(--font-mono)">${windowLabel(winSec)}</text>
    <text x="${width - 4}" y="${height - 3}" fill="var(--on-surface-variant)" font-size="10" text-anchor="end" font-family="var(--font-mono)">now</text>
    <text x="0" y="11" fill="var(--on-surface-variant)" font-size="10" font-family="var(--font-mono)">${series.has("latency") ? `${Math.round(peak)} ms` : `峰值 ${peakCalls} 次/桶`}</text>
  `;
  $("#p95-value").textContent = fmtInt(metrics.summary.p95_ms);

  if (!svg.dataset.drawn) {
    const lineEl = svg.querySelector("path[stroke]");
    if (lineEl && !reduceMotion() && typeof lineEl.getTotalLength === "function") {
      const len = Math.ceil(lineEl.getTotalLength());
      lineEl.style.setProperty("--len", len);
      lineEl.classList.add("draw");
    }
    svg.dataset.drawn = "1";
  }
}

function renderBars(metrics) {
  const entries = Object.entries(metrics?.summary?.by_backend || {}).sort((a, b) => b[1] - a[1]);
  if (!entries.length) {
    $("#bars").innerHTML = '<div class="empty">窗口内无调用</div>';
    return;
  }
  const max = Math.max(...entries.map(([, n]) => n));
  $("#bars").innerHTML = entries.map(([name, count]) => `
    <div class="bar-row">
      <span class="k">${esc(name)}</span>
      <span class="track"><i style="width:${((count / max) * 100).toFixed(1)}%"></i></span>
      <span class="v">${fmtInt(count)}</span>
    </div>`).join("");
}

const LOG_TARGETS = [
  ["notifications", "通知流", "条"],
  ["metrics", "遥测快照", "条"],
  ["outputs", "生成产物", "个"],
  ["backups", "配置备份", "个"],
];

function fmtBytes(n) {
  const v = Number(n) || 0;
  if (v >= 1073741824) return `${(v / 1073741824).toFixed(2)} GiB`;
  if (v >= 1048576) return `${(v / 1048576).toFixed(1)} MiB`;
  if (v >= 1024) return `${(v / 1024).toFixed(1)} KiB`;
  return `${v} B`;
}

function fmtAge(ts) {
  if (!ts) return "—";
  const sec = Math.max(0, Date.now() / 1000 - Number(ts));
  if (sec < 3600) return `${Math.max(1, Math.round(sec / 60))} 分钟前`;
  if (sec < 86400) return `${Math.round(sec / 3600)} 小时前`;
  return `${Math.round(sec / 86400)} 天前`;
}

function renderLogs(data) {
  const body = $("#logs-body");
  if (!body) return;
  const targets = data.targets || {};
  body.innerHTML = LOG_TARGETS.map(([key, label, unit]) => {
    const item = targets[key] || {};
    const count = key === "notifications" ? item.lines : key === "metrics" ? item.entries : item.files;
    const oldest = key === "notifications" ? (item.oldest ? Date.parse(item.oldest) / 1000 : 0) : item.oldest;
    return `<tr>
      <td>${label}</td>
      <td class="mono">${fmtInt(count || 0)} ${unit}</td>
      <td class="mono">${fmtBytes(item.bytes)}</td>
      <td class="mono">${fmtAge(oldest)}</td>
      <td class="ta-r"><button class="mini" data-log-prune="${key}">清理</button></td>
    </tr>`;
  }).join("");
  const policy = data.policy || {};
  $("#logs-auto").checked = Boolean(policy.auto);
  $("#logs-days").value = String(policy.keep_days || 7);
  $("#logs-status").textContent = policy.auto
    ? `自动清理已开启（每小时检查，保留 ${policy.keep_days} 天）`
    : "自动清理未开启";
}

async function refreshLogs() {
  try {
    renderLogs(await jsonFetch("/api/ui/logs"));
  } catch (err) {
    const status = $("#logs-status");
    if (status) status.textContent = "日志状态读取失败";
  }
}

async function logPrune(target) {
  const days = Number($("#logs-days").value) || 7;
  const label = (LOG_TARGETS.find(([key]) => key === target) || [null, "全部"])[1];
  try {
    const res = await jsonFetch("/api/ui/logs", {
      method: "POST",
      body: JSON.stringify({ op: "prune", target, keep_days: days }),
    });
    const removed = res.removed || {};
    const total = Object.values(removed).reduce((sum, item) => sum + (item.dropped || 0), 0);
    toast(`已清理${label}：${total} 项（保留 ${days} 天）`);
    refreshLogs();
  } catch (err) {
    toast(`清理失败：${err.message}`);
  }
}

async function saveLogPolicy() {
  try {
    await jsonFetch("/api/ui/logs", {
      method: "POST",
      body: JSON.stringify({
        op: "policy",
        auto: $("#logs-auto").checked,
        keep_days: Number($("#logs-days").value) || 7,
      }),
    });
    toast("日志策略已保存");
    refreshLogs();
  } catch (err) {
    toast(`保存失败：${err.message}`);
  }
}

function wireLogs() {
  const box = $("#logs-body");
  if (box) {
    box.addEventListener("click", (event) => {
      const btn = event.target.closest("[data-log-prune]");
      if (btn) logPrune(btn.dataset.logPrune);
    });
  }
  $("#logs-apply")?.addEventListener("click", saveLogPolicy);
  $("#logs-prune-all")?.addEventListener("click", () => logPrune("all"));
}

function renderMetricStats(metrics) {
  const summary = metrics?.summary;
  const cache = metrics?.cache || {};
  const sess = metrics?.sessions || {};
  const retry = metrics?.retry || {};
  const pctFmt = (v) => `${(Number(v || 0) * 100).toFixed(1)}%`;
  const classBits = Object.entries(retry.by_class || {}).map(([k, v]) => `${k}×${v}`).join(" · ") || "无";
  const items = [
    { label: "调用", value: fmtInt(summary?.total ?? 0), unit: "次", foot: `窗口 ${Math.round((metrics?.window_seconds || 0) / 60)} 分钟` },
    { label: "错误", value: fmtInt(summary?.errors ?? 0), unit: "次", foot: summary?.total ? `${((summary.errors / summary.total) * 100).toFixed(1)}% 失败率 · 429×${summary?.status_buckets?.rate_limited ?? 0}` : "—" },
    { label: "缓存命中", value: pctFmt(cache.hit_ratio), unit: "", foot: `${fmtInt(cache.cached_tokens ?? 0)} / ${fmtInt(cache.prompt_tokens ?? 0)} prompt tokens` },
    { label: "会话", value: `${fmtInt(sess.active ?? 0)}/${fmtInt(sess.tracked ?? 0)}`, unit: "活跃/总", foot: `最大 ctx ${fmtCtx(sess.max_ctx || 0)}` },
    { label: "重试", value: fmtInt(retry.retries ?? 0), unit: "次", foot: `对冲胜 ${retry.hedge_wins ?? 0}/${retry.hedge_waves ?? 0} · 免冷却 ${retry.cooldown_disabled ?? 0}` },
    { label: "重试分类", value: String(Object.keys(retry.by_class || {}).length), unit: "类", foot: classBits },
    { label: "吞吐", value: fmtInt(summary?.tokens_per_sec ?? 0), unit: "tok/s", foot: "输出吞吐（窗口均值）" },
    { label: "P50", value: fmtInt(summary?.p50_ms ?? 0), unit: "ms", foot: "中位延迟" },
    { label: "P95", value: fmtInt(summary?.p95_ms ?? 0), unit: "ms", foot: "尾部延迟" },
    { label: "Max", value: fmtInt(summary?.max_ms ?? 0), unit: "ms", foot: "窗口内峰值" },
  ];
  $("#metric-stats").innerHTML = items.map(statTile).join("");
}

/* --------------------------------------------------------------- data loop */

function setLink(ok) {
  const pill = $("#link-pill");
  pill.className = `pill ${ok ? "ok" : "err"}`;
  $("#link-txt").textContent = ok ? "已连接" : "离线";
}

async function refreshOverview() {
  try {
    const data = await jsonFetch("/api/ui/overview");
    state.overview = data;
    setLink(true);
    renderGpu(data.gpu);
    renderStats(data);
    renderLadder(data);
    renderProbes(data);
    renderOnline(data);
    renderTierHistory(data);
    renderSessions(data);
    if (state.nav === "models") renderModels();
    if (!state.metrics) renderRecent(null);
    if (!state.metrics24h || Date.now() - state.metrics24h.ts > 60000) {
      jsonFetch("/api/ui/metrics?window=86400")
        .then((d) => {
          state.metrics24h = { ...d, ts: Date.now() };
          if (state.nav === "overview" && state.overview) renderStats(state.overview);
        })
        .catch(() => {});
    }
    if ((state.nav === "providers" || state.nav === "apis") && Date.now() - state.registryAt > 30000) refreshRegistry();
  } catch (err) {
    setLink(false);
  }
}

function metricsWindow() {
  const n = Number(localStorage.getItem("olmr.metricsWindow") || 900);
  return Number.isFinite(n) && n >= 30 ? n : 900;
}

async function refreshMetrics() {
  try {
    const win = metricsWindow();
    const data = await jsonFetch(`/api/ui/metrics?window=${win}`);
    state.metrics = data;
    renderRecent(data);
    if (state.nav === "metrics") {
      renderChart(data);
      renderBars(data);
      renderMetricStats(data);
    }
    if (state.nav === "overview") {
      renderStats(state.overview || { t1: { decision: {} }, probes: {} });
      renderOnline(state.overview || {});
    }
  } catch (err) {
    /* keep last known values */
  }
}

/* --------------------------------------------------------------- actions */

async function testOnline(name) {
  toast(`测试 ${name} …`);
  try {
    const r = await jsonFetch("/api/ui/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "probe-online", name }),
    });
    const s = r?.probe || r?.result || r || {};
    if (s.ok) toast(`✓ ${name} · ${s.status} · ${s.ms}ms`);
    else toast(`✗ ${name} · ${s.status || "—"} ${s.error || ""}`.trim(), "error");
    await refreshRegistry();
  } catch (err) {
    toast(`测试失败：${err.message}`, "error");
  }
}

async function act(action, name) {
  const key = name || action;
  if (state.busy.has(key)) return;
  state.busy.add(key);
  renderModels();
  try {
    const result = await jsonFetch("/api/ui/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, name }),
    });
    if (result.ok === false) toast(result.warning || "操作未完全生效", "error");
    else if (action === "clear-metrics") toast("指标已清空");
    else toast(`${action} · ${name || ""}`.trim());
    await refreshOverview();
    if (action === "clear-metrics") await refreshMetrics();
  } catch (err) {
    toast(`操作失败：${err.message}`, "error");
  } finally {
    state.busy.delete(key);
    renderModels();
  }
}

/* --------------------------------------------------------------- APIs 管理（registry 热编辑） */

const REG_FIELD_DEFS = {
  online: [
    ["base_url", "base_url", "text"],
    ["upstream_model", "upstream 模型名（可选）", "text"],
    ["key_path", "key 文件路径（~ 可用）", "text"],
    ["proxy", "proxy（如 http://127.0.0.1:7890）", "text"],
    ["ctx", "ctx（token）", "number"],
    ["model_prefix", "model_prefix（逗号分隔）", "text"],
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
  const el = $("#groups-chips");
  if (!el) return;
  const reg = state.registry?.registry || {};
  const groups = reg.online_groups || [];
  const tpls = Object.keys(reg.templates || {});
  let html = groups.length
    ? groups.map((g) => `<span class="chip"><b>${esc(g)}</b><button class="mini warn" data-gdel="${esc(g)}">×</button></span>`).join(" ")
    : '<span class="hint">（暂无命名组，在线模型按 host 自动分组）</span>';
  html += '<span class="hint tpl-chip-sep">模板</span>';
  html += tpls.length
    ? tpls.map((t) => `<span class="chip"><b>${esc(t)}</b><button class="mini warn" data-tpldel="${esc(t)}">×</button></span>`).join(" ")
    : '<span class="hint">（无）</span>';
  el.innerHTML = html;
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
    <td class="chk"><input type="checkbox" data-sel="${esc(name)}"${stateApis.sel.has(name) ? " checked" : ""}></td>
    <td class="mono">${esc(name)}${name === regDefault() ? ' <span class="pill accent">default</span>' : ""}</td>
    <td>${isRouter ? "router" : esc(cfg.backend || "?")}</td>
    <td>${cfg.ctx ? esc(fmtCtx(cfg.ctx)) : "—"}</td>
    <td class="hint">${esc(desc || "—")}</td>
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
      : g.startsWith("online|") ? "在线 · " + g.slice(7) : "本地 · " + g.slice(6);
    const named = g.startsWith("online-group");
    let html = `<tr class="grp"><td colspan="7"><button data-grp="${esc(g)}">${stateApis.groups.has(g) ? "▸" : "▾"}</button> ${esc(title)} <span class="hint">(${groups.get(g).length})</span>`;
    if (named) html += ` <button class="mini warn" data-gdel="${esc(g.slice("online-group|".length))}">删除组</button>`;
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
      <td>${esc(String(provider))}</td>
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
  $("#apis-bulk").hidden = n === 0;
  $("#apis-bulk-txt").textContent = `已选 ${n}`;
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
    if (state.nav === "providers" || state.nav === "apis") renderApis();
  } catch {
    /* 保留旧数据 */
  }
}

const REG_FIELD_HTML5 = {
  base_url: { pattern: "https?://.+", title: "须以 http:// 或 https:// 开头" },
  proxy: { pattern: "(https?|socks5)://.+", title: "须以 http(s):// 或 socks5:// 开头" },
  ctx: { min: "1", title: "须为正整数" },
};

function regFieldHtml([k, label, kind], preVal) {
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
    ${(REG_FIELD_DEFS[type] || []).map(([k, label, kind]) => regFieldHtml([k, label, kind], prefill(k))).join("")}
    ${!img ? '<div class="fhint">后端键 <code>backend</code> 自动填为所选类型（router→router+kind:auto）；空值字段不写入。</div>' : ""}
    <div class="factions">
      <button type="button" class="btn" data-modal-close>取消</button>
      <button type="submit" class="btn primary">${isEdit ? "保存" : "添加"}</button>
    </div>`;
  const collectFields = () => {
    const out = {};
    form.querySelectorAll("input[data-k]").forEach((i) => {
      const v = i.value.trim();
      if (v === "") return;
      const k = i.dataset.k;
      out[k] = i.dataset.kind === "number" ? Number(v) : v;
    });
    return out;
  };
  if (!img) {
    form.querySelector("[data-fields]").addEventListener("change", (ev) => {
      const t = ev.target.value;
      form.querySelectorAll(".frow:has(> input[data-k]), .frow:has(> input[list]").forEach((r) => r.remove());
      form.insertAdjacentHTML("beforebegin", (REG_FIELD_DEFS[t] || []).map(([k, label, kind]) => regFieldHtml([k, label, kind], prefill(k))).join(""));
    });
  }
  if (tplPanel) {
    const applyTemplate = (fields, backendType) => {
      if (backendType) { const sel = form.querySelector("select[name=backend]"); if (sel && ["online", "llama", "router"].includes(backendType)) sel.value = backendType; }
      form.querySelectorAll("input[data-k]").forEach((i) => { if (fields[i.dataset.k] !== undefined) i.value = Array.isArray(fields[i.dataset.k]) ? fields[i.dataset.k].join(",") : String(fields[i.dataset.k]); });
      toast("已填入");
    };
    $("#tpl-apply").addEventListener("click", () => {
      const sel = $("#tpl-select");
      const t = sel.value;
      if (!t) { toast("先选一个模板", "error"); return; }
      const tpl = (state.registry?.registry?.templates || {})[t];
      if (!tpl) return;
      applyTemplate(tpl.fields || {}, tpl.type);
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
          `<button type="button" class="mini tpl-item" data-model="${esc(i.model)}" data-ctx="${i.ctx ?? ""}" data-note="${esc(i.provider)}·${esc(i.model_name)} ${esc(i.note)}" data-keyenv="${esc((i.key_env || []).join("/"))}" data-keyhint="${esc(i.key_hint || "")}">${esc(i.provider)}/${esc(i.model)} <span class="hint">ctx=${i.ctx ? fmtCtx(i.ctx) : "?"} out=${i.output ? fmtCtx(i.output) : "?"}${i.key_hint ? " · key已备" : ""}</span></button>`
        ).join(" ");
        $("#oc-res").querySelectorAll(".tpl-item").forEach((b) => b.addEventListener("click", () => {
          const typeSel = form.querySelector("select[name=backend]");
          if (typeSel && typeSel.value !== "online") typeSel.value = "online";
          applyTemplate({
            upstream_model: b.dataset.model,
            ctx: b.dataset.ctx || undefined,
            key_path: b.dataset.keyhint || undefined,
            note: `${b.dataset.note}（key env: ${b.dataset.keyenv || "?"}）`.trim(),
          }, "online");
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
    try {
      const r = await jsonFetch(`/api/ui/check-key?path=${encodeURIComponent(v)}`);
      if (r.exists) { keyHint.textContent = `✓ key 文件存在（${r.bytes ?? "?"}B ${r.mode || ""}）`; keyHint.className = "key-hint ok"; return true; }
      keyHint.textContent = "⚠ key 文件不存在（保存前请确认路径，否则鉴权会静默失败）";
      keyHint.className = "key-hint warn";
      return false;
    } catch { keyHint.textContent = ""; keyHint.className = "key-hint"; return true; }
  };
  keyInput?.addEventListener("change", checkKeyPath);
  keyInput?.addEventListener("blur", checkKeyPath);
  form.onsubmit = async (ev) => {
    ev.preventDefault();
    const nameVal = (form.querySelector("input[name=name]")?.value || "").trim();
    const backendType = img ? null : (form.querySelector("select[name=backend]")?.value || "online");
    const out = collectFields();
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
      refreshOverview();
    } catch (err) {
      toast(`保存失败：${err.message}`, "error");
    }
  };
  openOverlay($("#modal"), "input[name=name]");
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
    await refreshRegistry();
    refreshOverview();
  } catch (err) {
    toast(`删除失败：${err.message}`, "error");
  }
}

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

/* --------------------------------------------------------------- teams */

async function refreshTeams() {
  const grid = $("#teams-grid");
  if (!grid) return;
  if (!grid.children.length) grid.innerHTML = skeleton(3, "card");
  let data;
  try {
    data = await jsonFetch("/api/ui/teams");
  } catch (err) {
    grid.innerHTML = `<div class="stat"><span class="label">团组</span><span class="value">加载失败</span><span class="foot">${esc(err.message)}</span></div>`;
    return;
  }
  const teams = Object.values(data.teams || {}).sort((a, b) => {
    const ag = a.kind === "gp" ? 1 : 0, bg = b.kind === "gp" ? 1 : 0;
    return ag - bg || String(a.id).localeCompare(String(b.id));
  });
  if (!teams.length) {
    grid.innerHTML = `<div class="stat"><span class="label">团组</span><span class="value">暂无</span><span class="foot">用上方 GP 编组提议创建</span></div>`;
    return;
  }
  grid.innerHTML = teams.map(teamCard).join("");
}

const CTX_PRESETS = [
  { label: "短对话", range: [8192, 32768], hint: "单轮/短上下文任务" },
  { label: "长文", range: [32768, 262144], hint: "长文档、代码库问答" },
  { label: "超长", range: [262144, 1048576], hint: "整库/长会话" },
  { label: "不限", range: [0, 0], hint: "不设区间" },
];

const SRC_TEAM = { team: "团组", provider: "提供者", global: "全局", default: "内置默认" };

function teamCard(t) {
  const members = (t.members || [])
    .map((m) => (typeof m === "string" ? m : (m.ref || "")))
    .map((r) => r.split(":").pop()).filter(Boolean);
  const ctxMin = Number(t.ctx_min || 0);
  const ctxPref = Number(t.ctx_pref || 0);
  const rng = Array.isArray(t.ctx_range) ? t.ctx_range : [0, 0];
  const ctxLo = Number(rng[0] || 0);
  const ctxHi = Number(rng[1] || 0);
  const retry = t.retry ? Object.keys(t.retry).length : 0;
  const limits = t.limits ? Object.keys(t.limits).length : 0;
  return `<article class="team-card card" data-team="${esc(t.id)}">
  <header class="team-head">
    <span class="team-id">
      <strong>${esc(t.name || t.id)}</strong>
      <span class="pill ${t.kind === "gp" ? "accent" : "mute"}">${esc(t.kind)}</span>
      ${t.manual ? `<span class="pill mute" title="手动锁定，GP 刷新不覆盖">手动</span>` : ""}
      ${t.blueprint ? `<span class="pill accent" title="由蓝图应用：${esc(t.blueprint)}">蓝图 ${esc(t.blueprint)}</span>` : ""}
      ${t.rule_sources ? `<span class="pill mute" title="规则生效层（team > provider > global > default）">规则 ${SRC_TEAM[t.rule_sources.retry] || "内置默认"}</span>` : ""}
    </span>
    <label class="switch"><input type="checkbox" data-field="passthrough"${t.passthrough ? " checked" : ""}><i></i><span>透传</span></label>
  </header>
  <div class="team-row team-range">
    <span class="l">ctx 区间</span>
    <span class="range-pair">
      <input type="range" min="0" max="1048576" step="1024" value="${ctxLo}" data-field="ctx_range_lo" aria-label="区间下界">
      <input type="range" min="0" max="1048576" step="1024" value="${ctxHi}" data-field="ctx_range_hi" aria-label="区间上界（0 = 不限）">
    </span>
    <output>${ctxLo ? fmtCtx(ctxLo) : "0"} – ${ctxHi ? fmtCtx(ctxHi) : "不限"}</output>
  </div>
  <div class="team-chips">${CTX_PRESETS.map((p) => `<button type="button" class="mini" data-preset="${p.range[0]}-${p.range[1]}" title="${esc(p.hint)}">${esc(p.label)}</button>`).join("")}</div>
  <label class="team-row"><span class="l">ctx 偏好</span><input type="range" min="0" max="100" step="1" value="${ctxPref}" data-field="ctx_pref"><output>${ctxPref}%</output></label>
  <div class="team-hint">下界是硬门槛（成员 ctx 必须 ≥），上界是软偏好（区间内成员优先，区间外兜底）</div>
  <div class="team-meta">成员 ${members.length}${retry ? ` · 重试规则 ${retry}` : ""}${limits ? ` · 限流 ${limits}` : ""}</div>
  ${members.length ? `<div class="team-members">${members.map(esc).join(" · ")}</div>` : ""}
  <footer class="team-foot">
    <button type="button" class="mini" data-act="probe">立即重试</button>
    <button type="button" class="mini" data-act="manual">锁定手动</button>
    <span class="hint team-probe-out"></span>
  </footer>
</article>`;
}

/* ------------------------------------------------------------ 蓝图（规则包） */

const BP_PRESET_LABELS = {
  instant: "立即重试",
  accelerate: "加量提速",
  hedged: "固定对冲",
  backoff: "指数退避",
  "cost-saver": "省额度",
  strict: "严格串行",
  off: "不重试",
};

/* ---------------------------------------------------------------- 蓝图节点图
 * Blender 式数据流：trigger → (condition) → action 链；hedge/budget/limits 是修饰器。
 * 画布是 SVG：拖节点、拖背景平移、滚轮缩放、端口连线、Delete 删除。
 */
const BP_NODE = {
  trigger: { label: "触发器", w: 176, h: 96, color: "var(--primary)" },
  condition: { label: "条件", w: 176, h: 92, color: "var(--prism-violet)" },
  action: { label: "动作", w: 176, h: 96, color: "var(--success)" },
  hedge: { label: "对冲", w: 176, h: 104, color: "var(--prism-amber)" },
  budget: { label: "预算", w: 176, h: 92, color: "var(--prism-amber)" },
  limits: { label: "限流", w: 176, h: 92, color: "var(--prism-amber)" },
};
const BP_NODE_TIPS = {
  trigger: "蓝图由触发器开始：选择它要接管的错误类型",
  condition: "按错误类或尝试次数过滤，不满足则跳过该分支",
  action: "命中后执行的动作；重试动作可配置等待时间与次数上限",
  hedge: "同时打多路请求，最先返回正常响应的一路胜出（加量提速）",
  budget: "防止无限放大的护栏：超出预算立即返回明确的 503",
  limits: "网关侧限流，避免打满上游 rpm / tpm 配额",
};
const BP_CLASSES = ["rate_limit", "server", "auth", "model_missing", "bad_request", "timeout", "moderation", "other"];
const BP_KINDS = ["retry", "next_provider", "stop", "strip_and_retry", "blacklist_model", "notify"];
const BP_CLASS_LABELS = {
  rate_limit: "限流 429",
  server: "服务端 5xx",
  auth: "鉴权失败",
  model_missing: "模型不存在",
  bad_request: "请求非法",
  timeout: "超时",
  moderation: "内容审核",
  other: "其他",
};
const BP_KIND_LABELS = {
  retry: "重试",
  next_provider: "切换后端",
  stop: "停止",
  strip_and_retry: "剥离参数后重试",
  blacklist_model: "拉黑模型",
  notify: "发送通知",
};
const bpClassLabel = (c) => BP_CLASS_LABELS[c] || c;
const bpKindLabel = (k) => BP_KIND_LABELS[k] || k;

function bpState() {
  if (!state.bpGraph) state.bpGraph = { nodes: [], edges: [] };
  if (!state.bpView) state.bpView = { x: 40, y: 30, z: 1 };
  return state.bpGraph;
}

function bpNodeDef(type) {
  return BP_NODE[type] || BP_NODE.action;
}

const BP_CLASS_SHORT = {
  rate_limit: "429 限流",
  server: "5xx",
  auth: "鉴权",
  model_missing: "模型缺失",
  bad_request: "请求非法",
  timeout: "超时",
  moderation: "审核",
  other: "其他",
};
const bpClassShort = (c) => BP_CLASS_SHORT[c] || c;

function bpNodeSummary(n) {
  const p = n.props || {};
  if (n.type === "trigger") return p.classes && p.classes.length ? p.classes.map(bpClassShort).join(" · ") : "全部错误";
  if (n.type === "condition")
    return p.class ? `仅 ${bpClassShort(p.class)}` : p.attempt_gt !== undefined ? `第 ${p.attempt_gt} 次之后` : "（未设条件）";
  if (n.type === "action") {
    const bits = [bpKindLabel(p.kind)];
    if (p.kind === "retry") {
      bits.push(p.wait_ms ? `等 ${p.wait_ms}ms` : "立即");
      bits.push(p.max === -1 || p.max === undefined ? "不限次数" : `最多 ${p.max} 次`);
    }
    if (p.ignore_retry_after) bits.push("忽略 RA");
    if (p.no_cooldown) bits.push("无冷却");
    return bits.join(" · ");
  }
  if (n.type === "hedge") return `${p.n ?? 2} 路并行 · 错峰 ${p.delay_ms ?? 0}ms${p.adaptive ? " · 自适应" : ""}`;
  if (n.type === "budget") {
    const w = p.max_waves ? `${p.max_waves} 波` : "不限波数";
    return `${p.max_wall_s ? `${p.max_wall_s}s 内` : "不限时长"} · ${w}`;
  }
  if (n.type === "limits") {
    const bits = [];
    if (p.rpm) bits.push(`rpm ${p.rpm}`);
    if (p.tpm) bits.push(`tpm ${p.tpm}`);
    if (p.concurrency) bits.push(`并发 ${p.concurrency}`);
    return bits.length ? bits.join(" · ") : "（未设限流）";
  }
  return "";
}

function bpNodeSvg(n) {
  const d = bpNodeDef(n.type);
  const sel = state.bpSel && state.bpSel.kind === "node" && state.bpSel.id === n.id;
  const hasIn = n.type !== "trigger" && n.type !== "hedge" && n.type !== "budget" && n.type !== "limits";
  const hasOut = n.type !== "hedge" && n.type !== "budget" && n.type !== "limits";
  const cx = n.x + d.w / 2;
  const lines = String(bpNodeSummary(n)).split(" · ");
  return `<g class="bp-node${sel ? " is-sel" : ""}" data-node="${esc(n.id)}" transform="translate(${n.x},${n.y})">
    <rect class="bp-node-box" width="${d.w}" height="${d.h}" rx="10" style="--node-accent:${d.color}"></rect>
    <text class="bp-node-type" x="12" y="20">${esc(d.label)}</text>
    <text class="bp-node-id" x="${d.w - 12}" y="20" text-anchor="end">${esc(n.id)}</text>
    ${lines.slice(0, 2).map((t, i) => `<text class="bp-node-sub" x="12" y="${40 + i * 16}">${esc(t.slice(0, 26))}</text>`).join("")}
    ${n.type === "action" && (n.props || {}).kind ? `<text class="bp-node-kind" x="12" y="${d.h - 12}">${esc((n.props || {}).kind)}</text>` : ""}
    ${hasIn ? `<circle class="bp-port-hit" data-port="in" data-node="${esc(n.id)}" cx="0" cy="${d.h / 2}" r="14"></circle><circle class="bp-port" cx="0" cy="${d.h / 2}" r="5"><title>输入</title></circle>` : ""}
    ${hasOut ? `<circle class="bp-port-hit" data-port="out" data-node="${esc(n.id)}" cx="${d.w}" cy="${d.h / 2}" r="14"></circle><circle class="bp-port" cx="${d.w}" cy="${d.h / 2}" r="5"><title>输出</title></circle>` : ""}
  </g>`;
}

function bpEdgePath(a, b, temp) {
  const dy = Math.max(40, Math.abs(b.y - a.y) / 2);
  return `M ${a.x} ${a.y} C ${a.x + dy} ${a.y}, ${b.x - dy} ${b.y}, ${b.x} ${b.y}`;
}

function bpPortPos(nodeId, side) {
  const n = bpState().nodes.find((x) => x.id === nodeId);
  if (!n) return { x: 0, y: 0 };
  const d = bpNodeDef(n.type);
  return side === "out" ? { x: n.x + d.w, y: n.y + d.h / 2 } : { x: n.x, y: n.y + d.h / 2 };
}

/* 画布空态：节点为空时给一条居中引导文案。
 * 放在 #bp-svg 直下的覆盖组（不受 #bp-viewport 的 translate/scale 影响），
 * 用 50%/50% + text-anchor/dominant-baseline 实现屏幕居中，缩放平移都不跑位。 */
function bpEmptyState() {
  return '<g class="bp-empty-wrap"><text class="bp-empty" x="50%" y="50%" ' +
    'text-anchor="middle" dominant-baseline="middle" ' +
    'fill="var(--on-surface-variant)" font-size="15">' +
    '画布为空 · 从左侧选择蓝图或点「新建蓝图」开始</text></g>';
}

function bpRender() {
  const g = bpState();
  const vp = $("#bp-viewport");
  if (!vp) return;
  const v = state.bpView;
  vp.setAttribute("transform", `translate(${v.x},${v.y}) scale(${v.z})`);
  const zv = $("#bp-zoom-val");
  if (zv) zv.textContent = `${Math.round(v.z * 100)}%`;
  $("#bp-edges").innerHTML =
    g.edges
      .map((e, i) => {
        const a = bpPortPos(e.from.split(":")[0], "out");
        const b = bpPortPos(e.to.split(":")[0], "in");
        const sel = state.bpSel && state.bpSel.kind === "edge" && state.bpSel.id === i;
        return `<path class="bp-edge${sel ? " is-sel" : ""}" data-edge="${i}" d="${bpEdgePath(a, b)}"></path>`;
      })
      .join("") +
    (state.bpLink
      ? `<path class="bp-edge is-temp" d="${bpEdgePath(state.bpLink.a, state.bpLink.b)}"></path>`
      : "");
  const nodesHost = $("#bp-nodes");
  nodesHost.innerHTML = g.nodes.length ? g.nodes.map(bpNodeSvg).join("") : "";
  const svg = $("#bp-svg");
  const existingEmpty = svg?.querySelector(".bp-empty-wrap");
  if (!g.nodes.length && svg) {
    if (!existingEmpty) svg.insertAdjacentHTML("beforeend", bpEmptyState());
  } else if (existingEmpty) {
    existingEmpty.remove();
  }
  if (state.bpLink) $$(".bp-port-hit").forEach((p) => p.classList.add("is-link-target"));
  bpRenderInspector();
}

function bpRenderInspector() {
  const host = $("#bp-inspector");
  if (!host) return;
  const sel = state.bpSel;
  if (!sel || sel.kind !== "node") {
    host.innerHTML = '<span class="hint">未选中节点（点击节点编辑属性；拖端口连线）</span>';
    return;
  }
  const n = bpState().nodes.find((x) => x.id === sel.id);
  if (!n) {
    host.innerHTML = '<span class="hint">节点已删除</span>';
    return;
  }
  const p = n.props || {};
  const sec = (title, inner) => `<div class="bp-sec"><div class="bp-sec-h">${title}</div>${inner}</div>`;
  const num = (key, label, step = 1, min = 0, hint = "") =>
    `<label class="ctrl"><span>${label}</span><input type="number" data-prop="${key}" step="${step}" min="${min}" value="${p[key] ?? ""}" placeholder="${hint}"></label>`;
  const bool = (key, label) =>
    `<label class="chk"><input type="checkbox" data-prop="${key}"${p[key] ? " checked" : ""}> ${label}</label>`;
  let body = "";
  if (n.type === "trigger") {
    body = sec(
      "匹配哪些错误",
      `<div class="bp-classes">${BP_CLASSES.map(
        (c) =>
          `<label class="chk"><input type="checkbox" data-class="${c}"${(p.classes || []).includes(c) ? " checked" : ""}> ${bpClassLabel(c)}</label>`,
      ).join("")}</div><span class="hint">全不选 = 该触发器承接全部错误类</span>`,
    );
  } else if (n.type === "condition") {
    body =
      sec(
        "过滤条件",
        `<div class="bp-row"><label class="ctrl"><span>错误类</span><select data-prop="class" class="sel"><option value="">（不限）</option>${BP_CLASSES.map(
          (c) => `<option value="${c}"${p.class === c ? " selected" : ""}>${bpClassLabel(c)}</option>`,
        ).join("")}</select></label>${num("attempt_gt", "第几次之后", 1, 0, "留空 = 不限")}</div><span class="hint">条件不满足时沿出边跳过该分支</span>`,
      );
  } else if (n.type === "action") {
    body =
      sec(
        "执行动作",
        `<label class="ctrl"><span>动作类型</span><select data-prop="kind" class="sel">${BP_KINDS.map(
          (k) => `<option value="${k}"${p.kind === k ? " selected" : ""}>${bpKindLabel(k)}</option>`,
        ).join("")}</select></label>`,
      ) +
      sec(
        "重试参数",
        `<div class="bp-row">${num("wait_ms", "等待 ms", 50, 0, "0 = 立即")}${num("max", "最多次数", 1, -1, "-1 = 不限")}</div><div class="bp-flags">${bool("ignore_retry_after", "忽略上游 Retry-After")}${bool("no_cooldown", "禁用冷却期")}</div>`,
      );
  } else if (n.type === "hedge") {
    body =
      sec(
        "并行对冲",
        `<div class="bp-row">${num("n", "并行路数", 1, 1)}${num("delay_ms", "固定错峰 ms", 50, 0, "0 = 同时发出")}</div><div class="bp-flags">${bool("adaptive", "自适应错峰（按 P50 延迟）")}</div>`,
      ) +
      sec(
        "自适应范围",
        `<div class="bp-row">${num("min_delay_ms", "下限 ms", 50, 0)}${num("max_delay_ms", "上限 ms", 50, 0)}${num("max_parallel", "并行上限", 1, 1)}${num("escalate_after", "升档阈值", 1, 0)}</div>`,
      );
  } else if (n.type === "budget") {
    body = sec(
      "重试预算上限",
      `<div class="bp-row">${num("max_wall_s", "总时长 s", 5, 0)}${num("max_waves", "总波数", 1, 0)}${num("max_parallel", "并行上限", 1, 1)}</div><span class="hint">任一项为 0 表示该项不限制</span>`,
    );
  } else if (n.type === "limits") {
    body = sec(
      "本地限流（保护上游配额）",
      `<div class="bp-row">${num("rpm", "每分钟请求", 10, 0)}${num("tpm", "每分钟 token", 1000, 0)}${num("concurrency", "并发上限", 1, 0)}</div><span class="hint">超限请求在网关侧自撰 429，不打到上游</span>`,
    );
  }
  host.innerHTML = `<div class="bp-inspect-head"><strong>${esc(bpNodeDef(n.type).label)}</strong><span class="pill mono">${esc(n.id)}</span><span class="hint">${esc(BP_NODE_TIPS[n.type] || "")}</span></div>${body}`;
  host.querySelectorAll("[data-prop]").forEach((el) => {
    el.addEventListener("change", () => {
      const key = el.dataset.prop;
      if (el.type === "checkbox") n.props[key] = el.checked;
      else if (el.type === "number") n.props[key] = el.value === "" ? undefined : Number(el.value);
      else n.props[key] = el.value;
      if (n.props[key] === undefined) delete n.props[key];
      bpRender();
      bpPreview();
    });
  });
  host.querySelectorAll("[data-class]").forEach((el) => {
    el.addEventListener("change", () => {
      const set = new Set(n.props.classes || []);
      if (el.checked) set.add(el.dataset.class);
      else set.delete(el.dataset.class);
      n.props.classes = [...set];
      bpRender();
      bpPreview();
    });
  });
}

function bpScreenToGraph(ev) {
  const svg = $("#bp-svg");
  const rect = svg.getBoundingClientRect();
  const v = state.bpView;
  return { x: (ev.clientX - rect.left - v.x) / v.z, y: (ev.clientY - rect.top - v.y) / v.z };
}

function bpWireCanvas() {
  const svg = $("#bp-svg");
  if (!svg) return;
  let drag = null;
  let pan = null;

  svg.addEventListener("pointerdown", (ev) => {
    const port = ev.target.closest("[data-port]");
    if (port) {
      ev.preventDefault();
      const nid = port.dataset.node;
      const side = port.dataset.port;
      const p = bpPortPos(nid, side);
      state.bpLink = { from: nid, side, a: p, b: p };
      drag = { kind: "link" };
      try { svg.setPointerCapture(ev.pointerId); } catch { /* 合成事件无指针 */ }
      return;
    }
    const nodeEl = ev.target.closest("[data-node]");
    if (nodeEl) {
      const id = nodeEl.dataset.node;
      const n = bpState().nodes.find((x) => x.id === id);
      state.bpSel = { kind: "node", id };
      bpRender();
      const g = bpScreenToGraph(ev);
      drag = { kind: "node", id, dx: g.x - n.x, dy: g.y - n.y };
      try { svg.setPointerCapture(ev.pointerId); } catch { /* 合成事件无指针 */ }
      return;
    }
    const edgeEl = ev.target.closest("[data-edge]");
    if (edgeEl) {
      state.bpSel = { kind: "edge", id: Number(edgeEl.dataset.edge) };
      bpRender();
      return;
    }
    // 背景：平移 + 取消选择
    state.bpSel = null;
    bpRender();
    pan = { x: state.bpView.x, y: state.bpView.y, sx: ev.clientX, sy: ev.clientY };
    try { svg.setPointerCapture(ev.pointerId); } catch { /* 合成事件无指针 */ }
  });

  svg.addEventListener("pointermove", (ev) => {
    if (drag && drag.kind === "node") {
      const n = bpState().nodes.find((x) => x.id === drag.id);
      const g = bpScreenToGraph(ev);
      n.x = Math.round(g.x - drag.dx);
      n.y = Math.round(g.y - drag.dy);
      bpRender();
    } else if (drag && drag.kind === "link" && state.bpLink) {
      state.bpLink.b = bpScreenToGraph(ev);
      bpRender();
    } else if (pan) {
      state.bpView.x = pan.x + (ev.clientX - pan.sx);
      state.bpView.y = pan.y + (ev.clientY - pan.sy);
      bpRender();
    }
  });

  svg.addEventListener("pointerup", (ev) => {
    if (drag && drag.kind === "link" && state.bpLink) {
      const target = document.elementFromPoint(ev.clientX, ev.clientY);
      const port = target && target.closest("[data-port]");
      const link = state.bpLink;
      if (port && port.dataset.port !== link.side) {
        const other = port.dataset.node;
        const from = link.side === "out" ? link.from : other;
        const to = link.side === "out" ? other : link.from;
        if (from !== to) {
          bpState().edges = bpState().edges.filter((e) => e.from.split(":")[0] !== from);
          bpState().edges.push({ from: `${from}:out`, to: `${to}:in` });
        }
      }
      state.bpLink = null;
      drag = null;
      bpRender();
      bpPreview();
      return;
    }
    drag = null;
    pan = null;
  });

  svg.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    const v = state.bpView;
    const rect = svg.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    const my = ev.clientY - rect.top;
    const factor = ev.deltaY < 0 ? 1.12 : 1 / 1.12;
    const nz = Math.min(2.2, Math.max(0.35, v.z * factor));
    v.x = mx - ((mx - v.x) * nz) / v.z;
    v.y = my - ((my - v.y) * nz) / v.z;
    v.z = nz;
    bpRender();
  }, { passive: false });

  $("#bp-canvas").addEventListener("keydown", (ev) => {
    if (ev.key === "Delete" || ev.key === "Backspace") {
      ev.preventDefault();
      bpDeleteSel();
    }
  });
}

function bpDeleteSel() {
  const sel = state.bpSel;
  if (!sel) return;
  const g = bpState();
  if (sel.kind === "node") {
    g.nodes = g.nodes.filter((n) => n.id !== sel.id);
    g.edges = g.edges.filter((e) => e.from.split(":")[0] !== sel.id && e.to.split(":")[0] !== sel.id);
  } else if (sel.kind === "edge") {
    g.edges.splice(sel.id, 1);
  }
  state.bpSel = null;
  bpRender();
  bpPreview();
}

function bpAutoLayout() {
  const g = bpState();
  const nextOf = {};
  for (const e of g.edges) nextOf[e.from.split(":")[0]] = e.to.split(":")[0];
  const depth = {};
  const roots = g.nodes.filter((n) => n.type === "trigger");
  const walk = (id, d) => {
    if (depth[id] !== undefined && depth[id] <= d) return;
    depth[id] = d;
    const nx = nextOf[id];
    if (nx) walk(nx, d + 1);
  };
  roots.forEach((r) => walk(r.id, 0));
  let orphanY = 0;
  for (const n of g.nodes) {
    if (depth[n.id] !== undefined) {
      n.x = 40 + depth[n.id] * 230;
      n.y = 40 + roots.findIndex((r) => r.id === n.id) * 0 + (depth[n.id] ? 120 : 0);
    } else {
      n.x = 40;
      n.y = 300 + orphanY;
      orphanY += 120;
    }
  }
  // 同层纵向错开，避免重叠
  const byDepth = {};
  for (const n of g.nodes) (byDepth[depth[n.id] ?? 99] ||= []).push(n);
  for (const list of Object.values(byDepth)) list.forEach((n, i) => { n.y = 60 + i * 130; });
  bpRender();
  bpPreview();
}

function bpAddNode(type) {
  const g = bpState();
  const id = `n${Date.now().toString(36).slice(-4)}`;
  const props =
    type === "trigger" ? { classes: [] }
    : type === "condition" ? { class: "rate_limit" }
    : type === "action" ? { kind: "retry", wait_ms: 0, max: -1 }
    : type === "hedge" ? { n: 2, delay_ms: 300, adaptive: true }
    : type === "budget" ? { max_wall_s: 90, max_waves: 12, max_parallel: 3 }
    : { rpm: 0, tpm: 0, concurrency: 0 };
  g.nodes.push({ id, type, x: 60 + (g.nodes.length % 4) * 220, y: 60 + Math.floor(g.nodes.length / 4) * 150, props });
  state.bpSel = { kind: "node", id };
  bpRender();
  bpPreview();
}

async function bpPreview() {
  const out = $("#bp-json");
  if (!out) return;
  const spec = bpCollect();
  if (!spec.graph.nodes.length) {
    out.textContent = "{}";
    return;
  }
  try {
    const data = await jsonFetch("/api/ui/blueprints", {
      method: "POST",
      body: JSON.stringify({ op: "validate", spec }),
    });
    out.textContent = data.ok ? JSON.stringify(data.spec.retry, null, 2) : `校验失败：${data.error}`;
  } catch (err) {
    out.textContent = `校验失败：${err.message}`;
  }
}

function bpCollect() {
  const g = bpState();
  const lo = Number($("#bp-ctx-lo")?.value || 0);
  const hi = Number($("#bp-ctx-hi")?.value || 0);
  return { graph: JSON.parse(JSON.stringify(g)), ctx_range: [lo, hi] };
}

function bpListHtml(items, current) {
  if (!items.length) return '<div class="empty">暂无蓝图</div>';
  return items
    .map((b) => {
      const r = b.retry || {};
      const h = r.hedge || {};
      const bud = r.budget || {};
      const chips = [];
      if (b.graph) chips.push("节点图");
      if (b.preset) chips.push(BP_PRESET_LABELS[b.preset] || b.preset);
      if (h.n >= 2) chips.push(`对冲×${h.n}${h.adaptive ? " 自适应" : ""}`);
      if (bud.max_wall_s) chips.push(`预算 ${bud.max_wall_s}s`);
      if (b.limits && (b.limits.rpm || b.limits.tpm || b.limits.concurrency)) {
        chips.push(`限流 ${[b.limits.rpm && `rpm${b.limits.rpm}`, b.limits.tpm && `tpm${b.limits.tpm}`, b.limits.concurrency && `并发${b.limits.concurrency}`].filter(Boolean).join(" ")}`);
      }
      if (b.ctx_range && (b.ctx_range[0] || b.ctx_range[1])) {
        chips.push(`ctx ${b.ctx_range[0] ? fmtCtx(b.ctx_range[0]) : "0"}–${b.ctx_range[1] ? fmtCtx(b.ctx_range[1]) : "不限"}`);
      }
      const applied = Array.isArray(b.applied_to) ? b.applied_to : [];
      if (applied.length) {
        const names = applied.map((a) => `${a.kind === "provider" ? "提供者" : "团组"} ${a.id}`).join("、");
        chips.push(`应用于 ${applied.length}：${names}`);
      }
      return `<button type="button" class="bp-item${b.id === current ? " is-active" : ""}" data-bp="${esc(b.id)}">
        <span class="bp-item-head"><strong>${esc(b.label)}</strong>${b.builtin ? '<span class="pill mute">内置</span>' : ""}</span>
        <span class="bp-item-hint">${esc(b.hint || "")}</span>
        <span class="bp-item-chips">${chips.map((c) => `<span class="pill">${esc(c)}</span>`).join("")}</span>
      </button>`;
    })
    .join("");
}

async function refreshBlueprints() {
  const list = $("#bp-list");
  if (list && !list.children.length) list.innerHTML = skeleton(4);
  try {
    const data = await jsonFetch("/api/ui/blueprints");
    state.blueprints = data.blueprints || [];
    state.bpPresets = data.presets || {};
    state.bpPresetGraphs = data.preset_graphs || {};
    renderBlueprints();
    fillBpPresets();
    fillBpTargets();
    if (!state.bpCurrent && (state.blueprints || []).length) {
      state.bpCurrent = state.blueprints[0].id;
      renderBlueprints();
      bpFillForm(state.blueprints[0]);
    } else {
      bpRender();
    }
  } catch (err) {
    $("#bp-list").innerHTML = `<div class="empty">蓝图加载失败：${esc(err.message)}</div>`;
  }
}

function renderBlueprints() {
  const list = $("#bp-list");
  if (!list) return;
  list.innerHTML = bpListHtml(state.blueprints || [], state.bpCurrent);
}

function fillBpPresets() {
  const sel = $("#bp-preset");
  if (!sel) return;
  const presets = state.bpPresets || {};
  const opts = ['<option value="">自定义</option>'];
  for (const [id, meta] of Object.entries(presets)) {
    opts.push(`<option value="${esc(id)}">${esc(meta.label || id)}</option>`);
  }
  sel.innerHTML = opts.join("");
  sel.value = "";
}

async function fillBpTargets() {
  try {
    const [prov, teams] = await Promise.all([jsonFetch("/api/ui/providers"), jsonFetch("/api/ui/teams")]);
    const psel = $("#bp-apply-provider");
    if (psel) psel.innerHTML = '<option value="">选择提供者</option>' + Object.keys(prov.providers || {}).map((p) => `<option value="${esc(p)}">${esc(p)}</option>`).join("");
    const tsel = $("#bp-apply-team");
    if (tsel) {
      const list = teams.teams ? (Array.isArray(teams.teams) ? teams.teams : Object.values(teams.teams)) : [];
      tsel.innerHTML = '<option value="">选择团组</option>' + list.map((t) => `<option value="${esc(t.id)}">${esc(t.name || t.id)}</option>`).join("");
    }
  } catch {
    /* 目标列表失败不影响编辑 */
  }
}

function bpFillForm(bp) {
  $("#bp-name").value = bp ? bp.label : "";
  $("#bp-id").value = bp ? bp.id : "";
  $("#bp-desc").value = bp ? bp.hint || "" : "";
  const rng = (bp && bp.ctx_range) || [0, 0];
  $("#bp-ctx-lo").value = rng[0] || "";
  $("#bp-ctx-hi").value = rng[1] || "";
  $("#bp-delete").hidden = !bp || bp.builtin;
  $("#bp-status").textContent = bp && bp.builtin ? "内置蓝图：另存为新 id 才能修改" : "";
  const graph = (bp && bp.graph) || (bp && state.bpPresetGraphs && state.bpPresetGraphs[bp.preset]) || { nodes: [], edges: [] };
  state.bpGraph = JSON.parse(JSON.stringify(graph));
  state.bpSel = null;
  state.bpView = { x: 40, y: 30, z: 1 };
  if (!state.bpGraph.nodes.length) {
    state.bpGraph = {
      nodes: [
        { id: "t1", type: "trigger", x: 40, y: 60, props: { classes: [] } },
        { id: "a1", type: "action", x: 280, y: 60, props: { kind: "retry", wait_ms: 0, max: -1 } },
      ],
      edges: [{ from: "t1:out", to: "a1:in" }],
    };
  }
  bpRender();
  bpPreview();
}

async function bpValidate() {
  const spec = bpCollect();
  try {
    const data = await jsonFetch("/api/ui/blueprints", { method: "POST", body: JSON.stringify({ op: "validate", spec }) });
    const st = $("#bp-status");
    st.textContent = data.ok
      ? `校验通过：${Object.keys((data.spec.retry || {}).on || {}).length} 个错误类`
      : `校验失败：${data.error}`;
    st.classList.toggle("ok", !!data.ok);
    st.classList.toggle("err", !data.ok);
    toast(data.ok ? "校验通过" : `校验失败：${data.error}`, data.ok ? "ok" : "error");
  } catch (err) {
    const st = $("#bp-status");
    st.textContent = `校验失败：${err.message}`;
    st.classList.toggle("ok", false);
    st.classList.toggle("err", true);
    toast(`校验失败：${err.message}`, "error");
  }
}

async function bpSave() {
  const name = $("#bp-name").value.trim();
  if (!name) {
    toast("请填写蓝图名称", "error");
    $("#bp-name").focus();
    return;
  }
  const spec = bpCollect();
  spec.id = $("#bp-id").value.trim() || undefined;
  try {
    const data = await jsonFetch("/api/ui/blueprints", {
      method: "POST",
      body: JSON.stringify({
        op: "save",
        name,
        id: $("#bp-id").value.trim(),
        hint: $("#bp-desc").value.trim(),
        spec,
      }),
    });
    if (!data.ok) throw new Error(data.error || "保存失败");
    toast(`蓝图已保存${data.backup ? "（registry 已备份）" : ""}`);
    state.bpCurrent = data.id;
    await refreshBlueprints();
  } catch (err) {
    toast(`保存失败：${err.message}`, "error");
  }
}

async function bpApply(kind) {
  const bpId = state.bpCurrent;
  if (!bpId) {
    toast("先选择一个蓝图", "error");
    return;
  }
  const sel = kind === "provider" ? $("#bp-apply-provider") : $("#bp-apply-team");
  const target = sel.value;
  if (!target) {
    toast(kind === "provider" ? "选择提供者" : "选择团组", "error");
    return;
  }
  try {
    const data = await jsonFetch("/api/ui/blueprints", {
      method: "POST",
      body: JSON.stringify({ op: `apply-${kind}`, blueprint: bpId, name: target }),
    });
    if (!data.ok) throw new Error(data.error || "应用失败");
    toast(`已应用到 ${target}（热生效）`);
    await refreshBlueprints();
  } catch (err) {
    toast(`应用失败：${err.message}`, "error");
  }
}

async function bpDelete() {
  const id = state.bpCurrent;
  if (!id) return;
  if (!(await askConfirm(`删除蓝图 ${id}？`, { title: "删除蓝图", okText: "删除", danger: true }))) return;
  try {
    const data = await jsonFetch("/api/ui/blueprints", { method: "POST", body: JSON.stringify({ op: "delete", id }) });
    if (!data.ok) throw new Error(data.error || "删除失败");
    toast("蓝图已删除");
    state.bpCurrent = "";
    await refreshBlueprints();
    bpFillForm(null);
  } catch (err) {
    toast(`删除失败：${err.message}`, "error");
  }
}

function wireBlueprints() {
  const list = $("#bp-list");
  if (!list) return;
  list.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-bp]");
    if (!btn) return;
    state.bpCurrent = btn.dataset.bp;
    renderBlueprints();
    const bp = (state.blueprints || []).find((b) => b.id === state.bpCurrent);
    bpFillForm(bp || null);
  });
  $("#bp-new").addEventListener("click", () => {
    state.bpCurrent = "";
    renderBlueprints();
    bpFillForm(null);
  });
  $("#bp-preset").addEventListener("change", () => {
    const preset = $("#bp-preset").value;
    if (!preset) return;
    const graph = (state.bpPresetGraphs || {})[preset];
    if (!graph) return;
    const keepName = $("#bp-name").value;
    const keepId = $("#bp-id").value;
    state.bpGraph = JSON.parse(JSON.stringify(graph));
    state.bpSel = null;
    bpRender();
    $("#bp-name").value = keepName || `${BP_PRESET_LABELS[preset] || preset} 副本`;
    $("#bp-id").value = keepId;
    $("#bp-delete").hidden = true;
    bpPreview();
  });
  $("#bp-add-btn").addEventListener("click", () => bpAddNode($("#bp-add-node").value));
  $("#bp-del-node").addEventListener("click", bpDeleteSel);
  $("#bp-autolayout").addEventListener("click", bpAutoLayout);
  const setZoom = (z, cx, cy) => {
    const next = Math.min(2.4, Math.max(0.35, z));
    const anchor = cx ?? $("#bp-svg").clientWidth / 2;
    const anchorY = cy ?? $("#bp-svg").clientHeight / 2;
    const k = next / state.bpView.z;
    state.bpView.x = anchor - (anchor - state.bpView.x) * k;
    state.bpView.y = anchorY - (anchorY - state.bpView.y) * k;
    state.bpView.z = next;
    bpRender();
  };
  $("#bp-zoom-in")?.addEventListener("click", () => setZoom(state.bpView.z * 1.2));
  $("#bp-zoom-out")?.addEventListener("click", () => setZoom(state.bpView.z / 1.2));
  $("#bp-zoom-val")?.addEventListener("click", () => setZoom(1));
  $("#bp-zoom-fit")?.addEventListener("click", () => {
    const g = bpState();
    if (!g.nodes.length) return setZoom(1);
    const xs = g.nodes.map((n) => n.x), ys = g.nodes.map((n) => n.y);
    const xe = g.nodes.map((n) => n.x + bpNodeDef(n.type).w), ye = g.nodes.map((n) => n.y + bpNodeDef(n.type).h);
    const minX = Math.min(...xs), maxX = Math.max(...xe), minY = Math.min(...ys), maxY = Math.max(...ye);
    const svg = $("#bp-svg");
    const pad = 40;
    const z = Math.min(
      2,
      Math.max(0.35, Math.min((svg.clientWidth - pad * 2) / Math.max(1, maxX - minX), (svg.clientHeight - pad * 2) / Math.max(1, maxY - minY))),
    );
    state.bpView = { z, x: (svg.clientWidth - (maxX - minX) * z) / 2 - minX * z, y: (svg.clientHeight - (maxY - minY) * z) / 2 - minY * z };
    bpRender();
  });
  $("#bp-validate").addEventListener("click", bpValidate);
  $("#bp-save").addEventListener("click", (ev) => {
    ev.preventDefault();
    bpSave();
  });
  $("#bp-apply-provider-btn").addEventListener("click", () => bpApply("provider"));
  $("#bp-apply-team-btn").addEventListener("click", () => bpApply("team"));
  $("#bp-delete").addEventListener("click", bpDelete);
  bpWireCanvas();
}

function wireTeams() {
  const grid = $("#teams-grid");
  grid.addEventListener("change", async (ev) => {
    const el = ev.target;
    if (!el.dataset || !el.dataset.field) return;
    const card = el.closest(".team-card");
    if (!card) return;
    const teamId = card.dataset.team;
    const field = el.dataset.field;
    let body;
    if (field === "ctx_range_lo" || field === "ctx_range_hi") {
      let lo = Number(card.querySelector('[data-field="ctx_range_lo"]').value) || 0;
      let hi = Number(card.querySelector('[data-field="ctx_range_hi"]').value) || 0;
      if (hi && hi < lo) [lo, hi] = [hi, lo];
      body = { op: "update", name: teamId, cfg: { ctx_range: [lo, hi] } };
      const out = card.querySelector(".team-range output");
      if (out) out.textContent = `${lo ? fmtCtx(lo) : "0"} – ${hi ? fmtCtx(hi) : "不限"}`;
    } else {
      const value = field === "passthrough" ? el.checked : Number(el.value);
      body = { op: "update", name: teamId, cfg: { [field]: value } };
    }
    try {
      await jsonFetch("/api/ui/teams", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const out = el.closest(".team-row")?.querySelector("output");
      if (out && field === "ctx_min") out.textContent = fmtCtx(value);
      else if (out && field === "ctx_pref") out.textContent = `${value}%`;
      toast(`已更新 ${teamId} · ${field}${body.cfg.ctx_range ? "=" + body.cfg.ctx_range.join("-") : ""}`);
      if (field === "passthrough") refreshRegistry();
    } catch (err) {
      toast(`更新失败：${err.message}`, "error");
    }
  });
  grid.addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-act]");
    const card = ev.target.closest(".team-card");
    if (!btn || !card) return;
    const teamId = card.dataset.team;
    const out = card.querySelector(".team-probe-out");
    if (btn.dataset.act === "probe") {
      out.textContent = "探活中…";
      try {
        const r = await jsonFetch("/api/ui/teams", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ op: "probe", name: teamId }),
        });
        const res = r.results || [];
        const ok = res.filter((x) => x.ok).length;
        out.textContent = res.length ? `${ok}/${res.length} 存活 · ${new Date().toTimeString().slice(0, 8)}` : "无成员";
        if (res.length) {
          const r2 = probeToast({ ok, total: res.length, failed: res.length - ok });
          toast(r2.message, r2.level);
        }
      } catch (err) {
        out.textContent = `探活失败：${err.message}`;
      }
      return;
    }
    if (btn.dataset.act === "manual") {
      try {
        await jsonFetch("/api/ui/teams", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ op: "manual", name: teamId }),
        });
        toast(`${teamId} 已锁定为手动（GP 刷新不再覆盖）`);
        refreshTeams();
      } catch (err) {
        toast(`锁定失败：${err.message}`, "error");
      }
    }
  });
  $("#teams-gp-propose").addEventListener("click", async () => {
    const hint = $("#teams-gp-hint");
    try {
      const r = await jsonFetch("/api/ui/gp/propose");
      hint.textContent = `提议 ${r.count} 组 · registry ${r.registry}`;
    } catch (err) {
      hint.textContent = `提议失败：${err.message}`;
    }
  });
  $("#teams-gp-apply").addEventListener("click", async () => {
    try {
      const r = await jsonFetch("/api/ui/gp/apply", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      toast(`GP 应用 ${r.applied?.length || 0} 组 · 跳过 ${r.skipped?.length || 0}`);
      refreshTeams();
      refreshRegistry();
    } catch (err) {
      toast(`GP 应用失败：${err.message}`, "error");
    }
  });
  $("#teams-gp-refresh").addEventListener("click", async () => {
    try {
      const r = await jsonFetch("/api/ui/gp/refresh", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      toast(`GP 刷新 · 新增 ${r.added?.length || 0} · 更新 ${r.updated?.length || 0} · 跳过 ${r.skipped_manual?.length || 0}`);
      refreshTeams();
    } catch (err) {
      toast(`GP 刷新失败：${err.message}`, "error");
    }
  });
}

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
  const panel = $("#rules-panel");
  openOverlay(panel, "#rules-apply");
  let current = {};
  try {
    const r = await jsonFetch("/api/ui/policy", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op: "get-global" }) });
    current = r.policy_global || {};
  } catch { /* 读取失败按空渲染 */ }
  $("#matrix-body").innerHTML = rulesMatrixHtml(current);
  $("#limits-body").innerHTML = rulesLimitsHtml(current);
  $("#notify-body").innerHTML = rulesNotifyHtml(current);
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
      <div class="prov-src mono">${["retry", "limits"].map((f) => `${f === "retry" ? "重试" : "限流"}来自${SRC_LABELS[(p.sources || {})[f]] || "内置默认"}${(p.child_overrides || {})[f] ? `（${(p.child_overrides || {})[f]} 个子模型覆盖）` : ""}`).join(" · ")}</div>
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
  return { on, limits, events, webhook };
}

async function rulesApply() {
  const { on, limits, events, webhook } = rulesCollect();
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
  try {
    await jsonFetch("/api/ui/policy", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op: "set-global", global }) });
    toast("全局规则已应用（热生效，不重启）");
  } catch (err) {
    toast(`应用失败：${err.message}`, "error");
    return;
  }
  closeOverlay($("#rules-panel"));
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
  const panel = $("#rules-panel");
  $("#rules-open")?.addEventListener("click", openRules);
  panel.querySelector("[data-rules-close]").addEventListener("click", () => closeOverlay(panel));
  $("#rules-apply").addEventListener("click", rulesApply);
  $("#rules-reset").addEventListener("click", rulesReset);
}

/* --------------------------------------------------------------- wiring */

function wire() {
  $$(".rail-btn[data-nav]").forEach((btn) => {
    btn.addEventListener("click", () => showPage(btn.dataset.nav));
  });
  $$(".mtab[data-mtab]").forEach((tab) => {
    tab.addEventListener("click", () => showPage(tab.dataset.mtab));
  });
  $("#theme-toggle").addEventListener("click", cycleTheme);
  wireLogs();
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
  const winSel = $("#metrics-window");
  if (winSel) {
    winSel.value = String(metricsWindow());
    winSel.addEventListener("change", () => {
      localStorage.setItem("olmr.metricsWindow", winSel.value);
      refreshMetrics();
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

  $("#apis-add").addEventListener("click", () => openRegModal("add", "", false));
  $("#net-refresh").addEventListener("click", () => netAct("refresh"));
  $("#net-ip").addEventListener("click", () => netAct("ip"));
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
    const grp = ev.target.closest("button[data-grp]");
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
      if (ev.target.checked) Object.keys(state.registry?.registry?.models || {}).forEach((n) => stateApis.sel.add(n));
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
    if (ev.target === ev.currentTarget || ev.target.closest("[data-modal-close]")) closeOverlay($("#modal"));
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
  wireModelEditor();
  wireRules();
  $("#model-unhide")?.addEventListener("click", unhideModels);
  wireBlueprints();
}

function boot() {
  const requested = new URLSearchParams(location.search).get("theme");
  applyTheme(THEMES.some((t) => t.id === requested) ? requested : (localStorage.getItem("neko-theme") || "dark"));
  wire();
  const initial = location.hash.replace("#", "").split("&")[0];
  const initialKey = initial === "apis" ? "providers" : initial;
  showPage(TITLES[initialKey] ? initialKey : "overview");
  const statsHost = $("#stats");
  if (!state.overview && statsHost) {
    statsHost.dataset.skel = "1";
    statsHost.innerHTML = Array.from({ length: 6 }, () => '<div class="skeleton tile"></div>').join("");
  }
  requestAnimationFrame(positionRail);
  refreshOverview();
  refreshMetrics();
  // 轮询门控：页面隐藏时跳过轮询，回到前台立即补刷一次
  setInterval(() => { if (!document.hidden) refreshOverview(); }, 4000);
  setInterval(() => { if (!document.hidden && state.nav !== "sessions") refreshMetrics(); }, 6000);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    refreshOverview();
    if (state.nav !== "sessions") refreshMetrics();
  });
}

boot();
