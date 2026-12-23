/* NekoOLMR WebUI · chart-data.js — 图表数据整形（纯函数，可单测）。 */

/** 服务端 series（整窗时间桶）→ 图表 buckets 形状；无 series 返回 null（调用方回退 calls 分桶）。 */
export function seriesToBuckets(series) {
  if (!Array.isArray(series) || !series.length) return null;
  const pts = series.filter((p) => p && p.ts != null);
  if (!pts.length) return null;
  return pts.map((p) => ({
    t: Number(p.ts) || 0,
    n: Number(p.n) || 0,
    err: Number(p.errors) || 0,
    p95: Number(p.p95_ms) || 0,
    tin: Number(p.tokens_in) || 0,
    tout: Number(p.tokens_out) || 0,
  }));
}

/* ---- 计费/汇率换算（纯函数，可单测）。billing = {currency, rate, rates, symbol} ---- */
/** 当前币种相对 USD 的汇率；rate 缺失回退 rates[currency]；再缺失回退 1。 */
export function fxRate(billing) {
  if (!billing) return 1;
  const r = Number(billing.rate);
  if (Number.isFinite(r) && r > 0) return r;
  const cur = billing.currency;
  if (cur && billing.rates && Number.isFinite(Number(billing.rates[cur])) && Number(billing.rates[cur]) > 0) {
    return Number(billing.rates[cur]);
  }
  return 1;
}

/** USD 金额 → 目标币种金额。 */
export function fxAmount(usd, billing) {
  return (Number(usd) || 0) * fxRate(billing);
}

/** 目标币种符号；缺失回退 currency，再缺失回退 "$"。 */
export function fxSymbol(billing) {
  if (billing && billing.symbol) return billing.symbol;
  if (billing && billing.currency) return billing.currency;
  return "$";
}

/** 金额格式化：USD 保留 4 位，其余币种保留 2 位。 */
export function fmtMoney(usd, billing) {
  const v = fxAmount(usd, billing);
  const sym = fxSymbol(billing);
  const dec = sym === "$" ? 4 : 2;
  return `${sym}${v.toFixed(dec)}`;
}

/** 服务端 24h series → 总览 spark 的 48 桶形状；无 series 返回 null。 */
export function sparkFromSeries(series, now, span, BUCKETS) {
  if (!Array.isArray(series) || !series.length) return null;
  const counts = new Array(BUCKETS).fill(0);
  const errs = new Array(BUCKETS).fill(0);
  const ms = Array.from({ length: BUCKETS }, () => []);
  const start = now - span;
  let total = 0;
  for (const p of series) {
    if (!p || p.ts == null) continue;
    const idx = Math.floor(((Number(p.ts) - start) / span) * BUCKETS);
    if (idx < 0 || idx >= BUCKETS) continue;
    const n = Number(p.n) || 0;
    counts[idx] += n;
    errs[idx] += Number(p.errors) || 0;
    if (typeof p.p95_ms === "number" && p.p95_ms > 0) ms[idx].push(p.p95_ms);
    else if (typeof p.avg_ms === "number" && p.avg_ms > 0) ms[idx].push(p.avg_ms);
    total += n;
  }
  const p95 = ms.map((arr) => {
    if (!arr.length) return null;
    const s = arr.slice().sort((a, b) => a - b);
    return s[Math.min(s.length - 1, Math.floor(s.length * 0.95))];
  });
  return { BUCKETS, now, span, counts, errs, p95, total };
}

/* ---- 指标页整页查询状态 + 历史图几何（纯函数，可单测） ---- */
export const MQ_PRESETS = [900, 3600, 21600, 86400, 259200, 604800, 2592000];
export const MQ_DEFAULT = 86400;

/** localStorage 原始值 / 对象 → 查询状态；非法一律回退默认 24h。 */
export function parseMqRange(raw) {
  let v = raw;
  if (typeof raw === "string") {
    try {
      v = JSON.parse(raw);
    } catch (err) {
      v = null;
    }
  }
  if (v && v.mode === "custom") {
    const since = Number(v.since);
    const until = Number(v.until);
    if (Number.isFinite(since) && Number.isFinite(until) && since > 0 && until > since) {
      return { mode: "custom", since, until };
    }
  }
  if (v && v.mode === "preset") {
    const win = Number(v.window);
    if (Number.isFinite(win) && win >= 30) return { mode: "preset", window: win };
  }
  return { mode: "preset", window: MQ_DEFAULT };
}

