/* wsprobe 插件页：本地 LLM 与 GPU（T1 阶梯 / 选档历史 / 本地后端）。 */
import { $, esc, jsonFetch, pill, toast } from "../core.js";
import { statTile } from "../../ui.js";
import { renderLadder, renderTierHistory } from "./overview.js";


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
        statTile({ label: "GPU 空闲显存", value: g.available ? `${g.free_mib} MiB` : "—", foot: g.available ? `${g.name} · ${g.util_pct}% util` : "nvidia-smi 不可用" }),
        statTile({ label: "GPU 总显存", value: g.total_mib ? `${g.total_mib} MiB` : "—", foot: g.used_mib != null ? `已用 ${g.used_mib} MiB` : "" }),
        statTile({ label: "当前档位", value: (ov.t1?.decision?.tier || "—").replace("bonsai-", ""), foot: `ctx ${ov.t1?.decision?.ctx ?? "—"}` }),
        statTile({ label: "本地后端", value: String((ov.probes?.local || []).length), foot: "wsprobe 插件提供" }),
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
            return `<tr><td class="mono-sm">${esc(n)}</td><td>${ok ? pill("ok", "ok") : pill("失败", "err")}</td><td class="num">${esc(p.ms ?? "—")}</td></tr>`;
          }).join("")
        : '<tr><td colspan="3" class="empty">无本地后端</td></tr>';
    }
  } catch (err) {
    toast(`wsprobe 面板读取失败：${err.message || err}`, "error");
  }
}

export { refreshWsprobe };
