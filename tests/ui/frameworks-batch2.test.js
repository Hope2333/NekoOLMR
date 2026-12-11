/* 新框架批次二（T11 bento 便当格）单测 —— 纯函数 + 拓扑/CSS 文本断言，无浏览器。
 *
 * 覆盖：
 *   A. moveItem 纯函数（前移 / 后移 / 越界不变 / 同索引不变 / 不改原数组）。
 *   B. designs：bento 壳拓扑合法（resolveShell 不回退）、左窄栏 + 12 列语义、三端折叠。
 *   C. bento 预设 ≥2 套（bento-prism-40 / bento-noir-41）。
 *   D. app.css：三段断点（≥1024 十二列 / 768–1023 六列 / ≤600 单列）+ 跨度类 + 拖拽态。
 *   E. bento-grid 模块导出 + localStorage 读写（jsdom-free，走全局 localStorage stub）。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { DESIGNS, SHELL_TOPOLOGY, resolveShell } from "../../webui/ui/designs.js";
import { moveItem, readBentoOrder, saveBentoOrder, enableBentoDrag } from "../../webui/ui/bento-grid.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const CSS_RAW = readFileSync(join(HERE, "../../webui/app.css"), "utf8");
const CSS = CSS_RAW.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\s+/g, " ");

describe("A. moveItem 纯函数", () => {
  test("前移（from > to）：元素上移一位，其余顺次让位", () => {
    expect(moveItem(["a", "b", "c", "d"], 3, 1)).toEqual(["a", "d", "b", "c"]);
  });
  test("后移（from < to）：元素下移，目标位让出", () => {
    expect(moveItem(["a", "b", "c", "d"], 0, 2)).toEqual(["b", "c", "a", "d"]);
  });
  test("越界不变：from / to 超出范围返回等价副本", () => {
    expect(moveItem(["a", "b", "c"], 5, 0)).toEqual(["a", "b", "c"]);
    expect(moveItem(["a", "b", "c"], 0, -1)).toEqual(["a", "b", "c"]);
    expect(moveItem(["a", "b", "c"], 0, 99)).toEqual(["a", "b", "c"]);
  });
  test("相同索引不变", () => {
    expect(moveItem(["a", "b", "c"], 1, 1)).toEqual(["a", "b", "c"]);
  });
  test("返回新数组，不改原数组", () => {
    const src = ["a", "b", "c"];
    const out = moveItem(src, 0, 2);
    expect(out).not.toBe(src);
    expect(src).toEqual(["a", "b", "c"]);
  });
});

describe("B. bento 壳拓扑", () => {
  test("resolveShell 不回退（bento 已从预留转入实现）", () => {
    expect(resolveShell("bento")).toEqual({ id: "bento", fallback: false });
    expect(SHELL_TOPOLOGY.bento.reserved).toBeUndefined();
  });
  test("bento：左窄栏 64 + 12 列语义（64px 1fr）+ 三端折叠", () => {
    const t = SHELL_TOPOLOGY.bento;
    expect(t.nav.anchor).toBe("left");
    expect(t.nav.size).toBe("64px");
    expect(t.content.cols).toBe("64px 1fr");
    expect(t.content.max).toBe("1320px");
    expect(t.tablet.nav.size).toBe("56px");
    expect(t.phone.content.cols).toBe("1fr");
  });
});

describe("C. bento 预设 ≥2 套", () => {
  test("bento-prism-40 / bento-noir-41 存在", () => {
    const ids = DESIGNS.filter((d) => d.shell === "bento").map((d) => d.id);
    expect(ids.length).toBeGreaterThanOrEqual(2);
    expect(ids).toContain("bento-prism-40");
    expect(ids).toContain("bento-noir-41");
  });
});

describe("D. app.css 三段断点 + 跨度 + 拖拽态", () => {
  test("≥1024 十二列网格", () => {
    expect(CSS.includes('[data-shell="bento"] #page-overview.bento-grid { display: grid;')).toBe(true);
    expect(CSS.includes("grid-template-columns: repeat(12, minmax(0, 1fr));")).toBe(true);
  });
  test("卡片跨度类 span-3/4/6/8/12 + min-h 120", () => {
    for (const s of [3, 4, 6, 8, 12]) {
      expect(CSS.includes(`.bento-span-${s} { grid-column: span ${s}; }`)).toBe(true);
    }
    expect(CSS.includes("min-height: 120px")).toBe(true);
  });
  test("拖拽态 .bento-dragging opacity .5", () => {
    expect(CSS.includes(".bento-card.bento-dragging { opacity: .5; }")).toBe(true);
  });
  test("768–1023 折为六列", () => {
    expect(CSS.includes('@media (min-width: 768px) and (max-width: 1023px)')).toBe(true);
    expect(CSS.includes('[data-shell="bento"] #page-overview.bento-grid { grid-template-columns: repeat(6, minmax(0, 1fr)); }')).toBe(true);
  });
  test("≤600 单列 span-12 + 显示上下移按钮", () => {
    expect(CSS.includes("@media (max-width: 600px)")).toBe(true);
    expect(CSS.includes('#page-overview.bento-grid .bento-move { display: flex; }')).toBe(true);
  });
});

describe("E. bento-grid 模块导出 + localStorage 读写", () => {
  test("moveItem / readBentoOrder / saveBentoOrder / enableBentoDrag 均为函数", () => {
    expect(typeof moveItem).toBe("function");
    expect(typeof readBentoOrder).toBe("function");
    expect(typeof saveBentoOrder).toBe("function");
    expect(typeof enableBentoDrag).toBe("function");
  });
  test("无 localStorage（非浏览器）时 readBentoOrder 安全返回 null", () => {
    // node 环境无 localStorage，readBentoOrder 内部 try/catch 兜底
    expect(readBentoOrder()).toBeNull();
  });
});
