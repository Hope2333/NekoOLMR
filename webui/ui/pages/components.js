/* 组件展示页：把设计基元按类别铺开，供逐主题核对。
   入口： #components（不进导航）。 */
import { $, esc, pill, statTile } from "../core.js";
import { emptyRow, skeleton, smoothPath } from "../../ui.js";
import { askConfirm, toast } from "../core.js";

let built = false;

const ICONS = [
  ["活动", '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>'],
  ["齿轮", '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.87-.34 1.7 1.7 0 0 0-1 1.55V21a2 2 0 1 1-4 0v-.09a1.7 1.7 0 0 0-1-1.55 1.7 1.7 0 0 0-1.87.34l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.7 1.7 0 0 0 .34-1.87 1.7 1.7 0 0 0-1.55-1H3a2 2 0 1 1 0-4h.09a1.7 1.7 0 0 0 1.55-1 1.7 1.7 0 0 0-.34-1.87l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.7 1.7 0 0 0 1.87.34H9a1.7 1.7 0 0 0 1-1.55V3a2 2 0 1 1 4 0v.09a1.7 1.7 0 0 0 1 1.55 1.7 1.7 0 0 0 1.87-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.7 1.7 0 0 0-.34 1.87V9a1.7 1.7 0 0 0 1.55 1H21a2 2 0 1 1 0 4h-.09a1.7 1.7 0 0 0-1.55 1z"/>'],
  ["搜索", '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>'],
  ["刷新", '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>'],
  ["立方", '<path d="M21 16V8l-9-5-9 5v8l9 5 9-5z"/><path d="M3.3 7.5 12 12l8.7-4.5M12 22V12"/>'],
  ["钥匙", '<circle cx="7.5" cy="15.5" r="4.5"/><path d="m10.7 12.3 9.3-9.3M17 5l2 2M14 8l2 2"/>'],
];

