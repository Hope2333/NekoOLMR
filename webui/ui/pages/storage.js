/* 设置 → 系统：存储与缓存管理 + 关于（分级展开）。
 * 后端：GET/POST /api/ui/storage、GET /api/ui/about（数据全部来自接口，不自造）。
 * 纯逻辑（fmtBytes / fmtAge / fmtUptime / parseZfsDetail / describeCompression）导出供单测。 */
import { $, esc, jsonFetch, toast } from "../core.js";

let storageCache = null;
let aboutCache = null;
let aboutLevel = 0; // 0=简版 1=git 2=补丁 3=运行

/* ------------------------------------------------------------- 纯函数 */

const BYTE_UNITS = ["B", "KB", "MB", "GB", "TB", "PB"];

// 十进制（1000 进制）容量，单位取到 PB；与 zfs used/logicalused 展示口径一致。
function fmtBytes(n) {
  const v = Number(n);
  if (!Number.isFinite(v) || v <= 0) return "0 B";
  let i = 0;
  let x = v;
  while (x >= 1000 && i < BYTE_UNITS.length - 1) {
    x /= 1000;
    i += 1;
  }
  const dec = i === 0 ? 0 : x < 10 ? 2 : 1;
  return `${x.toFixed(dec)} ${BYTE_UNITS[i]}`;
}

// unix 秒时间戳 → 距今「N 天前 / N 小时前 / N 分钟前」；空值给「—」。
function fmtAge(ts, nowSec) {
  const v = Number(ts);
  if (!Number.isFinite(v) || v <= 0) return "—";
  const now = Number.isFinite(Number(nowSec)) ? Number(nowSec) : Date.now() / 1000;
  const s = Math.max(0, Math.floor(now - v));
  if (s < 60) return "刚刚";
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`;
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`;
  return `${Math.floor(s / 86400)} 天前`;
}

// 运行时长秒 → "3d 4h 5m" / "2h 5m" / "5m 3s" / "8s"。
function fmtUptime(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d) return `${d}d ${h}h ${m}m`;
  if (h) return `${h}h ${m}m`;
  if (m) return `${m}m ${s % 60}s`;
  return `${s}s`;
}

// zfs get -Hp stdout："值\t属性名" 每行一条 → 对象（数字转 Number）。
function parseZfsDetail(stdout) {
  const out = {};
  if (typeof stdout !== "string") return out;
  for (const line of stdout.split(/\r?\n/)) {
    if (!line.trim()) continue;
    const parts = line.split("\t");
    if (parts.length < 2) continue;
    const key = parts[1] ? parts[1].trim() : "";
    const val = parts[0] ? parts[0].trim() : "";
    if (!key || !val) continue;
    const n = Number(val);
    out[key] = Number.isFinite(n) ? n : val;
  }
  return out;
}

// 把压缩探测 detail 解析成一行可读文案；解析不出返回空串（调用方回退 <pre>）。
function describeCompression(detail, fstype) {
  if (!detail || typeof detail !== "object") return "";
  const fst = String(fstype || "").toLowerCase();
  if (fst === "zfs") {
    const d = parseZfsDetail(detail.stdout || "");
    const parts = [];
    if (Number.isFinite(d.compressratio) && d.compressratio) parts.push(`压缩比 ${d.compressratio}`);
    if (Number.isFinite(d.used) && d.used) parts.push(`已用 ${fmtBytes(d.used)}`);
    if (Number.isFinite(d.logicalused) && d.logicalused) parts.push(`逻辑 ${fmtBytes(d.logicalused)}`);
    return parts.join(" · ");
  }
  if (fst === "btrfs") {
    const text = typeof detail.stdout === "string" ? detail.stdout : "";
    const total = text.split(/\r?\n/).find((l) => /^TOTAL/i.test(l.trim()));
    return total ? total.replace(/\s+/g, " ").trim() : "";
  }
  return "";
}

// 目标数量列：按 kind 取有的那个计数字段。
function targetCount(t) {
  if (!t) return "—";
  const kind = String(t.kind || "files");
  const n = Number(t[kind] ?? t.files ?? t.lines ?? t.entries);
  if (!Number.isFinite(n)) return "—";
  const unit = kind === "lines" ? "行" : kind === "entries" ? "条" : "个文件";
  return `${n.toLocaleString("en-US")} ${unit}`;
}

/* ------------------------------------------------------------- 存储渲染 */

function renderFs(fs) {
  const total = Number(fs?.total_bytes) || 0;
  const used = Number(fs?.used_bytes) || 0;
  const free = Number(fs?.free_bytes) || 0;
  const pct = total > 0 ? Math.min(100, Math.max(0, (used / total) * 100)) : 0;
  return `<div class="storage-fs">
    <div class="storage-fs-line"><b class="mono">${esc(fs?.fstype || "unknown")}</b>
      <span class="storage-dot" aria-hidden="true">·</span> 挂载 <span class="mono">${esc(fs?.mount || "—")}</span>
      <span class="storage-dot" aria-hidden="true">·</span>
      <span class="mono tabular">${fmtBytes(used)} / ${fmtBytes(total)}</span>
      <span class="storage-dot" aria-hidden="true">·</span> 可用 <span class="mono tabular">${fmtBytes(free)}</span>
    </div>
    <div class="storage-bar" role="progressbar" aria-label="磁盘用量" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct.toFixed(1)}">
      <span style="width:${pct.toFixed(1)}%"></span>
    </div>
    <div class="hint mono storage-path">${esc(fs?.path || "")}</div>
  </div>`;
}

