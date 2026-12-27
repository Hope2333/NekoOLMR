/* NekoOLMR WebUI · pages/overview-legacy.js — 「总览样式 · Prism」旧版总览。
 * 自 d36a3ca 的 pages/overview.js 取回旧渲染，作用域限定 #ov-legacy、id 全部加 ovl- 前缀，
 * 与 V3 的 #stats/#probes/#online-grid/#recent-body 并存而不冲突。数据源仍是同一份
 * /api/ui/overview + /api/ui/metrics（core.js 轮询后分发）。
 */
import { $, $$, act, clockLabel, emptyRow, esc, fmtCtx, fmtInt, reduceMotion, state, tipLeftFor } from "../core.js";
import { sparkFromSeries, fmtMoney } from "../chart-data.js";

const ROOT_ID = "ov-legacy";
const LT_KEY = "olmr.tilesLegacy";
const LEGACY_DEFAULTS = ["calls", "cache", "sess", "p95", "probes", "trend"];

const root = () => document.getElementById(ROOT_ID);

function loadTiles() {
  try {
    const v = JSON.parse(localStorage.getItem(LT_KEY) || "null");
    if (v && Array.isArray(v.order)) {
      const order = v.order.filter((k) => LEGACY_DEFAULTS.includes(k));
      for (const k of LEGACY_DEFAULTS) if (!order.includes(k)) order.push(k);
      return { order, hidden: new Set(v.hidden || []), closed: new Set(v.closed || []) };
    }
  } catch { /* ignore */ }
  return { order: [...LEGACY_DEFAULTS], hidden: new Set(), closed: new Set() };
}
let tiles = loadTiles();
function saveTiles() {
  try {
    localStorage.setItem(LT_KEY, JSON.stringify({ order: tiles.order, hidden: [...tiles.hidden], closed: [...tiles.closed] }));
  } catch { /* ignore */ }
}

/* 当前结算口径：优先隐藏锚点 #ui-billing（core.js 写入），回退 state.metrics24h.billing。 */
function overviewBilling() {
  const el = typeof document !== "undefined" ? document.getElementById("ui-billing") : null;
  const b = state.metrics24h?.billing || {};
  return {
    currency: el?.dataset.currency || b.currency || "USD",
    symbol: el?.dataset.symbol || b.symbol || "$",
    rate: b.rate,
    rates: b.rates,
  };
}