/** 查询状态 → 区间（秒）。now 可注入便于测试。 */
export function mqRangeSecs(range, now = Math.floor(Date.now() / 1000)) {
  if (range && range.mode === "custom") return { since: range.since, until: range.until };
  const win = Number(range && range.window) || MQ_DEFAULT;
  return { since: now - win, until: now };
}

/** 查询状态 → 主指标接口 query string（preset 走 window；custom 走 since/until）。 */
export function mqMetricsQuery(range, now = Math.floor(Date.now() / 1000)) {
  const { since, until } = mqRangeSecs(range, now);
  if (range && range.mode === "custom") {
    return `window=${Math.max(30, Math.ceil(until - since))}&since=${Math.floor(since)}&until=${Math.floor(until)}`;
  }
  return `window=${Math.max(30, Math.floor(until - since))}`;
}

/** 区间跨度 → 历史查询桶宽：≤1d 60s / ≤7d 3600s / 更大 21600s。 */
export function histBucketFor(span) {
  const s = Number(span) || 0;
  if (s <= 86400) return 60;
  if (s <= 604800) return 3600;
  return 21600;
}

/** 查询状态 → 历史接口 query string（since/until 秒 + 自动桶宽）。 */
export function mqHistoryQuery(range, now = Math.floor(Date.now() / 1000)) {
  const { since, until } = mqRangeSecs(range, now);
  const bucket = histBucketFor(until - since);
  return `since=${Math.floor(since)}&until=${Math.floor(until)}&bucket=${bucket}`;
}

/** 历史点集 → 图例汇总（总调用 / P95 峰值 / 错误总数）。 */
export function histSummary(pts) {
  const list = Array.isArray(pts) ? pts : [];
  let total = 0;
  let errTotal = 0;
  let p95Peak = 0;
  let msSum = 0;
  let msN = 0;
  for (const p of list) {
    if (!p) continue;
    const n = Number(p.n) || 0;
    total += n;
    errTotal += Number(p.errors) || 0;
    const v = Math.max(Number(p.p95_ms) || 0, Number(p.avg_ms) || 0);
    if (v > p95Peak) p95Peak = v;
    if (n && Number.isFinite(Number(p.avg_ms))) {
      msSum += Number(p.avg_ms) * n;
      msN += n;
    }
  }
  return { total, errTotal, p95Peak: Math.round(p95Peak), avg: msN ? Math.round(msSum / msN) : 0 };
}

/** 历史图几何：像素坐标映射（X / YMs / YN）+ 索引定位，宽 ≥320。 */
export function histGeometry(pts, width, height) {
  const list = Array.isArray(pts) ? pts : [];
  const W = Math.max(320, Math.round(Number(width) || 720));
  const H = Math.max(120, Math.round(Number(height) || 170));
  const padL = 44;
  const padR = 14;
  const padT = 14;
  const padB = 24;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const x0 = list.length ? Number(list[0].ts) || 0 : 0;
  const x1 = list.length ? Number(list[list.length - 1].ts) || x0 + 1 : x0 + 1;
  const maxMs = Math.max(60, ...list.map((p) => Math.max(Number(p.avg_ms) || 0, Number(p.p95_ms) || 0)));
  const maxN = Math.max(1, ...list.map((p) => Number(p.n) || 0));
  const baseY = H - padB;
  const X = (ts) => padL + ((Number(ts) - x0) / Math.max(1, x1 - x0)) * plotW;
  const YMs = (v) => padT + (1 - (Number(v) || 0) / maxMs) * plotH;
  const YN = (v) => padT + (1 - (Number(v) || 0) / maxN) * plotH;
  const indexAt = (px) => {
    if (!list.length) return 0;
    return Math.max(0, Math.min(list.length - 1, Math.round(((px - padL) / Math.max(1, plotW)) * (list.length - 1))));
  };
  return { W, H, padL, padR, padT, padB, plotW, plotH, baseY, x0, x1, maxMs, maxN, X, YMs, YN, indexAt };
}
