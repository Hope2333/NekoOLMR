/* NekoOLMR WebUI · pages/blueprints.js — app.js 按 section 拆分；裸名互调，ES module 循环绑定安全。 */
import { $, $$, act, askConfirm, esc, fmtCtx, jsonFetch, pill, probeToast, skeleton, state, toast } from "../core.js";
import { refreshRegistry } from "./providers.js";
import { refreshTeams } from "./teams.js";
/* ------------------------------------------------------------ 蓝图（规则包） */

const BP_PRESET_LABELS = {
  instant: "立即重试",
  accelerate: "加量提速",
  hedged: "固定对冲",
  backoff: "指数退避",
  "cost-saver": "省额度",
  strict: "严格串行",
  off: "不重试",
};

/* ---------------------------------------------------------------- 蓝图节点图
 * Blender 式数据流：trigger → (condition) → action 链；hedge/budget/limits 是修饰器。
 * 画布是 SVG：拖节点、拖背景平移、滚轮缩放、端口连线、Delete 删除。
 */
const BP_NODE = {
  trigger: { label: "触发器", w: 176, h: 96, color: "var(--primary)" },
  condition: { label: "条件", w: 176, h: 92, color: "var(--prism-violet)" },
  action: { label: "动作", w: 176, h: 96, color: "var(--success)" },
  hedge: { label: "对冲", w: 176, h: 104, color: "var(--prism-amber)" },
  budget: { label: "预算", w: 176, h: 92, color: "var(--prism-amber)" },
  limits: { label: "限流", w: 176, h: 92, color: "var(--prism-amber)" },
};
const BP_NODE_TIPS = {
  trigger: "蓝图由触发器开始：选择它要接管的错误类型",
  condition: "按错误类或尝试次数过滤，不满足则跳过该分支",
  action: "命中后执行的动作；重试动作可配置等待时间与次数上限",
  hedge: "同时打多路请求，最先返回正常响应的一路胜出（加量提速）",
  budget: "防止无限放大的护栏：超出预算立即返回明确的 503",
  limits: "网关侧限流，避免打满上游 rpm / tpm 配额",
};
const BP_CLASSES = ["rate_limit", "server", "auth", "model_missing", "bad_request", "timeout", "moderation", "other"];
const BP_KINDS = ["retry", "next_provider", "stop", "strip_and_retry", "blacklist_model", "notify"];
const BP_CLASS_LABELS = {
  rate_limit: "限流 429",
  server: "服务端 5xx",
  auth: "鉴权失败",
  model_missing: "模型不存在",
  bad_request: "请求非法",
  timeout: "超时",
  moderation: "内容审核",
  other: "其他",
};
const BP_KIND_LABELS = {
  retry: "重试",
  next_provider: "切换后端",
  stop: "停止",
  strip_and_retry: "剥离参数后重试",
  blacklist_model: "拉黑模型",
  notify: "发送通知",
};
const bpClassLabel = (c) => BP_CLASS_LABELS[c] || c;
const bpKindLabel = (k) => BP_KIND_LABELS[k] || k;

function bpState() {
  if (!state.bpGraph) state.bpGraph = { nodes: [], edges: [] };
  if (!state.bpView) state.bpView = { x: 40, y: 30, z: 1 };
  return state.bpGraph;
}

function bpNodeDef(type) {
  return BP_NODE[type] || BP_NODE.action;
}

const BP_CLASS_SHORT = {
  rate_limit: "429 限流",
  server: "5xx",
  auth: "鉴权",
  model_missing: "模型缺失",
  bad_request: "请求非法",
  timeout: "超时",
  moderation: "审核",
  other: "其他",
};
const bpClassShort = (c) => BP_CLASS_SHORT[c] || c;

function bpNodeSummary(n) {
  const p = n.props || {};
  if (n.type === "trigger") return p.classes && p.classes.length ? p.classes.map(bpClassShort).join(" · ") : "全部错误";
  if (n.type === "condition")
    return p.class ? `仅 ${bpClassShort(p.class)}` : p.attempt_gt !== undefined ? `第 ${p.attempt_gt} 次之后` : "（未设条件）";
  if (n.type === "action") {
    const bits = [bpKindLabel(p.kind)];
    if (p.kind === "retry") {
      bits.push(p.wait_ms ? `等 ${p.wait_ms}ms` : "立即");
      bits.push(p.max === -1 || p.max === undefined ? "不限次数" : `最多 ${p.max} 次`);
    }
    if (p.ignore_retry_after) bits.push("忽略 RA");
    if (p.no_cooldown) bits.push("无冷却");
    return bits.join(" · ");
  }
  if (n.type === "hedge") return `${p.n ?? 2} 路并行 · 错峰 ${p.delay_ms ?? 0}ms${p.adaptive ? " · 自适应" : ""}`;
  if (n.type === "budget") {
    const w = p.max_waves ? `${p.max_waves} 波` : "不限波数";
    return `${p.max_wall_s ? `${p.max_wall_s}s 内` : "不限时长"} · ${w}`;
  }
  if (n.type === "limits") {
    const bits = [];
    if (p.rpm) bits.push(`rpm ${p.rpm}`);
    if (p.tpm) bits.push(`tpm ${p.tpm}`);
    if (p.concurrency) bits.push(`并发 ${p.concurrency}`);
    return bits.length ? bits.join(" · ") : "（未设限流）";
  }
  return "";
}

