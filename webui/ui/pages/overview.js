/* NekoOLMR WebUI · pages/overview.js — app.js 按 section 拆分；裸名互调，ES module 循环绑定安全。 */
import { $, $$, act, clockLabel, emptyRow, esc, fmtCtx, fmtInt, pill, reduceMotion, rel, state, tipLeftFor } from "../core.js";
import { hudLampState } from "../hud.js";
import { sparkFromSeries, fmtMoney } from "../chart-data.js";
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

const KPI_ICONS = {
  activity: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
  zap: '<path d="M13 2 3 14h9l-1 8 10-12h-9l1-8z"/>',
  message: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  shield: '<path d="M12 2 4 5v6c0 5 3.5 8.5 8 11 4.5-2.5 8-6 8-11V5z"/>',
};
function kpiIcon(name) {
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${KPI_ICONS[name] || ""}</svg>`;
}

/** 探活目标名 → 后端标签（oxr-vlm/oxr-docparse→oxr，pvl→pvl）。 */
function probeTag(name) {
  if (/docparse/i.test(name)) return "oxr";
  if (/^oxr/i.test(name)) return "oxr";
  if (/pvl/i.test(name)) return "pvl";
  return name;
}

function tileDefs(overview) {
  const m24 = state.metrics24h;
  const metrics = m24?.summary || state.metrics?.summary;
  const decision = overview.t1.decision;
  const billing = overviewBilling();
  const probes = Object.values(overview.probes || {});
  const healthy = probes.filter((p) => p.ok).length;
  return {
    calls: {
      label: "调用（窗口内）",
      value: metrics ? fmtInt(metrics.total) : "—",
      unit: "次",
      foot: metrics ? `错误 ${metrics.errors} · ${Object.keys(metrics.by_backend || {}).length} 个后端` : "采集静默中",
      icon: "activity",
      tone: "accent",
    },
    p95: {
      label: "P95 延迟",
      value: metrics ? fmtInt(metrics.p95_ms) : "—",
      unit: "ms",
      foot: metrics ? `p50 ${fmtInt(metrics.p50_ms)}ms · avg ${fmtInt(metrics.avg_ms)}ms` : "—",
      icon: "clock",
      tone: "warning",
    },
    cache: (() => {
      // 总览页的 24h 指标由 refreshOverview() 异步拉到 state.metrics24h（core.js），
      // state.metrics 只在指标页 refreshMetrics() 填充 —— 旧版读 state.metrics 导致
      // 总览缓存卡永远显示「—」。此处对两个来源都兼容，优先 24h。
      const cc = state.metrics24h?.cache || state.metrics?.cache;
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
        icon: "zap",
        tone: "success",
      };
    })(),
    sess: (() => {
      const ss = m24?.sessions || state.metrics?.sessions;
      return {
        label: "活跃会话",
        value: ss ? String(ss.active ?? 0) : "—",
        unit: "",
        foot: ss
          ? `追踪 ${ss.tracked} · 最大 ctx ${fmtCtx(ss.max_ctx || 0)}`
          : "窗口内无数据",
        icon: "message",
        tone: "violet",
      };
    })(),
    probes: {
      label: "服务探活",
      value: `${healthy}/${probes.length}`,
      unit: "在线",
      foot: probes.length ? probes.map((p) => (p.ok ? "ok" : "down")).join(" · ") : "—",
      icon: "shield",
      tone: "success",
    },
  };
}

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
  // 分钟级聚合（METRICS_MAX 溢出后的历史）：weighted 计数，保证 24h 不截断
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
    + '<div class="spark-canvas">'
    + '<div class="spark-y" aria-hidden="true"></div>'
    + '<svg class="spark-svg" viewBox="0 0 600 132" preserveAspectRatio="none" role="img" aria-label="24 小时调用量、P95 延迟与错误趋势"></svg>'
    + "</div>"
    + '<div class="spark-tip" aria-hidden="true"></div>'
    + '<div class="spark-axis"><span>-24h</span><span>-12h</span><span>-6h</span><span>现在</span></div>'
    + '<div class="spark-legend" role="group" aria-label="趋势图系列"></div>'
    + "</div>";
}

function renderSparkInto(wrap) {
  if (!wrap) return;
  const b = sparkBuckets();
  const svg = wrap.querySelector(".spark-svg");
  const legend = wrap.querySelector(".spark-legend");
  const yEl = wrap.querySelector(".spark-y");
  if (!b.total) {
    svg.innerHTML = "";
    if (yEl) yEl.innerHTML = "";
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
  // 5 条水平网格线 + 左侧 y 轴刻度（0..max）
  let grid = "";
  for (let g = 0; g < 5; g++) {
    const y = PAD + (innerH / 4) * g;
    grid += '<line x1="0" y1="' + y.toFixed(1) + '" x2="' + W + '" y2="' + y.toFixed(1) + '" />';
  }
  if (yEl) {
    yEl.innerHTML = [maxC, maxC * 0.75, maxC * 0.5, maxC * 0.25, 0]
      .map((v) => "<span>" + Math.round(v) + "</span>").join("");
  }
  const dots = S.calls
    ? b.counts.map((n, i) => (n > 0 ? '<circle class="spark-dot" cx="' + xAt(i).toFixed(1) + '" cy="' + yC(n).toFixed(1) + '" r="2.5" />' : "")).join("")
    : "";
  const errDots = S.errors
    ? b.errs.map((n, i) => (n ? '<circle class="spark-err" cx="' + xAt(i).toFixed(1) + '" cy="' + yC(b.counts[i]).toFixed(1) + '" r="2.2" />' : "")).join("")
    : "";
  const maxTxt = b.counts.indexOf(maxC);
  svg.innerHTML =
    '<defs><linearGradient id="sparkFill" x1="0" y1="0" x2="0" y2="1">'
    + '<stop offset="0%" stop-color="var(--primary)" stop-opacity="0.12"/>'
    + '<stop offset="100%" stop-color="var(--primary)" stop-opacity="0.01"/>'
    + "</linearGradient></defs>"
    + '<g class="spark-grid">' + grid + "</g>"
    + (S.calls ? '<path class="spark-area" d="' + areaD + '" fill="url(#sparkFill)"/>'
        + '<path class="spark-line" d="' + sparkPath(ptsC, true) + '" fill="none"/>' : "")
    + (S.latency && ptsP.some(Boolean) ? '<path class="spark-p95" d="' + sparkPath(ptsP, true) + '" fill="none"/>' : "")
    + dots + errDots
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

function trendSpark() {
  return sparkHtml();
}

function tileCollapsed(key, defs) {
  return state.tiles.closed.has(key);
}

function buildTileEl(k, d, defs) {
  const el = document.createElement("div");
  el.className = "stat kpi";
  el.dataset.key = k;
  el.innerHTML = `
    <div class="kpi-icon tone-${d.tone}" aria-hidden="true">${kpiIcon(d.icon)}</div>
    <div class="stat-body">
      <div class="label"><span class="l-txt">${esc(d.label)}</span></div>
      <div class="value"><span class="v-main">${esc(d.value)}</span>${d.unit ? `<small>${esc(d.unit)}</small>` : ""}</div>
      <div class="foot tone-${d.tone}">${esc(d.foot)}</div>
    </div>
    <button class="stat-chevron" title="折叠 / 展开" aria-label="折叠 / 展开磁贴">▾</button>
    <div class="stat-tools">
      <button class="tool-btn" title="磁贴管理" aria-label="磁贴管理">⋯</button>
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
  syncTileEl(el, k, d, defs);
}