function tokenSwatches() {
  const cs = getComputedStyle(document.documentElement);
  const props = Array.from(cs).filter((n) => n.startsWith("--"));
  const probe = document.createElement("i");
  probe.style.display = "none";
  document.body.appendChild(probe);
  const resolve = (name) => {
    probe.style.color = "";
    probe.style.color = `var(${name})`;
    const out = getComputedStyle(probe).color;
    return /^rgb/.test(out) ? out : "";
  };
  const colors = [];
  for (const name of props) {
    const raw = cs.getPropertyValue(name).trim();
    if (!raw) continue;
    let v = raw;
    if (!/^(#[0-9a-f]{3,8}|rgb|hsl)/i.test(v)) v = resolve(name);
    if (!v) continue;
    colors.push([name, v]);
  }
  probe.remove();
  const groups = new Map();
  for (const [n, v] of colors) {
    const key = n.replace(/^--/, "").split("-")[0];
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push([n, v]);
  }
  return [...groups.entries()]
    .sort((a, b) => b[1].length - a[1].length)
    .map(([key, list]) => `
      <div class="comp-sec">
        <h3>${esc(key)} · ${list.length}</h3>
        <div class="swgrid">
          ${list.map(([n, v]) => `<div class="sw"><i style="background:var(${n})"></i><b title="${esc(n)}">${esc(n)}</b><small>${esc(v)}</small></div>`).join("")}
        </div>
      </div>`).join("");
}

function chartDemo() {
  const pts = [[0, 82], [40, 70], [80, 74], [120, 46], [160, 52], [200, 30], [240, 38], [280, 18], [320, 24]];
  const p = smoothPath(pts);
  const area = `${p} L320,120 L0,120 Z`;
  return `<svg viewBox="0 0 320 120" width="100%" height="120" role="img" aria-label="折线图示例">
    <defs><linearGradient id="cg" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="var(--primary)" stop-opacity=".28"/><stop offset="1" stop-color="var(--primary)" stop-opacity="0"/>
    </linearGradient></defs>
    <path d="${area}" fill="url(#cg)"/>
    <path d="${p}" fill="none" stroke="var(--primary)" stroke-width="2" stroke-linecap="round"/>
    <line x1="0" y1="36" x2="320" y2="36" stroke="var(--warning)" stroke-dasharray="4 4" stroke-width="1"/>
    ${pts.map(([x, y]) => `<circle cx="${x}" cy="${y}" r="2.2" fill="var(--primary)"/>`).join("")}
  </svg>`;
}

function render() {
  const host = $("#comp-root");
  if (!host) return;
  host.innerHTML = `
    <div class="comp-sec">
      <h3>色板（实时 token）</h3>
      <div class="comp-note">直接读 :root 计算值；换主题后重进本页刷新。</div>
      <div id="comp-swatches"></div>
    </div>

    <div class="comp-sec">
      <h3>按钮</h3>
      <div class="comp-card">
        <div class="comp-row">
          <button class="btn" type="button">次要按钮</button>
          <button class="btn primary" type="button">主按钮</button>
          <button class="btn icon" type="button" aria-label="刷新示例">${ICONS[3][1].replace("<path", '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path')}</svg></button>
          <button class="btn" type="button" disabled>禁用</button>
        </div>
      </div>
    </div>

    <div class="comp-sec">
      <h3>徽标 / 徽标族</h3>
      <div class="comp-card">
        <div class="comp-row">
          ${pill("默认")}${pill("在线", "ok")}${pill("警告", "warn")}${pill("错误", "err")}${pill("强调", "accent")}${pill("中性", "muted")}${pill("插件", "plugin")}
        </div>
        <div class="comp-row">
          <div class="seg" role="group" aria-label="分段示例">
            <span class="seg-hl" aria-hidden="true" style="left:3px;width:64px"></span>
            <button type="button" class="is-on">选项一</button>
            <button type="button">选项二</button>
            <button type="button">选项三</button>
          </div>
          <div class="pills" role="group" aria-label="筛选示例">${pill("全部", "is-on")}${pill("在线")}${pill("离线")}</div>
        </div>
        <div class="comp-note">选中态填充 = primary-fill；墨色按对比度自动取反。</div>
      </div>
    </div>

    <div class="comp-sec">
      <h3>磁贴</h3>
      <div class="stats">
        ${statTile({ label: "活跃模型", value: "45", foot: "本地 30 · 在线 15" })}
        ${statTile({ label: "24h 调用", value: "3,945", foot: "错误 25 · 0.6%" })}
        ${statTile({ label: "缓存命中", value: "62%", foot: "节省 18.4 万 tokens" })}
      </div>
    </div>

    <div class="comp-sec">
      <h3>图表</h3>
      <div class="comp-card">${chartDemo()}</div>
    </div>

    <div class="comp-sec">
      <h3>表格 / 空态</h3>
      <div class="comp-card">
        <div class="table-wrap"><table class="data">
          <thead><tr><th scope="col">名称</th><th scope="col">状态</th><th scope="col" class="ta-r">延迟</th></tr></thead>
          <tbody>
            <tr><td>sensenova-6.8-flash</td><td>${pill("在线", "ok")}</td><td class="ta-r mono">797ms</td></tr>
            <tr><td>agnes-3.0-flash</td><td>${pill("警告", "warn")}</td><td class="ta-r mono">1.4s</td></tr>
            <tr><td>gemini-2.5-flash</td><td>${pill("错误", "err")}</td><td class="ta-r mono">—</td></tr>
          </tbody>
        </table></div>
        <div class="table-wrap" style="margin-top:10px"><table class="data">
          <thead><tr><th scope="col">空态</th></tr></thead>
          <tbody>${emptyRow(1, "暂无数据")}</tbody>
        </table></div>
      </div>
    </div>

    <div class="comp-sec">
      <h3>表单 / 开关</h3>
      <div class="comp-card">
        <div class="comp-row">
          <input class="set-input" aria-label="文本示例" placeholder="文本输入" style="max-width:220px">
          <select class="set-input" aria-label="下拉示例" style="max-width:160px"><option>选项 A</option><option>选项 B</option></select>
          <label class="switch"><input type="checkbox" checked aria-label="开关示例"><i></i><span>开</span></label>
          <label class="comp-row" style="gap:6px"><input type="checkbox" aria-label="复选示例"> 复选项</label>
        </div>
        <div class="comp-row"><textarea class="set-input" aria-label="多行示例" rows="2" placeholder="多行文本"></textarea></div>
      </div>
    </div>

    <div class="comp-sec">
      <h3>骨架 / 反馈</h3>
      <div class="comp-card">
        <div class="comp-row">${skeleton(3)}</div>
        <div class="comp-row" style="margin-top:12px">
          <button class="btn" type="button" id="comp-toast">触发 toast</button>
          <button class="btn" type="button" id="comp-dialog">触发确认框</button>
        </div>
      </div>
    </div>

    <div class="comp-sec">
      <h3>图标（Lucide 轮廓）</h3>
      <div class="comp-card"><div class="comp-row">
        ${ICONS.map(([name, d]) => `<span title="${name}" style="display:inline-flex;gap:6px;align-items:center;font-size:12px"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${d}</svg>${name}</span>`).join("")}
      </div></div>
    </div>`;

  $("#comp-swatches").innerHTML = tokenSwatches();
  $("#comp-toast")?.addEventListener("click", () => toast("示例通知"));
  $("#comp-dialog")?.addEventListener("click", async () => {
    const ok = await askConfirm("示例确认框", "这是一个演示用的确认对话框，不会产生副作用。");
    toast(ok ? "已确认" : "已取消");
  });
}

export function refreshComponents() {
  if (!built) { built = true; render(); return; }
  render();
}