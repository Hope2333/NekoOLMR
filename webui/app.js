const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => (
  { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
));

const state = {
  overview: null,
  metrics: null,
  nav: "overview",
  filter: "all",
  query: "",
  busy: new Set(),
  sort: "name",
  group: "provider",
  collapsed: new Set(),
};

const TITLES = {
  overview: ["总览", "NekoOLMR · 本地 + 在线统一路由"],
  models: ["模型", "全部注册档位与运行状态"],
  sessions: ["会话", "亲和与失败学习"],
  metrics: ["指标", "调用延迟与分布"],
};

function toast(message, kind = "ok") {
  const node = $("#toast");
  node.textContent = message;
  node.dataset.kind = kind;
  node.dataset.show = "1";
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { delete node.dataset.show; }, 3600);
}

function rel(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

function fmtInt(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return Number(value).toLocaleString("en-US");
}

function fmtCtx(value) {
  const n = Number(value);
  if (!n) return "—";
  const isPow2 = (x) => Number.isInteger(x) && x >= 1 && (x & (x - 1)) === 0;
  const mi = n / 1048576;
  const ki = n / 1024;
  // 2 的幂整数：用更大的干净单位
  if (isPow2(mi)) return `${mi}Mi`;
  if (isPow2(ki)) return `${ki}Ki`;
  // 非 2 的幂：>=1Mi 时用 Mi 两位小数；若两位后仍恰为整 Mi（如 1.00，实际 1.001）则退位到 Ki
  if (n >= 1048576) {
    const mi2 = Math.round(mi * 100) / 100;
    if (mi2 === Math.round(mi2)) return `${Math.round(ki)}Ki`;
    return `${mi2}Mi`;
  }
  const ki2 = Math.round(ki * 100) / 100;
  return `${ki2}Ki`;
}

function clockLabel(ts) {
  const d = new Date(ts * 1000);
  return d.toTimeString().slice(0, 8);
}

async function jsonFetch(url, options) {
  const resp = await fetch(url, options);
  if (!resp.ok) throw new Error(`${resp.status} ${resp.statusText}`);
  return resp.json();
}

/* --------------------------------------------------------------- theme */

const THEMES = [
  { id: "dark", label: "暗色" },
  { id: "light", label: "亮色" },
  { id: "amoled", label: "纯黑" },
];

function applyTheme(id) {
  const root = document.documentElement;
  const theme = THEMES.find((t) => t.id === id) || THEMES[0];
  root.dataset.theme = theme.id === "amoled" ? "dark" : theme.id;
  if (theme.id === "amoled") root.dataset.amoled = "1"; else delete root.dataset.amoled;
  $("#theme-label").textContent = theme.label;
  localStorage.setItem("neko-theme", theme.id);
}

function cycleTheme() {
  const current = localStorage.getItem("neko-theme") || "dark";
  const index = THEMES.findIndex((t) => t.id === current);
  applyTheme(THEMES[(index + 1) % THEMES.length].id);
}

/* --------------------------------------------------------------- nav */

function showPage(name) {
  state.nav = name;
  $$(".page").forEach((page) => {
    if (page.id === `page-${name}`) page.dataset.active = "1";
    else delete page.dataset.active;
  });
  $$(".rail-btn[data-nav]").forEach((btn) => {
    if (btn.dataset.nav === name) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });
  const [title, sub] = TITLES[name] || TITLES.overview;
  $("#page-title").textContent = title;
  $("#page-sub").textContent = sub;
  if (location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
  if (name === "metrics") refreshMetrics();
  if (name === "models") renderModels();
}

/* --------------------------------------------------------------- overview */

function renderGpu(gpu) {
  const bar = $("#gpu-bar");
  const txt = $("#gpu-txt");
  if (!gpu || !gpu.available) {
    bar.style.width = "0%";
    txt.textContent = "GPU 不可用";
    return;
  }
  const usedPct = gpu.total_mib ? (gpu.used_mib / gpu.total_mib) * 100 : 0;
  bar.style.width = `${Math.min(100, usedPct).toFixed(1)}%`;
  bar.style.background = usedPct > 88 ? "var(--error)" : usedPct > 70 ? "var(--warning)" : "var(--primary)";
  txt.textContent = `${fmtInt(gpu.free_mib)} MiB 空闲 · ${Math.round(usedPct)}%`;
}

function renderStats(overview) {
  const metrics = state.metrics?.summary;
  const decision = overview.t1.decision;
  const probes = Object.values(overview.probes || {});
  const healthy = probes.filter((p) => p.ok).length;
  const stats = [
    {
      label: "GPU 空闲显存",
      value: overview.gpu?.available ? fmtInt(overview.gpu.free_mib) : "—",
      unit: "MiB",
      foot: overview.gpu?.available ? `${overview.gpu.name} · ${overview.gpu.util_pct}% util` : "nvidia-smi 不可用",
    },
    {
      label: "当前 T1 档位",
      value: (decision.tier || "—").replace("bonsai-", ""),
      unit: "",
      foot: `${rel(overview.uptime_seconds)} uptime · 默认 ${overview.default}`,
    },
    {
      label: "调用（窗口内）",
      value: metrics ? fmtInt(metrics.total) : "—",
      unit: "次",
      foot: metrics ? `错误 ${metrics.errors} · ${Object.keys(metrics.by_backend || {}).length} 个后端` : "采集静默中",
    },
    {
      label: "P95 延迟",
      value: metrics ? fmtInt(metrics.p95_ms) : "—",
      unit: "ms",
      foot: metrics ? `p50 ${fmtInt(metrics.p50_ms)}ms · avg ${fmtInt(metrics.avg_ms)}ms` : "—",
    },
    {
      label: "服务探活",
      value: `${healthy}/${probes.length}`,
      unit: "在线",
      foot: probes.length ? probes.map((p) => (p.ok ? "ok" : "down")).join(" · ") : "—",
    },
  ];
  $("#stats").innerHTML = stats.map((s) => `
    <div class="stat">
      <div class="label">${esc(s.label)}</div>
      <div class="value">${esc(s.value)}${s.unit ? `<small>${esc(s.unit)}</small>` : ""}</div>
      <div class="foot">${esc(s.foot)}</div>
    </div>`).join("");
}

function renderLadder(overview) {
  const { ladder, decision } = overview.t1;
  const free = decision.free_mib;
  const margin = 512;
  $("#tier-current").textContent = decision.tier;
  const pressure = decision.running >= 2 ? ` · 并行 ${decision.running} 已降档` : "";
  $("#tier-hint").textContent = `可用 ${fmtInt(free)} MiB${pressure} · 需留 ${margin} MiB 余量`;
  $("#ladder").innerHTML = ladder.map((tier) => {
    const fit = free >= tier.estimate_mib + margin;
    const active = tier.active ? "data-active" : "";
    return `
      <div class="tier" ${active} data-fit="${fit ? 1 : 0}">
        <span class="name">
          ${active ? '<svg class="tick" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="m3 8.5 3.2 3.2L13 4.8"/></svg>' : '<span style="width:14px"></span>'}
          ${esc(tier.name)}
        </span>
        <span class="meta">ctx ${fmtCtx(tier.ctx)}</span>
        <span class="need">需 ${fmtInt(tier.estimate_mib + margin)} MiB</span>
        <span class="meta">${fit ? "可容纳" : "余量不足"}</span>
      </div>`;
  }).join("");
}

function renderTierHistory(overview) {
  const body = $("#tier-history-body");
  if (!body) return;
  const rows = (overview.t1 && overview.t1.history) || [];
  const hint = $("#tier-history-hint");
  const last = rows.length ? rows[rows.length - 1] : null;
  if (hint) hint.textContent = last ? `${rows.length} 次切换 · 最近 ${rel(Date.now() / 1000 - last.ts)} 前` : "仅记录档位变化 · 最多 120 条";
  if (!rows.length) {
    body.innerHTML = '<tr><td colspan="5" class="empty">暂无档位切换</td></tr>';
    return;
  }
  body.innerHTML = rows.slice().reverse().map((row) => {
    const moved = row.from ? `${String(row.from).replace("bonsai-", "")} → ${String(row.tier).replace("bonsai-", "")}` : String(row.tier).replace("bonsai-", "");
    return `<tr>
      <td class="mono">${esc(clockLabel(row.ts))}</td>
      <td><span class="pill accent">${esc(moved)}</span></td>
      <td class="mono">${fmtInt(row.free_mib)} MiB</td>
      <td class="mono">${esc(String(row.running ?? "—"))}</td>
      <td class="reason">${esc((row.reasons || []).slice(-1)[0] || "—")}</td>
    </tr>`;
  }).join("");
}

function renderProbes(overview) {
  const probes = overview.probes || {};
  const entries = Object.entries(probes);
  if (!entries.length) {
    $("#probes").innerHTML = '<div class="empty">未配置探活目标</div>';
    return;
  }
  $("#probes").innerHTML = entries.map(([name, probe]) => {
    const status = Number(probe.status ?? 0);
    const reachable = Boolean(probe.ok);
    const gated = status === 401 || status === 403;
    const wrongPath = status === 404;
    const tone = reachable ? (gated || wrongPath ? "warn" : "ok") : "err";
    const label = reachable ? (gated ? "需鉴权" : wrongPath ? "端点不符" : "正常") : "不可达";
    const detail = reachable
      ? `${fmtInt(probe.ms)} ms · ${status || "—"}`
      : `${esc(probe.error || `HTTP ${probe.status ?? "?"}`)}`;
    return `
      <div class="probe">
        <span class="status-dot ${tone}"></span>
        <div>
          <div class="name">${esc(name)}</div>
          <div class="ms">${detail}</div>
        </div>
        <div class="spacer"></div>
        <span class="pill ${tone}"><span class="dot"></span>${label}</span>
      </div>`;
  }).join("");
}

function renderOnline(overview) {
  const grid = $("#online-grid");
  if (!grid) return;
  const list = overview.online || [];
  if (!list.length) {
    grid.innerHTML = '<div class="empty">registry 中没有在线后端</div>';
    return;
  }
  grid.innerHTML = list.map((o) => {
    const tone = o.state === "ok" ? "ok" : o.state === "degraded" ? "err" : o.state === "cooling" ? "warn" : "idle";
    const label = o.state === "ok" ? "正常"
      : o.state === "degraded" ? "降级"
      : o.state === "cooling" ? `冷却 ${Math.ceil(o.cooldown_seconds)}s`
      : "未使用";
    const p = o.probe;
    const probeTxt = !p ? "未探活" : p.ok ? `可达 ${fmtInt(p.ms)}ms` : `${p.status ? "HTTP " + p.status : "失败"}`;
    const probeTone = !p ? "mute" : p.ok ? (p.status === 401 || p.status === 403 ? "warn" : "") : "err";
    const needsKey = Boolean(p) && (p.status === 401 || p.status === 403);
    const keyTxt = o.has_key ? "key ✓" : needsKey ? "缺 key" : "免鉴权";
    return `
      <div class="online">
        <div class="head">
          <span class="status-dot ${tone}"></span>
          <div style="min-width:0;flex:1">
            <div class="title" title="${esc(o.name)}">${esc(o.name)}</div>
            <div class="host" title="${esc(o.host || "")}">${esc(o.host || "—")}</div>
          </div>
          <span class="pill ${tone === "idle" ? "mute" : tone}"><span class="dot"></span>${esc(label)}</span>
        </div>
        <div class="nums">
          <div><span class="k">1h 调用</span><span class="v">${fmtInt(o.calls)}</span></div>
          <div><span class="k">错误 / 429</span><span class="v">${fmtInt(o.errors)} / ${fmtInt(o.rate_limits)}</span></div>
          <div><span class="k">p95</span><span class="v">${o.p95_ms ? fmtInt(o.p95_ms) + " ms" : "—"}</span></div>
        </div>
        <div class="foot">
          <span class="pill plain">${keyTxt}</span>
          <span class="hint">${esc(probeTxt)}</span>
          <div class="spacer"></div>
          <button class="btn" data-act="probe-online" data-name="${esc(o.name)}">探活</button>
        </div>
      </div>`;
  }).join("");
}

function renderRecent(metrics) {
  const body = $("#recent-body");
  const rows = (metrics?.calls || []).slice(-14).reverse();
  if (!rows.length) {
    body.innerHTML = '<tr><td colspan="5" class="empty">暂无调用</td></tr>';
    $("#recent-hint").textContent = "窗口内无记录";
    return;
  }
  $("#recent-hint").textContent = `${rows.length} / ${metrics.summary.total} 条`;
  body.innerHTML = rows.map((row) => {
    const bad = row.status >= 400;
    return `
      <tr class="${bad ? "row-err" : ""}">
        <td class="mono">${clockLabel(row.ts)}</td>
        <td class="mono">${esc(row.model || "—")}</td>
        <td class="mono">${esc(row.backend)}</td>
        <td><span class="pill ${bad ? "err" : "ok"}"><span class="dot"></span>${esc(row.status)}</span></td>
        <td class="mono">${fmtInt(row.ms)} ms</td>
      </tr>`;
  }).join("");
}

/* --------------------------------------------------------------- models */

function modelMatches(model) {
  if (state.filter === "local" && model.cfg.backend !== "llama" && model.cfg.backend !== "static") return false;
  if (state.filter === "online" && model.cfg.backend !== "online") return false;
  if (state.filter === "vision" && !model.cfg.vision) return false;
  if (state.filter === "running" && !model.runtime.running) return false;
  if (!state.query) return true;
  const haystack = [model.id, model.cfg.file, model.cfg.provider, model.cfg.backend, model.cfg.quant]
    .filter(Boolean).join(" ").toLowerCase();
  return haystack.includes(state.query);
}

function modelStatus(model) {
  const rt = model.runtime;
  if (rt.online) {
    if (rt.cooldown_seconds > 0) return ["warn", `冷却 ${Math.ceil(rt.cooldown_seconds)}s`];
    return ["ok", "在线"];
  }
  if (rt.static) return ["ok", "常驻"];
  if (rt.running) return ["ok", rt.active > 0 ? `推理 ${rt.active}` : `运行 · 空闲 ${rel(rt.idle_seconds)}`];
  return ["idle", "未加载"];
}

function modelSortCmp(a, b) {
  switch (state.sort) {
    case "ctx":
      return (Number(b.cfg.ctx) || 0) - (Number(a.cfg.ctx) || 0);
    case "status": {
      const rank = (m) => (m.runtime.running ? 0 : m.runtime.online ? 1 : m.runtime.static ? 2 : 3);
      return rank(a) - rank(b) || a.id.localeCompare(b.id);
    }
    case "provider":
      return (a.cfg.provider || a.cfg.backend || "").localeCompare(b.cfg.provider || b.cfg.backend || "");
    default:
      return a.id.localeCompare(b.id);
  }
}

function modelGroupKey(model) {
  if (state.group === "backend") return model.runtime.online ? "在线" : model.runtime.static ? "常驻" : "本地";
  if (state.group === "tier") return model.cfg.backend === "router" ? "T1 路由" : model.cfg.backend;
  if (model.runtime.online) return model.cfg.provider || "在线";
  if (model.runtime.static) return "常驻 (static)";
  if (model.cfg.backend === "router") return "T1 路由";
  const family = model.id.split(/[-\d]/)[0] || "本地";
  return `本地 · ${family}`;
}

function modelCard(model) {
  const [tone, text] = modelStatus(model);
  const rt = model.runtime;
  const canStart = !rt.online && !rt.static && !rt.running;
  const canStop = !rt.online && !rt.static && rt.running;
  const busy = state.busy.has(model.id);
  const badge = rt.online ? "online" : rt.static ? "static" : "local";
  return `
      <article class="model" data-model="${esc(model.id)}">
        <div class="head">
          <span class="status-dot ${tone}"></span>
          <div style="min-width:0;flex:1">
            <div class="title" title="${esc(model.id)}">${esc(model.id)}</div>
            <div class="file" title="${esc(model.cfg.host || model.cfg.file || "")}">${esc(model.cfg.host || model.cfg.file || model.cfg.provider || "")}</div>
          </div>
          <div class="actions">
            ${canStart ? `<button class="btn primary" data-act="start" data-name="${esc(model.id)}" ${busy ? "disabled" : ""}>加载</button>` : ""}
            ${canStop ? `<button class="btn danger" data-act="stop" data-name="${esc(model.id)}" ${busy ? "disabled" : ""}>卸载</button>` : ""}
            <button class="btn" data-act="pin" data-name="${esc(model.id)}" title="设为默认模型">设为默认</button>
          </div>
        </div>
        <div class="nums">
          <div><span class="k">ctx</span><span class="v">${fmtCtx(model.cfg.ctx)}</span></div>
          <div><span class="k">量化</span><span class="v">${esc(model.cfg.quant || "—")}</span></div>
          <div><span class="k">显存</span><span class="v">${esc(model.cfg.estimate ? String(model.cfg.estimate).replace("约 ", "") : (rt.port ? `:${rt.port}` : "—"))}</span></div>
        </div>
        <div class="foot">
          <span class="pill plain">${esc(badge)}</span>
          <span class="pill ${tone === "ok" ? "ok" : tone === "warn" ? "warn" : "mute"}"><span class="dot"></span>${esc(text)}</span>
          ${model.cfg.vision ? '<span class="pill plain">视觉</span>' : ""}
          ${model.cfg.params ? `<span class="pill plain">${esc(model.cfg.params)}</span>` : ""}
        </div>
      </article>`;
}

function renderModels() {
  const overview = state.overview;
  if (!overview) return;
  const models = overview.models.filter(modelMatches).sort(modelSortCmp);
  const host = $("#models");
  if (!models.length) {
    host.innerHTML = '<div class="empty">没有匹配的模型</div>';
    return;
  }
  if (state.group === "none") {
    host.innerHTML = models.map(modelCard).join("");
    return;
  }
  const groups = new Map();
  for (const model of models) {
    const key = modelGroupKey(model);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(model);
  }
  const keys = [...groups.keys()].sort((a, b) => a.localeCompare(b));
  host.innerHTML = keys.map((key) => {
    const items = groups.get(key);
    const id = `grp-${esc(key)}`;
    const isOpen = !state.collapsed.has(id);
    return `
      <section class="model-group" data-grp="${id}">
        <button class="group-toggle" data-grp="${id}" aria-expanded="${isOpen}">
          <span class="grp-caret">${isOpen ? "▾" : "▸"}</span>
          <span class="grp-name">${esc(key)}</span>
          <span class="grp-count">${items.length}</span>
        </button>
        <div class="group-body" ${isOpen ? "" : 'hidden'}>${items.map(modelCard).join("")}</div>
      </section>`;
  }).join("");
}

/* --------------------------------------------------------------- sessions */

function renderSessions(overview) {
  const sessions = overview.sessions || [];
  $("#session-hint").textContent = sessions.length ? `${sessions.length} 条亲和` : "暂无亲和记录";
  $("#session-body").innerHTML = sessions.length
    ? sessions.map((row) => `
      <tr>
        <td class="mono">${esc(row.sid)}</td>
        <td class="mono">${esc(row.backend)}</td>
        <td class="mono">${rel(row.age_seconds)}</td>
      </tr>`).join("")
    : '<tr><td colspan="3" class="empty">暂无会话亲和</td></tr>';

  const blacklist = overview.blacklist || [];
  $("#blacklist-hint").textContent = blacklist.length ? `${blacklist.length} 条记录` : "无";
  $("#blacklist-body").innerHTML = blacklist.length
    ? blacklist.map((row) => `
      <tr>
        <td class="mono">${esc(row.model || "—")}</td>
        <td class="mono">${esc(row.backend)}</td>
        <td class="mono">${rel(row.age_seconds)}</td>
      </tr>`).join("")
    : '<tr><td colspan="3" class="empty">没有 404 学习记录</td></tr>';
}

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

function smoothPath(points) {
  if (points.length < 2) return "";
  let d = `M ${points[0][0].toFixed(2)} ${points[0][1].toFixed(2)}`;
  for (let i = 0; i < points.length - 1; i += 1) {
    const p0 = points[Math.max(0, i - 1)];
    const p1 = points[i];
    const p2 = points[i + 1];
    const p3 = points[Math.min(points.length - 1, i + 2)];
    const c1x = p1[0] + (p2[0] - p0[0]) / 6;
    const c1y = p1[1] + (p2[1] - p0[1]) / 6;
    const c2x = p2[0] - (p3[0] - p1[0]) / 6;
    const c2y = p2[1] - (p3[1] - p1[1]) / 6;
    d += ` C ${c1x.toFixed(2)} ${c1y.toFixed(2)}, ${c2x.toFixed(2)} ${c2y.toFixed(2)}, ${p2[0].toFixed(2)} ${p2[1].toFixed(2)}`;
  }
  return d;
}

function renderChart(metrics) {
  const svg = $("#chart");
  const width = Math.max(320, Math.round(svg.clientWidth || 720));
  const height = Math.round(svg.getBoundingClientRect().height || 190);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  const padTop = 26;
  const padBottom = 18;
  const buckets = bucketize(metrics?.calls || [], metrics?.window_seconds || 900, 15);
  const values = buckets.map((b) => b.p95);
  const peak = Math.max(60, ...values) * 1.18;
  const stepX = width / Math.max(1, buckets.length - 1);
  const y = (value) => padTop + (1 - value / peak) * (height - padTop - padBottom);
  const points = buckets.map((bucket, i) => [i * stepX, y(bucket.p95)]);
  const line = smoothPath(points);
  const area = line ? `${line} L ${width} ${height - padBottom} L 0 ${height - padBottom} Z` : "";
  const errors = buckets.map((bucket, i) => [i * stepX, bucket.err]).filter(([, n]) => n > 0);

  if (!line) {
    svg.innerHTML = `<text x="${width / 2}" y="${height / 2}" fill="var(--on-surface-variant)" font-size="12" text-anchor="middle" font-family="var(--font-mono)">窗口内无调用</text>`;
    $("#p95-value").textContent = "—";
    return;
  }

  const grid = [0.25, 0.5, 0.75].map((f) => {
    const gy = padTop + f * (height - padTop - padBottom);
    return `<line x1="0" x2="${width}" y1="${gy}" y2="${gy}" stroke="var(--outline-variant)" stroke-width="0.5" opacity="0.5"/>`;
  }).join("");

  svg.innerHTML = `
    <defs>
      <linearGradient id="fill" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="var(--primary)" stop-opacity="0.22"/>
        <stop offset="100%" stop-color="var(--primary)" stop-opacity="0.02"/>
      </linearGradient>
    </defs>
    ${grid}
    <path d="${area}" fill="url(#fill)"/>
    <path d="${line}" fill="none" stroke="var(--primary)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
    ${errors.map(([x, n]) => `<circle cx="${x}" cy="${padTop}" r="2.5" fill="var(--error)"/>`).join("")}
    <line x1="0" x2="${width}" y1="${height - padBottom}" y2="${height - padBottom}" stroke="var(--outline)" stroke-width="1"/>
    <text x="0" y="${height - 3}" fill="var(--on-surface-variant)" font-size="10" font-family="var(--font-mono)">-15m</text>
    <text x="${width - 4}" y="${height - 3}" fill="var(--on-surface-variant)" font-size="10" text-anchor="end" font-family="var(--font-mono)">now</text>
    <text x="0" y="11" fill="var(--on-surface-variant)" font-size="10" font-family="var(--font-mono)">${Math.round(peak)} ms</text>
  `;
  $("#p95-value").textContent = fmtInt(metrics.summary.p95_ms);
}

function renderBars(metrics) {
  const entries = Object.entries(metrics?.summary?.by_backend || {}).sort((a, b) => b[1] - a[1]);
  if (!entries.length) {
    $("#bars").innerHTML = '<div class="empty">窗口内无调用</div>';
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

function renderMetricStats(metrics) {
  const summary = metrics?.summary;
  const items = [
    { label: "调用", value: fmtInt(summary?.total ?? 0), unit: "次", foot: `窗口 ${Math.round((metrics?.window_seconds || 0) / 60)} 分钟` },
    { label: "错误", value: fmtInt(summary?.errors ?? 0), unit: "次", foot: summary?.total ? `${((summary.errors / summary.total) * 100).toFixed(1)}% 失败率` : "—" },
    { label: "P50", value: fmtInt(summary?.p50_ms ?? 0), unit: "ms", foot: "中位延迟" },
    { label: "P95", value: fmtInt(summary?.p95_ms ?? 0), unit: "ms", foot: "尾部延迟" },
    { label: "Max", value: fmtInt(summary?.max_ms ?? 0), unit: "ms", foot: "窗口内峰值" },
  ];
  $("#metric-stats").innerHTML = items.map((s) => `
    <div class="stat">
      <div class="label">${esc(s.label)}</div>
      <div class="value">${esc(s.value)}<small>${esc(s.unit)}</small></div>
      <div class="foot">${esc(s.foot)}</div>
    </div>`).join("");
}

/* --------------------------------------------------------------- data loop */

function setLink(ok) {
  const pill = $("#link-pill");
  pill.className = `pill ${ok ? "ok" : "err"}`;
  $("#link-txt").textContent = ok ? "已连接" : "离线";
}

async function refreshOverview() {
  try {
    const data = await jsonFetch("/api/ui/overview");
    state.overview = data;
    setLink(true);
    renderGpu(data.gpu);
    renderStats(data);
    renderLadder(data);
    renderProbes(data);
    renderOnline(data);
    renderTierHistory(data);
    renderSessions(data);
    if (state.nav === "models") renderModels();
    if (!state.metrics) renderRecent(null);
  } catch (err) {
    setLink(false);
  }
}

async function refreshMetrics() {
  try {
    const data = await jsonFetch("/api/ui/metrics?window=900");
    state.metrics = data;
    renderRecent(data);
    if (state.nav === "metrics") {
      renderChart(data);
      renderBars(data);
      renderMetricStats(data);
    }
    if (state.nav === "overview") {
      renderStats(state.overview || { t1: { decision: {} }, probes: {} });
      renderOnline(state.overview || {});
    }
  } catch (err) {
    /* keep last known values */
  }
}

/* --------------------------------------------------------------- actions */

async function act(action, name) {
  const key = name || action;
  if (state.busy.has(key)) return;
  state.busy.add(key);
  renderModels();
  try {
    const result = await jsonFetch("/api/ui/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, name }),
    });
    if (result.ok === false) toast(result.warning || "操作未完全生效", "error");
    else if (action === "clear-metrics") toast("指标已清空");
    else toast(`${action} · ${name || ""}`.trim());
    await refreshOverview();
    if (action === "clear-metrics") await refreshMetrics();
  } catch (err) {
    toast(`操作失败：${err.message}`, "error");
  } finally {
    state.busy.delete(key);
    renderModels();
  }
}

/* --------------------------------------------------------------- wiring */

function wire() {
  $$(".rail-btn[data-nav]").forEach((btn) => {
    btn.addEventListener("click", () => showPage(btn.dataset.nav));
  });
  $("#theme-toggle").addEventListener("click", cycleTheme);

  $$(".chip[data-filter]").forEach((chip) => {
    chip.addEventListener("click", () => {
      state.filter = chip.dataset.filter;
      $$(".chip[data-filter]").forEach((c) => c.setAttribute("aria-pressed", String(c === chip)));
      renderModels();
    });
  });

  $("#model-search").addEventListener("input", (event) => {
    state.query = event.target.value.trim().toLowerCase();
    renderModels();
  });

  const sortSel = $("#model-sort");
  if (sortSel) sortSel.addEventListener("change", (event) => {
    state.sort = event.target.value;
    renderModels();
  });
  const groupSel = $("#model-group");
  if (groupSel) groupSel.addEventListener("change", (event) => {
    state.group = event.target.value;
    state.collapsed = new Set();
    renderModels();
  });
  const collapseAll = $("#model-collapse-all");
  if (collapseAll) collapseAll.addEventListener("click", () => {
    const keys = [...new Set(state.group === "none" ? [] :
      (state.overview?.models || []).filter(modelMatches).map(modelGroupKey))];
    const collapsedCount = keys.filter((k) => state.collapsed.has(`grp-${k}`)).length;
    const target = collapsedCount === 0 ? "collapse" : "expand";
    keys.forEach((k) => {
      const id = `grp-${k}`;
      if (target === "collapse") state.collapsed.add(id); else state.collapsed.delete(id);
    });
    collapseAll.textContent = target === "collapse" ? "全展开" : "全折叠";
    renderModels();
  });

  $("#models").addEventListener("click", (event) => {
    const grp = event.target.closest("button.group-toggle");
    if (grp) {
      const id = grp.dataset.grp;
      if (state.collapsed.has(id)) state.collapsed.delete(id); else state.collapsed.add(id);
      const body = grp.parentElement.querySelector(".group-body");
      if (body) body.hidden = state.collapsed.has(id);
      grp.setAttribute("aria-expanded", String(!state.collapsed.has(id)));
      const caret = grp.querySelector(".grp-caret");
      if (caret) caret.textContent = state.collapsed.has(id) ? "▸" : "▾";
      return;
    }
    const btn = event.target.closest("button[data-act]");
    if (!btn) return;
    const map = { start: "start", stop: "stop", pin: "pin-default" };
    act(map[btn.dataset.act], btn.dataset.name);
  });

  $("#online-grid").addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-act]");
    if (!btn) return;
    act("probe-online", btn.dataset.name);
  });

  $$("[data-action]").forEach((btn) => {
    btn.addEventListener("click", () => act(btn.dataset.action));
  });

  window.addEventListener("hashchange", () => {
    const name = location.hash.replace("#", "");
    if (TITLES[name]) showPage(name);
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "r" && (event.metaKey || event.ctrlKey)) return;
    if (event.key === "1") showPage("overview");
    if (event.key === "2") showPage("models");
    if (event.key === "3") showPage("sessions");
    if (event.key === "4") showPage("metrics");
  });
}

function boot() {
  const requested = new URLSearchParams(location.search).get("theme");
  applyTheme(THEMES.some((t) => t.id === requested) ? requested : (localStorage.getItem("neko-theme") || "dark"));
  wire();
  const initial = location.hash.replace("#", "");
  showPage(TITLES[initial] ? initial : "overview");
  refreshOverview();
  refreshMetrics();
  setInterval(refreshOverview, 4000);
  setInterval(() => { if (state.nav !== "sessions") refreshMetrics(); }, 6000);
}

boot();
