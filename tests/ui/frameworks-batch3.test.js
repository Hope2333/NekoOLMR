/* 新框架批次三（T12 hud 监控台）单测 —— 纯函数 + 拓扑/CSS 文本断言，无浏览器。
 *
 * 覆盖：
 *   A. hudLampState 纯函数（ok / slow / fail / idle 四态映射 + 不改输入）。
 *   B. designs：hud 壳拓扑合法（resolveShell 不回退）、顶部满幅导航语义、三端折叠。
 *   C. hud 预设 ≥2 套（hud-prism-42 / hud-noir-43）。
 *   D. app.css：三段断点（≥1024 四列 KPI + 两列灯墙 / 768–1023 两列灯墙 / ≤600 单列灯墙 + KPI 2×2）
 *      + 48px tabular 数字 + 120×28 sparkline + 8px 方灯 + 四状态机。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { DESIGNS, SHELL_TOPOLOGY, resolveShell } from "../../webui/ui/designs.js";
import { hudLampState } from "../../webui/ui/hud.js";
import { isZen, toggleZen } from "../../webui/ui/focus.js";

/** 假 body/classList：验证 toggleZen 纯函数只动这一个类。 */
function fakeBody() {
  const set = new Set();
  return {
    classList: {
      contains: (c) => set.has(c),
      add: (c) => set.add(c),
      remove: (c) => set.delete(c),
      toggle: (c, on) => { if (on === undefined) { set.has(c) ? set.delete(c) : set.add(c); } else if (on) set.add(c); else set.delete(c); return set.has(c); },
    },
    get _set() { return set; },
  };
}

const HERE = dirname(fileURLToPath(import.meta.url));
const CSS_RAW = readFileSync(join(HERE, "../../webui/app.css"), "utf8");
const CSS = CSS_RAW.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\s+/g, " ");

describe("A. hudLampState 纯函数（四态映射）", () => {
  test("probe 正常 + state ok → is-ok / ok", () => {
    expect(hudLampState({ state: "ok", probe: { ok: true, ms: 42 } }))
      .toEqual({ cls: "is-ok", label: "ok" });
  });
  test("probe 正常但 degraded / cooling → is-slow / slow", () => {
    expect(hudLampState({ state: "degraded", probe: { ok: true, ms: 900 } }).cls).toBe("is-slow");
    expect(hudLampState({ state: "cooling", probe: { ok: true, ms: 900 } }).label).toBe("slow");
  });
  test("probe 不可达 / state fail → is-fail / fail", () => {
    expect(hudLampState({ state: "ok", probe: { ok: false, status: 502 } }).cls).toBe("is-fail");
    expect(hudLampState({ state: "fail", probe: { ok: true, ms: 5 } }).label).toBe("fail");
  });
  test("无 probe → is-idle / 未探", () => {
    expect(hudLampState({ state: "idle" })).toEqual({ cls: "is-idle", label: "未探" });
    expect(hudLampState({ state: "idle", probe: null }).cls).toBe("is-idle");
  });
  test("纯函数：不修改入参对象", () => {
    const src = { state: "ok", probe: { ok: true, ms: 1 } };
    hudLampState(src);
    expect(src).toEqual({ state: "ok", probe: { ok: true, ms: 1 } });
  });
});

describe("B. hud 壳拓扑", () => {
  test("resolveShell 不回退（hud 已实现，非预留）", () => {
    expect(resolveShell("hud")).toEqual({ id: "hud", fallback: false });
    expect(SHELL_TOPOLOGY.hud.reserved).toBeUndefined();
  });
  test("hud：顶部满幅导航 + 满幅内容 + 三端折叠", () => {
    const t = SHELL_TOPOLOGY.hud;
    expect(t.nav.anchor).toBe("top");
    expect(t.nav.pos).toBe("sticky");
    expect(t.content.cols).toBe("1fr");
    expect(t.content.rows).toBe("auto 1fr");
    expect(t.phone.content.cols).toBe("1fr");
  });
});

