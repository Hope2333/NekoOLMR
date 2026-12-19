// 配置编辑器三模式：蓝图（节点图，由 blueprints.js 负责）/ 积木 / 文本。
// 三模式共享 state.bpGraph + ctx 输入；本模块负责模式切换、积木编辑、文本编辑器。
import { $, $$, esc, escBlockMeta, jsonFetch, positionMtabInd, state, toast } from "../core.js";
import { bpRender, bpPreview } from "./blueprints.js";

const CMODES = ["graph", "blocks", "text"];
const MODE_HINTS = {
  graph: "蓝图：拖连线定义触发 → 动作链；对冲 / 预算 / 限流为修饰器",
  blocks: "积木：粗粒度块按顺序连成动作链，点积木改参数",
  text: "文本：直接编辑 JSON，含高亮/补全/手册/诊断；Agent 可接管",
};

function cfgMode() {
  const m = localStorage.getItem("neko.cfgMode") || "graph";
  return CMODES.includes(m) ? m : "graph";
}

function setCfgMode(m) {
  if (!CMODES.includes(m)) return;
  // 离开文本模式时把脏编辑写回 spec，避免"改了没应用→切走→保存丢失"的假象。
  if (state.cfgMode === "text" && m !== "text" && state.cfgTextDirty) applyTextIfDirty();
  localStorage.setItem("neko.cfgMode", m);
  state.cfgMode = m;
  for (const btn of $$("#cfg-modes .mtab")) {
    const on = btn.dataset.cmode === m;
    btn.classList.toggle("is-on", on);
    btn.setAttribute("aria-selected", String(on));
  }
  for (const pane of $$(".cfg-pane")) pane.hidden = pane.dataset.cpane !== m;
  const hint = $("#cfg-mode-hint");
  if (hint) hint.textContent = MODE_HINTS[m];
  requestAnimationFrame(() => positionMtabInd());
  if (m === "blocks") renderBlocks();
  if (m === "text") syncTextFromGraph();
}

// 解析 textarea JSON 并应用；返回是否成功（不弹 toast，供切换时静默调用）。
function applyTextIfDirty() {
  const ta = $("#cfg-textarea");
  if (!ta) return false;
  try {
    const spec = JSON.parse(ta.value);
    applySpec(spec);
    state.cfgTextDirty = false;
    if (state.cfgMode !== "text") setCfgMode(state.cfgMode);
    return true;
  } catch (e) {
    toast(`文本应用失败：${e.message}`, "error");
    return false;
  }
}

// ---------------------------------------------------------------- 共享 spec <-> 文本
function collectSpec() {
  const g = state.bpGraph || { nodes: [], edges: [] };
  const lo = Number($("#bp-ctx-lo")?.value || 0);
  const hi = Number($("#bp-ctx-hi")?.value || 0);
  const spec = {
    label: $("#bp-name")?.value || "",
    hint: $("#bp-desc")?.value || "",
    ctx_range: [lo, hi],
    graph: JSON.parse(JSON.stringify(g)),
  };
  // 派生字段随文本一并展示（供人类阅读/Agent 接管）；写入时以 graph 为准编译。
  const extra = state.cfgExtra;
  if (extra) {
    if (extra.retry) spec.retry = JSON.parse(JSON.stringify(extra.retry));
    if (extra.limits) spec.limits = JSON.parse(JSON.stringify(extra.limits));
    if (extra.notify) spec.notify = JSON.parse(JSON.stringify(extra.notify));
  }
  return spec;
}

function applySpec(spec) {
  if (!spec || typeof spec !== "object") return;
  if (Array.isArray(spec.ctx_range) && spec.ctx_range.length === 2) {
    if ($("#bp-ctx-lo")) $("#bp-ctx-lo").value = spec.ctx_range[0] ?? 0;
    if ($("#bp-ctx-hi")) $("#bp-ctx-hi").value = spec.ctx_range[1] ?? 0;
  }
  if (spec.label !== undefined && $("#bp-name")) $("#bp-name").value = spec.label;
  if (spec.hint !== undefined && $("#bp-desc")) $("#bp-desc").value = spec.hint;
  if (spec.graph && Array.isArray(spec.graph.nodes)) {
    state.bpGraph = JSON.parse(JSON.stringify(spec.graph));
    // 文本模式权威：同步派生字段，供再次切回文本时完整展示
    state.cfgExtra = { retry: spec.retry || {}, limits: spec.limits || {}, notify: spec.notify || {} };
    bpRender();
    bpPreview();
  }
}

