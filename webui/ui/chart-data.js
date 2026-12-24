/* NekoOLMR WebUI · chart-data.js — 图表数据整形（纯函数，可单测）。 */
import { fmtRangeLabel } from "./calendar-picker.js";

/** 服务端 series（整窗时间桶）→ 图表 buckets 形状；无 series 返回 null（调用方回退 calls 分桶）。 */
export function seriesToBuckets(series) {
  if (!Array.isArray(series) || !series.length) return null;
  const pts = series.filter((p) => p && p.ts != null);
  if (!pts.length) return null;
  return pts.map((p) => {
    const tin = Number(p.tokens_in) || 0;
    const tout = Number(p.tokens_out) || 0;
    return {
      t: Number(p.ts) || 0,
      n: Number(p.n) || 0,
      err: Number(p.errors) || 0,
      p95: Number(p.p95_ms) || 0,
      tin,
      tout,
      // 复合 Tokens：后端 tokens_total 优先，未上线时回退 in+out
      ttotal: Number(p.tokens_total) || tin + tout,
      tcached: Number(p.tokens_cached) || 0,
      tcacheWrite: Number(p.tokens_cache_write) || 0,
      treasoning: Number(p.tokens_reasoning) || 0,
    };
  });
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

/* ---- 币种符号 / 金额格式（纯函数，可单测）---- */
const CURRENCY_SYMBOLS = {
  USD: "US$", CNY: "¥", EUR: "€", JPY: "JP¥", HKD: "HK$", GBP: "£",
};

/** 币种代码 → 展示符号；未知回退 "$"。 */
export function symbolForCurrency(cur) {
  const k = String(cur == null ? "" : cur).toUpperCase();
  return CURRENCY_SYMBOLS[k] || "$";
}

/** 自适应精度：0 → 2 位；|v|<0.01 → 4 位；否则 2 位；均带千分位。 */
function fmtWithSymbol(v, sym) {
  const n = Number(v) || 0;
  const dec = n === 0 ? 2 : (Math.abs(n) < 0.01 ? 4 : 2);
  return `${sym}${n.toLocaleString("en-US", {
    minimumFractionDigits: dec,
    maximumFractionDigits: dec,
  })}`;
}

/** USD 金额 → 结算币种并格式化（自适应精度）。 */
export function fmtMoney(usd, billing) {
  return fmtWithSymbol(fxAmount(usd, billing), fxSymbol(billing));
}

/** 已经是某币种的原生金额（不再换算）→ 格式化，符号按币种代码取。 */
export function fmtMoneyIn(v, cur) {
  return fmtWithSymbol(v, symbolForCurrency(cur));
}

/** 预算状态：enabled=limit>0；pct=used/limit*100 四舍五入 2 位；over/warn 带 1e-4 容差。 */
export function budgetState(used, limit) {
  const u = Number(used) || 0;
  const lim = Number(limit) || 0;
  const enabled = lim > 0;
  if (!enabled) return { pct: null, over: false, warn: false, enabled: false };
  const pct = Math.round((u / lim) * 100 * 100) / 100;
  return {
    pct,
    over: u >= lim - 1e-4,
    warn: u >= lim * 0.8 - 1e-4,
    enabled: true,
  };
}

/** cost.by_currency 对象 → 排序后的数组（按 actual_usd 降序）。 */
export function byCurrencyRows(byCurrency) {
  if (!byCurrency || typeof byCurrency !== "object") return [];
  return Object.entries(byCurrency)
    .map(([currency, v]) => ({
      currency,
      calls: usageNum(v && v.calls),
      actual_native: usageNum(v && v.actual_native),
      theoretical_native: usageNum(v && v.theoretical_native),
      actual_usd: usageNum(v && v.actual_usd),
    }))
    .sort((a, b) => b.actual_usd - a.actual_usd || b.actual_native - a.actual_native);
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

/* ---- 平台用量卡查询范围：跟随全局 / 自定义（纯函数，可单测）---- */
export const USAGE_PRESETS = [86400, 259200, 604800];
export const USAGE_DEFAULT = { mode: "follow" };

/** localStorage 原始值 → 用量查询状态。兼容旧纯数字/数字字符串；非法一律回退 follow。 */
export function parseUsageRange(raw) {
  let v = raw;
  if (typeof raw === "string") {
    try {
      v = JSON.parse(raw);
    } catch (err) {
      v = null;
    }
  }
  // 旧值：纯数字（如 "259200"）或裸数字 → preset
  if (typeof v === "number" || (typeof v === "string" && v.trim() !== "")) {
    const win = Number(v);
    if (Number.isFinite(win) && win > 0) return { mode: "preset", window: win };
  }
  if (v && v.mode === "follow") return { mode: "follow" };
  if (v && v.mode === "preset") {
    const win = Number(v.window);
    if (Number.isFinite(win) && win > 0) return { mode: "preset", window: win };
  }
  if (v && v.mode === "custom") {
    const since = Number(v.since);
    const until = Number(v.until);
    if (Number.isFinite(since) && Number.isFinite(until) && since > 0 && until > since) {
      return { mode: "custom", since, until };
    }
  }
  return { mode: "follow" };
}

/** 用量查询状态 + 全局主图区间 → 归一化区间描述（custom / preset）。 */
export function usageRangeSpec(uRange, mqRange, now = Math.floor(Date.now() / 1000)) {
  const u = parseUsageRange(uRange);
  if (u.mode === "custom") return { kind: "custom", since: u.since, until: u.until };
  if (u.mode === "preset") return { kind: "preset", window: u.window };
  // follow：取全局主图区间
  const mq = parseMqRange(mqRange);
  const { since, until } = mqRangeSecs(mq, now);
  if (mq.mode === "custom") return { kind: "custom", since, until };
  return { kind: "preset", window: Math.max(30, Math.floor(until - since)) };
}

const usageSpan = (spec) => Math.max(60, Math.floor(spec.until) - Math.floor(spec.since));

/** 用量主接口（/api/ui/metrics）query：custom 带 window/since/until，均带 bucket=3600。 */
export function usageMetricsQuery(uRange, mqRange, now = Math.floor(Date.now() / 1000)) {
  const spec = usageRangeSpec(uRange, mqRange, now);
  if (spec.kind === "custom") {
    const since = Math.floor(spec.since);
    const until = Math.floor(spec.until);
    return `window=${usageSpan(spec)}&since=${since}&until=${until}&bucket=3600`;
  }
  return `window=${Math.max(30, Math.floor(spec.window))}&bucket=3600`;
}

/** 用量分析接口（/api/ui/analysis）query：dim + custom 的 window/since/until 或 preset 的 window。 */
export function usageAnalysisQuery(dim, uRange, mqRange, now = Math.floor(Date.now() / 1000)) {
  const spec = usageRangeSpec(uRange, mqRange, now);
  const d = encodeURIComponent(String(dim));
  if (spec.kind === "custom") {
    const since = Math.floor(spec.since);
    const until = Math.floor(spec.until);
    return `dim=${d}&window=${usageSpan(spec)}&since=${since}&until=${until}`;
  }
  return `dim=${d}&window=${Math.max(30, Math.floor(spec.window))}`;
}

const GLOBAL_PRESET_LABELS = { 900: "15 分钟", 3600: "1 小时", 21600: "6 小时", 86400: "24 小时", 259200: "3 日", 604800: "7 日", 2592000: "30 日" };
const USAGE_PRESET_LABELS = { 86400: "24 小时", 259200: "3 日", 604800: "7 日" };

function windowLabelCN(win) {
  const w = Number(win) || 0;
  if (w >= 86400) return `${Math.round(w / 86400)} 日`;
  if (w >= 3600) return `${Math.round(w / 3600)} 小时`;
  return `${Math.max(1, Math.round(w / 60))} 分钟`;
}

/** 用量查询状态 + 全局区间 → 人话标签。 */
export function usageRangeLabel(uRange, mqRange, now = Math.floor(Date.now() / 1000)) {
  const u = parseUsageRange(uRange);
  if (u.mode === "custom") return `自定义 ${fmtRangeLabel(u.since, u.until)}`;
  if (u.mode === "preset") return USAGE_PRESET_LABELS[u.window] || windowLabelCN(u.window);
  const mq = parseMqRange(mqRange);
  if (mq.mode === "custom") return `跟随全局 · ${fmtRangeLabel(mq.since, mq.until)}`;
  return `跟随全局 · ${GLOBAL_PRESET_LABELS[mq.window] || windowLabelCN(mq.window)}`;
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

/* ---- 平台用量卡（#usage）纯函数 ----
 * 数据源全部是本网关自有记账：
 *   /api/ui/metrics?window=W&bucket=3600 → summary/tokens/cache/cost + series
 *   /api/ui/analysis?dim=time&window=W   → 逐小时 rows（cost_actual 等，本地时间 key "MM-DD HH:MM"）
 * 缺失字段一律按 0 防御取值；币种换算由调用方传 billing（fxAmount/fxSymbol）。 */

const usageNum = (v) => {
  const n = Number(v);
  return Number.isFinite(n) ? n : 0;
};

/** epoch 秒 → 本地日期 {mmdd, full}（"12-24" / "2026-12-24"）。 */
export function usageDayOf(ts) {
  const d = new Date(usageNum(ts) * 1000);
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return { mmdd: `${mm}-${dd}`, full: `${d.getFullYear()}-${mm}-${dd}` };
}

/** 指标 summary → 顶部磁贴数值（tokens_total 缺省回退 in+out）。 */
export function usageTotals(metrics) {
  const s = metrics?.summary || {};
  const tin = usageNum(s.tokens_in ?? s.tokens_prompt);
  const tout = usageNum(s.tokens_out);
  const cached = usageNum(s.tokens_cached);
  const cache = metrics?.cache || {};
  const cost = metrics?.cost || {};
  return {
    calls: usageNum(s.total),
    errors: usageNum(s.errors),
    tokensIn: tin,
    tokensOut: tout,
    tokensCached: cached,
    tokensReasoning: usageNum(s.tokens_reasoning),
    tokensTotal: usageNum(s.tokens_total) || tin + tout,
    hitRatio: usageNum(cache.hit_ratio),
    promptTokens: usageNum(cache.prompt_tokens ?? tin),
    costActualUsd: usageNum(cost.actual_usd),
    costTheoreticalUsd: usageNum(cost.theoretical_usd),
    costSavedUsd: usageNum(cost.saved_usd),
  };
}

/**
 * 每日序列：series（bucket=3600）按本地日期归并 n/tokens；analysis dim=time rows
 * 按本地日期归并 cost_actual。返回按时间升序的 [{label,full,n,tokens_in,tokens_out,
 * tokens_total,tokens_cached,cost}]；无任何调用/费用的日子剔除。
 */
export function usageDaily(series, timeRows = []) {
  const map = new Map();
  const ensure = (day) => {
    let e = map.get(day.mmdd);
    if (!e) {
      e = { label: day.mmdd, full: day.full, n: 0, tokens_in: 0, tokens_out: 0, tokens_total: 0, tokens_cached: 0, cost: 0 };
      map.set(day.mmdd, e);
    }
    return e;
  };
  for (const p of Array.isArray(series) ? series : []) {
    const n = usageNum(p?.n);
    const tin = usageNum(p?.tokens_in);
    const tout = usageNum(p?.tokens_out);
    const cached = usageNum(p?.tokens_cached);
    const total = usageNum(p?.tokens_total) || tin + tout;
    if (!n && !total && !cached) continue;
    const e = ensure(usageDayOf(p?.ts));
    e.n += n;
    e.tokens_in += tin;
    e.tokens_out += tout;
    e.tokens_total += total;
    e.tokens_cached += cached;
  }
  for (const r of Array.isArray(timeRows) ? timeRows : []) {
    const cost = usageNum(r?.cost_actual);
    const mmdd = String(r?.key || "").slice(0, 5);
    if (!/^\d{2}-\d{2}$/.test(mmdd)) continue;
    const e = map.get(mmdd);
    if (e) e.cost += cost;
    else if (cost) {
      const [mm, dd] = mmdd.split("-");
      map.set(mmdd, { label: mmdd, full: `${new Date().getFullYear()}-${mm}-${dd}`, n: 0, tokens_in: 0, tokens_out: 0, tokens_total: 0, tokens_cached: 0, cost });
    }
  }
  return [...map.values()].sort((a, b) => (a.full < b.full ? -1 : a.full > b.full ? 1 : 0));
}

/** 每日柱图最大标度：cost（billing 换算后）/ tokens / count。空 → 0。 */
export function usageDailyMax(daily, metric = "cost", rate = 1) {
  const list = Array.isArray(daily) ? daily : [];
  const val = (d) => (metric === "tokens" ? usageNum(d.tokens_total) : metric === "count" ? usageNum(d.n) : usageNum(d.cost) * (usageNum(rate) || 1));
  return list.length ? Math.max(...list.map(val)) : 0;
}

/** analysis rows（dim=model / dim=account）→ 表格行（Tokens 合计缺省回退 in+out，按 n 降序）。 */
export function usageRows(rows) {
  return (Array.isArray(rows) ? rows : [])
    .map((r) => {
      const tin = usageNum(r?.tokens_in);
      const tout = usageNum(r?.tokens_out);
      return {
        key: String(r?.key ?? "—"),
        n: usageNum(r?.n),
        tokensTotal: usageNum(r?.tokens_total) || tin + tout,
        tokensCached: usageNum(r?.tokens_cached),
        costUsd: usageNum(r?.cost_actual),
        costCurrency: r?.cost_currency == null ? "" : String(r.cost_currency),
        costActualNative: r?.cost_actual_native == null ? null : usageNum(r.cost_actual_native),
        costTheoreticalNative: r?.cost_theoretical_native == null ? null : usageNum(r.cost_theoretical_native),
      };
    })
    .sort((a, b) => b.n - a.n || b.tokensTotal - a.tokensTotal || (a.key < b.key ? -1 : 1));
}

/** 每日用量 CSV 列（费用按 billing 换算后输出 4 位小数）。 */
export function usageDailyColumns(billing) {
  const { fxAmount } = { fxAmount: (usd) => usageNum(usd) * (usageNum(billing?.rate) || 1) };
  return [
    { key: "label", label: "日期" },
    { key: "n", label: "次数" },
    { key: "tokens_in", label: "tokens_in" },
    { key: "tokens_out", label: "tokens_out" },
    { key: "tokens_total", label: "tokens_total" },
    { key: (r) => fxAmount(r?.cost).toFixed(4), label: "费用" },
  ];
}


/* ---- 成本参考库匹配置信度 → 中文标签（纯函数，可单测）---- */
const COST_MATCH_LABELS = { exact: "精确", prefix: "前缀", contains: "包含", similar: "相似" };

/** 参考价匹配类型 → 中文徽标文案；未知类型原样回退（空 → 「相似」）。 */
export function costMatchLabel(match) {
  const k = String(match == null ? "" : match).trim().toLowerCase();
  if (k in COST_MATCH_LABELS) return COST_MATCH_LABELS[k];
  return k ? String(match) : "相似";
}