/* ---------------- T12 hud 监控台：大数字卡 + 状态灯墙 ----------------
 * 仅在 hud 壳生效（renderStats 顶部按 data-shell 分流），其他壳的磁贴渲染不受影响。
 * 灯色必须伴随文本状态（AA 不靠颜色）：is-ok/is-slow/is-fail/is-idle 各带文字。
 */

/** 纯函数：单个在线后端/节点 → 灯状态 { cls, label }。
 * 绿=ok / 琥珀=slow / 红=fail / 灰=未探(idle)。实现见 hud.js（无 DOM、可单测）。 */

/** 迷你 sparkline svg（120×28），复用 24h 趋势桶数据。 */
function hudSparkSvg(vals, w = 120, h = 28) {
  const clean = (vals || []).map((v) => (v == null ? 0 : v));
  const max = Math.max(1, ...clean);
  const n = clean.length;
  const pts = n > 1
    ? clean.map((v, i) => [(i / (n - 1)) * w, h - 2 - (v / max) * (h - 6)])
    : [[0, h - 2], [w, h - 2]];
  const d = sparkPath(pts, true);
  return `<svg class="hud-spark" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" preserveAspectRatio="none" role="img" aria-label="24 小时趋势"><path class="hud-spark-line" d="${d}" fill="none"/></svg>`;
}