// ---------------------------------------------------------------- 积木模式
const BLOCK_META = {
  trigger: { ico: "T", title: "触发器", props: [["classes", "错误类(逗号分隔)", "text"]] },
  condition: { ico: "?", title: "条件", props: [["key", "字段", "text"], ["op", "操作", "text"], ["value", "值", "text"]] },
  action: { ico: "A", title: "动作", props: [["kind", "动作", "select:retry|next_provider|stop|strip_and_retry|blacklist_model|notify"], ["wait_ms", "等待ms", "number"], ["max", "最大次数", "number"]] },
  hedge: { ico: "H", title: "对冲", props: [["n", "路数", "number"], ["delay_ms", "错峰ms", "number"]] },
  budget: { ico: "B", title: "预算", props: [["max_wall_s", "墙钟秒", "number"], ["max_waves", "最大轮", "number"], ["max_parallel", "并行上限", "number"]] },
  limits: { ico: "L", title: "限流", props: [["rpm", "RPM", "number"], ["tpm", "TPM", "number"], ["concurrency", "并发", "number"]] },
};

function nodeSub(n) {
  const p = n.props || {};
  if (n.type === "action") return `${p.kind || "retry"} · wait=${p.wait_ms ?? 0}`;
  if (n.type === "trigger") return (p.classes || []).join(",") || "全部错误类";
  if (n.type === "hedge") return `n=${p.n || 2} delay=${p.delay_ms || 0}ms`;
  if (n.type === "budget") return `${p.max_wall_s || 0}s / ${p.max_waves || 0}轮`;
  if (n.type === "limits") return `rpm=${p.rpm || 0} c=${p.concurrency || 0}`;
  return Object.entries(p).map(([k, v]) => `${k}=${v}`).join(" ");
}

function renderBlocks() {
  const host = $("#cfg-blocks");
  if (!host) return;
  const g = state.bpGraph || { nodes: [], edges: [] };
  const nodes = g.nodes || [];
  if (!nodes.length) {
    host.innerHTML = `<div class="empty hint">还没有积木。选类型后点「添加积木」开始。</div>`;
    return;
  }
  const CONNECTOR = '<div class="cfg-chain" aria-hidden="true"><span class="line"></span><span class="arrow">↓</span></div>';
  host.innerHTML = nodes.map((n, i) => {
    const meta = BLOCK_META[n.type] || { ico: "?", title: String(n.type ?? "?"), props: [] };
    const em = escBlockMeta(meta, esc);
    const sel = state.cfgBlockSel === n.id;
    const props = sel ? `<div class="cfg-block-props">${meta.props.map(([k, label, typ]) => {
      const val = (n.props || {})[k] ?? "";
      let input;
      if (typ.startsWith("select:")) {
        const opts = typ.slice(7).split("|").map(o => `<option value="${esc(o)}"${o === val ? " selected" : ""}>${esc(o)}</option>`).join("");
        input = `<select data-bk="${esc(k)}">${opts}</select>`;
      } else {
        input = `<input type="${typ}" data-bk="${esc(k)}" value="${esc(String(val))}">`;
      }
      return `<label>${esc(label)} ${input}</label>`;
    }).join("")}</div>` : "";
    return `<div class="cfg-block${sel ? " is-sel" : ""}" data-bid="${esc(n.id)}">
      <span class="cfg-blk-ico">${em.ico}</span>
      <div class="cfg-blk-main"><div class="cfg-blk-title">${em.title} #${i + 1}</div><div class="cfg-blk-sub">${esc(nodeSub(n))}</div></div>
      <div class="cfg-blk-ops">
        <button class="mini" type="button" data-bop="up" title="上移"${i === 0 ? " disabled" : ""}>↑</button>
        <button class="mini" type="button" data-bop="down" title="下移"${i === nodes.length - 1 ? " disabled" : ""}>↓</button>
        <button class="mini" type="button" data-bop="del" title="删除">×</button>
      </div>${props}</div>`;
  }).join(CONNECTOR);
}

function mutateBlocks(fn) {
  const g = state.bpGraph || { nodes: [], edges: [] };
  fn(g);
  // 按节点顺序重建连线（积木=线性链）
  g.edges = g.nodes.slice(0, -1).map((n, i) => ({ from: `${n.id}:out`, to: `${g.nodes[i + 1].id}:in` }));
  state.bpGraph = g;
  renderBlocks();
  bpRender();
  bpPreview();
}

