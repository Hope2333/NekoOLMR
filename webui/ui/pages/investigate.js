/* NekoOLMR WebUI · pages/investigate.js — 调查：表单 / 折线 / A-B 对比 / 明细。 */
import { $, esc, fmtInt, jsonFetch, syncSeg, toast, wireSeg } from "../core.js";
import { smoothPath } from "../../ui.js";

const S = { kind: "rollup", cmp: false };

const pad2 = (n) => String(n).padStart(2, "0");
const toLocal = (ts) => {
  const d = new Date(ts * 1000);
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
};
const fromLocal = (s) => (s ? Math.floor(new Date(s).getTime() / 1000) : 0);
const fmtTs = (ts) => {
  const d = new Date(ts * 1000);
  return `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
};
const ms = (v) => (Number(v) >= 1000 ? `${(Number(v) / 1000).toFixed(1)}s` : `${Math.round(Number(v) || 0)}ms`);

function presetRange(hours) {
  const now = Math.floor(Date.now() / 1000);
  const a = now - hours * 3600;
  $("#inv-a-from").value = toLocal(a);
  $("#inv-a-to").value = toLocal(now);
  if (S.cmp) {
    $("#inv-b-from").value = toLocal(a - hours * 3600);
    $("#inv-b-to").value = toLocal(a);
  }
  return [a, now];
}

async function fetchSeries(since, until, bucket) {
  const q = new URLSearchParams({ kind: S.kind, since: String(since), until: String(until), bucket: String(bucket) });
  let d = (await jsonFetch(`/api/ui/metrics/history?${q}`)) || {};
  // 指标聚合桶尚未闭合时回落原始记录（否则刚重启后一片空）
  if (S.kind === "rollup" && !(d.series || []).length) {
    q.set("kind", "raw");
    d = (await jsonFetch(`/api/ui/metrics/history?${q}`)) || {};
  }
  return d;
}

function renderChart(A, B) {
  const svg = $("#inv-chart");
  if (!svg) return;
  const W = 600, H = 200, padL = 46, padR = 14, padT = 16, padB = 26;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const pts = [...(A.series || []), ...((B && B.series) || [])];
  if (!pts.length) {
    svg.innerHTML = `<text x="${W / 2}" y="${H / 2}" text-anchor="middle" fill="var(--muted)" font-size="12">该区间无数据</text>`;
    return;
  }
  const xs = pts.map((p) => Number(p.ts) || 0);
  const ys = pts.map((p) => Number(p.p95_ms || p.avg_ms) || 0);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y1 = Math.max(1, ...ys);
  const X = (ts) => padL + ((ts - x0) / Math.max(1, x1 - x0)) * (W - padL - padR);
  const Y = (v) => padT + (1 - (Number(v) || 0) / y1) * (H - padT - padB);

  let out = "";
  for (let i = 0; i <= 4; i++) {
    const y = padT + (i * (H - padT - padB)) / 4;
    out += `<line class="inv-grid" x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}"/>`;
  }
  out += `<text x="8" y="${padT + 4}" fill="var(--muted)" font-size="9">${ms(y1)}</text><text x="8" y="${H - padB + 4}" fill="var(--muted)" font-size="9">0</text>`;
  const line = (series, cls) => {
    if (!series || !series.length) return "";
    const arr = series.map((p) => [X(Number(p.ts) || 0), Y(p.p95_ms || p.avg_ms)]);
    if (arr.length === 1) return `<circle class="inv-dot ${cls}" cx="${arr[0][0].toFixed(1)}" cy="${arr[0][1].toFixed(1)}" r="3"/>`;
    return `<path class="inv-line ${cls}" d="${smoothPath(arr)}"/>`;
  };
  out += line(A.series, "inv-a");
  if (B) out += line(B.series, "inv-b");
  out += `<text x="${padL}" y="${H - 7}" fill="var(--muted)" font-size="9">${fmtTs(x0)}</text><text x="${W - padR}" y="${H - 7}" text-anchor="end" fill="var(--muted)" font-size="9">${fmtTs(x1)}</text>`;
  svg.innerHTML = out;
}