/** hud 版式：4 个大数字卡（48px tabular + 12px 标签 + sparkline）+ 2 列状态灯墙。
 *  keyed 更新：按 KPI/灯 id 复用元素，4s 轮询只改文案/类名，不重建 DOM（不毁 hover / title）。 */
function renderHud(overview) {
  const host = $("#stats");
  if (!host) return;
  if (host.dataset.skel) { host.innerHTML = ""; delete host.dataset.skel; }
  const b = sparkBuckets();
  const online = overview.online || [];
  const okCount = online.filter((o) => o.state === "ok").length;
  const errTotal = b.errs.reduce((a, c) => a + c, 0);
  const p95Peak = Math.max(0, ...b.p95.filter((v) => v != null));
  const kpis = [
    { key: "calls", label: "24h 调用", value: fmtInt(b.total), spark: hudSparkSvg(b.counts) },
    { key: "p95", label: "P95 峰值", value: fmtInt(Math.round(p95Peak)), unit: "ms", spark: hudSparkSvg(b.p95) },
    { key: "errors", label: "24h 错误", value: fmtInt(errTotal), spark: hudSparkSvg(b.errs) },
    { key: "online", label: "在线后端", value: `${okCount}/${online.length}`, spark: hudSparkSvg(b.counts) },
  ];

  // 灯墙：在线后端 + 探活目标（去重，按名）
  const lamps = [];
  const seen = new Set();
  for (const o of online) {
    const name = o.display_name || o.name;
    if (seen.has(name)) continue;
    seen.add(name);
    lamps.push({ name, probe: o.probe, state: o.state, raw: o });
  }
  for (const [name, probe] of Object.entries(overview.probes || {})) {
    if (seen.has(name)) continue;
    seen.add(name);
    lamps.push({ name, probe, state: probe.ok ? "ok" : "fail", raw: { probe, state: probe.ok ? "ok" : "fail" } });
  }

  // 容器只建一次
  let kpisEl = host.querySelector(".hud-kpis");
  if (!kpisEl) { kpisEl = document.createElement("div"); kpisEl.className = "hud-kpis"; host.insertBefore(kpisEl, host.firstChild); }
  let wallEl = host.querySelector(".hud-wall");
  if (!wallEl) { wallEl = document.createElement("div"); wallEl.className = "hud-wall"; host.appendChild(wallEl); }

  // KPI：按 key 复用元素
  const kExist = new Map(Array.from(kpisEl.querySelectorAll(".hud-kpi")).map((el) => [el.dataset.hk, el]));
  kpis.forEach((k) => {
    let el = kExist.get(k.key);
    if (!el) {
      el = document.createElement("div");
      el.className = "hud-kpi card";
      el.dataset.hk = k.key;
      el.innerHTML = '<div class="hud-label"></div><div class="hud-num"><span class="v-main"></span><small></small></div><div class="hud-spark-slot"></div>';
    }
    el.querySelector(".hud-label").textContent = k.label;
    animateNumber(el.querySelector(".v-main"), k.value);
    el.querySelector(".hud-num small").textContent = k.unit || "";
    el.querySelector(".hud-spark-slot").innerHTML = k.spark;
    kpisEl.appendChild(el);
    kExist.delete(k.key);
  });
  for (const el of kExist.values()) el.remove();

  // 灯墙：按 name 复用元素（同磁贴 diff 思路），hover/title 不被 4s 重建毁掉
  wallEl.querySelector(".empty")?.remove();
  const lExist = new Map(Array.from(wallEl.querySelectorAll(".hud-lamp")).map((el) => [el.dataset.lk, el]));
  lamps.forEach((l) => {
    const s = hudLampState(l.raw);
    const ms = l.probe && typeof l.probe.ms === "number" ? `${fmtInt(l.probe.ms)}ms` : "—";
    const status = l.probe && l.probe.status ? `HTTP ${l.probe.status}` : "";
    const title = `${l.name} · ${s.label}${l.probe ? ` · ${ms}${status ? " · " + status : ""}` : " · 未探活"}`;
    let el = lExist.get(l.name);
    if (!el) {
      el = document.createElement("div");
      el.dataset.lk = l.name;
      el.innerHTML = '<span class="lamp-dot" aria-hidden="true"></span><span class="lamp-name"></span><span class="lamp-ms"></span><span class="lamp-state"></span>';
    }
    el.className = `hud-lamp ${s.cls}`;
    el.title = title;
    el.querySelector(".lamp-name").textContent = l.name;
    el.querySelector(".lamp-ms").textContent = ms;
    el.querySelector(".lamp-state").textContent = s.label;
    wallEl.appendChild(el);
    lExist.delete(l.name);
  });
  for (const el of lExist.values()) el.remove();
  if (!lamps.length) wallEl.innerHTML = '<div class="empty">无可展示的后端 / 节点</div>';
}