function wireBlocks() {
  $("#cfg-block-add")?.addEventListener("click", () => {
    const type = $("#cfg-block-type")?.value || "action";
    const id = `n${Date.now().toString(36)}`;
    const defaults = {
      trigger: { classes: ["rate_limit", "server", "timeout"] },
      condition: { key: "ctx", op: ">=", value: "8192" },
      action: { kind: "retry", wait_ms: 0, max: -1 },
      hedge: { n: 2, delay_ms: 320 },
      budget: { max_wall_s: 120, max_waves: 120, max_parallel: 4 },
      limits: { rpm: 60, concurrency: 2 },
    };
    const x = 40 + (state.bpGraph?.nodes?.length || 0) * 30;
    mutateBlocks(g => g.nodes.push({ id, type, x, y: 60, props: defaults[type] || {} }));
    state.cfgBlockSel = id;
    renderBlocks();
  });
  $("#cfg-blocks")?.addEventListener("click", ev => {
    const blk = ev.target.closest(".cfg-block");
    if (!blk) return;
    const id = blk.dataset.bid;
    const bop = ev.target.closest("[data-bop]")?.dataset.bop;
    if (bop) {
      ev.stopPropagation();
      if (bop === "del") {
        mutateBlocks(g => { g.nodes = g.nodes.filter(n => n.id !== id); });
        if (state.cfgBlockSel === id) state.cfgBlockSel = null;
      } else if (bop === "up" || bop === "down") {
        mutateBlocks(g => {
          const i = g.nodes.findIndex(n => n.id === id);
          const j = bop === "up" ? i - 1 : i + 1;
          if (i >= 0 && j >= 0 && j < g.nodes.length) [g.nodes[i], g.nodes[j]] = [g.nodes[j], g.nodes[i]];
        });
      }
      return;
    }
    state.cfgBlockSel = state.cfgBlockSel === id ? null : id;
    renderBlocks();
  });
  $("#cfg-blocks")?.addEventListener("change", ev => {
    const field = ev.target.dataset.bk;
    if (!field) return;
    const id = ev.target.closest(".cfg-block")?.dataset.bid;
    const n = (state.bpGraph?.nodes || []).find(n => n.id === id);
    if (!n) return;
    const meta = BLOCK_META[n.type] || { props: [] };
    const typ = (meta.props.find(p => p[0] === field) || [])[2] || "text";
    let val = ev.target.value;
    if (typ === "number") val = Number(val);
    else if (field === "classes") val = String(val).split(",").map(s => s.trim()).filter(Boolean);
    mutateBlocks(() => { n.props[field] = val; });
  });
}

// ---------------------------------------------------------------- 文本编辑器（高亮/补全/手册/诊断）
function escJson(s) {
  return esc(s).replace(/&quot;/g, '"');
}

function highlight(json) {
  // 轻量 JSON 高亮：键 / 字符串 / 数字 / 布尔
  return esc(json)
    .replace(/(&quot;(?:[^&]|&(?!quot;))*?&quot;)(\s*:)/g, '<span class="tok-key">$1</span>$2')
    .replace(/:(\s*)(&quot;[^&]*?&quot;)/g, ':$1<span class="tok-str">$2</span>')
    .replace(/:(\s*)(-?\d+(?:\.\d+)?)/g, ':$1<span class="tok-num">$2</span>')
    .replace(/:(\s*)(true|false|null)/g, ':$1<span class="tok-bool">$2</span>');
}

let cfgDiagTimer = null;
let cfgHoveredKey = "";
let cfgCompItems = [];
let cfgCompTimer = 0;
let cfgCompIndex = 0;

function textSpec() {
  // 文本模式只暴露「配置」：graph/retry/limits/notify/ctx_range。
  // label、hint、id、$schema、$ui 等属于蓝图/积木的外观与元信息，由编辑器生成，不进文本。
  const s = collectSpec();
  delete s.label;
  delete s.hint;
  return s;
}

function syncTextFromGraph() {
  const ta = $("#cfg-textarea");
  if (!ta || !state.cfgTextDirty) {
    if (ta) ta.value = JSON.stringify(textSpec(), null, 2);
  }
  refreshHighlight();
  refreshGutter();
  cfgLint();
}

