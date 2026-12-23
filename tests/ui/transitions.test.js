/* 过渡动画与顺序：静态断言 app.css 关键帧 + reduce-motion + 无布局属性动画（bun test tests/ui）。 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

const css = read("webui/app.css");
const core = read("webui/ui/core.js");

/** 取某个 @keyframes 块的 body 文本（大括号配平，到本块结束）。 */
function keyframeBody(name) {
  const idx = css.indexOf(`@keyframes ${name}`);
  if (idx < 0) return null;
  const start = css.indexOf("{", idx);
  let depth = 0;
  for (let i = start; i < css.length; i++) {
    if (css[i] === "{") depth++;
    else if (css[i] === "}") { depth--; if (depth === 0) return css.slice(start, i + 1); }
  }
  return css.slice(start);
}

describe("页面子元素交错入场", () => {
  test("page-child-in 关键帧存在且只用 opacity/transform", () => {
    const body = keyframeBody("page-child-in");
    expect(body).not.toBeNull();
    expect(body).toContain("opacity");
    expect(body).toContain("transform");
  });
  test("子元素 stagger 选择器 + 递增 animation-delay", () => {
    expect(css).toMatch(/\.page\[data-active\]\.page-enter\s*>\s*\*\s*\{[^}]*animation:\s*page-child-in/);
    expect(css).toMatch(/nth-child\(2\)[^}]*animation-delay:\s*35ms/);
    expect(css).toMatch(/nth-child\(3\)[^}]*animation-delay:\s*70ms/);
    expect(css).toMatch(/nth-child\(n\+9\)/);
  });
});

describe("每日柱入场", () => {
  test("usg-bar-in 关键帧只用 transform/opacity", () => {
    const body = keyframeBody("usg-bar-in");
    expect(body).not.toBeNull();
    expect(body).toContain("transform");
    expect(body).toContain("opacity");
  });
});

describe("reduced-motion 覆盖新动画", () => {
  test("prefers-reduced-motion 块关闭 page-child 与 usg-bar 动画", () => {
    // 找到 reduced-motion 块内同时含 page-child 与 ds-bar 的规则
    expect(css).toMatch(/@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[\s\S]*?\.page\[data-active\]\.page-enter\s*>\s*\*[^}]*animation:\s*none\s*!important/);
    expect(css).toMatch(/\.usg-bar[^}]*animation:\s*none\s*!important/);
  });
});

describe("不 animate 布局属性", () => {
  test("page-child-in / usg-bar-in 关键帧 body 不含 width/height/left/top", () => {
    for (const name of ["page-child-in", "usg-bar-in"]) {
      const body = keyframeBody(name);
      expect(body).not.toBeNull();
      expect(body).not.toMatch(/\b(width|height|left|top)\s*:/);
    }
  });
  test("app.css 无 transition: all（不新加）", () => {
    expect(css).not.toMatch(/transition:\s*all\b/);
  });
});

describe("showPage 重触发 .page-enter", () => {
  test("core.js 定义 retriggerPageEnter 并在 showPage 两分支调用", () => {
    expect(core).toMatch(/function\s+retriggerPageEnter\s*\(/);
    expect(core).toContain("page-enter");
    // 两处 apply() 后都跟着 retriggerPageEnter()
    const hits = core.match(/apply\(\);\s*retriggerPageEnter\(\);/g) || [];
    expect(hits.length).toBeGreaterThanOrEqual(2);
  });
});

describe("历史图 draw-in 入场", () => {
  test("metrics.js 在历史图绘制后加 .draw（getTotalLength）", () => {
    const src = read("webui/ui/pages/metrics.js");
    expect(src).toContain("getTotalLength");
    expect(src).toContain('classList.add("draw")');
  });
  test("core.js 切页时重置历史图 drawn 以重放入场", () => {
    expect(core).toMatch(/delete\s+histChart\.dataset\.drawn/);
  });
});