function bpNodeSvg(n) {
  const d = bpNodeDef(n.type);
  const sel = state.bpSel && state.bpSel.kind === "node" && state.bpSel.id === n.id;
  const hasIn = n.type !== "trigger" && n.type !== "hedge" && n.type !== "budget" && n.type !== "limits";
  const hasOut = n.type !== "hedge" && n.type !== "budget" && n.type !== "limits";
  const cx = n.x + d.w / 2;
  const lines = String(bpNodeSummary(n)).split(" · ");
  return `<g class="bp-node${sel ? " is-sel" : ""}" data-node="${esc(n.id)}" transform="translate(${n.x},${n.y})" style="--node-accent:${d.color}">
    <rect class="bp-node-box" width="${d.w}" height="${d.h}" rx="10"></rect>
    <text class="bp-node-type" x="12" y="20">${esc(d.label)}</text>
    <text class="bp-node-id" x="${d.w - 12}" y="20" text-anchor="end">${esc(n.id)}</text>
    ${lines.slice(0, 2).map((t, i) => `<text class="bp-node-sub" x="12" y="${40 + i * 16}">${esc(t.slice(0, 26))}</text>`).join("")}
    ${n.type === "action" && (n.props || {}).kind ? `<text class="bp-node-kind" x="12" y="${d.h - 12}">${esc((n.props || {}).kind)}</text>` : ""}
    ${hasIn ? `<circle class="bp-port-hit" data-port="in" data-node="${esc(n.id)}" cx="0" cy="${d.h / 2}" r="14"></circle><circle class="bp-port" cx="0" cy="${d.h / 2}" r="5"><title>输入</title></circle>` : ""}
    ${hasOut ? `<circle class="bp-port-hit" data-port="out" data-node="${esc(n.id)}" cx="${d.w}" cy="${d.h / 2}" r="14"></circle><circle class="bp-port" cx="${d.w}" cy="${d.h / 2}" r="5"><title>输出</title></circle>` : ""}
  </g>`;
}

function bpEdgePath(a, b, temp) {
  const dy = Math.max(40, Math.abs(b.y - a.y) / 2);
  return `M ${a.x} ${a.y} C ${a.x + dy} ${a.y}, ${b.x - dy} ${b.y}, ${b.x} ${b.y}`;
}

function bpPortPos(nodeId, side) {
  const n = bpState().nodes.find((x) => x.id === nodeId);
  if (!n) return { x: 0, y: 0 };
  const d = bpNodeDef(n.type);
  return side === "out" ? { x: n.x + d.w, y: n.y + d.h / 2 } : { x: n.x, y: n.y + d.h / 2 };
}

/* 画布空态：节点为空时给一条居中引导文案。
 * 放在 #bp-svg 直下的覆盖组（不受 #bp-viewport 的 translate/scale 影响），
 * 用 50%/50% + text-anchor/dominant-baseline 实现屏幕居中，缩放平移都不跑位。 */
function bpEmptyState() {
  return '<g class="bp-empty-wrap"><text class="bp-empty" x="50%" y="50%" ' +
    'text-anchor="middle" dominant-baseline="middle" ' +
    'fill="var(--on-surface-variant)" font-size="15">' +
    '画布为空 · 从左侧选择蓝图或点「新建蓝图」开始</text></g>';
}

function bpRender() {
  const g = bpState();
  const vp = $("#bp-viewport");
  if (!vp) return;
  const v = state.bpView;
  vp.setAttribute("transform", `translate(${v.x},${v.y}) scale(${v.z})`);
  const zv = $("#bp-zoom-val");
  if (zv) zv.textContent = `${Math.round(v.z * 100)}%`;
  $("#bp-edges").innerHTML =
    g.edges
      .map((e, i) => {
        const a = bpPortPos(e.from.split(":")[0], "out");
        const b = bpPortPos(e.to.split(":")[0], "in");
        const sel = state.bpSel && state.bpSel.kind === "edge" && state.bpSel.id === i;
        return `<path class="bp-edge${sel ? " is-sel" : ""}" data-edge="${i}" d="${bpEdgePath(a, b)}"></path>`;
      })
      .join("") +
    (state.bpLink
      ? `<path class="bp-edge is-temp" d="${bpEdgePath(state.bpLink.a, state.bpLink.b)}"></path>`
      : "");
  const nodesHost = $("#bp-nodes");
  nodesHost.innerHTML = g.nodes.length ? g.nodes.map(bpNodeSvg).join("") : "";
  const svg = $("#bp-svg");
  const existingEmpty = svg?.querySelector(".bp-empty-wrap");
  if (!g.nodes.length && svg) {
    if (!existingEmpty) svg.insertAdjacentHTML("beforeend", bpEmptyState());
  } else if (existingEmpty) {
    existingEmpty.remove();
  }
  if (state.bpLink) $$(".bp-port-hit").forEach((p) => p.classList.add("is-link-target"));
  bpRenderInspector();
}

