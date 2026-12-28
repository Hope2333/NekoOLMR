/* 超长内容防溢出契约（防止边缘破限 · 过长）。
 *
 * 锁住 2026-12-28 的根因修复：
 *   1. `.pill` 徽章默认允许换行（max-width:100%; min-width:0; overflow-wrap:anywhere; white-space:normal），
 *      与 `.pills .pill`（切换按钮，nowrap）彻底分离，禁止无作用域的 `.pill` 按钮覆盖；
 *   2. `.seg`/`.pills` 作为 flex/grid 子项必须 `min-width: 0`（否则 min-width:auto 压过 max-width:100%）；
 *   3. grid/flex 溢出源：`.inv-form`/`.bp-list` 用 `minmax(0,1fr)`，`.inv-row`/`.bp-item-head`/`.team-id`/`.card-head` 允许换行；
 *   4. `.page` 全页 `overflow-wrap: anywhere`，超长无空格串（URL/ID）可在任意位置断行。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const ROOT = join(import.meta.dir, "..", "..");
const css = readFileSync(join(ROOT, "webui/app.css"), "utf8");

/* 取某个顶层选择器（精确匹配 `sel {`）的第一个规则块内容，处理嵌套花括号（media 内不会命中）。 */
function block(sel) {
  const idx = css.indexOf(sel + " {");
  expect(idx).toBeGreaterThan(-1);
  const end = css.indexOf("}", idx);
  return css.slice(idx, end);
}

describe("超长内容防破限：.pill 徽章可换行", () => {
  const pill = block(".pill");
  test("徽章基类具备收缩与任意断行", () => {
    expect(pill).toContain("max-width: 100%");
    expect(pill).toContain("min-width: 0");
    expect(pill).toContain("overflow-wrap: anywhere");
    expect(pill).toContain("white-space: normal");
    expect(pill).not.toContain("white-space: nowrap");
  });
  test("禁止无作用域的 .pill 规则强加 nowrap（双义覆盖是历史根因）", () => {
    const bare = [...css.matchAll(/(?:^|\n)\.pill\s*\{([^}]*)\}/g)].map((m) => m[1]);
    expect(bare.length).toBeGreaterThan(0);
    for (const body of bare) expect(body).not.toContain("white-space: nowrap");
  });
  test("切换按钮药丸只在 .pills 容器内生效", () => {
    const toggle = css.slice(css.indexOf(".pills .pill {"));
    expect(toggle).toContain("white-space: nowrap");
    expect(block(".pills")).toContain("min-width: 0");
  });
});

describe("超长内容防破限：容器可收缩", () => {
  test(".seg 作为 flex 子项可收缩（min-width 0 压过 min-width:auto）", () => {
    const seg = block(".seg");
    expect(seg).toContain("min-width: 0");
    expect(seg).toContain("overflow-x: auto");
  });
  test(".inv-row/.bp-item-head/.team-id/.card-head 允许换行", () => {
    expect(block(".inv-row")).toContain("flex-wrap: wrap");
    expect(block(".bp-item-head")).toContain("flex-wrap: wrap");
    expect(block(".team-id")).toContain("flex-wrap: wrap");
    expect(block(".card-head")).toContain("flex-wrap: wrap");
  });
  test("grid 列用 minmax(0,1fr) 防内容撑宽", () => {
    expect(block(".inv-form")).toContain("minmax(0, 1fr)");
    expect(block(".bp-list")).toContain("minmax(0, 1fr)");
    expect(block(".bp-item")).toContain("min-width: 0");
  });
  test(".page 全页任意断行（URL/长 ID）", () => {
    expect(block(".page")).toContain("overflow-wrap: anywhere");
  });
  test("顶栏与弹层同样任意断行", () => {
    expect(block(".topbar")).toContain("overflow-wrap: anywhere");
    expect(block(".modal")).toContain("overflow-wrap: anywhere");
  });
  test(".bp-item-chips 的 pill 也允许换行（不再 nowrap+ellipsis 截断）", () => {
    const b = css.slice(css.indexOf(".bp-item-chips .pill {"));
    expect(b.slice(0, 400)).toContain("white-space: normal");
  });
});