function tileDefs(overview) {
  const m24 = state.metrics24h;
  const metrics = m24?.summary || state.metrics?.summary;
  const probes = Object.values(overview.probes || {});
  const healthy = probes.filter((p) => p.ok).length;
  return {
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
    cache: (() => {
      const cc = state.metrics24h?.cache || state.metrics?.cache;
      const billing = overviewBilling();
      return {
        label: "缓存命中",
        value: cc ? `${((cc.hit_ratio || 0) * 100).toFixed(0)}` : "—",
        unit: "%",
        foot: cc
          ? `${fmtInt(cc.cached_tokens)} / ${fmtInt(cc.prompt_tokens)} prompt tokens` +
            (cc.saved_tokens > 0
              ? ` · 已省 ≈ ${fmtInt(cc.saved_tokens)} token` +
                ((m24 != null && m24.cost && Number(m24.cost.theoretical_usd) > 0) ? ` · 费用 理论 ${fmtMoney(m24.cost.theoretical_usd, billing)} / 实际 ${fmtMoney(m24.cost.actual_usd, billing)}` : "")
              : "")
          : "窗口内无数据",
      };
    })(),
    sess: (() => {
      const ss = m24?.sessions || state.metrics?.sessions;
      return {
        label: "活跃会话",
        value: ss ? String(ss.active ?? 0) : "—",
        unit: "",
        foot: ss ? `追踪 ${ss.tracked} · 最大 ctx ${fmtCtx(ss.max_ctx || 0)}` : "窗口内无数据",
      };
    })(),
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

/* ---------------- 趋势 spark（旧版结构，独立于 V3 趋势卡） ---------------- */

const SPARK_KEY = "olmr.sparkSeries";
function sparkSeries() {
  try {
    const v = JSON.parse(localStorage.getItem(SPARK_KEY) || "null");
    if (v && typeof v === "object") {
      return { calls: v.calls !== false, latency: v.latency !== false, errors: v.errors !== false };
    }
  } catch { /* ignore */ }
  return { calls: true, latency: true, errors: true };
}
function saveSparkSeries(s) {
  try { localStorage.setItem(SPARK_KEY, JSON.stringify(s)); } catch { /* ignore */ }
}

function sparkBuckets() {
  const calls = (state.metrics24h && state.metrics24h.calls) || [];
  const BUCKETS = 48;
  const now = Date.now() / 1000;
  const span = 86400;
  const fromSeries = sparkFromSeries(state.metrics24h && state.metrics24h.series, now, span, BUCKETS);
  if (fromSeries) return fromSeries;
  const counts = new Array(BUCKETS).fill(0);
  const errs = new Array(BUCKETS).fill(0);
  const ms = Array.from({ length: BUCKETS }, () => []);
  for (const c of calls) {
    const idx = Math.floor(((c.ts - (now - span)) / span) * BUCKETS);
    if (idx < 0 || idx >= BUCKETS) continue;
    counts[idx] += 1;
    if (c.status >= 400) errs[idx] += 1;
    if (typeof c.ms === "number") ms[idx].push(c.ms);
  }
  const roll = (state.metrics24h && state.metrics24h.rollup) || [];
  let rolled = 0;
  for (const r of roll) {
    const idx = Math.floor(((r.ts - (now - span)) / span) * BUCKETS);
    if (idx < 0 || idx >= BUCKETS) continue;
    counts[idx] += r.n || 1;
    errs[idx] += r.errors || 0;
    if (typeof r.p95_ms === "number") ms[idx].push(r.p95_ms);
    rolled += r.n || 1;
  }
  const p95 = ms.map((arr) => {
    if (!arr.length) return null;
    const s = arr.slice().sort((a, b) => a - b);
    return s[Math.min(s.length - 1, Math.floor(s.length * 0.95))];
  });
  return { BUCKETS, now, span, counts, errs, p95, total: calls.length + rolled };
}

function sparkPath(pts, smooth) {
  let d = "";
  let open = false;
  for (let i = 0; i < pts.length; i++) {
    const p = pts[i];
    if (!p) { open = false; continue; }
    if (!open) { d += "M" + p[0].toFixed(1) + "," + p[1].toFixed(1); open = true; continue; }
    if (!smooth) { d += "L" + p[0].toFixed(1) + "," + p[1].toFixed(1); continue; }
    const prev = pts[i - 1];
    const cx = (prev[0] + p[0]) / 2;
    d += "C" + cx.toFixed(1) + "," + prev[1].toFixed(1) + " " + cx.toFixed(1) + "," + p[1].toFixed(1) + " " + p[0].toFixed(1) + "," + p[1].toFixed(1);
  }
  return d;
}

function sparkHtml() {
  return '<div class="spark-wrap" data-spark>'
    + '<svg class="spark-svg" viewBox="0 0 600 132" preserveAspectRatio="none" role="img" aria-label="24 小时调用量、P95 延迟与错误趋势"></svg>'
    + '<div class="spark-tip" aria-hidden="true"></div>'
    + '<div class="spark-axis"><span>-24h</span><span>-12h</span><span>现在</span></div>'
    + '<div class="spark-legend" role="group" aria-label="趋势图系列"></div>'
    + "</div>";
}

function renderSparkInto(wrap) {
  if (!wrap) return;
  const b = sparkBuckets();
  const svg = wrap.querySelector(".spark-svg");
  const legend = wrap.querySelector(".spark-legend");
  if (!b.total) {
    svg.innerHTML = "";
    legend.innerHTML = '<span class="hint">暂无 24h 调用</span>';
    return;
  }
  const S = sparkSeries();
  const W = 600, H = 132, PAD = 8;
  const innerH = H - PAD * 2;
  const maxC = Math.max(1, ...b.counts);
  const maxP = Math.max(1, ...b.p95.filter((v) => v != null));
  const xAt = (i) => (i / (b.BUCKETS - 1)) * W;
  const yC = (v) => H - PAD - (v / maxC) * innerH;
  const yP = (v) => H - PAD - (v / maxP) * innerH;
  const ptsC = b.counts.map((v, i) => [xAt(i), yC(v)]);
  const ptsP = b.p95.map((v, i) => (v == null ? null : [xAt(i), yP(v)]));
  const areaD = sparkPath(ptsC, true) + "L" + W + "," + H + " L0," + H + " Z";
  let grid = "";
  for (let g = 1; g <= 3; g++) {
    const y = PAD + (innerH / 4) * g;
    grid += '<line x1="0" y1="' + y.toFixed(1) + '" x2="' + W + '" y2="' + y.toFixed(1) + '" />';
  }
  const dots = S.errors
    ? b.errs.map((n, i) => (n ? '<circle class="spark-err" cx="' + xAt(i).toFixed(1) + '" cy="' + yC(b.counts[i]).toFixed(1) + '" r="2.4" />' : "")).join("")
    : "";
  const maxTxt = b.counts.indexOf(maxC);
  svg.innerHTML =
    '<defs><linearGradient id="sparkFillL" x1="0" y1="0" x2="0" y2="1">'
    + '<stop offset="0%" stop-color="var(--primary)" stop-opacity="0.28"/>'
    + '<stop offset="100%" stop-color="var(--primary)" stop-opacity="0.02"/>'
    + "</linearGradient></defs>"
    + '<g class="spark-grid">' + grid + "</g>"
    + (S.calls ? '<path class="spark-area" d="' + areaD + '" fill="url(#sparkFillL)"/>'
        + '<path class="spark-line" d="' + sparkPath(ptsC, true) + '" fill="none"/>' : "")
    + (S.latency && ptsP.some(Boolean) ? '<path class="spark-p95" d="' + sparkPath(ptsP, true) + '" fill="none"/>' : "")
    + dots
    + '<line class="spark-cross" x1="0" y1="' + PAD + '" x2="0" y2="' + (H - PAD) + '" style="display:none"/>';
  svg.setAttribute("aria-label",
    "24 小时共 " + b.total + " 次调用，峰值 " + maxC + " 次/半小时（第 " + (maxTxt + 1) + " 段），错误 " +
    b.errs.reduce((a, c) => a + c, 0) + " 次，P95 峰值 " + Math.round(maxP) + "ms");
  const errTotal = b.errs.reduce((a, c) => a + c, 0);
  const chip = (k, label, val, on) =>
    '<button type="button" class="spark-chip' + (on ? " is-on" : "") + '" data-series="' + k + '" aria-pressed="' + on + '">'
    + label + " <b>" + val + "</b></button>";
  legend.innerHTML = chip("calls", "调用", b.total, S.calls)
    + chip("latency", "P95 峰值", Math.round(maxP) + "ms", S.latency)
    + chip("errors", "错误", errTotal, S.errors);
  wrap._spark = { b, W, H, PAD, maxC, maxP };
}

function wireSpark(el) {
  const wrap = el.querySelector("[data-spark]");
  if (!wrap || wrap._wired) return;
  wrap._wired = true;
  const svg = wrap.querySelector(".spark-svg");
  const tip = wrap.querySelector(".spark-tip");
  const hide = () => {
    tip.classList.remove("on");
    const c = svg.querySelector(".spark-cross");
    if (c) c.style.display = "none";
  };
  svg.addEventListener("pointermove", (e) => {
    const d = wrap._spark;
    if (!d) return;
    const rect = svg.getBoundingClientRect();
    if (!rect.width) return;
    const rel = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const i = Math.round(rel * (d.b.BUCKETS - 1));
    const x = (i / (d.b.BUCKETS - 1)) * d.W;
    const cross = svg.querySelector(".spark-cross");
    if (cross) { cross.setAttribute("x1", x.toFixed(1)); cross.setAttribute("x2", x.toFixed(1)); cross.style.display = ""; }
    const start = d.b.now - d.b.span + (i / d.b.BUCKETS) * d.b.span;
    const hh = new Date(start * 1000);
    const label = hh.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
    const p = d.b.p95[i];
    tip.innerHTML = "<b>" + label + "</b> 调用 " + d.b.counts[i] + " · 错误 " + d.b.errs[i]
      + " · p95 " + (p == null ? "—" : p + "ms");
    const wr = wrap.getBoundingClientRect();
    const anchor = rel * rect.width + (rect.left - wr.left);
    tip.style.left = `${tipLeftFor(tip, anchor, wr.width)}px`;
    tip.classList.add("on");
  });
  svg.addEventListener("pointerleave", hide);
  wrap.addEventListener("click", (e) => {
    const chip = e.target.closest("[data-series]");
    if (!chip) return;
    const cur = sparkSeries();
    cur[chip.dataset.series] = !cur[chip.dataset.series];
    saveSparkSeries(cur);
    renderSparkInto(wrap);
  });
}

/* ---------------- 磁贴（旧版 .stat，无 KPI 图标） ---------------- */

function tileCollapsed(key) {
  return tiles.closed.has(key);
}

function buildTileEl(k, d) {
  const el = document.createElement("div");
  el.className = "stat" + (d.wide ? " wide" : "");
  el.dataset.key = k;
  el.innerHTML = `
    <div class="stat-body">
      <div class="label"><span class="l-txt">${esc(d.label)}</span></div>
      <div class="value"><span class="v-main">${esc(d.value)}</span>${d.unit ? `<small>${esc(d.unit)}</small>` : ""}</div>
      ${d.chart ? `<div class="l-spark">${sparkHtml()}</div>` : `<div class="foot">${esc(d.foot)}</div>`}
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
  syncTileEl(el, k);
  if (d.chart) {
    const wrap = el.querySelector("[data-spark]");
    renderSparkInto(wrap);
    wireSpark(el);
  }
  return el;
}

function syncTileEl(el, k) {
  el.classList.toggle("collapsed", tileCollapsed(k));
  const toggle = el.querySelector('[data-cmd="toggle"]');
  if (toggle) toggle.textContent = tileCollapsed(k) ? "展开" : "折叠";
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

function updateTileEl(el, k, d) {
  el.querySelector(".l-txt").textContent = d.label;
  if (d.chart) {
    const wrap = el.querySelector("[data-spark]");
    const calls = (state.metrics24h && state.metrics24h.calls) || [];
    const sig = calls.length + ":" + (calls.length ? calls[calls.length - 1].ts : 0);
    if (wrap && wrap.dataset.sig !== sig) {
      wrap.dataset.sig = sig;
      renderSparkInto(wrap);
    }
  }
  animateNumber(el.querySelector(".v-main"), d.value);
  const small = el.querySelector(".value small");
  if (small) small.textContent = d.unit || "";
  const foot = el.querySelector(".stat-body .foot");
  if (foot) foot.textContent = d.foot || "";
  syncTileEl(el, k);
}

function renderStats(overview) {
  const host = ensureShell();
  if (!host) return;
  const statsHost = host.querySelector("#ovl-stats");
  const defs = tileDefs(overview);
  const t = tiles;
  const visible = t.order.filter((k) => defs[k] && !t.hidden.has(k));
  const existing = new Map([...statsHost.querySelectorAll(".stat")].map((el) => [el.dataset.key, el]));
  visible.forEach((k) => {
    const d = defs[k];
    let el = existing.get(k);
    if (el) updateTileEl(el, k, d);
    else el = buildTileEl(k, d);
    statsHost.appendChild(el);
  });
  for (const [k, el] of existing) if (!visible.includes(k) && el.parentNode === statsHost) el.remove();
  const hiddenKeys = t.order.filter((k) => defs[k] && t.hidden.has(k));
  let chips = statsHost.querySelector(".tile-chips");
  if (hiddenKeys.length) {
    if (!chips) {
      chips = document.createElement("div");
      chips.className = "tile-chips";
      statsHost.appendChild(chips);
    }
    chips.innerHTML = hiddenKeys.map((k) => `<button class="tile-chip" data-restore="${k}">＋ ${esc(defs[k].label)}</button>`).join("") + '<button class="tile-chip" data-tile-reset>重置布局</button>';
    statsHost.appendChild(chips);
  } else if (chips) chips.remove();
}

function renderProbes(overview) {
  const host = ensureShell();
  if (!host) return;
  const el = host.querySelector("#ovl-probes");
  const probes = overview.probes || {};
  const entries = Object.entries(probes);
  if (!entries.length) {
    el.innerHTML = '<div class="empty">未配置探活目标</div>';
    return;
  }
  el.innerHTML = entries.map(([name, probe]) => {
    const status = Number(probe.status ?? 0);
    const reachable = Boolean(probe.ok);
    const gated = status === 401 || status === 403;
    const wrongPath = status === 404;
    const tone = reachable ? (gated || wrongPath ? "warn" : "ok") : "err";
    const label = reachable ? (gated ? "需鉴权" : wrongPath ? "端点不符" : "正常") : "不可达";
    const detail = reachable ? `${fmtInt(probe.ms)} ms · ${status || "—"}` : `${esc(probe.error || `HTTP ${probe.status ?? "?"}`)}`;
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
  const host = ensureShell();
  if (!host) return;
  const grid = host.querySelector("#ovl-online-grid");
  const list = overview.online || [];
  if (!list.length) {
    grid.innerHTML = '<div class="empty">registry 中没有在线后端</div>';
    return;
  }
  grid.innerHTML = list.map((o) => {
    const dispName = o.display_name || o.name;
    const tone = o.state === "ok" ? "ok" : o.state === "degraded" ? "err" : o.state === "cooling" ? "warn" : "idle";
    const label = o.state === "ok" ? "正常"
      : o.state === "degraded" ? "降级"
      : o.state === "cooling" ? `冷却 ${Math.ceil(o.cooldown_seconds)}s`
      : "未使用";
    const p = o.probe;
    const probeTxt = !p ? "未探活" : p.ok ? `可达 ${fmtInt(p.ms)}ms` : `${p.status ? "HTTP " + p.status : "失败"}`;
    const needsKey = Boolean(p) && (p.status === 401 || p.status === 403);
    const keyTxt = o.has_key ? "key ✓" : needsKey ? "缺 key" : "免鉴权";
    return `
      <div class="online">
        <div class="head">
          <span class="status-dot ${tone}"></span>
          <div style="min-width:0;flex:1">
            <div class="title" title="${esc(o.name)}">${esc(dispName)}</div>
            <div class="host" title="${esc(o.host || "")}">${esc(o.provider_label || o.host || "—")}</div>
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
  const host = ensureShell();
  if (!host) return;
  const body = host.querySelector("#ovl-recent-body");
  const hint = host.querySelector("#ovl-recent-hint");
  const rows = (metrics?.calls || []).slice(-14).reverse();
  if (!rows.length) {
    body.innerHTML = emptyRow(5, "暂无调用");
    hint.textContent = "窗口内无记录";
    return;
  }
  hint.textContent = `${rows.length} / ${metrics.summary.total} 条`;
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

/* ---------------- 容器 + 事件（磁贴管理 / 探活按钮） ---------------- */

const SHELL = `<div class="stats" id="ovl-stats"></div>
  <div class="section-title"><h2>服务探活</h2><span class="hint">本地 OCR / 解析 / VLM</span></div>
  <div class="probes" id="ovl-probes"></div>
  <div class="section-title"><h2>在线后端</h2><span class="hint" id="ovl-online-hint">状态取自真实流量；探活为手动、不消耗 token</span></div>
  <div class="online-grid" id="ovl-online-grid"></div>
  <div class="section-title"><h2>最近调用</h2><span class="hint" id="ovl-recent-hint">—</span></div>
  <div class="card flush"><div class="table-wrap"><table class="data"><thead><tr><th scope="col">时间</th><th scope="col">模型</th><th scope="col">后端</th><th scope="col">状态</th><th scope="col">耗时</th></tr></thead><tbody id="ovl-recent-body"><tr><td colspan="5" class="empty">暂无调用</td></tr></tbody></table></div></div>`;

function ensureShell() {
  const host = root();
  if (!host) return null;
  if (!host.dataset.built) {
    host.innerHTML = SHELL;
    host.dataset.built = "1";
    wire();
  }
  return host;
}

function wire() {
  const host = root();
  if (!host || host.dataset.wired) return;
  host.dataset.wired = "1";
  host.addEventListener("click", (ev) => {
    const probeBtn = ev.target.closest("button[data-act]");
    if (probeBtn) {
      act(probeBtn.dataset.act, probeBtn.dataset.name);
      return;
    }
    const restore = ev.target.closest("[data-restore]");
    if (restore) {
      tiles.hidden.delete(restore.dataset.restore);
      saveTiles();
      if (state.overview) renderStats(state.overview);
      return;
    }
    if (ev.target.closest("[data-tile-reset]")) {
      tiles.order = [...LEGACY_DEFAULTS];
      tiles.hidden.clear();
      tiles.closed.clear();
      saveTiles();
      if (state.overview) renderStats(state.overview);
      return;
    }
    const chev = ev.target.closest(".stat-chevron");
    if (chev) {
      const el = chev.closest(".stat");
      const k = el.dataset.key;
      const wasCollapsed = el.classList.contains("collapsed");
      if (wasCollapsed) tiles.closed.delete(k);
      else tiles.closed.add(k);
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
      const order = tiles.order;
      if (c === "up" || c === "down") {
        const visible = order.filter((x) => !tiles.hidden.has(x));
        const vi = visible.indexOf(k);
        const target = visible[vi + (c === "up" ? -1 : 1)];
        if (target) {
          const i = order.indexOf(k);
          const j = order.indexOf(target);
          [order[i], order[j]] = [order[j], order[i]];
        }
      } else if (c === "toggle") {
        const node = host.querySelector(`#ovl-stats .stat[data-key="${k}"]`);
        if (node) {
          const wasCollapsed = node.classList.contains("collapsed");
          if (wasCollapsed) tiles.closed.delete(k);
          else tiles.closed.add(k);
          node.classList.toggle("collapsed", !wasCollapsed);
        }
      } else if (c === "hide") {
        tiles.hidden.add(k);
      }
      saveTiles();
      if (state.overview) renderStats(state.overview);
    }
  });
}

/* ---------------- 对外入口 ---------------- */

/** 旧版总览整页渲染：KPI 磁贴 + 探活 + 在线后端。 */
function renderLegacy(overview) {
  if (!overview) return;
  ensureShell();
  renderStats(overview);
  renderProbes(overview);
  renderOnline(overview);
}

/** 旧版总览的最近调用（数据来自 /api/ui/metrics）。 */
function renderLegacyRecent(metrics) {
  renderRecent(metrics);
}

export { renderLegacy, renderLegacyRecent };
