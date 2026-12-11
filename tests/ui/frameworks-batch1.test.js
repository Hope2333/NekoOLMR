/* 新框架批次一（T9 terminal-dense / T10 palette）单测 —— 纯函数 + 拓扑/CSS 文本断言，无浏览器。
 *
 * 覆盖：
 *   A. filterCommands 纯函数（空查询 / 大小写不敏感子串 / 无匹配 / 保留顺序）。
 *   B. designs 两壳拓扑合法（resolveShell 不回退）、五槽/三端字段、关键尺寸。
 *   C. 两壳预设各 ≥2 套（DESIGNS）。
 *   D. app.css 断点规则字符串（terminal-dense 主栅格 / inspector 折叠 / ≤600 隐藏 chrome；palette 居中 1100）。
 *   E. 命令面板模块导出 createPalette / mountCommandPalette。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { DESIGNS, SHELL_TOPOLOGY, resolveShell } from "../../webui/ui/designs.js";
import { filterCommands, createPalette, mountCommandPalette } from "../../webui/ui/command-palette.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const CSS_RAW = readFileSync(join(HERE, "../../webui/app.css"), "utf8");
/* 归一空白，便于做选择器+声明块的整串匹配 */
const CSS = CSS_RAW.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\s+/g, " ");

const SAMPLE = [
  { id: "nav:overview", label: "总览", group: "页面" },
  { id: "nav:models", label: "模型", group: "页面" },
  { id: "action:theme", label: "切换主题", group: "动作", keywords: "theme dark light" },
];

describe("A. filterCommands 纯函数", () => {
  test("空查询返回全量（副本）", () => {
    const out = filterCommands("", SAMPLE);
    expect(out.length).toBe(3);
    expect(out).not.toBe(SAMPLE); // 返回副本，不改原数组
    expect(filterCommands("   ", SAMPLE).length).toBe(3);
  });
  test("大小写不敏感子串匹配 label / id / keywords", () => {
    expect(filterCommands("模型", SAMPLE).map((c) => c.id)).toEqual(["nav:models"]);
    expect(filterCommands("THEME", SAMPLE).map((c) => c.id)).toEqual(["action:theme"]);
    expect(filterCommands("nav:", SAMPLE).length).toBe(2);
  });
  test("无匹配返回空数组", () => {
    expect(filterCommands("zzz-不存在", SAMPLE)).toEqual([]);
  });
  test("保留原顺序", () => {
    expect(filterCommands("", SAMPLE).map((c) => c.id)).toEqual(["nav:overview", "nav:models", "action:theme"]);
  });
});

describe("B. 两壳拓扑", () => {
  test("resolveShell 不回退（两壳均为合法拓扑）", () => {
    expect(resolveShell("terminal-dense")).toEqual({ id: "terminal-dense", fallback: false });
    expect(resolveShell("palette")).toEqual({ id: "palette", fallback: false });
  });
  test("terminal-dense：左列 48 + 右 inspector 280 + modal overlay + 三端齐全", () => {
    const t = SHELL_TOPOLOGY["terminal-dense"];
    expect(t.nav.anchor).toBe("left");
    expect(t.nav.size).toBe("48px");
    expect(t.content.cols).toBe("48px 1fr");
    expect(t.aside.size).toBe("280px");
    expect(t.overlay.mode).toBe("modal");
    expect(t.tablet.nav.size).toBe("48px");
    expect(t.phone.nav.anchor).toBe("bottom");
    expect(t.phone.content.cols).toBe("1fr");
  });
  test("palette：nav 隐藏 + 内容居中 1100 + 三端 nav 全隐藏", () => {
    const t = SHELL_TOPOLOGY.palette;
    expect(t.nav.display).toBe("none");
    expect(t.content.cols).toBe("1fr");
    expect(t.content.max).toBe("1100px");
    expect(t.tablet.nav.display).toBe("none");
    expect(t.phone.nav.display).toBe("none");
  });
});

describe("C. 两壳预设各 ≥2 套", () => {
  test("terminal-dense 预设 ≥2", () => {
    const ids = DESIGNS.filter((d) => d.shell === "terminal-dense").map((d) => d.id);
    expect(ids.length).toBeGreaterThanOrEqual(2);
    expect(ids).toContain("terminal-dense-mint-36");
  });
  test("palette 预设 ≥2", () => {
    const ids = DESIGNS.filter((d) => d.shell === "palette").map((d) => d.id);
    expect(ids.length).toBeGreaterThanOrEqual(2);
    expect(ids).toContain("palette-paper-38");
  });
});

describe("D. app.css 断点规则", () => {
  test("terminal-dense 桌面主栅格 48px 1fr", () => {
    expect(CSS.includes('[data-shell="terminal-dense"] .shell { grid-template-columns: 48px 1fr; }')).toBe(true);
  });
  test("terminal-dense statusline h26 mono 11 / keyhint h24 / inspector 280", () => {
    expect(CSS.includes('[data-shell="terminal-dense"] .statusline {')).toBe(true);
    expect(CSS.includes("height: 26px")).toBe(true);
    expect(CSS.includes('[data-shell="terminal-dense"] .keyhint {')).toBe(true);
    expect(CSS.includes("height: 24px")).toBe(true);
    expect(CSS.includes('[data-shell="terminal-dense"] .inspector {')).toBe(true);
    expect(CSS.includes("width: 280px")).toBe(true);
  });
  test("tablet 块 inspector 折叠（display:none）", () => {
    expect(CSS.includes('[data-shell="terminal-dense"] .inspector { display: none; }')).toBe(true);
  });
  test("≤600 隐藏 statusline/keyhint 且 rail 变底栏", () => {
    expect(CSS.includes('[data-shell="terminal-dense"] .statusline, [data-shell="terminal-dense"] .keyhint { display: none; }')).toBe(true);
    expect(CSS.includes("bottom: 0; top: auto")).toBe(true);
  });
  test("表格行高 28 / 12px mono", () => {
    expect(CSS.includes("--dense-row")).toBe(true);
    expect(CSS.includes("font-family: var(--mono)")).toBe(true);
  });
  test("palette 无侧栏 + 内容居中 1100", () => {
    expect(CSS.includes('[data-shell="palette"] .rail { display: none; }')).toBe(true);
    expect(CSS.includes("max-width: 1100px")).toBe(true);
  });
});

describe("E. 命令面板模块导出", () => {
  test("createPalette / mountCommandPalette 都是函数", () => {
    expect(typeof createPalette).toBe("function");
    expect(typeof mountCommandPalette).toBe("function");
  });
});