/* keyed diff：只更新文案与类名，不重建 DOM —— 4s 轮询重渲染不会毁掉 hover 的 ⋯ 菜单 */
function renderStats(overview) {
  // hud 监控台：改走大数字 + 灯墙版式（仅 hud 壳；其他壳照走磁贴逻辑）
  if (document.documentElement.dataset.shell === "hud") { renderHud(overview); return; }
  const defs = tileDefs(overview);
  const t = state.tiles;
  const host = $("#stats");
  if (host.dataset.skel) { host.innerHTML = ""; delete host.dataset.skel; }
  const visible = t.order.filter((k) => defs[k] && !t.hidden.has(k));
  const existing = new Map($$("#stats .stat").map((el) => [el.dataset.key, el]));
  // 按 order 逐位 appendChild：appendChild 对已存在的节点是「移动到末尾」，
  // 依序 append 即得到 order 顺序（旧实现只更新内容不重排 DOM，导致上移/下移失效）。
  visible.forEach((k) => {
    const d = defs[k];
    let el = existing.get(k);
    if (el) updateTileEl(el, k, d, defs);
    else el = buildTileEl(k, d, defs);
    host.appendChild(el);
  });
  for (const [k, el] of existing) if (!visible.includes(k) && el.parentNode === host) el.remove();
  const hiddenKeys = t.order.filter((k) => defs[k] && t.hidden.has(k));
  let chips = host.querySelector(".tile-chips");
  if (hiddenKeys.length) {
    if (!chips) {
      chips = document.createElement("div");
      chips.className = "tile-chips";
      host.appendChild(chips);
    }
    chips.innerHTML = hiddenKeys.map((k) => `<button class="tile-chip" data-restore="${k}">＋ ${esc(defs[k].label)}</button>`).join("") + '<button class="tile-chip" data-tile-reset>重置布局</button>';
    host.appendChild(chips); // 磁贴被 appendChild 重排后 chips 会落到前面，重新置底
  } else if (chips) chips.remove();
}

function renderLadder(overview) {
  const { ladder, decision } = overview.t1;
  const free = decision.free_mib;
  const reserve = decision.reserve_mib ?? 512;
  $("#tier-current").textContent = decision.tier;
  const pressure = decision.running >= 2 ? ` · 并行 ${decision.running} 已降档` : "";
  const curCtx = decision.ctx ? ` · 当前 ctx ${fmtCtx(decision.ctx)}` : "";
  $("#tier-hint").textContent = `可用 ${fmtInt(free)} MiB · 需留 ${reserve} MiB 余量${curCtx}${pressure}`;
  $("#ladder").innerHTML = ladder.map((tier) => {
    const fit = tier.fit !== false;
    const active = tier.active ? "data-active" : "";
    const ctxTxt = tier.ctx ? fmtCtx(tier.ctx) : "—";
    return `
      <div class="tier" ${active} data-fit="${fit ? 1 : 0}">
        <span class="name">
          ${active ? '<svg class="tick" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="m3 8.5 3.2 3.2L13 4.8"/></svg>' : '<span style="width:14px"></span>'}
          ${esc(tier.name)}
        </span>
        <span class="meta">ctx ${ctxTxt}</span>
        <span class="need">需 ${fmtInt(tier.need_mib)} MiB</span>
        <span class="meta">${fit ? "可容纳" : "余量不足"}</span>
        ${tier.note ? `<span class="meta">${esc(tier.note)}</span>` : ""}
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
      <td>${pill(moved, "accent")}</td>
      <td class="mono">${fmtInt(row.free_mib)} MiB</td>
      <td class="mono">${esc(String(row.running ?? "—"))}</td>
      <td class="reason">${esc((row.reasons || []).slice(-1)[0] || "—")}</td>
    </tr>`;
  }).join("");
}