describe("C. hud 预设 ≥2 套", () => {
  test("hud-prism-42 / hud-noir-43 存在", () => {
    const ids = DESIGNS.filter((d) => d.shell === "hud").map((d) => d.id);
    expect(ids.length).toBeGreaterThanOrEqual(2);
    expect(ids).toContain("hud-prism-42");
    expect(ids).toContain("hud-noir-43");
  });
});

describe("D. app.css 三段断点 + hud 组件", () => {
  test("≥1024：四列 KPI + 两列灯墙", () => {
    expect(CSS.includes('[data-shell="hud"] .hud-kpis { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));')).toBe(true);
    expect(CSS.includes('[data-shell="hud"] .hud-wall { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));')).toBe(true);
  });
  test("48px tabular 大数字 + 12px 标签", () => {
    expect(CSS.includes(".hud-num { font-size: 48px;")).toBe(true);
    expect(CSS.includes("font-variant-numeric: tabular-nums;")).toBe(true);
    expect(CSS.includes(".hud-label { font-size: 12px;")).toBe(true);
  });
  test("120×28 sparkline + 8px 方灯", () => {
    expect(CSS.includes(".hud-spark { width: 120px; height: 28px;")).toBe(true);
    expect(CSS.includes(".lamp-dot { width: 8px; height: 8px;")).toBe(true);
  });
  test("四状态机 is-ok/is-slow/is-fail/is-idle 均有着色与文本色", () => {
    for (const s of ["is-ok", "is-slow", "is-fail", "is-idle"]) {
      expect(CSS.includes(`.hud-lamp.${s} .lamp-dot`)).toBe(true);
      expect(CSS.includes(`.hud-lamp.${s} .lamp-state`)).toBe(true);
    }
  });
  test("768–1023 灯墙两列 + ≤600 灯墙单列且 KPI 2×2", () => {
    expect(CSS.includes("@media (min-width: 768px) and (max-width: 1023px)")).toBe(true);
    expect(CSS.includes('@media (max-width: 600px)')).toBe(true);
    expect(CSS.includes('[data-shell="hud"] .hud-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }')).toBe(true);
    expect(CSS.includes('[data-shell="hud"] .hud-wall { grid-template-columns: 1fr; }')).toBe(true);
  });
});

/* T13 broadsheet（报版 · 多栏） —— 追加批次 */
describe("E. broadsheet 壳拓扑 + 预设", () => {
  test("resolveShell(broadsheet) 不回退；nav=top + content 多栏语义", () => {
    expect(resolveShell("broadsheet")).toEqual({ id: "broadsheet", fallback: false });
    const t = SHELL_TOPOLOGY.broadsheet;
    expect(t.nav.anchor).toBe("top");
    expect(t.nav.pos).toBe("sticky");
    expect(t.content.cols).toBe("1fr");
  });
  test("broadsheet-paper-44 / broadsheet-slate-45 存在", () => {
    const ids = DESIGNS.filter((d) => d.shell === "broadsheet").map((d) => d.id);
    expect(ids.length).toBeGreaterThanOrEqual(2);
    expect(ids).toContain("broadsheet-paper-44");
    expect(ids).toContain("broadsheet-slate-45");
  });
});

describe("F. app.css broadsheet 多栏 + masthead", () => {
  test("桌面 3 栏 + 列分隔线（column-count / column-rule）", () => {
    expect(CSS.includes('[data-shell="broadsheet"] .page {')).toBe(true);
    expect(CSS.includes("column-count: 3; column-gap: 32px; column-rule: var(--rule);")).toBe(true);
  });
  test("表格/图片 break-inside: avoid 防撕裂", () => {
    expect(CSS.includes("break-inside: avoid;")).toBe(true);
    expect(CSS.includes('[data-shell="broadsheet"] .page table,')).toBe(true);
  });
  test("首字下沉 ::first-letter + 衬线 26px 标题", () => {
    expect(CSS.includes("::first-letter")).toBe(true);
    expect(CSS.includes("font-size: 26px; line-height: 1.15;")).toBe(true);
  });
  test("三端断点：≤1023 两栏、≤600 单栏 + masthead 左对齐", () => {
    expect(CSS.includes('[data-shell="broadsheet"] .page { column-count: 2;')).toBe(true);
    expect(CSS.includes("column-count: 1; column-gap: 0; column-rule: none;")).toBe(true);
    expect(CSS.includes('[data-shell="broadsheet"] .rail { align-items: flex-start;')).toBe(true);
  });
});