function rows(d, label) {
  const s = d.series || [];
  if (!s.length) return `<tr><td>${label}</td><td class="empty" colspan="7">无数据</td></tr>`;
  const n = s.reduce((a, p) => a + (Number(p.n) || 0), 0);
  const err = s.reduce((a, p) => a + (Number(p.errors) || 0), 0);
  const tin = s.reduce((a, p) => a + (Number(p.tokens_in) || 0), 0);
  const tout = s.reduce((a, p) => a + (Number(p.tokens_out) || 0), 0);
  const avgW = n ? s.reduce((a, p) => a + (Number(p.avg_ms) || 0) * (Number(p.n) || 0), 0) / n : 0;
  const p95 = Math.max(0, ...s.map((p) => Number(p.p95_ms) || 0));
  const rate = n ? (err / n) * 100 : 0;
  return `<tr><td>${label}</td><td>${fmtInt(s.length)}</td><td>${fmtInt(n)}</td><td>${fmtInt(err)}</td><td>${rate.toFixed(rate < 10 ? 1 : 0)}%</td><td>${ms(avgW)}</td><td>${ms(p95)}</td><td class="mono-sm">${fmtInt(tin)} / ${fmtInt(tout)}</td></tr>`;
}

export async function refreshInvestigate() {
  const from = $("#inv-a-from");
  if (from && !from.value) {
    $("#inv-preset").value = "24";
    presetRange(24);
  }
  if (from && from.value) await runInvestigate();
}

export async function runInvestigate() {
  const hint = $("#inv-hint");
  const body = $("#inv-body");
  if (!body) return;
  const since = fromLocal($("#inv-a-from").value);
  const until = fromLocal($("#inv-a-to").value);
  if (!since || !until || until <= since) {
    toast("请选择有效区间（起点应早于终点）", "warn");
    return;
  }
  const span = until - since;
  const sel = Number($("#inv-bucket").value) || 0;
  const autoBucket = span <= 6 * 3600 ? 300 : span <= 2 * 86400 ? 900 : span <= 7 * 86400 ? 3600 : 21600;
  const bucket = sel || autoBucket;
  body.innerHTML = `<tr><td colspan="8" class="empty">加载中…</td></tr>`;
  try {
    const A = await fetchSeries(since, until, bucket);
    let B = null;
    if (S.cmp) {
      const bf = fromLocal($("#inv-b-from").value);
      const bt = fromLocal($("#inv-b-to").value);
      if (bf && bt && bt > bf) B = await fetchSeries(bf, bt, bucket);
    }
    renderChart(A, B);
    $("#inv-legend").hidden = !B;
    hint.textContent = `${A.series?.length || 0} 点 · ${A.kind || S.kind} · 桶 ${bucket}s${sel ? "" : "（自动）"} · 跨度 ${Math.round(span / 3600)}h${B ? ` · 对比 ${B.series?.length || 0} 点` : ""}`;
    body.innerHTML = rows(A, "A") + (B ? rows(B, "B") : "");
  } catch (e) {
    body.innerHTML = `<tr><td colspan="8" class="empty">查询失败：${esc(String(e.message || e))}</td></tr>`;
  }
}

export function wireInvestigate() {
  wireSeg($("#inv-kind"), (v) => {
    S.kind = v;
    runInvestigate();
  });
  syncSeg($("#inv-kind"), "rollup");
  $("#inv-cmp")?.addEventListener("change", (ev) => {
    S.cmp = ev.target.checked;
    $("#inv-b-row").hidden = !S.cmp;
    if (S.cmp && !$("#inv-b-from").value) presetRange(Number($("#inv-preset").value) || 24);
  });
  $("#inv-preset")?.addEventListener("change", (ev) => {
    const h = Number(ev.target.value);
    if (h) {
      presetRange(h);
      runInvestigate();
    }
  });
  $("#inv-bucket")?.addEventListener("change", () => runInvestigate());
  $("#inv-run")?.addEventListener("click", runInvestigate);
  $("#inv-a-from")?.addEventListener("change", () => {
    $("#inv-preset").value = "";
  });
  $("#inv-a-to")?.addEventListener("change", () => {
    $("#inv-preset").value = "";
  });
}