function refreshHighlight() {
  const ta = $("#cfg-textarea");
  const pre = $("#cfg-highlight");
  if (!ta || !pre) return;
  pre.innerHTML = highlight(ta.value) + "\n";
  pre.scrollTop = ta.scrollTop;
  pre.scrollLeft = ta.scrollLeft;
}

function refreshGutter() {
  const ta = $("#cfg-textarea");
  const gutter = $("#cfg-gutter");
  if (!ta || !gutter) return;
  const n = ta.value.split("\n").length;
  const errLines = new Set((state.cfgDiag || []).filter(d => d.severity === "error").map(d => d.line));
  gutter.innerHTML = Array.from({ length: n }, (_, i) => {
    const ln = i + 1;
    return `<div class="${errLines.has(ln) ? "ln-err" : ""}">${ln}</div>`;
  }).join("");
}

async function cfgLint() {
  const ta = $("#cfg-textarea");
  const box = $("#cfg-diag");
  if (!ta || !box) return;
  try {
    const data = await jsonFetch("/api/ui/config/lint", { method: "POST", body: JSON.stringify({ text: ta.value }) });
    state.cfgDiag = data.diagnostics || [];
    const ds = state.cfgDiag;
    if (!ds.length) {
      box.innerHTML = `<span class="dg-ok">✓ 配置合法</span>`;
    } else {
      box.innerHTML = ds.slice(0, 6).map(d =>
        `<div class="dg-${d.severity === "error" ? "err" : "warn"}">${d.line}:${d.col} ${esc(d.message)}</div>`
      ).join("") + (ds.length > 6 ? `<div class="hint">…还有 ${ds.length - 6} 条</div>` : "");
    }
    refreshGutter();
  } catch (err) {
    box.innerHTML = `<span class="dg-err">校验请求失败：${esc(err.message)}</span>`;
  }
}

function caretPos(ta) {
  return ta.selectionStart ?? ta.value.length;
}

function keyAtPoint(ta, line) {
  const lines = ta.value.split("\n");
  const pick = (ln) => {
    const m = ln.match(/"([\w.-]+)"\s*:/);
    return m ? m[1] : "";
  };
  if (line < 0 || line >= lines.length) return "";
  let k = pick(lines[line]);
  if (k) return k;
  for (let i = line; i >= 0 && i > line - 40; i--) {
    k = pick(lines[i]);
    if (k) return k;
  }
  return "";
}