function bpRenderInspector() {
  const host = $("#bp-inspector");
  if (!host) return;
  const sel = state.bpSel;
  if (!sel || sel.kind !== "node") {
    host.innerHTML = '<span class="hint">未选中节点（点击节点编辑属性；拖端口连线）</span>';
    return;
  }
  const n = bpState().nodes.find((x) => x.id === sel.id);
  if (!n) {
    host.innerHTML = '<span class="hint">节点已删除</span>';
    return;
  }
  const p = n.props || {};
  const sec = (title, inner) => `<div class="bp-sec"><div class="bp-sec-h">${title}</div>${inner}</div>`;
  const num = (key, label, step = 1, min = 0, hint = "") =>
    `<label class="ctrl"><span>${label}</span><input type="number" data-prop="${key}" step="${step}" min="${min}" value="${esc(p[key] ?? "")}" placeholder="${hint}"></label>`;
  const bool = (key, label) =>
    `<label class="chk"><input type="checkbox" data-prop="${key}"${p[key] ? " checked" : ""}> ${label}</label>`;
  let body = "";
  if (n.type === "trigger") {
    body = sec(
      "匹配哪些错误",
      `<div class="bp-classes">${BP_CLASSES.map(
        (c) =>
          `<label class="chk"><input type="checkbox" data-class="${c}"${(p.classes || []).includes(c) ? " checked" : ""}> ${bpClassLabel(c)}</label>`,
      ).join("")}</div><span class="hint">全不选 = 该触发器承接全部错误类</span>`,
    );
  } else if (n.type === "condition") {
    body =
      sec(
        "过滤条件",
        `<div class="bp-row"><label class="ctrl"><span>错误类</span><select data-prop="class" class="sel"><option value="">（不限）</option>${BP_CLASSES.map(
          (c) => `<option value="${c}"${p.class === c ? " selected" : ""}>${bpClassLabel(c)}</option>`,
        ).join("")}</select></label>${num("attempt_gt", "第几次之后", 1, 0, "留空 = 不限")}</div><span class="hint">条件不满足时沿出边跳过该分支</span>`,
      );
  } else if (n.type === "action") {
    body =
      sec(
        "执行动作",
        `<label class="ctrl"><span>动作类型</span><select data-prop="kind" class="sel">${BP_KINDS.map(
          (k) => `<option value="${k}"${p.kind === k ? " selected" : ""}>${bpKindLabel(k)}</option>`,
        ).join("")}</select></label>`,
      ) +
      sec(
        "重试参数",
        `<div class="bp-row">${num("wait_ms", "等待 ms", 50, 0, "0 = 立即")}${num("max", "最多次数", 1, -1, "-1 = 不限")}</div><div class="bp-flags">${bool("ignore_retry_after", "忽略上游 Retry-After")}${bool("no_cooldown", "禁用冷却期")}</div>`,
      );
  } else if (n.type === "hedge") {
    body =
      sec(
        "并行对冲",
        `<div class="bp-row">${num("n", "并行路数", 1, 1)}${num("delay_ms", "固定错峰 ms", 50, 0, "0 = 同时发出")}</div><div class="bp-flags">${bool("adaptive", "自适应错峰（按 P50 延迟）")}</div>`,
      ) +
      sec(
        "自适应范围",
        `<div class="bp-row">${num("min_delay_ms", "下限 ms", 50, 0)}${num("max_delay_ms", "上限 ms", 50, 0)}${num("max_parallel", "并行上限", 1, 1)}${num("escalate_after", "升档阈值", 1, 0)}</div>`,
      );
  } else if (n.type === "budget") {
    body = sec(
      "重试预算上限",
      `<div class="bp-row">${num("max_wall_s", "总时长 s", 5, 0)}${num("max_waves", "总波数", 1, 0)}${num("max_parallel", "并行上限", 1, 1)}</div><span class="hint">任一项为 0 表示该项不限制</span>`,
    );
  } else if (n.type === "limits") {
    body = sec(
      "本地限流（保护上游配额）",
      `<div class="bp-row">${num("rpm", "每分钟请求", 10, 0)}${num("tpm", "每分钟 token", 1000, 0)}${num("concurrency", "并发上限", 1, 0)}</div><span class="hint">超限请求在网关侧自撰 429，不打到上游</span>`,
    );
  }
  host.innerHTML = `<div class="bp-inspect-head"><strong>${esc(bpNodeDef(n.type).label)}</strong><span class="pill mono">${esc(n.id)}</span><span class="hint">${esc(BP_NODE_TIPS[n.type] || "")}</span></div>${body}`;
  host.querySelectorAll("[data-prop]").forEach((el) => {
    el.addEventListener("change", () => {
      const key = el.dataset.prop;
      if (el.type === "checkbox") n.props[key] = el.checked;
      else if (el.type === "number") n.props[key] = el.value === "" ? undefined : Number(el.value);
      else n.props[key] = el.value;
      if (n.props[key] === undefined) delete n.props[key];
      bpRender();
      bpPreview();
    });
  });
  host.querySelectorAll("[data-class]").forEach((el) => {
    el.addEventListener("change", () => {
      const set = new Set(n.props.classes || []);
      if (el.checked) set.add(el.dataset.class);
      else set.delete(el.dataset.class);
      n.props.classes = [...set];
      bpRender();
      bpPreview();
    });
  });
}

let bpRafPending = false;
function bpScheduleRender() {
  if (bpRafPending) return;
  bpRafPending = true;
  requestAnimationFrame(() => {
    bpRafPending = false;
    bpRender();
  });
}

function bpScreenToGraph(ev) {
  const svg = $("#bp-svg");
  const rect = svg.getBoundingClientRect();
  const v = state.bpView;
  return { x: (ev.clientX - rect.left - v.x) / v.z, y: (ev.clientY - rect.top - v.y) / v.z };
}

