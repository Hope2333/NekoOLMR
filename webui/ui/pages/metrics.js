/* NekoOLMR WebUI · pages/metrics.js — app.js 按 section 拆分；裸名互调，ES module 循环绑定安全。 */
import { $, $$, esc, fmtCtx, fmtInt, jsonFetch, metricsWindow, positionSegHl, reduceMotion, refreshMetrics, state, statTile, syncSeg, toast, wireSeg } from "../core.js";
import { smoothPath } from "../../ui.js";
import { DS_DAILY_COLUMNS, dsDailyMax, dsDailySeries, dsKeyRows, dsModelRows, dsTotals, fmtMoney, histGeometry, histSummary, mqHistoryQuery, mqRangeSecs, parseMqRange, seriesToBuckets } from "../chart-data.js";
import { fmtRangeLabel, mountRangePicker } from "../calendar-picker.js";
import { downloadText, timestampName, toCsv } from "../export.js";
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


function chartSeries() {
  try {
    const raw = JSON.parse(localStorage.getItem("olmr.chartSeries") || "null");
    if (Array.isArray(raw) && raw.length) return new Set(raw);
  } catch (err) {
    /* ignore */
  }
  return new Set(["latency", "calls", "errors"]);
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

/* 指标类型偏好：次数(count) / Tokens(tokens)，持久化 olmr.mqMetric。 */
function mqMetric() {
  return localStorage.getItem("olmr.mqMetric") === "tokens" ? "tokens" : "count";
}

function saveMqMetric(val) {
  localStorage.setItem("olmr.mqMetric", val === "tokens" ? "tokens" : "count");
}

function setCallsChipLabel(tokMode) {
  const chip = document.querySelector('#chart-series .series-chip[data-series="calls"]');
  if (!chip) return;
  const i = chip.querySelector("i");
  chip.innerHTML = `${i ? i.outerHTML : ""}${tokMode ? "复合 Tokens" : "调用量"}`;
}

function renderChart(metrics) {
  const svg = $("#chart");
  const width = Math.max(320, Math.round(svg.clientWidth || 720));
  const height = Math.round(svg.getBoundingClientRect().height || 190);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  const padTop = 26;
  const padBottom = 18;
  const padRight = 40; // 右轴计数标签留白
  const series = chartSeries();
  const winSec = metrics?.window_seconds || metricsWindow();
  const buckets = seriesToBuckets(metrics?.series) || bucketize(metrics?.calls || [], winSec, 15);
  const values = buckets.map((b) => b.p95);
  const peak = Math.max(60, ...values) * 1.18;
  const tokMode = mqMetric() === "tokens";
  const barVal = (b) => (tokMode ? (Number(b.ttotal) || (Number(b.tin || 0) + Number(b.tout || 0)) || b.n) : b.n);
  const peakCalls = Math.max(1, ...buckets.map(barVal));
  setCallsChipLabel(tokMode);
  const stepX = (width - padRight) / Math.max(1, buckets.length - 1);
  const plotH = height - padTop - padBottom;
  const y = (value) => padTop + (1 - value / peak) * plotH;
  const yCalls = (value) => padTop + (1 - value / peakCalls) * plotH;
  const baseY = height - padBottom;
  const points = buckets.map((bucket, i) => [i * stepX, y(bucket.p95)]);
  const line = series.has("latency") ? smoothPath(points) : "";
  const area = line ? `${line} L ${(buckets.length - 1) * stepX} ${baseY} L 0 ${baseY} Z` : "";
  const barW = Math.max(1.5, Math.min(10, stepX * 0.55));
  const callsBars = series.has("calls")
    ? buckets
        .map((b, i) => {
          const v = barVal(b);
          if (!v) return "";
          const top = yCalls(v);
          return `<rect x="${(i * stepX - barW / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(0, baseY - top).toFixed(1)}" rx="1" fill="var(--prism-violet)" opacity="0.18"/>`;
        })
        .join("")
    : "";
  const errBars = series.has("errors")
    ? buckets
        .map((b, i) => {
          if (!b.err) return "";
          const top = yCalls(b.err);
          return `<rect x="${(i * stepX - barW / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(0, baseY - top).toFixed(1)}" rx="1" fill="url(#hatch)" opacity="0.9"/>`;
        })
        .join("")
    : "";

  if (!series.size) {
    svg.innerHTML = `<text x="${width / 2}" y="${height / 2}" fill="var(--on-surface-variant)" font-size="12" text-anchor="middle" font-family="var(--font-mono)">选择至少一个系列</text>`;
    svg._chart = null;
    return;
  }
  if (!line && !callsBars && !errBars) {
    svg.innerHTML = `<text x="${width / 2}" y="${height / 2}" fill="var(--on-surface-variant)" font-size="12" text-anchor="middle" font-family="var(--font-mono)">窗口内无调用 · 可扩大时间窗口或稍后再看</text>`;
    svg._chart = null;
    $("#p95-value").textContent = "—";
    return;
  }

  const grid = [0.25, 0.5, 0.75].map((f) => {
    const gy = padTop + f * plotH;
    return `<line x1="0" x2="${width - padRight}" y1="${gy}" y2="${gy}" stroke="var(--outline-variant)" stroke-width="0.5" opacity="0.5"/>`;
  }).join("");
  const axisL = series.has("latency")
    ? [0, 0.5, 1].map((f) => {
        const v = Math.round(peak * f);
        return `<text x="0" y="${(baseY - f * plotH + 3).toFixed(1)}" fill="var(--on-surface-variant)" font-size="9" font-family="var(--font-mono)" opacity="0.75">${v}</text>`;
      }).join("")
    : "";
  const axisR = series.has("calls")
    ? [0, 1].map((f) => {
        const v = Math.round(peakCalls * f);
        return `<text x="${width - 2}" y="${(baseY - f * plotH + 3).toFixed(1)}" fill="var(--prism-violet)" font-size="9" font-family="var(--font-mono)" text-anchor="end" opacity="0.8">${v}</text>`;
      }).join("")
    : "";

  svg.innerHTML = `
    <defs>
      <linearGradient id="fill" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="var(--primary)" stop-opacity="0.22"/>
        <stop offset="100%" stop-color="var(--primary)" stop-opacity="0.02"/>
      </linearGradient>
      <pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
        <line x1="0" y1="0" x2="0" y2="6" stroke="var(--error)" stroke-width="1.6" opacity="0.55"/>
      </pattern>
    </defs>
    ${grid}
    ${area ? `<path d="${area}" fill="url(#fill)"/>` : ""}
    ${callsBars}
    ${errBars}
    ${line ? `<path d="${line}" fill="none" stroke="var(--primary)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>` : ""}
    <line x1="0" x2="${width - padRight}" y1="${baseY}" y2="${baseY}" stroke="var(--outline)" stroke-width="1"/>
    ${axisL}
    ${axisR}
    <text x="0" y="${height - 3}" fill="var(--on-surface-variant)" font-size="10" font-family="var(--font-mono)">${windowLabel(winSec)}</text>
    <text x="${width - padRight}" y="${height - 3}" fill="var(--on-surface-variant)" font-size="10" text-anchor="end" font-family="var(--font-mono)">now</text>
    <text x="0" y="11" fill="var(--on-surface-variant)" font-size="10" font-family="var(--font-mono)">${series.has("latency") ? `延迟(ms) · 左轴` : ""}${series.has("latency") && series.has("calls") ? "　" : ""}${series.has("calls") ? (tokMode ? "复合 Tokens/桶 · 右轴" : "调用/桶 · 右轴") : ""}${series.has("errors") ? "　▨ 错误" : ""}</text>
    <line class="chart-cross" x1="0" x2="0" y1="${padTop}" y2="${baseY}" style="display:none"/>
    <rect class="chart-hit" x="0" y="0" width="${width}" height="${height}" fill="transparent"/>
  `;
  svg._chart = { buckets, width, height, padRight, stepX, tokMode };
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
    $("#bars").innerHTML = '<div class="empty">窗口内无调用 · 可扩大时间窗口或稍后再看</div>';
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
  const billing = metrics?.billing || null;
  const money = (v) => fmtMoney(v, billing);
  const tokMode = mqMetric() === "tokens";
  const tokIn = Number(summary?.tokens_prompt ?? summary?.tokens_in ?? 0);
  const tokOut = Number(summary?.tokens_out ?? 0);
  const tokCached = Number(summary?.tokens_cached ?? 0);
  const tokReasoning = Number(summary?.tokens_reasoning ?? 0);
  const tokSum = Number(summary?.tokens_total ?? (tokIn + tokOut));
  const pctFmt = (v) => `${(Number(v || 0) * 100).toFixed(1)}%`;
  const classBits = Object.entries(retry.by_class || {}).map(([k, v]) => `${k}×${v}`).join(" · ") || "无";
  const winFoot = `窗口 ${Math.round((metrics?.window_seconds || 0) / 60)} 分钟`;
  const items = [
    tokMode
      ? { label: "Tokens（复合）", value: fmtInt(tokSum), unit: "", foot: `入 ${fmtInt(tokIn)}（缓存命中 ${fmtInt(tokCached)}）· 出 ${fmtInt(tokOut)}（推理 ${fmtInt(tokReasoning)}）` }
      : { label: "调用", value: fmtInt(summary?.total ?? 0), unit: "次", foot: winFoot },
    { label: "错误", value: fmtInt(summary?.errors ?? 0), unit: "次", foot: summary?.total ? `${((summary.errors / summary.total) * 100).toFixed(1)}% 失败率 · 429×${summary?.status_buckets?.rate_limited ?? 0}` : "—" },
    { label: "缓存命中", value: pctFmt(cache.hit_ratio), unit: "", foot: `${fmtInt(cache.cached_tokens ?? 0)} / ${fmtInt(cache.prompt_tokens ?? 0)} prompt tokens` +
        (cache.saved_tokens > 0 ? ` · 已省 ≈ ${fmtInt(cache.saved_tokens)} token` : "") },
    { label: "参考费用", value: money(metrics?.cost?.actual_usd), unit: "", foot: `理论 ${money(metrics?.cost?.theoretical_usd)} · 省 ${money(metrics?.cost?.saved_usd)}（${fmtInt(metrics?.cost?.priced_calls ?? 0)} 次有价）` },
    { label: "会话", value: `${fmtInt(sess.active ?? 0)}/${fmtInt(sess.tracked ?? 0)}`, unit: "活跃/总", foot: `最大 ctx ${fmtCtx(sess.max_ctx || 0)}` },
    { label: "重试", value: fmtInt(retry.retries ?? 0), unit: "次", foot: `对冲胜 ${retry.hedge_wins ?? 0}/${retry.hedge_waves ?? 0} · 免冷却 ${retry.cooldown_disabled ?? 0}` },
    { label: "重试分类", value: String(Object.keys(retry.by_class || {}).length), unit: "类", foot: classBits },
    { label: "吞吐", value: fmtInt(summary?.tokens_per_sec ?? 0), unit: "tok/s", foot: "输出吞吐（窗口均值）" },
    { label: "P50", value: fmtInt(summary?.p50_ms ?? 0), unit: "ms", foot: "中位延迟" },
    { label: "P95", value: fmtInt(summary?.p95_ms ?? 0), unit: "ms", foot: "尾部延迟" },
    { label: "Max", value: fmtInt(summary?.max_ms ?? 0), unit: "ms", foot: "窗口内峰值" },
  ];
  // 时段制计费：非「标准」时段额外渲染 tile（USD 换算为当前币种）
  const tiers = metrics?.cost?.by_time_tier || {};
  const tierTiles = Object.entries(tiers)
    .filter(([name]) => name && name !== "标准")
    .map(([name, t]) => ({
      label: `时段 · ${name}`,
      value: money(t?.actual_usd),
      unit: "",
      foot: `${fmtInt(t?.calls ?? 0)} 次 · 理论 ${money(t?.theoretical_usd)}`,
    }));
  if (tierTiles.length) {
    const at = items.findIndex((it) => it.label === "参考费用");
    items.splice(at >= 0 ? at + 1 : items.length, 0, ...tierTiles);
  }
  $("#metric-stats").innerHTML = items.map(statTile).join("");
}


/* ---- 遥测历史查询（与页面级查询联动：原始 / 指标各按保留与容量裁剪，可回看旧数据） ---- */
let histPoints = [];
const HIST_SERIES_KEY = "olmr.histSeries";
const HIST_SERIES_DEF = ["calls", "latency", "p95", "errors"];

function histSeriesSet() {
  try {
    const raw = JSON.parse(localStorage.getItem(HIST_SERIES_KEY) || "null");
    if (Array.isArray(raw)) return new Set(raw.filter((k) => HIST_SERIES_DEF.includes(k)));
  } catch (err) {
    /* ignore */
  }
  return new Set(HIST_SERIES_DEF);
}

function saveHistSeries(set) {
  localStorage.setItem(HIST_SERIES_KEY, JSON.stringify([...set]));
  $$("#hist-series .series-chip").forEach((chip) => {
    const on = set.has(chip.dataset.series);
    chip.classList.toggle("is-on", on);
    chip.setAttribute("aria-pressed", on ? "true" : "false");
  });
}

function mqState() {
  return parseMqRange(localStorage.getItem("olmr.mqRange") || "null");
}

function histFmtTs(ts) {
  const d = new Date(ts * 1000);
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function histFmtFull(ts) {
  const d = new Date(ts * 1000);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function renderHistTable(pts) {
  const body = $("#hist-table-body");
  if (!body) return;
  const rows = (pts || []).slice().sort((a, b) => Number(b.ts) - Number(a.ts)).slice(0, 200);
  if (!rows.length) {
    body.innerHTML = '<tr><td colspan="7" class="empty">该时段无数据</td></tr>';
    return;
  }
  body.innerHTML = rows.map((r) => `<tr>
      <td class="mono">${histFmtFull(r.ts)}</td>
      <td class="mono">${fmtInt(r.n || 0)}</td>
      <td class="mono">${fmtInt(r.errors || 0)}</td>
      <td class="mono">${fmtInt(Math.round(r.avg_ms || 0))} ms</td>
      <td class="mono">${fmtInt(Math.round(r.p95_ms || 0))} ms</td>
      <td class="mono">${fmtInt(r.tokens_in || 0)}</td>
      <td class="mono">${fmtInt(r.tokens_out || 0)}</td>
    </tr>`).join("");
}

function renderHistChips(pts) {
  const sum = histSummary(pts);
  const tokMode = mqMetric() === "tokens";
  const tokTotal = (pts || []).reduce((s, p) => s + (Number(p?.tokens_total) || (Number(p?.tokens_in) || 0) + (Number(p?.tokens_out) || 0)), 0);
  const label = document.querySelector('[data-hist-label="calls"]');
  if (label) label.textContent = tokMode ? "复合 Tokens" : "调用量";
  const set = (key, text) => {
    const el = document.querySelector(`[data-hist-sum="${key}"]`);
    if (el) el.textContent = text;
  };
  set("calls", fmtInt(tokMode ? tokTotal : sum.total));
  set("latency", `${fmtInt(sum.avg)}ms`);
  set("p95", `${fmtInt(sum.p95Peak)}ms`);
  set("errors", fmtInt(sum.errTotal));
}

function renderHistoryChart(d) {
  const svg = $("#hist-chart");
  if (!svg) return;
  const pts = (d.series || []).filter((p) => p && p.ts);
  histPoints = pts;
  renderHistChips(pts);
  renderHistTable(pts);
  const S = histSeriesSet();
  const width = Math.max(320, Math.round(svg.clientWidth || 720));
  const height = Math.round(svg.getBoundingClientRect().height || 170);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  if (!pts.length) {
    svg.innerHTML = `<text x="${width / 2}" y="${height / 2}" text-anchor="middle" fill="var(--muted)" font-size="12">该时段无数据</text>`;
    svg._hist = null;
    return;
  }
  const g = histGeometry(pts, width, height);
  const grid = [0.25, 0.5, 0.75]
    .map((f) => {
      const gy = g.padT + f * g.plotH;
      const gx = g.padL + f * g.plotW;
      return `<line x1="${g.padL}" y1="${gy.toFixed(1)}" x2="${width - g.padR}" y2="${gy.toFixed(1)}"/>`
        + `<line x1="${gx.toFixed(1)}" y1="${g.padT}" x2="${gx.toFixed(1)}" y2="${g.baseY}"/>`;
    })
    .join("");
  const barW = Math.max(1.5, Math.min(14, (g.plotW / Math.max(1, pts.length)) * 0.55));
  const tokMode = mqMetric() === "tokens";
  const tokTotal = pts.reduce((s, p) => s + (Number(p.tokens_total) || (Number(p.tokens_in) || 0) + (Number(p.tokens_out) || 0)), 0);
  const useTok = tokMode && tokTotal > 0;
  const barVal = (p) => (useTok ? (Number(p.tokens_total) || (Number(p.tokens_in) || 0) + (Number(p.tokens_out) || 0)) : Number(p.n) || 0);
  const maxV = Math.max(1, ...pts.map(barVal));
  const YV = (v) => g.padT + (1 - (Number(v) || 0) / maxV) * g.plotH;
  const callsBars = S.has("calls")
    ? pts.map((p) => {
        const top = YV(barVal(p));
        return `<rect x="${(g.X(p.ts) - barW / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(0, g.baseY - top).toFixed(1)}" rx="1" fill="var(--prism-violet)" opacity="0.32"/>`;
      }).join("")
    : "";
  const avgLine = S.has("latency") ? smoothPath(pts.map((p) => [g.X(p.ts), g.YMs(p.avg_ms || 0)])) : "";
  const avgArea = avgLine ? `${avgLine} L ${g.X(g.x1).toFixed(1)} ${g.baseY} L ${g.X(g.x0).toFixed(1)} ${g.baseY} Z` : "";
  const p95Line = S.has("p95") ? smoothPath(pts.map((p) => [g.X(p.ts), g.YMs(p.p95_ms || 0)])) : "";
  const errDots = S.has("errors")
    ? pts.map((p) => (p.errors ? `<circle cx="${g.X(p.ts).toFixed(1)}" cy="${g.YN(p.errors).toFixed(1)}" r="2.6" fill="var(--error)" opacity="0.9"/>` : "")).join("")
    : "";
  const axisMs = [0, 0.5, 1].map((f) => {
    const v = Math.round(g.maxMs * f);
    return `<text x="${g.padL - 6}" y="${(g.baseY - f * g.plotH + 3).toFixed(1)}" fill="var(--muted)" font-size="9" text-anchor="end">${v}ms</text>`;
  }).join("");
  svg.innerHTML = `
    <g stroke="var(--border)" stroke-width="1" opacity="0.7">${grid}</g>
    ${callsBars}
    ${avgArea ? `<path d="${avgArea}" fill="color-mix(in srgb, var(--primary) 12%, transparent)"/>` : ""}
    ${p95Line ? `<path d="${p95Line}" fill="none" stroke="var(--prism-amber)" stroke-width="1.2" stroke-dasharray="4 3" opacity="0.9"/>` : ""}
    ${avgLine ? `<path d="${avgLine}" fill="none" stroke="var(--primary)" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/>` : ""}
    ${errDots}
    ${axisMs}
    <text x="${g.padL}" y="${height - 6}" fill="var(--muted)" font-size="10">${histFmtTs(g.x0)}</text>
    <text x="${width - g.padR}" y="${height - 6}" text-anchor="end" fill="var(--muted)" font-size="10">${histFmtTs(g.x1)}</text>
    <line class="hist-cross" x1="0" x2="0" y1="${g.padT}" y2="${g.baseY}" style="display:none"/>
    <rect class="hist-hit" x="0" y="0" width="${width}" height="${height}" fill="transparent"/>
  `;
  svg._hist = { pts, g };
  // 入场：折线 draw-in（与主图一致），逐条路径描边；首次渲染后保持，避免切换系列时反复重放
  if (!svg.dataset.drawn && !reduceMotion()) {
    svg.querySelectorAll("path[stroke]").forEach((p) => {
      if (typeof p.getTotalLength === "function") {
        p.style.setProperty("--len", Math.ceil(p.getTotalLength()));
        p.classList.add("draw");
      }
    });
    svg.dataset.drawn = "1";
  }
}

function wireHistHover() {
  const svg = $("#hist-chart");
  if (!svg || svg._wired) return;
  svg._wired = "1";
  const wrap = svg.closest(".hist-wrap");
  const tip = wrap?.querySelector(".hist-tip");
  const hide = () => {
    if (tip) tip.classList.remove("on");
    const cross = svg.querySelector(".hist-cross");
    if (cross) cross.style.display = "none";
  };
  svg.addEventListener("pointermove", (ev) => {
    const d = svg._hist;
    if (!d) return;
    const rect = svg.getBoundingClientRect();
    if (!rect.width) return;
    const px = ((ev.clientX - rect.left) / rect.width) * d.g.W;
    const i = d.g.indexAt(px);
    const p = d.pts[i];
    if (!p) return;
    const x = d.g.X(p.ts);
    const cross = svg.querySelector(".hist-cross");
    if (cross) {
      cross.setAttribute("x1", x.toFixed(1));
      cross.setAttribute("x2", x.toFixed(1));
      cross.style.display = "";
    }
    if (tip) {
      const tin = Number(p.tokens_in) || 0, tout = Number(p.tokens_out) || 0;
      const tcached = Number(p.tokens_cached) || 0, tcw = Number(p.tokens_cache_write) || 0, treason = Number(p.tokens_reasoning) || 0;
      const ttotal = Number(p.tokens_total) || tin + tout;
      tip.innerHTML = `<b>${histFmtTs(p.ts)}</b> 调用 ${fmtInt(p.n || 0)} · 均 ${fmtInt(Math.round(p.avg_ms || 0))}ms · P95 ${fmtInt(Math.round(p.p95_ms || 0))}ms · 错 ${fmtInt(p.errors || 0)} · 复合 Tokens 合计 ${fmtInt(ttotal)} · 入 ${fmtInt(tin)} · 出 ${fmtInt(tout)} · 缓存命中 ${fmtInt(tcached)} · 缓存写入 ${fmtInt(tcw)} · 推理 ${fmtInt(treason)}`;
      tip.style.left = `${((x / d.g.W) * 100).toFixed(2)}%`;
      tip.classList.add("on");
    }
  });
  svg.addEventListener("pointerleave", hide);
}

function wireChartHover() {
  const svg = $("#chart");
  if (!svg || svg._wired) return;
  svg._wired = "1";
  const wrap = svg.closest(".chart-wrap");
  const tip = wrap?.querySelector(".chart-tip");
  const hide = () => {
    if (tip) tip.classList.remove("on");
    const cross = svg.querySelector(".chart-cross");
    if (cross) cross.style.display = "none";
  };
  svg.addEventListener("pointermove", (ev) => {
    const d = svg._chart;
    if (!d) return;
    const rect = svg.getBoundingClientRect();
    if (!rect.width) return;
    const px = ((ev.clientX - rect.left) / rect.width) * d.width;
    const i = Math.max(0, Math.min(d.buckets.length - 1, Math.round(px / Math.max(1, d.stepX))));
    const b = d.buckets[i];
    if (!b) return;
    const x = i * d.stepX;
    const cross = svg.querySelector(".chart-cross");
    if (cross) {
      cross.setAttribute("x1", x.toFixed(1));
      cross.setAttribute("x2", x.toFixed(1));
      cross.style.display = "";
    }
    if (tip) {
      if (d.tokMode) {
        const tin = Number(b.tin) || 0, tout = Number(b.tout) || 0;
        const tcached = Number(b.tcached) || 0, tcw = Number(b.tcacheWrite) || 0, treason = Number(b.treasoning) || 0;
        const ttotal = Number(b.ttotal) || tin + tout;
        tip.innerHTML = `<b>${histFmtTs(b.t)}</b> 复合 Tokens 合计 ${fmtInt(ttotal)} · 入 ${fmtInt(tin)} · 出 ${fmtInt(tout)} · 缓存命中 ${fmtInt(tcached)} · 缓存写入 ${fmtInt(tcw)} · 推理 ${fmtInt(treason)} · P95 ${fmtInt(Math.round(b.p95))}ms · 错 ${fmtInt(b.err)}`;
      } else {
        tip.innerHTML = `<b>${histFmtTs(b.t)}</b> 调用 ${fmtInt(b.n)} · P95 ${fmtInt(Math.round(b.p95))}ms · 错 ${fmtInt(b.err)}`;
      }
      tip.style.left = `${((x / d.width) * 100).toFixed(2)}%`;
      tip.classList.add("on");
    }
  });
  svg.addEventListener("pointerleave", hide);
}

function mqLabel(range) {
  const { since, until } = mqRangeSecs(range);
  if (range.mode === "custom") return `${histFmtTs(since)} → ${histFmtTs(until)} · 自定义`;
  return `${windowLabel(until - since)} · 整窗`;
}

function presetLabel(preset) {
  return preset?.selectedOptions?.[0]?.textContent || windowLabel(86400);
}

function applyMqRange() {
  const preset = $("#mq-preset");
  const hint = $("#mq-hint");
  let range;
  if (preset && preset.value === "custom") {
    const cur = mqState();
    if (cur.mode !== "custom") {
      toast("请点「时间范围」按钮选择起止时间", "warn");
      return;
    }
    range = { mode: "custom", since: cur.since, until: cur.until };
  } else {
    range = { mode: "preset", window: Number(preset?.value || 86400) };
  }
  localStorage.setItem("olmr.mqRange", JSON.stringify(range));
  if (hint) hint.textContent = mqLabel(range);
  if (range.mode === "preset") window.__mqPicker?.setLabel(presetLabel(preset));
  refreshMetrics();
  loadHistory();
}

function wireHist() {
  if (window.__mqWired) return;
  window.__mqWired = true;
  const preset = $("#mq-preset");
  const range = mqState();
  if (preset) {
    preset.value = range.mode === "custom" ? "custom" : String(range.window);
    if (!preset.value) preset.value = "86400";
    preset.addEventListener("change", () => {
      if (preset.value !== "custom") applyMqRange();
      else toast("点「时间范围」按钮选择自定义区间", "info");
    });
  }
  const hint = $("#mq-hint");
  if (hint) hint.textContent = mqLabel(range);
  // 指标类型（次数 / Tokens）
  const metricSeg = $("#mq-metric");
  if (metricSeg) {
    syncSeg(metricSeg, mqMetric());
    wireSeg(metricSeg, (val) => {
      saveMqMetric(val);
      if (state.metrics) {
        renderChart(state.metrics);
        renderMetricStats(state.metrics);
      }
      renderHistoryChart({ series: histPoints });
    });
  }
  // 日历 + 时间范围选择器（自定义区间）
  const picker = mountRangePicker(document, {
    onChange: (since, until) => {
      const r = { mode: "custom", since, until };
      localStorage.setItem("olmr.mqRange", JSON.stringify(r));
      if (preset) preset.value = "custom";
      if (hint) hint.textContent = mqLabel(r);
      refreshMetrics();
      loadHistory();
    },
  });
  window.__mqPicker = picker;
  picker.setRange(range, range.mode === "custom" ? "" : presetLabel(preset));
  $("#mq-apply")?.addEventListener("click", applyMqRange);
  $("#mq-export")?.addEventListener("click", exportHistory);
  const box = $("#hist-series");
  if (box) {
    saveHistSeries(histSeriesSet());
    box.addEventListener("click", (ev) => {
      const chip = ev.target.closest(".series-chip");
      if (!chip) return;
      const next = histSeriesSet();
      if (next.has(chip.dataset.series)) next.delete(chip.dataset.series);
      else next.add(chip.dataset.series);
      saveHistSeries(next);
      renderHistoryChart({ series: histPoints });
    });
  }
  wireChartHover();
  wireHistHover();
}

async function loadHistory() {
  const hintEl = $("#hist-hint");
  const range = mqState();
  const qs = mqHistoryQuery(range);
  try {
    let d = await jsonFetch(`/api/ui/metrics/history?${qs}`);
    if (!d.n) d = await jsonFetch(`/api/ui/metrics/history?${qs}&kind=raw`).catch(() => d);
    // 审计 R10 P1-2：rollup 块行只有 ms_sum/ms[]（无 avg_ms/p95_ms）→ 前端补齐派生值，图与 CSV 才不为零线
    const norm = (arr) => (Array.isArray(arr) ? arr : []).map((p) => {
      if (!p || typeof p !== "object") return p;
      if (p.avg_ms == null && p.ms_sum != null && Number(p.n) > 0) {
        const ms = Array.isArray(p.ms) ? [...p.ms].sort((a, b) => a - b) : [];
        const p95 = ms.length ? ms[Math.min(ms.length - 1, Math.floor(ms.length * 0.95))] : 0;
        return { ...p, avg_ms: Math.round((Number(p.ms_sum) / Number(p.n)) * 10) / 10, p95_ms: p95 };
      }
      return p;
    });
    histPoints = norm(d.series);
    renderHistoryChart({ ...d, series: histPoints });
    if (hintEl) {
      const cfg = d.stats?.cfg || {};
      const days = cfg.raw_keep_s ? (cfg.raw_keep_s / 86400).toFixed(1) : "?";
      hintEl.textContent = `${d.n} 点 · ${d.kind} · 桶 ${d.bucket}s · ${histFmtTs(d.since)} → ${histFmtTs(d.until)} · 原始保留 ${days} 天 / ${cfg.raw_max_mib ?? "?"} MiB`;
    }
  } catch (e) {
    toast(`历史查询失败：${e.message}`, "error");  // 审计 R10 P2-3：样式表只认 ok|error|warn
  }
}

const HIST_COLUMNS = [
  { key: (r) => new Date(Number(r.ts || 0) * 1000).toISOString(), label: "时间戳" },
  { key: (r) => histFmtTs(Number(r.ts || 0)), label: "时间(本地)" },
  { key: "n", label: "次数" },
  { key: "errors", label: "错误" },
  { key: "avg_ms", label: "平均耗时ms" },
  { key: "p95_ms", label: "P95ms" },
  { key: "tokens_in", label: "token入" },
  { key: "tokens_out", label: "token出" },
];

function exportHistory() {
  if (!histPoints.length) return toast("无数据可导出", "warn");  // 审计 R10 P2-7
  const csv = toCsv(histPoints, HIST_COLUMNS);
  downloadText(timestampName("metrics-history"), csv);
}

/* ---- DeepSeek 平台用量卡（/api/ui/billing/deepseek，参考 platform.deepseek.com/usage） ---- */
let dsSnap = null;
let dsDailyMetric = "cost"; // cost | tokens
let dsWarned = false; // 接口未就绪时只提示一次，避免反复报错

function dsMoney(cur, amount) {
  const v = Number(amount || 0);
  if (cur === "USD") return `US$${v.toFixed(2)}`;
  if (cur === "CNY") return `¥${v.toFixed(2)}`;
  return `${cur} ${v.toFixed(2)}`;
}

/** {CUR:amt} → 「US$0.00 / ¥18.48」（按 prefer 顺序，其余按字母序补后）。 */
function dsMoneyStr(map, prefer = ["CNY"]) {
  const src = map && typeof map === "object" ? map : {};
  const keys = Object.keys(src);
  const ord = [...prefer.filter((c) => keys.includes(c)), ...keys.filter((c) => !prefer.includes(c)).sort()];
  return ord.map((c) => dsMoney(c, src[c])).join(" / ") || "—";
}

const dsCost = (v) => `¥${Number(v || 0).toFixed(2)}`;

function dsDayLabel(ts) {
  const d = new Date(Number(ts || 0) * 1000);
  return `${d.getMonth() + 1}/${d.getDate()}`;
}

function dsDailyTipText(d) {
  return `${dsDayLabel(d.ts)} · ${fmtInt(d.requests)} 次 · ${fmtInt(d.tokens)} tok · ${dsCost(d.cost)}`;
}

function renderDsDailyChart(series) {
  const svg = $("#ds-daily");
  if (!svg) return;
  const width = Math.max(320, Math.round(svg.clientWidth || 720));
  const height = Math.round(svg.getBoundingClientRect().height || 150);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  if (!series.length) {
    svg.innerHTML = "";
    svg._ds = null;
    return;
  }
  const padL = 42;
  const padR = 12;
  const padT = 12;
  const padB = 22;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;
  const baseY = height - padB;
  const metric = dsDailyMetric;
  const max = dsDailyMax(series, metric) || 1;
  const stepX = plotW / Math.max(1, series.length);
  const barW = Math.max(2, Math.min(18, stepX * 0.66));
  const val = (d) => (metric === "tokens" ? d.tokens : d.cost);
  const y = (v) => padT + (1 - v / max) * plotH;
  const bars = series.map((d, i) => {
    const top = y(val(d));
    const h = Math.max(0, baseY - top);
    const cx = padL + i * stepX + stepX / 2;
    return `<rect class="ds-bar" x="${(cx - barW / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="1.5" fill="var(--prism-violet)" opacity="0.6" data-i="${i}"><title>${dsDailyTipText(d)}</title></rect>`;
  }).join("");
  const axis = [0, 0.5, 1].map((f) => {
    const v = Math.round(max * f);
    const label = metric === "tokens" ? fmtInt(v) : `¥${v.toFixed(2)}`;
    return `<text x="${padL - 6}" y="${(baseY - f * plotH + 3).toFixed(1)}" fill="var(--on-surface-variant)" font-size="9" text-anchor="end" font-family="var(--font-mono)">${label}</text>`;
  }).join("");
  const first = series[0];
  const last = series[series.length - 1];
  svg.innerHTML = `
    <line x1="${padL}" x2="${width - padR}" y1="${baseY}" y2="${baseY}" stroke="var(--outline-variant)" stroke-width="0.5"/>
    ${bars}
    ${axis}
    <text x="${padL}" y="${height - 6}" fill="var(--on-surface-variant)" font-size="9" font-family="var(--font-mono)">${dsDayLabel(first.ts)}</text>
    <text x="${width - padR}" y="${height - 6}" text-anchor="end" fill="var(--on-surface-variant)" font-size="9" font-family="var(--font-mono)">${dsDayLabel(last.ts)}</text>
    <rect class="ds-hit" x="${padL}" y="0" width="${plotW}" height="${height}" fill="transparent"/>`;
  svg._ds = { series, width, height, padL, plotW, stepX };
}

