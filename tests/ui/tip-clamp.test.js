/* 悬浮信息条夹紧（tip clamp）：图表 hover tooltip 在容器过左/过右时不得越界出框。
 * 纯函数 clampTipLeft 单测 + 页面/样式静态守卫。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { clampTipLeft, tipLeftFor } from "../../webui/ui.js";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

describe("clampTipLeft", () => {
  test("中间锚点：保持居中", () => {
    expect(clampTipLeft(200, 400, 800)).toBe(400);
  });
  test("过左（锚点 5）：夹到半宽，左缘不出容器", () => {
    expect(clampTipLeft(200, 5, 800)).toBe(100);
  });
  test("过右（锚点 795）：夹到 W-half，右缘不出容器", () => {
    expect(clampTipLeft(200, 795, 800)).toBe(700);
  });
  test("超出锚点（>W）：仍夹在右缘", () => {
    expect(clampTipLeft(200, 2000, 800)).toBe(700);
  });
  test("负锚点：夹在左缘", () => {
    expect(clampTipLeft(200, -50, 800)).toBe(100);
  });
  test("tip 比容器宽：贴容器左缘（half），不出现负坐标", () => {
    expect(clampTipLeft(500, 100, 400)).toBe(250);
    expect(clampTipLeft(500, 0, 400)).toBe(250);
    expect(clampTipLeft(500, 399, 400)).toBe(250);
  });
  test("宽度或容器为 0（未布局）：原样返回锚点", () => {
    expect(clampTipLeft(0, 123, 800)).toBe(123);
    expect(clampTipLeft(200, 123, 0)).toBe(123);
    expect(clampTipLeft(NaN, 123, 800)).toBe(123);
    expect(clampTipLeft(200, undefined, 800)).toBe(100);
  });
  test("刚好贴边：锚点=half 或 W-half 不被改动", () => {
    expect(clampTipLeft(200, 100, 800)).toBe(100);
    expect(clampTipLeft(200, 700, 800)).toBe(700);
  });
  test("tipLeftFor 读 tip.offsetWidth；空 tip 回退锚点", () => {
    expect(tipLeftFor({ offsetWidth: 200 }, 5, 800)).toBe(100);
    expect(tipLeftFor({ offsetWidth: 200 }, 795, 800)).toBe(700);
    expect(tipLeftFor(null, 123, 800)).toBe(123);
    expect(tipLeftFor({ offsetWidth: 0 }, 123, 800)).toBe(123);
  });
});

describe("共享注册与页面接线（静态守卫）", () => {
  test("ui.js 导出 clampTipLeft/tipLeftFor；core.js 引入并 re-export", () => {
    const ui = read("webui/ui.js");
    const core = read("webui/ui/core.js");
    expect(ui).toContain("export function clampTipLeft");
    expect(ui).toContain("export function tipLeftFor");
    expect(core).toContain("clampTipLeft, tipLeftFor");
    expect(core).toMatch(/export \{[^}]*clampTipLeft, tipLeftFor/);
  });

  test("四个悬浮信息条都用 tipLeftFor 定位（不再用 % left 出界）", () => {
    for (const f of ["webui/ui/pages/metrics.js", "webui/ui/pages/overview.js", "webui/ui/pages/overview-legacy.js"]) {
      const src = read(f);
      expect(src).toContain("tipLeftFor(");
    }
    const metrics = read("webui/ui/pages/metrics.js");
    expect(metrics).toMatch(/#chart[\s\S]*?tipLeftFor|tipLeftFor[\s\S]*?d\.width/);
    expect(metrics).not.toContain("tip.style.left = `${((x / d.g.W) * 100).toFixed(2)}%`");
    expect(metrics).not.toContain("tip.style.left = `${((cx / d.width) * 100).toFixed(2)}%`");
    for (const f of ["webui/ui/pages/overview.js", "webui/ui/pages/overview-legacy.js"]) {
      expect(read(f)).not.toContain('tip.style.left = (rel * 100).toFixed(2) + "%"');
    }
  });

  test("tooltip 样式：限宽 + 允许换行（窄屏长提示不横向溢出）", () => {
    const css = read("webui/app.css");
    const spark = css.split("\n").find((l) => l.startsWith(".spark-tip {"));
    const chart = css.split("\n").find((l) => l.startsWith(".chart-tip, .hist-tip {"));
    expect(spark).toContain("max-width: min(100%, 460px)");
    expect(spark).toContain("white-space: normal");
    expect(chart).toContain("max-width: min(100%, 460px)");
    expect(chart).toContain("white-space: normal");
  });
});

describe("悬浮条稳定宽度（禁止 abspos shrink-to-fit 自压缩）", () => {
  const css = read("webui/app.css");
  test(".spark-tip 有 width:max-content（宽度不随 left 可用空间收缩）", () => {
    const line = css.split("\n").find((l) => l.startsWith(".spark-tip {"));
    expect(line).toContain("width: max-content;");
    expect(line).toContain("max-width: min(100%, 460px)");
  });
  test(".chart-tip/.hist-tip 同样 width:max-content", () => {
    const line = css.split("\n").find((l) => l.startsWith(".chart-tip, .hist-tip {"));
    expect(line).toContain("width: max-content;");
    expect(line).toContain("max-width: min(100%, 460px)");
  });
});