function bpWireCanvas() {
  const svg = $("#bp-svg");
  if (!svg) return;
  let drag = null;
  let pan = null;

  svg.addEventListener("pointerdown", (ev) => {
    const port = ev.target.closest("[data-port]");
    if (port) {
      ev.preventDefault();
      const nid = port.dataset.node;
      const side = port.dataset.port;
      const p = bpPortPos(nid, side);
      state.bpLink = { from: nid, side, a: p, b: p };
      drag = { kind: "link" };
      try { svg.setPointerCapture(ev.pointerId); } catch { /* 合成事件无指针 */ }
      return;
    }
    const nodeEl = ev.target.closest("[data-node]");
    if (nodeEl) {
      const id = nodeEl.dataset.node;
      const n = bpState().nodes.find((x) => x.id === id);
      state.bpSel = { kind: "node", id };
      bpRender();
      const g = bpScreenToGraph(ev);
      drag = { kind: "node", id, dx: g.x - n.x, dy: g.y - n.y };
      try { svg.setPointerCapture(ev.pointerId); } catch { /* 合成事件无指针 */ }
      return;
    }
    const edgeEl = ev.target.closest("[data-edge]");
    if (edgeEl) {
      state.bpSel = { kind: "edge", id: Number(edgeEl.dataset.edge) };
      bpRender();
      return;
    }
    // 背景：平移 + 取消选择
    state.bpSel = null;
    bpRender();
    pan = { x: state.bpView.x, y: state.bpView.y, sx: ev.clientX, sy: ev.clientY };
    try { svg.setPointerCapture(ev.pointerId); } catch { /* 合成事件无指针 */ }
  });

  svg.addEventListener("pointermove", (ev) => {
    if (drag && drag.kind === "node") {
      const n = bpState().nodes.find((x) => x.id === drag.id);
      const g = bpScreenToGraph(ev);
      n.x = Math.round(g.x - drag.dx);
      n.y = Math.round(g.y - drag.dy);
      bpScheduleRender();
    } else if (drag && drag.kind === "link" && state.bpLink) {
      state.bpLink.b = bpScreenToGraph(ev);
      bpScheduleRender();
    } else if (pan) {
      state.bpView.x = pan.x + (ev.clientX - pan.sx);
      state.bpView.y = pan.y + (ev.clientY - pan.sy);
      bpScheduleRender();
    }
  });

  svg.addEventListener("pointerup", (ev) => {
    if (drag && drag.kind === "link" && state.bpLink) {
      const target = document.elementFromPoint(ev.clientX, ev.clientY);
      const port = target && target.closest("[data-port]");
      const link = state.bpLink;
      if (port && port.dataset.port !== link.side) {
        const other = port.dataset.node;
        const from = link.side === "out" ? link.from : other;
        const to = link.side === "out" ? other : link.from;
        if (from !== to) {
          bpState().edges = bpState().edges.filter((e) => e.from.split(":")[0] !== from);
          bpState().edges.push({ from: `${from}:out`, to: `${to}:in` });
        }
      }
      state.bpLink = null;
      drag = null;
      bpRender();
      bpPreview();
      return;
    }
    drag = null;
    pan = null;
  });

  svg.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    const v = state.bpView;
    const rect = svg.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    const my = ev.clientY - rect.top;
    const factor = ev.deltaY < 0 ? 1.12 : 1 / 1.12;
    const nz = Math.min(2.2, Math.max(0.35, v.z * factor));
    v.x = mx - ((mx - v.x) * nz) / v.z;
    v.y = my - ((my - v.y) * nz) / v.z;
    v.z = nz;
    bpRender();
  }, { passive: false });

  $("#bp-canvas").addEventListener("keydown", (ev) => {
    if (ev.key === "Delete" || ev.key === "Backspace") {
      ev.preventDefault();
      bpDeleteSel();
    }
  });
}

function bpDeleteSel() {
  const sel = state.bpSel;
  if (!sel) return;
  const g = bpState();
  if (sel.kind === "node") {
    g.nodes = g.nodes.filter((n) => n.id !== sel.id);
    g.edges = g.edges.filter((e) => e.from.split(":")[0] !== sel.id && e.to.split(":")[0] !== sel.id);
  } else if (sel.kind === "edge") {
    g.edges.splice(sel.id, 1);
  }
  state.bpSel = null;
  bpRender();
  bpPreview();
}

function bpAutoLayout() {
  const g = bpState();
  const nextOf = {};
  for (const e of g.edges) nextOf[e.from.split(":")[0]] = e.to.split(":")[0];
  const depth = {};
  const roots = g.nodes.filter((n) => n.type === "trigger");
  const walk = (id, d) => {
    if (depth[id] !== undefined && depth[id] <= d) return;
    depth[id] = d;
    const nx = nextOf[id];
    if (nx) walk(nx, d + 1);
  };
  roots.forEach((r) => walk(r.id, 0));
  let orphanY = 0;
  for (const n of g.nodes) {
    if (depth[n.id] !== undefined) {
      n.x = 40 + depth[n.id] * 230;
      n.y = 40 + roots.findIndex((r) => r.id === n.id) * 0 + (depth[n.id] ? 120 : 0);
    } else {
      n.x = 40;
      n.y = 300 + orphanY;
      orphanY += 120;
    }
  }
  // 同层纵向错开，避免重叠
  const byDepth = {};
  for (const n of g.nodes) (byDepth[depth[n.id] ?? 99] ||= []).push(n);
  for (const list of Object.values(byDepth)) list.forEach((n, i) => { n.y = 60 + i * 130; });
  bpRender();
  bpPreview();
}