/* T14 focus（单内容居中 · 专注模式） —— 追加批次 */
describe("G. focus 壳拓扑 + 预设", () => {
  test("resolveShell(focus) 不回退；nav=left 200 + 内容 max 720", () => {
    expect(resolveShell("focus")).toEqual({ id: "focus", fallback: false });
    const t = SHELL_TOPOLOGY.focus;
    expect(t.nav.anchor).toBe("left");
    expect(t.nav.size).toBe("200px");
    expect(t.content.max).toBe("720px");
    expect(t.content.cols).toBe("200px 1fr");
  });
  test("focus-paper-46 / focus-mint-47 存在", () => {
    const ids = DESIGNS.filter((d) => d.shell === "focus").map((d) => d.id);
    expect(ids).toContain("focus-paper-46");
    expect(ids).toContain("focus-mint-47");
    expect(DESIGNS.length).toBe(47);
  });
});

describe("H. app.css focus 单内容居中 + 专注模式", () => {
  test("内容列 max-width 720 + padding-inline 24 + 纯 --surface 无卡片边框", () => {
    expect(CSS.includes('[data-shell="focus"] .page { max-width: 720px;')).toBe(true);
    expect(CSS.includes("padding: 40px 24px 96px;")).toBe(true);
    expect(CSS.includes("background: var(--surface);")).toBe(true);
    expect(CSS.includes("border: 0;")).toBe(true);
  });
  test("标题 28px + 正文 15px/1.7", () => {
    expect(CSS.includes('[data-shell="focus"] h1,')).toBe(true);
    expect(CSS.includes("font-size: 28px;")).toBe(true);
    expect(CSS.includes("font-size: 15px; line-height: 1.7;")).toBe(true);
  });
  test("专注模式：nav display:none + 左上 24px 热区", () => {
    expect(CSS.includes("body.focus-zen .rail { display: none; }")).toBe(true);
    expect(CSS.includes(".focus-zone {")).toBe(true);
    expect(CSS.includes("width: 24px; height: 24px;")).toBe(true);
    expect(CSS.includes("body.focus-zen .focus-zone { display: block; }")).toBe(true);
  });
  test("≤600 nav 默认收起 + 内容 padding 16", () => {
    expect(CSS.includes('@media (max-width: 600px)')).toBe(true);
    expect(CSS.includes('[data-shell="focus"] .page { padding: 24px 16px 80px; }')).toBe(true);
  });
});

describe("I. toggleZen 纯函数", () => {
  test("toggle 开 → 关，返回布尔", () => {
    const body = fakeBody();
    expect(toggleZen(body)).toBe(true);
    expect(isZen(body)).toBe(true);
    expect(toggleZen(body)).toBe(false);
    expect(isZen(body)).toBe(false);
  });
  test("只动 focus-zen 一个类，不改其它类", () => {
    const body = fakeBody();
    body.classList.add("persisted");
    toggleZen(body);
    expect(body.classList.contains("focus-zen")).toBe(true);
    expect(body.classList.contains("persisted")).toBe(true);
    toggleZen(body);
    expect(body.classList.contains("focus-zen")).toBe(false);
    expect(body._set.size).toBe(1);
  });
  test("无入参 / null 不抛错", () => {
    expect(() => toggleZen(null)).not.toThrow();
    expect(isZen(null)).toBe(false);
  });
});