function wireDsDailyHover() {
  const svg = $("#ds-daily");
  if (!svg || svg._wired) return;
  svg._wired = "1";
  const tip = $("#ds-daily-tip");
  const hide = () => tip?.classList.remove("on");
  svg.addEventListener("pointermove", (ev) => {
    const d = svg._ds;
    if (!d || !tip) return;
    const rect = svg.getBoundingClientRect();
    if (!rect.width) return;
    const px = ((ev.clientX - rect.left) / rect.width) * d.width;
    let i = Math.floor((px - d.padL) / Math.max(1, d.stepX));
    i = Math.max(0, Math.min(d.series.length - 1, i));
    const day = d.series[i];
    if (!day) return;
    tip.innerHTML = dsDailyTipText(day);
    const cx = d.padL + i * d.stepX + d.stepX / 2;
    tip.style.left = `${((cx / d.width) * 100).toFixed(2)}%`;
    tip.classList.add("on");
  });
  svg.addEventListener("pointerleave", hide);
}

function renderDeepSeekUsage(data) {
  const body = $("#ds-usage-body");
  if (!body) return;
  const status = $("#ds-status");
  const snap = data?.snapshot;
  const setHidden = (id, hidden) => { const el = $(id); if (el) el.hidden = hidden; };
  if (!snap) {
    dsSnap = null;
    body.innerHTML = `<div class="ds-unavailable">平台用量暂不可用（需 OpenCLI 登录态）<span class="hint">${esc(data?.refresh_hint || "opencli 登录 platform.deepseek.com 后点「刷新」重试")}</span></div>`;
    if (status) status.textContent = "暂不可用";
    return;
  }
  dsSnap = snap;
  const totals = dsTotals(snap);
  const winDays = Number(snap.window?.days) || totals.days || 30;
  const tiles = [
    { label: "账户余额", value: dsMoneyStr(snap.balances, ["USD", "CNY"]), unit: "", foot: "平台钱包余额" },
    { label: "累计消费", value: dsMoneyStr(snap.total_costs, ["CNY"]), unit: "", foot: "平台累计账单" },
    { label: `近 ${winDays} 天消费`, value: dsMoneyStr(totals.cost, ["CNY"]), unit: "", foot: `${totals.days} 天有数据` },
    { label: "请求", value: fmtInt(totals.requests), unit: "次", foot: `近 ${winDays} 天` },
    { label: "Tokens", value: fmtInt(totals.tokens), unit: "", foot: "response + cache 合计" },
  ];
  $("#ds-stats").innerHTML = tiles.map(statTile).join("");

  const models = dsModelRows(snap.by_model);
  setHidden("#ds-model-head", !models.length);
  setHidden("#ds-model-wrap", !models.length);
  if (models.length) {
    $("#ds-model-body").innerHTML = models.map((m) => `<tr>
      <td class="mono">${esc(m.model)}</td>
      <td class="mono">${fmtInt(m.requests)}</td>
      <td class="mono" title="response ${fmtInt(m.response)} · cache 命中 ${fmtInt(m.cacheHit)} · 未命中 ${fmtInt(m.cacheMiss)}">${fmtInt(m.tokens)}</td>
      <td class="mono">${dsCost(m.cost)}</td>
    </tr>`).join("");
  }

  const keys = dsKeyRows(snap.by_api_key);
  setHidden("#ds-key-head", !keys.length);
  setHidden("#ds-key-wrap", !keys.length);
  if (keys.length) {
    $("#ds-key-body").innerHTML = keys.map((k) => `<tr>
      <td>${esc(k.name)}</td>
      <td class="mono">${esc(k.project || "—")}</td>
      <td class="mono">${fmtInt(k.requests)}</td>
      <td class="mono">${fmtInt(k.tokens)}</td>
      <td class="mono">${dsCost(k.cost)}</td>
    </tr>`).join("");
  }

  const series = dsDailySeries(snap.daily);
  setHidden("#ds-daily-wrap", !series.length);
  if (series.length) {
    // 首次揭示该面板时高亮层尚未定位（隐藏期 syncSeg 的 width 为 0），揭示后补一次
    requestAnimationFrame(() => positionSegHl($("#ds-daily-metric")));
    renderDsDailyChart(series);
  }

  if (status) {
    status.textContent = data?.stale
      ? `快照较旧 · 建议刷新（${fmtAge(snap.fetched_at)}）`
      : `刷新于 ${fmtAge(snap.fetched_at)}`;
  }
}