function bpAddNode(type) {
  const g = bpState();
  const id = `n${Date.now().toString(36).slice(-4)}`;
  const props =
    type === "trigger" ? { classes: [] }
    : type === "condition" ? { class: "rate_limit" }
    : type === "action" ? { kind: "retry", wait_ms: 0, max: -1 }
    : type === "hedge" ? { n: 2, delay_ms: 300, adaptive: true }
    : type === "budget" ? { max_wall_s: 90, max_waves: 12, max_parallel: 3 }
    : { rpm: 0, tpm: 0, concurrency: 0 };
  g.nodes.push({ id, type, x: 60 + (g.nodes.length % 4) * 220, y: 60 + Math.floor(g.nodes.length / 4) * 150, props });
  state.bpSel = { kind: "node", id };
  bpRender();
  bpPreview();
}

let bpPreviewTimer = 0;
function bpPreview() {
  clearTimeout(bpPreviewTimer);
  bpPreviewTimer = setTimeout(bpPreviewNow, 300);
}

async function bpPreviewNow() {
  const out = $("#bp-json");
  if (!out) return;
  const spec = bpCollect();
  if (!spec.graph.nodes.length) {
    out.textContent = "{}";
    return;
  }
  try {
    const data = await jsonFetch("/api/ui/blueprints", {
      method: "POST",
      body: JSON.stringify({ op: "validate", spec }),
    });
    out.textContent = data.ok ? JSON.stringify(data.spec.retry, null, 2) : `校验失败：${data.error}`;
  } catch (err) {
    out.textContent = `校验失败：${err.message}`;
  }
}

function bpCollect() {
  const g = bpState();
  const lo = Number($("#bp-ctx-lo")?.value || 0);
  const hi = Number($("#bp-ctx-hi")?.value || 0);
  const spec = { graph: JSON.parse(JSON.stringify(g)), ctx_range: [lo, hi] };
  // 文本模式显式编辑的派生字段（retry/limits/notify）必须随保存回写，
  // 否则「应用到配置」后点保存仍按 graph 编译，用户改动静默丢失。
  const extra = state.cfgExtra;
  if (extra) {
    if (extra.retry && Object.keys(extra.retry).length) spec.retry = JSON.parse(JSON.stringify(extra.retry));
    if (extra.limits && Object.keys(extra.limits).length) spec.limits = JSON.parse(JSON.stringify(extra.limits));
    if (extra.notify && Object.keys(extra.notify).length) spec.notify = JSON.parse(JSON.stringify(extra.notify));
  }
  return spec;
}

function bpListHtml(items, current) {
  if (!items.length) return '<div class="empty">暂无蓝图</div>';
  return items
    .map((b) => {
      const r = b.retry || {};
      const h = r.hedge || {};
      const bud = r.budget || {};
      const chips = [];
      if (b.graph) chips.push("节点图");
      if (b.preset && (BP_PRESET_LABELS[b.preset] || b.preset) !== b.label) chips.push(BP_PRESET_LABELS[b.preset] || b.preset);
      if (h.n >= 2) chips.push(`对冲×${h.n}${h.adaptive ? " 自适应" : ""}`);
      if (bud.max_wall_s) chips.push(`预算 ${bud.max_wall_s}s`);
      if (b.limits && (b.limits.rpm || b.limits.tpm || b.limits.concurrency)) {
        chips.push(`限流 ${[b.limits.rpm && `rpm${b.limits.rpm}`, b.limits.tpm && `tpm${b.limits.tpm}`, b.limits.concurrency && `并发${b.limits.concurrency}`].filter(Boolean).join(" ")}`);
      }
      if (b.ctx_range && (b.ctx_range[0] || b.ctx_range[1])) {
        chips.push(`ctx ${b.ctx_range[0] ? fmtCtx(b.ctx_range[0]) : "0"}–${b.ctx_range[1] ? fmtCtx(b.ctx_range[1]) : "不限"}`);
      }
      const applied = Array.isArray(b.applied_to) ? b.applied_to : [];
      if (applied.length) {
        const short = (t) => (t.length > 18 ? `${t.slice(0, 17)}…` : t);
        const names = applied.slice(0, 2).map((a) => `${a.kind === "provider" ? "提供者" : "团组"} ${short(a.id)}`).join("、");
        chips.push(`应用于 ${applied.length}：${names}${applied.length > 2 ? ` 等 ${applied.length} 项` : ""}`);
      }
      return `<button type="button" class="bp-item${b.id === current ? " is-active" : ""}" data-bp="${esc(b.id)}">
        <span class="bp-item-head"><strong>${esc(b.label)}</strong>${b.builtin ? pill("内置", "mute") : ""}</span>
        <span class="bp-item-hint">${esc(b.hint || "")}</span>
        <span class="bp-item-chips">${chips.map((c) => pill(c)).join("")}</span>
      </button>`;
    })
    .join("");
}

