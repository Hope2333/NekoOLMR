/* NekoOLMR WebUI · pages/metrics.js — app.js 按 section 拆分；裸名互调，ES module 循环绑定安全。 */
import { $, $$, emptyRow, esc, fmtAge, fmtBytesBin as fmtBytes, fmtCtx, fmtInt, jsonFetch, metricsWindow, modelDisplayName, positionSegHl, reduceMotion, refreshMetrics, state, statTile, syncSeg, tipLeftFor, toast, wireSeg } from "../core.js";
import { smoothPath } from "../../ui.js";
import { budgetState, byCurrencyRows, fmtMoney, fmtMoneyIn, histGeometry, histSummary, mqHistoryQuery, mqRangeSecs, parseMqRange, parseUsageRange, seriesToBuckets, symbolForCurrency, usageAnalysisQuery, usageDaily, usageDailyColumns, usageDailyMax, usageMetricsQuery, usageRangeLabel, usageRangeSpec, usageRows, usageTotals, USAGE_PRESETS } from "../chart-data.js";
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
    body.innerHTML = emptyRow(7, "该时段无数据");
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
      const wr = wrap ? wrap.getBoundingClientRect() : rect;
      const anchor = (x / d.g.W) * rect.width + (rect.left - wr.left);
      tip.style.left = `${tipLeftFor(tip, anchor, wr.width)}px`;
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
      const wr = wrap ? wrap.getBoundingClientRect() : rect;
      const anchor = (x / d.width) * rect.width + (rect.left - wr.left);
      tip.style.left = `${tipLeftFor(tip, anchor, wr.width)}px`;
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
  scheduleUsageFollow();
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
  // 日历 + 时间范围选择器（自定义区间）；重挂前先销毁旧实例（审计 R13 P2-12）
  window.__mqPicker?.destroy?.();
  const picker = mountRangePicker(document, {
    onChange: (since, until) => {
      const r = { mode: "custom", since, until };
      localStorage.setItem("olmr.mqRange", JSON.stringify(r));
      if (preset) preset.value = "custom";
      if (hint) hint.textContent = mqLabel(r);
      refreshMetrics();
      loadHistory();
      scheduleUsageFollow();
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

let _historySeq = 0;
async function loadHistory() {
  const seq = ++_historySeq;
  const hintEl = $("#hist-hint");
  const range = mqState();
  const qs = mqHistoryQuery(range);
  try {
    let d = await jsonFetch(`/api/ui/metrics/history?${qs}`);
    if (seq !== _historySeq) return; // 慢响应后到，丢弃避免覆盖新选区间（审计 R13 P2-11）
    if (!d.n) {
      d = await jsonFetch(`/api/ui/metrics/history?${qs}&kind=raw`).catch(() => d);
      if (seq !== _historySeq) return;
    }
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
    if (seq !== _historySeq) return; // 陈旧请求的失败不弹错、不覆盖新结果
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

/* ---- 平台用量卡（#usage）：本项目自有记账，非 provider 官方账单 ----
 * 数据源：/api/ui/metrics（summary/series/cache/cost/billing）+ /api/ui/analysis
 * （dim=model / dim=account / dim=time）+ /api/ui/billing（币种回退）。 */
const USAGE_LS_KEY = "olmr.usageRange";
let usageRangeState = parseUsageRange(localStorage.getItem(USAGE_LS_KEY) || null); // {mode:"follow"|"preset"|"custom"}
let usageMetric = "cost"; // cost | tokens | count
let usageData = null; // { metrics, model, account, daily, billing, rangeLabel }
let usagePicker = null; // 用量日历实例（mountRangePicker 第二实例）
let usageFollowTimer = null; // 跟随全局时的防抖

function mqRaw() {
  return localStorage.getItem("olmr.mqRange") || "null";
}

function saveUsageRange(range) {
  usageRangeState = parseUsageRange(range);
  try {
    localStorage.setItem(USAGE_LS_KEY, JSON.stringify(usageRangeState));
  } catch (err) { /* 忽略写入失败 */ }
}

/* 跟随全局模式下，全局区间变化后防抖重拉用量（避免并发多次）。 */
function scheduleUsageFollow() {
  if (usageRangeState.mode !== "follow") return;
  if (usageFollowTimer) clearTimeout(usageFollowTimer);
  usageFollowTimer = setTimeout(() => {
    usageFollowTimer = null;
    syncUsagePickerFromState();
    loadUsage();
  }, 120);
}

function usageTip(d, billing) {
  return `${d.label} · ${fmtInt(d.n)} 次 · 入 ${fmtInt(d.tokens_in)} · 出 ${fmtInt(d.tokens_out)} · 缓存命中 ${fmtInt(d.tokens_cached)} · 合计 ${fmtInt(d.tokens_total)} · 费用 ${fmtMoney(d.cost, billing)}`;
}

function renderUsageDaily() {
  const svg = $("#usage-daily");
  if (!svg) return;
  const daily = usageData?.daily || [];
  const billing = usageData?.billing;
  const width = Math.max(320, Math.round(svg.clientWidth || 720));
  const height = Math.round(svg.getBoundingClientRect().height || 150);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  if (!daily.length) {
    svg.innerHTML = "";
    svg._usg = null;
    return;
  }
  const padL = 46;
  const padR = 12;
  const padT = 12;
  const padB = 22;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;
  const baseY = height - padB;
  const rate = Number(billing?.rate) || 1;
  const max = usageDailyMax(daily, usageMetric, rate) || 1;
  const stepX = plotW / Math.max(1, daily.length);
  const barW = Math.max(2, Math.min(22, stepX * 0.66));
  const val = (d) => (usageMetric === "tokens" ? d.tokens_total : usageMetric === "count" ? d.n : d.cost * rate);
  const y = (v) => padT + (1 - v / max) * plotH;
  const bars = daily.map((d, i) => {
    const top = y(val(d));
    const h = Math.max(0, baseY - top);
    const cx = padL + i * stepX + stepX / 2;
    return `<rect class="usg-bar" x="${(cx - barW / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="1.5" fill="var(--prism-violet)" opacity="0.6" data-i="${i}"><title>${esc(usageTip(d, billing))}</title></rect>`;
  }).join("");
  const axis = [0, 0.5, 1].map((f) => {
    const v = max * f;
    const label = usageMetric === "cost" ? fmtMoney(v / rate, billing) : fmtInt(Math.round(v));
    return `<text x="${padL - 6}" y="${(baseY - f * plotH + 3).toFixed(1)}" fill="var(--on-surface-variant)" font-size="9" text-anchor="end" font-family="var(--font-mono)">${esc(label)}</text>`;
  }).join("");
  const first = daily[0];
  const last = daily[daily.length - 1];
  svg.innerHTML = `
    <line x1="${padL}" x2="${width - padR}" y1="${baseY}" y2="${baseY}" stroke="var(--outline-variant)" stroke-width="0.5"/>
    ${bars}
    ${axis}
    <text x="${padL}" y="${height - 6}" fill="var(--on-surface-variant)" font-size="9" font-family="var(--font-mono)">${esc(first.label)}</text>
    <text x="${width - padR}" y="${height - 6}" text-anchor="end" fill="var(--on-surface-variant)" font-size="9" font-family="var(--font-mono)">${esc(last.label)}</text>
    <rect class="usg-hit" x="${padL}" y="0" width="${plotW}" height="${height}" fill="transparent"/>`;
  svg._usg = { daily, width, height, padL, plotW, stepX, billing };
}

function wireUsageDailyHover() {
  const svg = $("#usage-daily");
  if (!svg || svg._usgWired) return;
  svg._usgWired = "1";
  const tip = $("#usage-daily-tip");
  const hide = () => tip?.classList.remove("on");
  svg.addEventListener("pointermove", (ev) => {
    const d = svg._usg;
    if (!d || !tip) return;
    const rect = svg.getBoundingClientRect();
    if (!rect.width) return;
    const px = ((ev.clientX - rect.left) / rect.width) * d.width;
    let i = Math.floor((px - d.padL) / Math.max(1, d.stepX));
    i = Math.max(0, Math.min(d.daily.length - 1, i));
    const day = d.daily[i];
    if (!day) return;
    tip.innerHTML = esc(usageTip(day, d.billing));
    const cx = d.padL + i * d.stepX + d.stepX / 2;
    const wrap = svg.closest(".hist-wrap");
    const wr = wrap ? wrap.getBoundingClientRect() : rect;
    const anchor = (cx / d.width) * rect.width + (rect.left - wr.left);
    tip.style.left = `${tipLeftFor(tip, anchor, wr.width)}px`;
    tip.classList.add("on");
  });
  svg.addEventListener("pointerleave", hide);
}

function usageEmpty(msg) {
  const stats = $("#usage-stats");
  if (stats) stats.innerHTML = `<div class="usg-empty">${esc(msg)}<span class="hint">无法读取本网关用量记账接口</span></div>`;
  for (const [id, cols] of [["#usage-model-body", 5], ["#usage-account-body", 4]]) {
    const body = $(id);
    if (body) body.innerHTML = emptyRow(cols, "该时段无数据");
  }
  const svg = $("#usage-daily");
  if (svg) { svg.innerHTML = ""; svg._usg = null; }
}

/* 行费用 title：单币种显示原生金额，混合币种显示「混合币种」。 */
function usageCostTitle(r) {
  if (r.costCurrency === "") return "混合币种";
  if (r.costCurrency && r.costActualNative != null) {
    const theo = r.costTheoreticalNative != null ? ` (theoretical ${fmtMoneyIn(r.costTheoreticalNative, r.costCurrency)})` : "";
    return `原生 ${fmtMoneyIn(r.costActualNative, r.costCurrency)}${theo}`;
  }
  return "";
}

/* #usage-settlement 结算条：周期/已用 + 月度预算进度 + 按定价币种原生金额。 */
function renderUsageSettlement(settlement) {
  const host = $("#usage-settlement");
  if (!host) return;
  if (!settlement || !settlement.spend) {
    host.innerHTML = "";
    return;
  }
  const spend = settlement.spend || {};
  const budget = settlement.budget || {};
  const cost = settlement.cost || {};
  const cur = spend.currency || (settlement.billing && settlement.billing.currency) || "USD";
  const usedDisplay = budget.used_display != null ? budget.used_display : spend.display;
  const bs = budgetState(usedDisplay, budget.limit);
  const badges = [];
  if (bs.over) badges.push(`<span class="pill err">超支</span>`);
  else if (bs.warn) badges.push(`<span class="pill warn">接近预算</span>`);

  const usedStr = fmtMoneyIn(spend.display != null ? spend.display : spend.usd, cur);
  const left = `<div class="usg-settle-left">
      <span class="usg-settle-period">${esc(settlement.period?.label || "")}</span>
      <span class="usg-settle-used">已用 ${esc(usedStr)}</span>
      ${badges.join("")}
    </div>`;

  let mid;
  if (bs.enabled) {
    const limStr = fmtMoneyIn(budget.limit, cur);
    const pctStr = bs.pct == null ? "" : `${bs.pct}%`;
    const cls = bs.over ? "over" : bs.warn ? "warn" : "";
    const w = Math.max(0, Math.min(100, Number(bs.pct) || 0));
    mid = `<div class="usg-settle-mid">
        <div class="usg-settle-budget-line"><span>预算 ${esc(limStr)}</span><span class="mono">${esc(pctStr)}</span></div>
        <div class="usg-settle-track"><i class="usg-settle-fill ${cls}" style="width:${w}%"></i></div>
        <div class="usg-settle-text">本月已用 ${esc(fmtMoneyIn(usedDisplay, cur))} / ${esc(limStr)}（${esc(pctStr || "0%")}）</div>
      </div>`;
  } else {
    mid = `<div class="usg-settle-mid"><div class="usg-settle-text">未设置月度预算（前往设置 → 计费与汇率）</div></div>`;
  }

  const rows = byCurrencyRows(cost.by_currency);
  const right = rows.length
    ? `<div class="usg-settle-right">${rows.map((r) =>
        `<span class="usg-settle-cur"><b>${esc(r.currency)}</b> ${esc(fmtMoneyIn(r.actual_native, r.currency))}（${fmtInt(r.calls)} 次）</span>`
      ).join("")}</div>`
    : `<div class="usg-settle-right"><span class="usg-settle-cur">暂无定价数据</span></div>`;

  host.innerHTML = left + mid + right;
}

function renderUsage(data) {
  const status = $("#usage-status");
  if (!data?.metrics) {
    usageData = null;
    usageEmpty("用量暂不可用");
    return;
  }
  usageData = data;
  const t = usageTotals(data.metrics);
  const billing = data.billing;
  const rangeLabel = data.rangeLabel || "";
  const tiles = [
    { label: "调用次数", value: fmtInt(t.calls), unit: "次", foot: `错误 ${fmtInt(t.errors)} · ${rangeLabel}` },
    { label: "Tokens（复合）", value: fmtInt(t.tokensTotal), unit: "", foot: `入 ${fmtInt(t.tokensIn)}（缓存命中 ${fmtInt(t.tokensCached)}）· 出 ${fmtInt(t.tokensOut)}（推理 ${fmtInt(t.tokensReasoning)}）` },
    { label: "费用", value: fmtMoney(t.costActualUsd, billing), unit: "", foot: `理论 ${fmtMoney(t.costTheoreticalUsd, billing)} · 省 ${fmtMoney(t.costSavedUsd, billing)}` },
    { label: "缓存命中率", value: `${(t.hitRatio * 100).toFixed(1)}%`, unit: "", foot: `${fmtInt(t.promptTokens)} prompt tokens` },
  ];
  const stats = $("#usage-stats");
  if (stats) stats.innerHTML = tiles.map(statTile).join("");
  renderUsageSettlement(data.settlement);

  const modelBody = $("#usage-model-body");
  if (modelBody) {
    modelBody.innerHTML = data.model.length
      ? data.model.map((r) => {
          const title = usageCostTitle(r);
          const disp = modelDisplayName(r.key);
          return `<tr>
          <td class="mono" title="${esc(r.key)}">${esc(disp)}</td>
          <td class="mono">${fmtInt(r.n)}</td>
          <td class="mono">${fmtInt(r.tokensTotal)}</td>
          <td class="mono">${fmtInt(r.tokensCached)}</td>
          <td class="mono"${title ? ` title="${esc(title)}"` : ""}>${fmtMoney(r.costUsd, billing)}</td>
        </tr>`;
        }).join("")
      : emptyRow(5, "该时段无调用");
  }
  const accountBody = $("#usage-account-body");
  if (accountBody) {
    accountBody.innerHTML = data.account.length
      ? data.account.map((r) => `<tr>
          <td>${esc(r.key)}</td>
          <td class="mono">${fmtInt(r.n)}</td>
          <td class="mono">${fmtInt(r.tokensTotal)}</td>
          <td class="mono">${fmtMoney(r.costUsd, billing)}</td>
        </tr>`).join("")
      : emptyRow(4, "该时段无调用");
  }
  const hint = $("#usage-daily-hint");
  if (hint) hint.textContent = `按本地日期聚合 · ${rangeLabel}`;
  requestAnimationFrame(() => positionSegHl($("#usage-range")));
  renderUsageDaily();
  if (status) status.textContent = `${fmtInt(t.calls)} 条记录 · ${rangeLabel}`;
}

let _usageSeq = 0;
async function loadUsage() {
  if (!$("#usage-stats")) return;
  const seq = ++_usageSeq;
  const status = $("#usage-status");
  if (status) status.textContent = "读取中…";
  const now = Math.floor(Date.now() / 1000);
  const uRange = usageRangeState;
  const mq = mqRaw();
  const qMetrics = usageMetricsQuery(uRange, mq, now);
  const qModel = usageAnalysisQuery("model", uRange, mq, now);
  const qAccount = usageAnalysisQuery("account", uRange, mq, now);
  const qTime = usageAnalysisQuery("time", uRange, mq, now);
  const rangeLabel = usageRangeLabel(uRange, mq, now);
  try {
    const [metrics, model, account, timeRows, billing, settlement] = await Promise.all([
      jsonFetch(`/api/ui/metrics?${qMetrics}`),
      jsonFetch(`/api/ui/analysis?${qModel}`),
      jsonFetch(`/api/ui/analysis?${qAccount}`),
      jsonFetch(`/api/ui/analysis?${qTime}`),
      jsonFetch("/api/ui/billing").catch(() => null),
      jsonFetch("/api/ui/settlement").catch(() => null),
    ]);
    if (seq !== _usageSeq) return; // 慢响应后到，丢弃避免覆盖新选区间（审计 R13 P2-11）
    const bill = metrics?.billing || billing || { currency: "USD", rate: 1, symbol: "$" };
    renderUsage({
      metrics,
      model: usageRows(model?.rows),
      account: usageRows(account?.rows),
      daily: usageDaily(metrics?.series, timeRows?.rows),
      billing: bill,
      settlement,
      rangeLabel,
    });
  } catch (err) {
    if (seq !== _usageSeq) return;
    usageEmpty("用量暂不可用");
    if (status) status.textContent = `读取失败：${err.message}`;
  }
}

/* 导出文件名用的区间标识：custom → c<since>-<until>；preset → w<window>。 */
function usageRangeTag() {
  const now = Math.floor(Date.now() / 1000);
  const spec = usageRangeSpec(usageRangeState, mqRaw(), now);
  return spec.kind === "custom"
    ? `c${Math.floor(spec.since)}-${Math.floor(spec.until)}`
    : `w${Math.floor(spec.window)}`;
}

function exportUsage() {
  const daily = usageData?.daily || [];
  if (!daily.length) return toast("无数据可导出", "warn");
  downloadText(timestampName(`usage-daily-${usageRangeTag()}`), toCsv(daily, usageDailyColumns(usageData.billing)));
}

/* 把当前用量区间同步到日历实例：custom 预填日期/时刻，按钮文字用区间标签。 */
function syncUsagePickerFromState() {
  if (!usagePicker) return;
  const now = Math.floor(Date.now() / 1000);
  const mq = mqRaw();
  const spec = usageRangeSpec(usageRangeState, mq, now);
  if (spec.kind === "custom") usagePicker.setRange({ mode: "custom", since: spec.since, until: spec.until });
  usagePicker.setLabel(usageRangeLabel(usageRangeState, mq, now));
}

function wireUsage() {
  const range = $("#usage-range");
  usageRangeState = parseUsageRange(localStorage.getItem(USAGE_LS_KEY) || null);
  if (range) {
    const segVal = usageRangeState.mode === "custom" ? "custom" : usageRangeState.mode === "follow" ? "follow" : String(usageRangeState.window);
    syncSeg(range, segVal);
    wireSeg(range, (val) => {
      if (val === "custom") {
        // 不立即改状态：预填当前区间后打开日历，由确认回调落库
        syncUsagePickerFromState();
        usagePicker?.open();
        return;
      }
      if (val === "follow") {
        saveUsageRange({ mode: "follow" });
      } else {
        const win = Number(val);
        if (!USAGE_PRESETS.includes(win)) return;
        saveUsageRange({ mode: "preset", window: win });
      }
      syncUsagePickerFromState();
      loadUsage();
    });
  }
  const metric = $("#usage-daily-metric");
  if (metric) {
    syncSeg(metric, usageMetric);
    wireSeg(metric, (val) => {
      usageMetric = val === "tokens" || val === "count" ? val : "cost";
      renderUsageDaily();
    });
  }
  // 日历第二实例（自定义区间）；按钮 #usage-range-btn 点击由 picker 自身开关弹层
  usagePicker?.destroy?.(); // 重挂前销毁旧实例，避免 document 监听器累积（审计 R13 P2-12）
  usagePicker = mountRangePicker(document, {
    btn: "#usage-range-btn",
    pop: "#usage-cal",
    idPrefix: "usage-",
    onChange: (since, until) => {
      saveUsageRange({ mode: "custom", since, until });
      syncSeg(range, "custom");
      syncUsagePickerFromState();
      loadUsage();
    },
  });
  syncUsagePickerFromState();
  $("#usage-refresh")?.addEventListener("click", loadUsage);
  $("#usage-export")?.addEventListener("click", exportUsage);
  wireUsageDailyHover();
}

export { LOG_TARGETS, applyMqRange, bucketize, chartSeries, exportHistory, exportUsage, fmtAge, fmtBytes, histFmtTs, loadHistory, loadUsage, logPrune, mqState, refreshLogs, renderBars, renderChart, renderHistTable, renderHistoryChart, renderLogs, renderMetricStats, renderUsage, saveChartSeries, saveLogPolicy, smoothPath, windowLabel, wireHist, wireLogs, wireUsage };

