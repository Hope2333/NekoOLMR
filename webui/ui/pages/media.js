import { $, esc, jsonFetch, pill, emptyRow, state } from "../core.js";

const KIND_LABEL = { image: "图像", video: "视频", text: "文本" };
const KIND_ORDER = { image: 0, video: 1 };

/* Normalize a dict-or-array registry section into a flat entry list. */
function toEntries(section, defaultKind) {
  if (!section) return [];
  const pairs = Array.isArray(section)
    ? section.map((e, i) => [String(e?.id ?? e?.name ?? i), e])
    : Object.entries(section);
  return pairs.map(([id, e]) => {
    const ent = e && typeof e === "object" ? e : {};
    const kind = ent.kind || defaultKind;
    return {
      id: String(id),
      kind,
      kindLabel: KIND_LABEL[kind] || String(kind),
      provider: ent.provider || "",
      provider_id: ent.provider_id || "",
      upstream_model: ent.upstream_model || ent.model || "",
      display_name: ent.display_name || "",
      builtin: !!ent.builtin,
    };
  });
}

/* Pure: merge image_models + video_models → sorted row list. */
export function mediaRows(reg) {
  if (!reg || typeof reg !== "object") return [];
  const rows = [
    ...toEntries(reg.image_models, "image"),
    ...toEntries(reg.video_models, "video"),
  ];
  rows.sort((a, b) => {
    const ka = KIND_ORDER[a.kind] ?? 2;
    const kb = KIND_ORDER[b.kind] ?? 2;
    return ka !== kb ? ka - kb : a.id.localeCompare(b.id);
  });
  return rows;
}

/* Pure: provider display-name fallback (by provider_id, then by label, then raw). */
export function providerLabelFor(entry, providers) {
  const provs = (providers && (providers.providers || providers)) || {};
  const pid = entry && entry.provider_id;
  if (pid && provs[pid]) {
    const row = provs[pid];
    return row.provider_display_name || row.display_name || row.label || pid;
  }
  const want = String((entry && entry.provider) || "").toLowerCase();
  if (want) {
    for (const [id, row] of Object.entries(provs)) {
      if (!row) continue;
      const names = [id, row.provider_display_name, row.display_name, row.label]
        .filter(Boolean).map((s) => String(s).toLowerCase());
      if (names.includes(want)) {
        return row.provider_display_name || row.display_name || row.label || id;
      }
    }
  }
  return (entry && entry.provider) || pid || "";
}

function renderRows(rows, providers) {
  const body = $("#media-body");
  if (!body) return;
  if (!rows.length) {
    body.innerHTML = emptyRow(5, "暂无图像 / 视频生成模型");
    return;
  }
  body.innerHTML = rows.map((r) => {
    const name = r.display_name
      ? `${esc(r.display_name)} <span class="muted">· ${esc(r.id)}</span>`
      : esc(r.id);
    const kindCls = r.kind === "video" ? "accent" : r.kind === "image" ? "" : "warn";
    return `<tr data-kind="${esc(r.kind)}">
      <td>${name}</td>
      <td>${pill(r.kindLabel, kindCls)}</td>
      <td>${esc(providerLabelFor(r, providers))}</td>
      <td class="mono">${esc(r.upstream_model || "—")}</td>
      <td>${esc(r.builtin ? "内置" : "registry")}</td>
    </tr>`;
  }).join("");
}

function renderCount(rows) {
  const el = $("#media-count");
  if (!el) return;
  const img = rows.filter((r) => r.kind === "image").length;
  const vid = rows.filter((r) => r.kind === "video").length;
  el.textContent = `${rows.length} 个 · 图像 ${img} · 视频 ${vid}`;
}

async function ensureData() {
  if (!state.registry?.registry) {
    try { state.registry = await jsonFetch("/api/ui/registry"); state.registryAt = Date.now(); } catch { /* ignore */ }
  }
  if (!state.providers?.providers) {
    try { state.providers = await jsonFetch("/api/ui/providers"); } catch { /* ignore */ }
  }
}

export async function renderMedia() {
  await ensureData();
  const rows = mediaRows(state.registry?.registry);
  const providers = state.providers || state.registry?.registry?.providers || {};
  renderRows(rows, providers);
  renderCount(rows);
}

export async function refreshMedia() {
  try { state.registry = await jsonFetch("/api/ui/registry"); state.registryAt = Date.now(); } catch { /* ignore */ }
  try { state.providers = await jsonFetch("/api/ui/providers"); } catch { /* ignore */ }
  return renderMedia();
}