async function refreshBlueprints() {
  const list = $("#bp-list");
  if (list && !list.children.length) list.innerHTML = skeleton(4);
  try {
    const data = await jsonFetch("/api/ui/blueprints");
    state.blueprints = data.blueprints || [];
    state.bpPresets = data.presets || {};
    state.bpPresetGraphs = data.preset_graphs || {};
    renderBlueprints();
    fillBpPresets();
    fillBpTargets();
    if (!state.bpCurrent && (state.blueprints || []).length) {
      state.bpCurrent = state.blueprints[0].id;
      renderBlueprints();
      bpFillForm(state.blueprints[0]);
    } else {
      bpRender();
    }
  } catch (err) {
    $("#bp-list").innerHTML = `<div class="empty">蓝图加载失败：${esc(err.message)}</div>`;
  }
}

function renderBlueprints() {
  const list = $("#bp-list");
  if (!list) return;
  list.innerHTML = bpListHtml(state.blueprints || [], state.bpCurrent);
}

function fillBpPresets() {
  const sel = $("#bp-preset");
  if (!sel) return;
  const presets = state.bpPresets || {};
  const opts = ['<option value="">自定义</option>'];
  for (const [id, meta] of Object.entries(presets)) {
    opts.push(`<option value="${esc(id)}">${esc(meta.label || id)}</option>`);
  }
  sel.innerHTML = opts.join("");
  sel.value = "";
}

async function fillBpTargets() {
  try {
    const [prov, teams] = await Promise.all([jsonFetch("/api/ui/providers"), jsonFetch("/api/ui/teams")]);
    const psel = $("#bp-apply-provider");
    if (psel) psel.innerHTML = '<option value="">选择提供者</option>' + Object.keys(prov.providers || {}).map((p) => `<option value="${esc(p)}">${esc(p)}</option>`).join("");
    const tsel = $("#bp-apply-team");
    if (tsel) {
      const list = teams.teams ? (Array.isArray(teams.teams) ? teams.teams : Object.values(teams.teams)) : [];
      tsel.innerHTML = '<option value="">选择团组</option>' + list.map((t) => `<option value="${esc(t.id)}">${esc(t.name || t.id)}</option>`).join("");
    }
  } catch {
    /* 目标列表失败不影响编辑 */
  }
}

function bpFillForm(bp) {
  $("#bp-name").value = bp ? bp.label : "";
  $("#bp-id").value = bp ? bp.id : "";
  $("#bp-desc").value = bp ? bp.hint || "" : "";
  const rng = (bp && bp.ctx_range) || [0, 0];
  $("#bp-ctx-lo").value = rng[0] || "";
  $("#bp-ctx-hi").value = rng[1] || "";
  $("#bp-delete").hidden = !bp || bp.builtin;
  $("#bp-status").textContent = bp && bp.builtin ? "内置蓝图：另存为新 id 才能修改" : "";
  // 派生字段（retry/limits/notify）随配置保留，供文本模式完整展示；写入仍以 graph 编译为准。
  state.cfgExtra = bp ? {
    retry: bp.retry || {},
    limits: bp.limits || {},
    notify: bp.notify || {},
  } : null;
  const graph = (bp && bp.graph) || (bp && state.bpPresetGraphs && state.bpPresetGraphs[bp.preset]) || { nodes: [], edges: [] };
  state.bpGraph = JSON.parse(JSON.stringify(graph));
  // 切换蓝图：丢弃上一份配置的文本脏编辑态，切回文本时由 syncTextFromGraph 重填新 spec。
  state.cfgTextDirty = false;
  state.bpSel = null;
  state.bpView = { x: 40, y: 30, z: 1 };
  if (!state.bpGraph.nodes.length) {
    state.bpGraph = {
      nodes: [
        { id: "t1", type: "trigger", x: 40, y: 60, props: { classes: [] } },
        { id: "a1", type: "action", x: 280, y: 60, props: { kind: "retry", wait_ms: 0, max: -1 } },
      ],
      edges: [{ from: "t1:out", to: "a1:in" }],
    };
  }
  bpRender();
  bpPreview();
}

async function bpValidate() {
  const spec = bpCollect();
  try {
    const data = await jsonFetch("/api/ui/blueprints", { method: "POST", body: JSON.stringify({ op: "validate", spec }) });
    const st = $("#bp-status");
    st.textContent = data.ok
      ? `校验通过：${Object.keys((data.spec.retry || {}).on || {}).length} 个错误类`
      : `校验失败：${data.error}`;
    st.classList.toggle("ok", !!data.ok);
    st.classList.toggle("err", !data.ok);
    toast(data.ok ? "校验通过" : `校验失败：${data.error}`, data.ok ? "ok" : "error");
  } catch (err) {
    const st = $("#bp-status");
    st.textContent = `校验失败：${err.message}`;
    st.classList.toggle("ok", false);
    st.classList.toggle("err", true);
    toast(`校验失败：${err.message}`, "error");
  }
}

async function bpSave() {
  const name = $("#bp-name").value.trim();
  if (!name) {
    toast("请填写蓝图名称", "error");
    $("#bp-name").focus();
    return;
  }
  const spec = bpCollect();
  spec.id = $("#bp-id").value.trim() || undefined;
  try {
    const data = await jsonFetch("/api/ui/blueprints", {
      method: "POST",
      body: JSON.stringify({
        op: "save",
        name,
        id: $("#bp-id").value.trim(),
        hint: $("#bp-desc").value.trim(),
        spec,
      }),
    });
    if (!data.ok) throw new Error(data.error || "保存失败");
    toast(`蓝图已保存${data.backup ? "（registry 已备份）" : ""}`);
    state.bpCurrent = data.id;
    await refreshBlueprints();
  } catch (err) {
    toast(`保存失败：${err.message}`, "error");
  }
}

