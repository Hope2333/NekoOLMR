/* 八壳 × 三端（桌面≥1024 / 平板768-1023 / 手机<768）结构断言 —— 纯 CSS 规则解析，无浏览器。
 *
 * 24 组断言（8 壳 × 3 端）逐一核对 app.css 里对应视口块的「结构关键属性」：
 *   导航栏宽度 / 定位（sticky·fixed·static）/ 显示状态（display）。
 * 桌面块 = @media (min-width:841px)；平板块 = @media (min-width:768px) and (max-width:1023px)；
 * 手机块 = @media (max-width:767px)。规则按出现顺序后写胜出（层叠），故取「最后一条命中规则」。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const HERE = dirname(fileURLToPath(import.meta.url));
const CSS = readFileSync(join(HERE, "../../webui/app.css"), "utf8");

const VIEWPORTS = {
  desktop: { media: "@media (min-width: 841px)", width: 1440 },
  tablet: { media: "@media (min-width: 768px) and (max-width: 1023px)", width: 834 },
  phone: { media: "@media (max-width: 767px)", width: 390 },
};

/** 抽出所有匹配 media 的 @media 块正文并拼接（app.css 里同一 media 可能出现多次）。
 * 只取顶层块（不被更深 @media 包裹的那层）。 */
function blockFor(media) {
  const out = [];
  let from = 0;
  for (;;) {
    const i = CSS.indexOf(media, from);
    if (i === -1) break;
    let depth = 0;
    let start = -1;
    for (let j = i; j < CSS.length; j++) {
      const c = CSS[j];
      if (c === "{") {
        depth++;
        if (depth === 1) start = j + 1;
      } else if (c === "}") {
        depth--;
        if (depth === 0) { out.push(CSS.slice(start, j)); from = j + 1; break; }
      }
    }
    if (start === -1) throw new Error(`媒体查询块未闭合：${media}`);
  }
  if (out.length === 0) throw new Error(`未找到媒体查询块：${media}`);
  return stripComments(out.join("\n"));
}

