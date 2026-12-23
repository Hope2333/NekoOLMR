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
  }));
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