async function bpApply(kind) {
  const bpId = state.bpCurrent;
  if (!bpId) {
    toast("先选择一个蓝图", "error");
    return;
  }
  const sel = kind === "provider" ? $("#bp-apply-provider") : $("#bp-apply-team");
  const target = sel.value;
  if (!target) {
    toast(kind === "provider" ? "选择提供者" : "选择团组", "error");
    return;
  }
  try {
    const data = await jsonFetch("/api/ui/blueprints", {
      method: "POST",
      body: JSON.stringify({ op: `apply-${kind}`, blueprint: bpId, name: target }),
    });
    if (!data.ok) throw new Error(data.error || "应用失败");
    toast(`已应用到 ${target}（热生效）`);
    await refreshBlueprints();
  } catch (err) {
    toast(`应用失败：${err.message}`, "error");
  }
}

async function bpDelete() {
  const id = state.bpCurrent;
  if (!id) return;
  if (!(await askConfirm(`删除蓝图 ${id}？`, { title: "删除蓝图", okText: "删除", danger: true }))) return;
  try {
    const data = await jsonFetch("/api/ui/blueprints", { method: "POST", body: JSON.stringify({ op: "delete", id }) });
    if (!data.ok) throw new Error(data.error || "删除失败");
    toast("蓝图已删除");
    state.bpCurrent = "";
    await refreshBlueprints();
    if (!(state.blueprints || []).length) bpFillForm(null);
  } catch (err) {
    toast(`删除失败：${err.message}`, "error");
  }
}

function wireBlueprints() {
  const list = $("#bp-list");
  if (!list) return;
  list.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-bp]");
    if (!btn) return;
    state.bpCurrent = btn.dataset.bp;
    renderBlueprints();
    const bp = (state.blueprints || []).find((b) => b.id === state.bpCurrent);
    bpFillForm(bp || null);
  });
  $("#bp-new").addEventListener("click", () => {
    state.bpCurrent = "";
    renderBlueprints();
    bpFillForm(null);
  });
  $("#bp-preset").addEventListener("change", () => {
    const preset = $("#bp-preset").value;
    if (!preset) return;
    const graph = (state.bpPresetGraphs || {})[preset];
    if (!graph) return;
    const keepName = $("#bp-name").value;
    const keepId = $("#bp-id").value;
    state.bpGraph = JSON.parse(JSON.stringify(graph));
    state.bpSel = null;
    bpRender();
    $("#bp-name").value = keepName || `${BP_PRESET_LABELS[preset] || preset} 副本`;
    $("#bp-id").value = keepId;
    $("#bp-delete").hidden = true;
    bpPreview();
  });
  $("#bp-add-btn").addEventListener("click", () => bpAddNode($("#bp-add-node").value));
  $("#bp-del-node").addEventListener("click", bpDeleteSel);
  $("#bp-autolayout").addEventListener("click", bpAutoLayout);
  const setZoom = (z, cx, cy) => {
    const next = Math.min(2.4, Math.max(0.35, z));
    const anchor = cx ?? $("#bp-svg").clientWidth / 2;
    const anchorY = cy ?? $("#bp-svg").clientHeight / 2;
    const k = next / state.bpView.z;
    state.bpView.x = anchor - (anchor - state.bpView.x) * k;
    state.bpView.y = anchorY - (anchorY - state.bpView.y) * k;
    state.bpView.z = next;
    bpRender();
  };
  $("#bp-zoom-in")?.addEventListener("click", () => setZoom(state.bpView.z * 1.2));
  $("#bp-zoom-out")?.addEventListener("click", () => setZoom(state.bpView.z / 1.2));
  $("#bp-zoom-val")?.addEventListener("click", () => setZoom(1));
  $("#bp-zoom-fit")?.addEventListener("click", () => {
    const g = bpState();
    if (!g.nodes.length) return setZoom(1);
    const xs = g.nodes.map((n) => n.x), ys = g.nodes.map((n) => n.y);
    const xe = g.nodes.map((n) => n.x + bpNodeDef(n.type).w), ye = g.nodes.map((n) => n.y + bpNodeDef(n.type).h);
    const minX = Math.min(...xs), maxX = Math.max(...xe), minY = Math.min(...ys), maxY = Math.max(...ye);
    const svg = $("#bp-svg");
    const pad = 40;
    const z = Math.min(
      2,
      Math.max(0.35, Math.min((svg.clientWidth - pad * 2) / Math.max(1, maxX - minX), (svg.clientHeight - pad * 2) / Math.max(1, maxY - minY))),
    );
    state.bpView = { z, x: (svg.clientWidth - (maxX - minX) * z) / 2 - minX * z, y: (svg.clientHeight - (maxY - minY) * z) / 2 - minY * z };
    bpRender();
  });
  $("#bp-validate").addEventListener("click", bpValidate);
  $("#bp-save").addEventListener("click", (ev) => {
    ev.preventDefault();
    bpSave();
  });
  $("#bp-apply-provider-btn").addEventListener("click", () => bpApply("provider"));
  $("#bp-apply-team-btn").addEventListener("click", () => bpApply("team"));
  $("#bp-delete").addEventListener("click", bpDelete);
  bpWireCanvas();
}

