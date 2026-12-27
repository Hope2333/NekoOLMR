/* NekoOLMR WebUI · pages/analysis.js — 按维度展开真实调用记账。 */
import { $, emptyRow, esc, fmtInt, jsonFetch, modelDisplayName, statTile, syncSeg, wireSeg, toast } from "../core.js";
import { downloadText, timestampName, toCsv } from "../export.js";
import { byCurrencyRows, fmtMoney, fmtMoneyIn } from "../chart-data.js";

const anaState = { dim: "model", window: 3600 };
let anaData = null;

function fmtUsd(v, billing) {
  return fmtMoney(v, billing);
}

function fmtMs(v) {
  const n = Number(v) || 0;
  return n >= 1000 ? `${(n / 1000).toFixed(1)}s` : `${Math.round(n)}ms`;
}

/* 行费用 title 的币种后缀：单币种显示原生金额，混合币种显示「混合币种」。 */
function nativeSuffix(r) {
  if (r.cost_currency === "") return "混合币种";
  if (r.cost_currency && r.cost_actual_native != null) {
    const theo = r.cost_theoretical_native != null ? ` (theoretical ${fmtMoneyIn(r.cost_theoretical_native, r.cost_currency)})` : "";
    return `原生 ${fmtMoneyIn(r.cost_actual_native, r.cost_currency)}${theo}`;
  }
  return "";
}

/* 顶部「币种结算」行：渲染 settlement.by_currency（按 actual_usd 降序）。 */
function renderAnaSettlement(d) {
  const host = $("#ana-settlement");
  if (!host) return;
  const byCur = (d && (d.settlement?.by_currency || d.cost?.by_currency)) || null;
  const rows = byCurrencyRows(byCur);
  if (!rows.length) {
    host.innerHTML = "";
    return;
  }
  host.innerHTML =
    `<span class="ana-settle-label">币种结算</span>` +
    rows
      .map((r) => `<span class="usg-settle-cur"><b>${esc(r.currency)}</b> ${esc(fmtMoneyIn(r.actual_native, r.currency))} · ${fmtInt(r.calls)} 次</span>`)
      .join(`<span class="ana-settle-sep" aria-hidden="true">·</span>`);
}

function anaRows(d) {
  const rows = d.rows || [];
  const billing = d.billing || null;
  if (!rows.length) return emptyRow(8, "该窗口无调用");
  return rows
    .map((r) => {
      const rate = r.n ? (r.errors / r.n) * 100 : 0;
      const nat = nativeSuffix(r);
      const title = `理论（全价） / 实际（含缓存折扣） · USD 原值 ${Number(r.cost_theoretical || 0).toFixed(6)} / ${Number(r.cost_actual || 0).toFixed(6)}${nat ? ` · ${nat}` : ""}`;
      const keyLabel = anaState.dim === "model" ? modelDisplayName(r.key) : String(r.key);
      return `<tr><td class="mono" title="${esc(String(r.key))}">${esc(keyLabel)}</td><td>${fmtInt(r.n)}</td><td>${fmtInt(r.errors)}</td><td>${rate.toFixed(rate < 10 ? 1 : 0)}%</td><td>${fmtMs(r.avg_ms)}</td><td>${fmtMs(r.p95_ms)}</td><td class="mono-sm">${fmtInt(r.tokens_in)} / ${fmtInt(r.tokens_out)}</td><td class="mono-sm" title="${esc(title)}">${fmtUsd(r.cost_theoretical, billing)} / ${fmtUsd(r.cost_actual, billing)}</td></tr>`;
    })
    .join("");
}

async function refreshAnalysis() {
  const body = $("#ana-body");
  if (body) body.innerHTML = emptyRow(8, "加载中…");
  let d = null;
  try {
    d = await jsonFetch(`/api/ui/analysis?dim=${encodeURIComponent(anaState.dim)}&window=${anaState.window}`);
  } catch (err) {
    if (body) body.innerHTML = emptyRow(8, `加载失败：${String(err.message || err)}`);
    return;
  }
  const tiles = $("#ana-tiles");
  const billing = d.billing || null;
  if (tiles) {
    tiles.innerHTML = [
      { label: "调用", value: fmtInt(d.total || 0), foot: `${d.window}s 窗口` },
      { label: "错误", value: fmtInt(d.errors || 0) },
      { label: "平均耗时", value: fmtMs(d.avg_ms) },
      { label: "P95", value: fmtMs(d.p95_ms) },
      { label: "理论费用", value: fmtUsd(d.cost?.theoretical_usd, billing), foot: `官方价全价 · ${fmtInt(d.cost?.priced_calls || 0)} 次有价` },
      { label: "实际花费", value: fmtUsd(d.cost?.actual_usd, billing), foot: `含缓存折扣 · 已省 ${fmtUsd(d.cost?.saved_usd, billing)}` },
    ].map(statTile).join("");
  }
  anaData = d;
  renderAnaSettlement(d);
  const th = document.querySelector("#ana-table thead th:last-child");
  if (th) th.textContent = `费用 理论 / 实际 (${d.billing?.currency || "USD"})`;
  if (body) body.innerHTML = anaRows(d);
  const hint = $("#ana-hint");
  if (hint) hint.textContent = `${d.dim} · ${d.window}s 窗口 · ${fmtInt(d.total || 0)} 次调用（真实记账，受内存保留上限约束）`;
}

const ANA_COLUMNS = [
  { key: "key", label: "维度" },
  { key: "n", label: "调用" },
  { key: "errors", label: "错误" },
  { key: (r) => (r.n ? ((r.errors / r.n) * 100).toFixed(2) : "0.00"), label: "错误率%" },
  { key: "avg_ms", label: "平均耗时ms" },
  { key: "p95_ms", label: "P95ms" },
  { key: "tokens_in", label: "token入" },
  { key: "tokens_out", label: "token出" },
  { key: (r) => Number(r.cost_theoretical || 0).toFixed(6), label: "理论费用USD" },
  { key: (r) => Number(r.cost_actual || 0).toFixed(6), label: "实际费用USD" },
];

function exportAnalysis() {
  const rows = anaData?.rows || [];
  if (!rows.length) return toast("无数据可导出", "warn");  // 审计 R10 P2-7
  const csv = toCsv(rows, ANA_COLUMNS);
  downloadText(timestampName(`analysis-${anaState.dim}`), csv);
}

function wireAnalysis() {
  wireSeg($("#ana-dim"), (val) => {
    anaState.dim = val;
    refreshAnalysis();
  });
  syncSeg($("#ana-dim"), "model");
  $("#ana-window")?.addEventListener("change", (ev) => {
    anaState.window = Number(ev.target.value) || 3600;
    refreshAnalysis();
  });
  $("#ana-refresh")?.addEventListener("click", refreshAnalysis);
  $("#ana-export")?.addEventListener("click", exportAnalysis);
}

export { exportAnalysis, refreshAnalysis, wireAnalysis };