function keyPathAtCaret(ta) {
  const pos = caretPos(ta);
  const prefix = ta.value.slice(0, pos);
  const m = prefix.match(/("[\w.]+")\s*:\s*$/);
  if (m) return m[1].replace(/"/g, "");
  // 光标在值里：找最近的 "key":
  const rev = [...prefix].reverse().join("");
  const m2 = rev.match(/^\s*:\s*"([\w.]+)"/);
  if (m2) return m2[1].split(".").reverse().join(".");
  return "";
}

async function showCompletion() {
  const ta = $("#cfg-textarea");
  const pop = $("#cfg-complete");
  if (!ta || !pop) return;
  try {
    const data = await jsonFetch("/api/ui/config/complete", {
      method: "POST", body: JSON.stringify({ text: ta.value, pos: caretPos(ta) }),
    });
    cfgCompItems = data.items || [];
    cfgCompIndex = 0;
    if (!cfgCompItems.length) { pop.hidden = true; return; }
    renderCompletion();
    const p2 = caretPos(ta), pre2 = ta.value.slice(0, p2);
    positionPopup(pop, ta, { line: pre2.split("\n").length - 1, col: p2 - (pre2.lastIndexOf("\n") + 1) });
    pop.hidden = false;
  } catch (_) { pop.hidden = true; }
}

function renderCompletion() {
  const pop = $("#cfg-complete");
  if (!pop) return;
  pop.innerHTML = cfgCompItems.map((it, i) =>
    `<button type="button" class="cmp-item${i === cfgCompIndex ? " is-on" : ""}" data-ci="${i}">
      <span class="cmp-kind">${esc(it.kind)}</span><span>${esc(it.label)}</span>
      <span class="cmp-doc">${esc(it.doc || "")}</span></button>`
  ).join("");
}

function cfgLineHeight(ta) {
  return parseFloat(getComputedStyle(ta).lineHeight) || 20;
}

function caretXY(ta) {
  // 等宽字体：用行号 × 行高 + 列 × 字宽 计算光标位置，避免镜像层在某些浏览器下偏移
  const cs = getComputedStyle(ta);
  const lh = cfgLineHeight(ta);
  const canvas = caretXY._c || (caretXY._c = document.createElement("canvas"));
  const ctx = canvas.getContext("2d");
  ctx.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
  const cw = ctx.measureText("0000000000").width / 10 || 7.8;
  const pos = caretPos(ta);
  const pre = ta.value.slice(0, pos);
  const line = pre.split("\n").length - 1;
  const col = pos - (pre.lastIndexOf("\n") + 1);
  const padT = parseFloat(cs.paddingTop) || 0;
  const padL = parseFloat(cs.paddingLeft) || 0;
  return { x: padL + col * cw - ta.scrollLeft, y: padT + line * lh - ta.scrollTop, lh };
}

function positionPopup(el, ta, opts = {}) {
  // 调用方给定行/列（行号从 0 起）；这里只做像素换算，避免各处算法不一致
  const cs = getComputedStyle(ta);
  const lh = cfgLineHeight(ta);
  const padT = parseFloat(cs.paddingTop) || 0;
  const padL = parseFloat(cs.paddingLeft) || 0;
  const canvas = caretXY._c || (caretXY._c = document.createElement("canvas"));
  const ctx = canvas.getContext("2d");
  ctx.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
  const cw = ctx.measureText("0000000000").width / 10 || 7.8;
  const line = Math.max(0, opts.line || 0);
  const col = Math.max(0, opts.col || 0);
  const tr = ta.getBoundingClientRect();
  const lineTop = tr.top + padT + line * lh - ta.scrollTop;
  const lineBot = lineTop + lh;
  let left = tr.left + padL + col * cw - ta.scrollLeft;
  const w = Math.min(el.offsetWidth || 260, Math.min(460, window.innerWidth - 24));
  left = Math.max(8, Math.min(left, window.innerWidth - w - 8));
  const h = el.offsetHeight || (opts.handbook ? 96 : 160);
  let top;
  if (opts.handbook) {
    top = lineTop - h - 10;                 // 与当前行留 10px 间距，避免遮字
    if (top < 8) top = lineBot + 10;
  } else {
    top = lineBot + 4;
    if (top + h > window.innerHeight - 8) top = lineTop - h - 4;
  }
  top = Math.max(8, Math.min(top, window.innerHeight - h - 8));   // 始终落在视口内
  const set = (k, v) => el.style.setProperty(k, v, "important");
  set("position", "fixed");
  set("left", Math.round(left) + "px");
  set("top", Math.round(top) + "px");
  set("max-width", w + "px");
  set("z-index", "80");
}

function applyCompletion(idx) {
  const ta = $("#cfg-textarea");
  const it = cfgCompItems[idx];
  if (!ta || !it) return;
  const pos = caretPos(ta);
  const before = ta.value.slice(0, pos);
  const after = ta.value.slice(pos);
  // 删除当前未完成的词干
  const stem = before.match(/[\w.]*$/)?.[0] || "";
  const start = pos - stem.length;
  const insert = it.insert;
  ta.value = ta.value.slice(0, start) + insert + after;
  const np = start + insert.length;
  ta.setSelectionRange(np, np);
  $("#cfg-complete").hidden = true;
  state.cfgTextDirty = true;
  refreshHighlight(); refreshGutter(); cfgLint();
  ta.focus();
}

async function showHandbook(key, line) {
  const box = $("#cfg-hover");
  const ta = $("#cfg-textarea");
  if (!box || !ta || !key) { if (box) box.hidden = true; return; }
  try {
    const hb = await jsonFetch(`/api/ui/config/handbook?key=${encodeURIComponent(key)}`);
    if (!hb.found) { box.hidden = true; return; }
    box.innerHTML = `<div class="hv-title">${esc(hb.title)} <span class="hv-type">${esc(hb.type)}</span></div>
      <div class="hv-doc">${esc(hb.doc)}</div>`;
    positionPopup(box, ta, { handbook: true, line: Math.max(0, line | 0), col: 0 });
    box.hidden = false;
  } catch (_) { box.hidden = true; }
}

function wireText() {
  const ta = $("#cfg-textarea");
  if (!ta) return;
  ta.addEventListener("input", () => {
    state.cfgTextDirty = true;
    refreshHighlight(); refreshGutter();
    clearTimeout(cfgDiagTimer);
    cfgDiagTimer = setTimeout(cfgLint, 350);
    // 编辑中实时给备选：刚输入 " 或 { 或 , 时自动弹出
    const ch = ta.value[caretPos(ta) - 1];
    if (ch === '"' || ch === "{" || ch === ",") { clearTimeout(cfgCompTimer); cfgCompTimer = setTimeout(showCompletion, 120); }
  });
  ta.addEventListener("scroll", () => {
    const pre = $("#cfg-highlight");
    const gutter = $("#cfg-gutter");
    if (pre) { pre.scrollTop = ta.scrollTop; pre.scrollLeft = ta.scrollLeft; }
    if (gutter) gutter.scrollTop = ta.scrollTop;
  });
  ta.addEventListener("keydown", ev => {
    const pop = $("#cfg-complete");
    if (ev.key === "Tab") {
      if (!pop.hidden) { ev.preventDefault(); applyCompletion(cfgCompIndex); return; }
      // 有选区时缩进；无选区时放行 Tab，让键盘用户可移出 textarea（避免焦点陷阱）
      if (ta.selectionStart !== ta.selectionEnd) {
        ev.preventDefault();
        const s = ta.selectionStart; ta.value = ta.value.slice(0, s) + "  " + ta.value.slice(ta.selectionEnd); ta.setSelectionRange(s + 2, s + 2);
        state.cfgTextDirty = true; refreshHighlight();
      }
      return;
    }
    if (!pop.hidden) {
      if (ev.key === "ArrowDown") { ev.preventDefault(); cfgCompIndex = (cfgCompIndex + 1) % cfgCompItems.length; renderCompletion(); return; }
      if (ev.key === "ArrowUp") { ev.preventDefault(); cfgCompIndex = (cfgCompIndex - 1 + cfgCompItems.length) % cfgCompItems.length; renderCompletion(); return; }
      if (ev.key === "Enter") { ev.preventDefault(); applyCompletion(cfgCompIndex); return; }
      if (ev.key === "Escape") { pop.hidden = true; return; }
    }
    // 补全触发：Alt+/（Ctrl+Space 会被输入法/系统截获）；Ctrl+Shift+Space 兼容保留
    if (ev.key === "/" && ev.altKey) { ev.preventDefault(); showCompletion(); return; }
    if (ev.key === " " && (ev.ctrlKey || ev.metaKey) && ev.shiftKey) { ev.preventDefault(); showCompletion(); return; }
    if (ev.key === "." && caretPos(ta) > 0) setTimeout(showCompletion, 10);
  });
  $("#cfg-complete")?.addEventListener("mousedown", ev => {
    const it = ev.target.closest("[data-ci]");
    if (it) { ev.preventDefault(); applyCompletion(Number(it.dataset.ci)); }
  });
  let mmRaf = 0;
  let mmEv = null;
  ta.addEventListener("mousemove", ev => {
    mmEv = ev;
    if (mmRaf) return;
    mmRaf = requestAnimationFrame(() => {
      mmRaf = 0;
      const e = mmEv;
      if (!e) return;
      const rect = ta.getBoundingClientRect();
      const y = e.clientY - rect.top + ta.scrollTop;
      const line = Math.floor(y / cfgLineHeight(ta));
      const lines = ta.value.split("\n");
      if (line < 0 || line >= lines.length) return;
      const key = keyAtPoint(ta, line);
      if (key && key !== cfgHoveredKey) { cfgHoveredKey = key; showHandbook(key, line); }
    });
  });
  $("#cfg-text-format")?.addEventListener("click", () => {
    try { ta.value = JSON.stringify(JSON.parse(ta.value), null, 2); state.cfgTextDirty = true; refreshHighlight(); refreshGutter(); cfgLint(); }
    catch (e) { toast(`格式化失败：${e.message}`, "error"); }
  });
  $("#cfg-text-lint")?.addEventListener("click", cfgLint);
  $("#cfg-text-apply")?.addEventListener("click", () => {
    if (applyTextIfDirty()) toast("文本已应用到当前配置，可继续用蓝图/积木编辑");
  });
}

// ---------------------------------------------------------------- 接线
function wireConfigModes() {
  for (const btn of $$("#cfg-modes .mtab")) {
    btn.addEventListener("click", () => setCfgMode(btn.dataset.cmode));
  }
  wireBlocks();
  wireText();
  setCfgMode(cfgMode());
}

export { wireConfigModes, setCfgMode, collectSpec, applySpec };
