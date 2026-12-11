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
