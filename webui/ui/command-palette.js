/* 命令面板（terminal-dense / palette 两壳共用）——纯函数与 DOM 分离。
 *
 * 本模块不 import core.js（避免 ES module 循环依赖）；宿主能力（页面跳转/主题/探活）
 * 由 core.js 在组装命令源 `_commandList()` 时以 command.action 形式注入。
 *
 * 导出：
 *   filterCommands(q, list)        纯函数，可单测：按 label/id/group/keywords 子串大小写不敏感过滤。
 *   createPalette(opts)            行内搜索条用：绑定已存在的 input + results 容器，返回 { render }。
 *   mountCommandPalette(opts)      全屏 overlay 用：注入 modal DOM，返回 { open, close, toggle }。
 */

/* ---------------- 纯函数：过滤 ----------------
 * list 元素契约：{ id, label, group, action?, keywords? }
 * 空查询返回全量副本；无匹配返回 []；保留原顺序。 */
export function filterCommands(q, list) {
  const src = Array.isArray(list) ? list : [];
  const query = String(q == null ? "" : q).trim().toLowerCase();
  if (!query) return src.slice();
  return src.filter((c) => {
    if (!c) return false;
    const hay = `${c.label || ""} ${c.id || ""} ${c.group || ""} ${c.keywords || ""}`.toLowerCase();
    return hay.includes(query);
  });
}

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}

/** 把过滤后的命令渲染进 results 容器（可选分组）。返回当前可见项数组。 */
function renderResults(results, list, q, grouped, cursor) {
  const matched = filterCommands(q, list);
  results.innerHTML = "";
  if (!matched.length) {
    results.append(el("div", "palette-empty", "无匹配 · Esc 清空"));
    return { items: [], nodes: [] };
  }
  let cursorNode = null;
  const nodes = [];
  let idx = 0;
  if (grouped) {
    const groups = new Map();
    for (const c of matched) {
      const g = c.group || "其他";
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g).push(c);
    }
    for (const [g, items] of groups) {
      results.append(el("div", "palette-group", g));
      for (const c of items) {
        const row = makeRow(c, idx === cursor);
        if (idx === cursor) cursorNode = row;
        results.append(row);
        nodes.push(row);
        idx++;
      }
    }
  } else {
    for (const c of matched) {
      const row = makeRow(c, idx === cursor);
      if (idx === cursor) cursorNode = row;
      results.append(row);
      nodes.push(row);
      idx++;
    }
  }
  if (cursorNode?.scrollIntoView) cursorNode.scrollIntoView({ block: "nearest" });
  return { items: matched, nodes };
}

function makeRow(cmd, on) {
  const row = el("div", "palette-item" + (on ? " is-on" : ""));
  row.setAttribute("role", "option");
  row.dataset.id = cmd.id || "";
  row.append(el("span", "palette-label", cmd.label));
  if (cmd.group) row.append(el("span", "palette-tag", cmd.group));
  return row;
}

/* ---------------- 行内搜索条面板（palette 壳顶部搜索） ----------------
 * opts: { input, results, list, grouped, onRun(cmd), onEscape() }
 * 返回 { render, setList, close }。渲染读取当前 input.value。 */
export function createPalette(opts = {}) {
  const { input, results } = opts;
  if (!input || !results) return { render() {}, setList() {}, close() {} };
  let list = opts.list || [];
  let cursor = 0;

  function render() {
    const r = renderResults(results, list, input.value, opts.grouped, cursor);
    _items = r.items;
    _nodes = r.nodes;
  }
  let _items = [];
  let _nodes = [];

  function move(delta) {
    if (!_items.length) return;
    cursor = (cursor + delta + _items.length) % _items.length;
    render();
  }
  function run() {
    const c = _items[cursor];
    if (!c) return;
    if (opts.onRun) opts.onRun(c);
    else if (c.action) c.action();
  }

  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); move(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); move(-1); }
    else if (e.key === "Enter") { e.preventDefault(); run(); }
    else if (e.key === "Escape") { e.preventDefault(); opts.onEscape && opts.onEscape(); }
  });
  input.addEventListener("input", () => { cursor = 0; });

  return {
    render,
    setList(next) { list = next || []; cursor = 0; render(); },
    close() { results.hidden = true; },
  };
}

/* ---------------- 全屏 overlay 命令面板（⌘K，两壳共用） ----------------
 * opts: { commands, onRun(cmd) }
 * 返回 { open, close, toggle }。 */
export function mountCommandPalette(opts = {}) {
  const commands = opts.commands || [];
  let list = commands;
  let cursor = 0;
  let _items = [];
  let root = null;
  let input = null;
  let results = null;

  function build() {
    root = el("div", "cmd-modal");
    root.setAttribute("role", "dialog");
    root.setAttribute("aria-modal", "true");
    root.setAttribute("aria-label", "命令面板");
    root.hidden = true;
    const backdrop = el("div", "cmd-modal-backdrop");
    const panel = el("div", "cmd-modal-panel");
    input = el("input", "cmd-modal-input");
    input.type = "text";
    input.placeholder = "输入命令 / 页面 / 动作…";
    input.setAttribute("aria-label", "命令过滤");
    input.autocomplete = "off";
    input.spellcheck = false;
    results = el("div", "cmd-modal-results");
    results.setAttribute("role", "listbox");
    panel.append(input, results);
    root.append(backdrop, panel);
    document.body.append(root);

    backdrop.addEventListener("click", close);
    input.addEventListener("input", () => { cursor = 0; render(); });
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") { e.preventDefault(); move(1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); move(-1); }
      else if (e.key === "Enter") { e.preventDefault(); run(); }
      else if (e.key === "Escape") { e.preventDefault(); close(); }
    });
    // Enter/点击行执行
    results.addEventListener("click", (e) => {
      const row = e.target.closest(".palette-item");
      if (!row) return;
      const i = _items.findIndex((c) => (c.id || "") === row.dataset.id);
      if (i >= 0) { cursor = i; run(); }
    });
  }

  function render() {
    const r = renderResults(results, list, input.value, true, cursor);
    _items = r.items;
  }
  function move(delta) {
    if (!_items.length) return;
    cursor = (cursor + delta + _items.length) % _items.length;
    render();
  }
  function run() {
    const c = _items[cursor];
    if (!c) return;
    close();
    if (opts.onRun) opts.onRun(c);
    else if (c.action) c.action();
  }
  function open() {
    if (!root) build();
    cursor = 0;
    input.value = "";
    root.hidden = false;
    render();
    requestAnimationFrame(() => input.focus());
  }
  function close() {
    if (root) root.hidden = true;
  }
  function toggle() {
    if (root && !root.hidden) close();
    else open();
  }

  return { open, close, toggle, setList(next) { list = next || []; } };
}