/** 去掉 /* ... *\/ 注释（注释里的花括号会干扰深度扫描）。 */
function stripComments(css) {
  return css.replace(/\/\*[\s\S]*?\*\//g, "");
}

/** 媒体块内所有命中 `sel` 的声明体，按出现顺序（后者覆盖前者）。
 * block 是已剥掉外层 @media 花括号的正文。每个 { 计 +1、每个 } 计 −1；
 * 只在 depth===0 遇到「{」时识别规则，取其配对「}」之间的正文。 */
function rulesFor(block, sel) {
  const out = [];
  let depth = 0;
  let selStart = 0;
  let ruleOpen = -1;
  for (let i = 0; i < block.length; i++) {
    const c = block[i];
    if (c === "{") {
      if (depth === 0) {
        const selector = block.slice(selStart, i).trim();
        if (selector === sel) ruleOpen = i;
      }
      depth++;
    } else if (c === "}") {
      depth--;
      if (depth === 0) {
        if (ruleOpen !== -1) { out.push(block.slice(ruleOpen + 1, i)); ruleOpen = -1; }
        selStart = i + 1;
      }
    }
  }
  return out;
}

/** 最后一条命中规则的某个属性值（trim 后），无则 undefined。 */
function lastValue(block, sel, prop) {
  const rules = rulesFor(block, sel);
  if (rules.length === 0) return undefined;
  const re = new RegExp(`(?:^|;)\\s*${prop}\\s*:\\s*([^;]+)`, "i");
  for (let i = rules.length - 1; i >= 0; i--) {
    const m = rules[i].match(re);
    if (m) return m[1].trim();
  }
  return undefined;
}

const hasRule = (block, sel) => rulesFor(block, sel).length > 0;

/** 视口作用域内某选择器的有效声明值：优先该视口块，回退到基础样式（默认壳 rail）。 */
function scopeValue(block, base, sel, prop) {
  return lastValue(block, sel, prop) ?? lastValue(base, sel, prop);
}

const BASE = stripComments(CSS);

/* 每壳 × 每端的结构契约：宽度 / 定位 / 显示状态。 */
const SPEC = {
  rail: {
    /* rail 是默认壳：桌面端不写 @media 覆盖，直接用基础 .shell（--rail 侧栏 + 1fr 内容）。
       这里断言「没有把它藏起来」的覆盖规则存在，且基础布局用双列网格。 */
    desktop: { sel: ".shell", has: ["grid-template-columns"] },
    tablet: { sel: '[data-shell="rail"] .rail', width: "56px" },
    phone: { sel: '[data-shell="rail"] .rail', pos: "fixed" },
  },
  top: {
    desktop: { sel: '[data-shell="top"] .shell', cols: "1fr" },
    tablet: { sel: '[data-shell="top"] .rail', pos: "sticky" },
    phone: { sel: '[data-shell="top"] .rail-more', display: "flex" },
  },
  dock: {
    desktop: { sel: '[data-shell="dock"] .shell', cols: "1fr 76px" },
    tablet: { sel: '[data-shell="dock"] .rail', width: "56px" },
    phone: { sel: '[data-shell="dock"] .rail', pos: "fixed" },
  },
  float: {
    desktop: { sel: '[data-shell="float"] .rail', pos: "fixed" },
    tablet: { sel: '[data-shell="float"] .rail', pos: "fixed" },
    phone: { sel: '[data-shell="float"] main', has: ["padding-bottom"] },
  },
  editorial: {
    desktop: { sel: '[data-shell="editorial"] .rail', display: "none" },
    tablet: { sel: '[data-shell="editorial"] .rail', display: "none" },
    phone: { sel: '[data-shell="editorial"] .page', has: ["max-width"] },
  },
  terminal: {
    desktop: { sel: '[data-shell="terminal"] .shell', cols: "56px 1fr" },
    tablet: { sel: '[data-shell="terminal"] .rail', pos: "sticky" },
    phone: { sel: '[data-shell="terminal"] .rail', pos: "sticky" },
  },
  atlas: {
    desktop: { sel: '[data-shell="atlas"] .shell', cols: "236px 1fr" },
    tablet: { sel: '[data-shell="atlas"] .shell', cols: "200px 1fr" },
    phone: { sel: '[data-shell="atlas"] .rail', pos: "static" },
  },
  canvas: {
    desktop: { sel: '[data-shell="canvas"] .rail', pos: "fixed" },
    tablet: { sel: '[data-shell="canvas"] .rail', pos: "fixed" },
    phone: { sel: '[data-shell="canvas"] .rail', pos: "fixed" },
  },
};

describe("八壳 × 三端结构断言（24 组）", () => {
  for (const [shell, ends] of Object.entries(SPEC)) {
    describe(`壳 [data-shell="${shell}"]`, () => {
      for (const [end, exp] of Object.entries(ends)) {
        test(`${shell} · ${end}（${VIEWPORTS[end].width}px）`, () => {
          const block = blockFor(VIEWPORTS[end].media);
          // 断言域 = 该视口块，回退到基础样式（默认壳 rail 无 @media 覆盖）。
          const rules = rulesFor(block, exp.sel);
          expect(rules.length > 0 || rulesFor(BASE, exp.sel).length > 0).toBe(true);
          const val = (p) => scopeValue(block, BASE, exp.sel, p);
          if (exp.cols !== undefined) expect(val("grid-template-columns")).toBe(exp.cols);
          if (exp.has) for (const p of exp.has) expect(val(p)).toBeDefined();
          if (exp.width !== undefined) expect(val("width")).toBe(exp.width);
          if (exp.pos !== undefined) expect(val("position")).toBe(exp.pos);
          if (exp.display !== undefined) expect(val("display")).toBe(exp.display);
          if (exp.not) expect(val(exp.not.prop)).not.toBe(exp.not.val);
        });
      }
    });
  }
});

describe("媒体块存在性", () => {
  test("三个视口块都在 app.css 中", () => {
    for (const v of Object.values(VIEWPORTS)) expect(CSS.includes(v.media)).toBe(true);
  });
  test("SHELLS 定义齐全（14 种：8 既有 + 2 批次一 + bento + hud + broadsheet + focus）", async () => {
    const { SHELLS } = await import("../../webui/ui/designs.js");
    expect(SHELLS.length).toBe(14);
    expect(SHELLS.map((s) => s.id)).toEqual([
      "rail", "top", "dock", "float", "editorial", "terminal", "atlas", "canvas",
      "terminal-dense", "palette", "bento", "hud", "broadsheet", "focus",
    ]);
  });
});