function wireTeams() {
  const grid = $("#teams-grid");
  grid.addEventListener("change", async (ev) => {
    const el = ev.target;
    if (!el.dataset || !el.dataset.field) return;
    const card = el.closest(".team-card");
    if (!card) return;
    const teamId = card.dataset.team;
    const field = el.dataset.field;
    let body;
    if (field === "ctx_range_lo" || field === "ctx_range_hi") {
      let lo = Number(card.querySelector('[data-field="ctx_range_lo"]').value) || 0;
      let hi = Number(card.querySelector('[data-field="ctx_range_hi"]').value) || 0;
      if (hi && hi < lo) [lo, hi] = [hi, lo];
      body = { op: "update", name: teamId, cfg: { ctx_range: [lo, hi] } };
      const out = card.querySelector(".team-range output");
      if (out) out.textContent = `${lo ? fmtCtx(lo) : "0"} – ${hi ? fmtCtx(hi) : "不限"}`;
    } else {
      const value = field === "passthrough" ? el.checked : Number(el.value);
      body = { op: "update", name: teamId, cfg: { [field]: value } };
    }
    try {
      await jsonFetch("/api/ui/teams", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const out = el.closest(".team-row")?.querySelector("output");
      if (out && field === "ctx_min") out.textContent = fmtCtx(value);
      else if (out && field === "ctx_pref") out.textContent = `${value}%`;
      toast(`已更新 ${teamId} · ${field}${body.cfg.ctx_range ? "=" + body.cfg.ctx_range.join("-") : ""}`);
      if (field === "passthrough") refreshRegistry();
    } catch (err) {
      toast(`更新失败：${err.message}`, "error");
    }
  });
  grid.addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-act]");
    const card = ev.target.closest(".team-card");
    if (!btn || !card) return;
    const teamId = card.dataset.team;
    if (btn.dataset.act === "probe") {
      const out = card.querySelector(".team-probe-out");
      if (out) out.textContent = "探活中…";
      try {
        const r = await jsonFetch("/api/ui/teams", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ op: "probe", name: teamId }),
        });
        const res = r.results || [];
        const ok = res.filter((x) => x.ok).length;
        // 并发轮询可能已重渲卡片，await 后按 team id 重查节点再写
        const out2 = document.querySelector(`#teams-grid [data-team="${CSS.escape(teamId)}"] .team-probe-out`);
        if (out2) out2.textContent = res.length ? `${ok}/${res.length} 存活 · ${new Date().toTimeString().slice(0, 8)}` : "无成员";
        if (res.length) {
          const r2 = probeToast({ ok, total: res.length, failed: res.length - ok });
          toast(r2.message, r2.level);
        }
      } catch (err) {
        const out3 = document.querySelector(`#teams-grid [data-team="${CSS.escape(teamId)}"] .team-probe-out`);
        if (out3) out3.textContent = `探活失败：${err.message}`;
      }
      return;
    }
    if (btn.dataset.act === "manual") {
      try {
        await jsonFetch("/api/ui/teams", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ op: "manual", name: teamId }),
        });
        toast(`${teamId} 已锁定为手动（GP 刷新不再覆盖）`);
        refreshTeams();
      } catch (err) {
        toast(`锁定失败：${err.message}`, "error");
      }
    }
  });
  $("#teams-gp-propose").addEventListener("click", async () => {
    const hint = $("#teams-gp-hint");
    try {
      const r = await jsonFetch("/api/ui/gp/propose");
      hint.textContent = `提议 ${r.count} 组 · registry ${r.registry}`;
    } catch (err) {
      hint.textContent = `提议失败：${err.message}`;
    }
  });
  $("#teams-gp-apply").addEventListener("click", async () => {
    try {
      const r = await jsonFetch("/api/ui/gp/apply", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      toast(`GP 应用 ${r.applied?.length || 0} 组 · 跳过 ${r.skipped?.length || 0}`);
      refreshTeams();
      refreshRegistry();
    } catch (err) {
      toast(`GP 应用失败：${err.message}`, "error");
    }
  });
  $("#teams-gp-refresh").addEventListener("click", async () => {
    try {
      const r = await jsonFetch("/api/ui/gp/refresh", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      toast(`GP 刷新 · 新增 ${r.added?.length || 0} · 更新 ${r.updated?.length || 0} · 跳过 ${r.skipped_manual?.length || 0}`);
      refreshTeams();
    } catch (err) {
      toast(`GP 刷新失败：${err.message}`, "error");
    }
  });
}

export { BP_CLASSES, BP_CLASS_LABELS, BP_CLASS_SHORT, BP_KINDS, BP_KIND_LABELS, BP_NODE, BP_NODE_TIPS, BP_PRESET_LABELS, bpAddNode, bpApply, bpAutoLayout, bpClassLabel, bpClassShort, bpCollect, bpDelete, bpDeleteSel, bpEdgePath, bpEmptyState, bpFillForm, bpKindLabel, bpListHtml, bpNodeDef, bpNodeSummary, bpNodeSvg, bpPortPos, bpPreview, bpRender, bpRenderInspector, bpSave, bpScreenToGraph, bpState, bpValidate, bpWireCanvas, fillBpPresets, fillBpTargets, refreshBlueprints, renderBlueprints, wireBlueprints, wireTeams };