function renderProbes(overview) {
  const host = $("#probes");
  if (!host) return;
  const entries = Object.entries(overview.probes || {});
  if (!entries.length) {
    host.innerHTML = '<div class="empty">未配置探活目标</div>';
    return;
  }
  host.innerHTML = entries.map(([name, probe]) => {
    const status = Number(probe.status ?? 0);
    const reachable = Boolean(probe.ok);
    const gated = status === 401 || status === 403;
    const wrongPath = status === 404;
    const tone = reachable ? (gated || wrongPath ? "warn" : "ok") : "err";
    const label = reachable ? (gated ? "需鉴权" : wrongPath ? "端点不符" : `${status || "—"} 正常`) : "不可达";
    const ms = reachable && typeof probe.ms === "number" ? `${fmtInt(probe.ms)} ms` : "";
    const pct = reachable ? Math.min(100, Math.max(60, 100 - (Number(probe.ms) || 0) * 2)) : 0;
    return `
      <div class="probe">
        <span class="status-dot ${tone}" aria-hidden="true"></span>
        <div class="probe-id">
          <div class="name">${esc(name)}</div>
          <div class="ms">${esc(probeTag(name))}</div>
        </div>
        <div class="probe-right">
          <div class="probe-stat"><span class="st ${tone}">${esc(label)}</span>${ms ? `<span class="ms">${ms}</span>` : ""}</div>
          <div class="probe-bar"><i style="width:${pct}%"></i></div>
        </div>
      </div>`;
  }).join("");
}

/* 调用趋势卡（从旧 trend 宽磁贴迁出）：标题/副标/总数 + 图表一次构建，轮询只重绘数据。 */
function renderTrendCard() {
  const body = $("#trend-body");
  if (!body) return;
  const b = sparkBuckets();
  let wrap = body.querySelector("[data-spark]");
  if (!wrap) {
    body.innerHTML = sparkHtml();
    wrap = body.querySelector("[data-spark]");
  }
  const total = b.total || 0;
  const maxP = Math.max(0, ...b.p95.filter((v) => v != null));
  const sub = $("#trend-sub");
  if (sub) sub.textContent = `${fmtInt(total)} 次 · 峰值 P95 ${fmtInt(Math.round(maxP))}ms`;
  const tot = $("#trend-total");
  if (tot) tot.textContent = `${fmtInt(total)} 次`;
  renderSparkInto(wrap);
  wireSpark(body);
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
    const keyTone = o.has_key ? "ok" : "mute";
    const p95 = o.p95_ms ? `${fmtInt(o.p95_ms)} ms` : "—";
    return `
      <div class="online">
        <div class="online-top">
          <div class="online-title" title="${esc(o.name)}">${esc(dispName)}</div>
          <span class="pill ${tone === "idle" ? "mute" : tone}"><span class="dot"></span>${esc(label)}</span>
        </div>
        <div class="online-prov" title="${esc(o.host || "")}">${esc(o.provider_label || o.host || "—")}</div>
        <div class="online-lines">
          <div>1H 调用 <b>${fmtInt(o.calls)}</b></div>
          <div>错误 / 429 <b>${fmtInt(o.errors)} / ${fmtInt(o.rate_limits)}</b></div>
          <div>P95 <b>${p95}</b></div>
        </div>
        <div class="online-foot">
          <span class="online-key ${keyTone}">${keyTxt}</span>
          <span class="online-probe">${esc(probeTxt)}</span>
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

export { animateNumber, buildTileEl, renderGpu, renderHud, hudLampState, renderLadder, renderOnline, renderProbes, renderRecent, renderStats, renderTrendCard, renderTierHistory, syncTileEl, tileCollapsed, tileDefs, trendSpark, updateTileEl };
