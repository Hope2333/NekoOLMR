/* wsprobe 插件页：本地 LLM 与 GPU（T1 阶梯 / 选档历史 / 本地后端）。 */
import { $, esc, jsonFetch, toast } from "../core.js";
import { renderLadder, renderTierHistory } from "./overview.js";

function tile(label, value, foot) {
  return `<div class="stat">
    <div class="label">${esc(label)}</div>
    <div class="value">${esc(value)}</div>
    <div class="foot">${esc(foot)}</div>
  </div>`;
}

async function refreshWsprobe() {
  try {
    const [ov, reg] = await Promise.all([
      jsonFetch("/api/ui/overview"),
      jsonFetch("/api/ui/registry"),
    ]);
    renderLadder(ov);
    renderTierHistory(ov);
    const g = ov.gpu || {};
    const gt = $("#ws-gpu");
    if (gt) {
      gt.innerHTML = [
        tile("GPU 空闲显存", g.available ? `${g.free_mib} MiB` : "—", g.available ? `${g.name} · ${g.util_pct}% util` : "nvidia-smi 不可用"),
        tile("GPU 总显存", g.total_mib ? `${g.total_mib} MiB` : "—", g.used_mib != null ? `已用 ${g.used_mib} MiB` : ""),
        tile("当前档位", (ov.t1?.decision?.tier || "—").replace("bonsai-", ""), `ctx ${ov.t1?.decision?.ctx ?? "—"}`),
        tile("本地后端", String((ov.probes?.local || []).length), "wsprobe 插件提供"),
      ].join("");
    }
    const lb = $("#ws-local-body");
    if (lb) {
      const models = (reg.registry || reg).models || {};
      const localNames = [...new Set(Object.entries(models).filter(([, m]) => ["llama", "static", "router"].includes(m?.backend)).map(([n]) => n))];
      const probes = ov.probes || {};
      lb.innerHTML = localNames.length
        ? localNames.map((n) => {
            const p = probes[n] || {};
            const ok = Boolean(p.ok);
            return `<tr><td class="mono-sm">${esc(n)}</td><td>${ok ? '<span class="pill ok">ok</span>' : '<span class="pill err">失败</span>'}</td><td class="num">${esc(p.ms ?? "—")}</td></tr>`;
          }).join("")
        : '<tr><td colspan="3" class="empty">无本地后端</td></tr>';
    }
  } catch (err) {
    toast(`wsprobe 面板读取失败：${err.message || err}`, "error");
  }
}

export { refreshWsprobe };