function renderTargets(targets) {
  const rows = (targets || [])
    .map((t) => {
      const can = t.clearable !== false;
      return `<tr class="storage-trow">
        <td class="storage-label"><b>${esc(t.label || t.id)}</b><small class="mono">${esc(t.path || "")}</small></td>
        <td class="mono tabular">${fmtBytes(t.bytes)}</td>
        <td class="mono tabular">${esc(targetCount(t))}</td>
        <td class="mono tabular">${esc(fmtAge(t.oldest))}</td>
        <td class="storage-actions">${can ? `<button type="button" class="btn" data-prune="${esc(t.id)}">释放过期</button>` : '<span class="hint">只读</span>'}</td>
      </tr>`;
    })
    .join("");
  return `<div class="storage-table-wrap"><table class="storage-table">
    <thead><tr><th>目标</th><th>大小</th><th>数量</th><th>最旧</th><th></th></tr></thead>
    <tbody>${rows || '<tr><td colspan="5" class="hint">无可清理目标</td></tr>'}</tbody>
  </table></div>`;
}

function renderExperimental(ex) {
  const e = ex || {};
  const avail = e.available === true;
  const badge = avail ? '<span class="storage-badge ok">可用</span>' : '<span class="storage-badge mute">不可用</span>';
  const desc = describeCompression(e.detail, e.fstype);
  let detailHtml = "";
  const raw = e.detail && typeof e.detail.stdout === "string" ? e.detail.stdout.trim() : "";
  if (desc) {
    detailHtml = `<div class="storage-comp mono tabular">${esc(desc)}</div>`;
  } else if (raw) {
    detailHtml = `<pre class="storage-pre">${esc(raw)}</pre>`;
  }
  return `<section class="set-sec storage-exp" id="storage-exp">
    <h4>透明压缩 <span class="storage-tag">实验性</span></h4>
    <div class="storage-exp-head"><b class="mono">${esc(e.fstype || "unknown")}</b> ${badge}
      <span class="hint">${esc(e.note || "")}</span></div>
    ${detailHtml}
  </section>`;
}

function renderStorage(d) {
  const host = $("#storage-body");
  if (!host) return;
  if (!d || !d.fs) {
    host.innerHTML = '<div class="hint">存储信息读取失败</div>';
    return;
  }
  host.innerHTML = `${renderFs(d.fs)}
    ${renderTargets(d.targets)}
    <div class="storage-toolbar"><button type="button" class="btn danger" data-prune="all">全部释放过期</button></div>
    ${renderExperimental(d.experimental)}`;
}

async function refreshStorage() {
  const host = $("#storage-body");
  if (!host) return;
  try {
    const d = await jsonFetch("/api/ui/storage");
    storageCache = d;
    renderStorage(d);
  } catch {
    host.innerHTML = '<div class="hint">存储信息读取失败</div>';
  }
}

/* ------------------------------------------------------------- 关于渲染 */

function levelBlock(level, d) {
  const g = d.git || {};
  const p = d.patches || {};
  const u = d.uncommitted || {};
  const r = d.runtime || {};
  if (level === 1) {
    const dirty = g.dirty ? '<span class="storage-badge warn">有未提交改动</span>' : "";
    return `<div class="about-block" data-lvl="1">
      <h5>版本</h5>
      <div class="about-kv"><span>提交</span><span class="mono"><button type="button" class="about-copy" data-copy="${esc(g.short || "")}" title="复制完整 SHA">${esc(g.short || "—")}</button></span></div>
      <div class="about-kv"><span>分支</span><span class="mono">${esc(g.branch || "—")}</span></div>
      <div class="about-kv"><span>描述</span><span class="mono">${esc(g.describe || "—")}</span></div>
      <div class="about-kv"><span>时间</span><span class="mono">${esc(g.date || "—")}</span></div>
      <div class="about-kv"><span>提交说明</span><span>${esc(g.subject || "—")} ${dirty}</span></div>
    </div>`;
  }
  if (level === 2) {
    const rows = (p.recent || [])
      .slice(0, 10)
      .map((c) => `<li class="about-patch"><span class="mono tabular">${esc(c.hash || "")}</span>
        <span class="mono tabular">${esc(c.date || "")}</span><span>${esc(c.subject || "")}</span></li>`)
      .join("");
    const files = (u.files || []).map((f) => `<li class="mono">${esc(f)}</li>`).join("");
    return `<div class="about-block" data-lvl="2">
      <h5>补丁 / 变更</h5>
      <div class="hint">最近 ${esc(String(p.count ?? 0))} 次提交 · 未提交 ${esc(String(u.count ?? 0))} 项</div>
      <ul class="about-list">${rows || '<li class="hint">无</li>'}</ul>
      ${files ? `<ul class="about-list about-files">${files}</ul>` : ""}
    </div>`;
  }
  if (level === 3) {
    return `<div class="about-block" data-lvl="3">
      <h5>运行与构建</h5>
      <div class="about-kv"><span>Python</span><span class="mono">${esc(r.python || "—")}</span></div>
      <div class="about-kv"><span>启动时间</span><span class="mono">${esc(r.started_at ? new Date(r.started_at * 1000).toLocaleString("zh-CN") : "—")}</span></div>
      <div class="about-kv"><span>已运行</span><span class="mono tabular">${esc(fmtUptime(r.uptime_s))}</span></div>
      <div class="about-kv"><span>远端</span><span class="mono">${esc(d.git?.remote || "—")}</span></div>
      <div class="about-kv"><span>完整 SHA</span><span class="mono">${esc(d.git?.commit || "—")}</span></div>
    </div>`;
  }
  return "";
}