async function loadDeepSeekUsage() {
  if (!$("#ds-usage-body")) return;
  const status = $("#ds-status");
  if (status) status.textContent = "读取中…";
  try {
    const data = await jsonFetch("/api/ui/billing/deepseek");
    renderDeepSeekUsage(data);
  } catch (err) {
    renderDeepSeekUsage({ snapshot: null, refresh_hint: "opencli 登录 platform.deepseek.com 后可刷新" });
    if (!dsWarned) {
      dsWarned = true;
      toast("平台用量接口未就绪（需 OpenCLI 登录态）", "warn");
    }
  }
}

async function refreshDeepSeekUsage() {
  const btn = $("#ds-refresh");
  const status = $("#ds-status");
  if (btn) btn.disabled = true;
  if (status) status.textContent = "刷新中…";
  try {
    const res = await jsonFetch("/api/ui/billing/deepseek", { method: "POST", body: JSON.stringify({ op: "refresh" }) });
    renderDeepSeekUsage({ ...res, age_s: 0, stale: false });
    toast("平台用量已刷新");
  } catch (err) {
    renderDeepSeekUsage({ snapshot: null, refresh_hint: "opencli 登录 platform.deepseek.com 后可刷新" });
    toast(`刷新失败：${err.message}`, "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

function exportDeepSeekUsage() {
  const series = dsDailySeries(dsSnap?.daily);
  if (!series.length) return toast("无数据可导出", "warn");
  downloadText(timestampName("deepseek-usage-daily"), toCsv(series, DS_DAILY_COLUMNS));
}

function wireDeepSeekUsage() {
  $("#ds-refresh")?.addEventListener("click", refreshDeepSeekUsage);
  $("#ds-export")?.addEventListener("click", exportDeepSeekUsage);
  const seg = $("#ds-daily-metric");
  if (seg) {
    syncSeg(seg, dsDailyMetric);
    wireSeg(seg, (val) => {
      dsDailyMetric = val === "tokens" ? "tokens" : "cost";
      if (dsSnap) renderDsDailyChart(dsDailySeries(dsSnap.daily));
    });
  }
  wireDsDailyHover();
}

export { LOG_TARGETS, applyMqRange, bucketize, chartSeries, exportDeepSeekUsage, exportHistory, fmtAge, fmtBytes, histFmtTs, loadDeepSeekUsage, loadHistory, logPrune, mqState, refreshDeepSeekUsage, refreshLogs, renderBars, renderChart, renderDeepSeekUsage, renderHistTable, renderHistoryChart, renderLogs, renderMetricStats, saveChartSeries, saveLogPolicy, smoothPath, windowLabel, wireDeepSeekUsage, wireHist, wireLogs };