function renderAbout(d) {
  const host = $("#about-body");
  if (!host) return;
  if (!d) {
    host.innerHTML = '<div class="hint">关于信息读取失败</div>';
    return;
  }
  const open = aboutLevel > 0;
  const blocks = [];
  for (let i = 1; i <= aboutLevel; i += 1) blocks.push(levelBlock(i, d));
  host.innerHTML = `<div class="about-card${open ? " is-open" : " is-center"}" id="about-card">
    <button type="button" class="about-hero" id="about-hero" aria-expanded="${open ? "true" : "false"}" aria-controls="about-more">
      <span class="about-name">${esc(d.name || "NekoOLMR")}</span>
      <span class="about-version mono tabular">${esc(d.version || "—")}</span>
      <span class="about-hint">${open ? "点击收起" : "点击展开 · 查看版本详情"}</span>
    </button>
    <div class="about-more" id="about-more"${open ? "" : " hidden"}>${blocks.join("")}</div>
    <div class="about-actions">
      ${open ? '<button type="button" class="btn" data-about="next">展开更多</button><button type="button" class="btn" data-about="collapse">收起</button>' : '<button type="button" class="btn" data-about="next">展开更多</button>'}
      <button type="button" class="btn" data-about="refresh">刷新</button>
    </div>
  </div>`;
}

async function refreshAbout() {
  const host = $("#about-body");
  if (!host) return;
  if (aboutCache) {
    renderAbout(aboutCache);
    return;
  }
  try {
    aboutCache = await jsonFetch("/api/ui/about");
    renderAbout(aboutCache);
  } catch {
    host.innerHTML = '<div class="hint">关于信息读取失败</div>';
  }
}

/* --------------------------------------------------------------- 交互 */

async function prune(target, btn) {
  if (!target) return;
  if (btn) {
    if (btn.disabled) return;
    btn.disabled = true;
  }
  try {
    const r = await jsonFetch("/api/ui/storage", {
      method: "POST",
      body: JSON.stringify({ op: "prune", target }),
    });
    if (r && r.storage) {
      storageCache = r.storage;
      renderStorage(r.storage);
    } else {
      await refreshStorage();
    }
    toast(`已释放 ${fmtBytes(r?.freed_bytes)}`, "ok");
  } catch {
    toast("释放失败", "error");
    if (btn) btn.disabled = false;
  }
}

function setLevel(next) {
  aboutLevel = ((next % 4) + 4) % 4;
  renderAbout(aboutCache);
}

function wireStorage() {
  const storageSec = $("#storage-sec");
  storageSec?.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-prune]");
    if (btn) {
      prune(btn.dataset.prune, btn);
      return;
    }
    if (ev.target.closest("[data-refresh-storage]")) refreshStorage();
  });

  const aboutSec = $("#about-sec");
  aboutSec?.addEventListener("click", async (ev) => {
    const copy = ev.target.closest("[data-copy]");
    if (copy) {
      const text = copy.dataset.copy || "";
      try {
        await navigator.clipboard.writeText(text);
        toast("已复制 SHA", "ok");
      } catch {
        toast("复制失败", "error");
      }
      return;
    }
    if (ev.target.closest("#about-hero")) {
      setLevel(aboutLevel + 1);
      return;
    }
    const act = ev.target.closest("[data-about]")?.dataset.about;
    if (act === "next") setLevel(aboutLevel + 1);
    else if (act === "collapse") setLevel(0);
    else if (act === "refresh") {
      aboutCache = null;
      refreshAbout();
    }
  });
  aboutSec?.addEventListener("keydown", (ev) => {
    if (!ev.target.closest("#about-hero")) return;
    if (ev.key === "Enter" || ev.key === " " || ev.key === "Spacebar") {
      ev.preventDefault();
      setLevel(aboutLevel + 1);
    }
  });
}

export {
  describeCompression, fmtAge, fmtBytes, fmtUptime, parseZfsDetail, targetCount,
  refreshAbout, refreshStorage, renderAbout, renderStorage, wireStorage,
};
