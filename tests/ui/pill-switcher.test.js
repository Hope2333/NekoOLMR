/* 药丸切换器（seg/mtabs/pills）美术 + 复合 Tokens 静态契约单测。
 *
 * 覆盖：
 *   1. 所有 .seg 容器都带 .seg-hl 高亮层（HTML 静态 + 动态模板）；
 *   2. core.js 提供 ensureSegHl 兜底注入 + 全局重定位；
 *   3. app.css 提供缺 hl 的实心底兜底 + 统一视觉档位；
 *   4. chart-data 复合 tokens_total 回退逻辑；
 *   5. metrics.js 复合 Tokens 展示文案。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { seriesToBuckets } from "../../webui/ui/chart-data.js";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

const html = read("webui/index.html");
const settings = read("webui/ui/pages/settings.js");
const core = read("webui/ui/core.js");
const css = read("webui/app.css");
const metrics = read("webui/ui/pages/metrics.js");

/* 抽取一个 div.seg 的开标签到其匹配结束标签之间的片段（够用：药丸组无嵌套 div）。 */
function segBlock(src, id) {
  const start = src.indexOf(`id="${id}"`);
  expect(start).toBeGreaterThan(-1);
  const open = src.lastIndexOf("<div", start);
  const close = src.indexOf("</div>", start);
  return src.slice(open, close);
}

describe("HTML .seg 高亮层齐备", () => {
  for (const id of ["mq-metric", "usage-range", "usage-daily-metric", "net-bypass-seg", "theme-seg", "rail-seg", "nav-seg", "brand-seg", "audience-seg", "ana-dim", "inv-kind", "palette-seg", "edit-seg"]) {
    test(`#${id} 首子节点是 .seg-hl`, () => {
      const blk = segBlock(html, id);
      expect(blk).toContain('<span class="seg-hl"');
      // 高亮层必须出现在第一个 button 之前（首个子节点）
      expect(blk.indexOf("seg-hl")).toBeLessThan(blk.indexOf("<button"));
    });
  }
});

describe("动态 .seg 模板也带高亮层", () => {
  test("settings.js ext-seg 模板注入 seg-hl", () => {
    const line = settings.split("\n").find((l) => l.includes("ext-seg-"));
    expect(line).toContain('<span class="seg-hl"');
  });
});

describe("core.js 兜底注入与重定位", () => {
  test("导出 ensureSegHl / positionAllSegs", () => {
    expect(core).toContain("function ensureSegHl");
    expect(core).toContain("function positionAllSegs");
    expect(core).toMatch(/export \{[^}]*ensureSegHl[^}]*\}/);
    expect(core).toMatch(/export \{[^}]*positionAllSegs[^}]*\}/);
  });
  test("positionSegHl 内调用 ensureSegHl 兜底", () => {
    const body = core.slice(core.indexOf("function positionSegHl"), core.indexOf("function positionAllSegs"));
    expect(body).toContain("ensureSegHl(seg)");
  });
  test("wireSeg 也兜底注入", () => {
    const body = core.slice(core.indexOf("function wireSeg"), core.indexOf("function wireSeg") + 200);
    expect(body).toContain("ensureSegHl(seg)");
  });
  test("resize / 字体就绪后重定位所有 .seg", () => {
    expect(core).toContain('window.addEventListener("resize", positionAllSegs)');
    expect(core).toContain("document.fonts.ready");
  });
});

describe("app.css 兜底与统一档位", () => {
  test("缺 .seg-hl 时激活按钮有实心底（防低对比）", () => {
    expect(css).toContain(".seg:not(:has(.seg-hl)) > button.is-on");
  });
  test("药丸档位统一（12px/600/26px 共享变量）", () => {
    expect(css).toContain("--pill-font-size: 12px");
    expect(css).toContain("--pill-height: 26px");
    // 共享选择器覆盖 .seg button / .mtab / .pills .pill / .series-chip / .spark-chip
    const block = css.slice(css.indexOf("药丸切换器统一视觉档位"));
    for (const sel of [".seg button", ".mtab", ".pills .pill", ".series-chip", ".spark-chip"]) {
      expect(block).toContain(sel);
    }
  });
});

describe("chart-data 复合 tokens 回退", () => {
  test("series 缺 tokens_total 时回退 in+out", () => {
    const now = Math.floor(Date.now() / 1000);
    const b = seriesToBuckets([{ ts: now, n: 2, tokens_in: 10, tokens_out: 5 }]);
    expect(b[0].ttotal).toBe(15);
    expect(b[0].tin).toBe(10);
    expect(b[0].tout).toBe(5);
    expect(b[0].tcached).toBe(0);
  });
  test("后端提供 tokens_total 时优先采用", () => {
    const now = Math.floor(Date.now() / 1000);
    const b = seriesToBuckets([{ ts: now, n: 2, tokens_in: 10, tokens_out: 5, tokens_total: 42, tokens_cached: 7, tokens_cache_write: 3, tokens_reasoning: 1 }]);
    expect(b[0].ttotal).toBe(42);
    expect(b[0].tcached).toBe(7);
    expect(b[0].tcacheWrite).toBe(3);
    expect(b[0].treasoning).toBe(1);
  });
});

describe("动态揭示路径高亮补位（CDP 实测暴露）", () => {
  test("settings.js 动态 ext-seg 在 syncExtControls 内补定位", () => {
    const body = settings.slice(settings.indexOf("function syncExtControls"), settings.indexOf("async function refreshSettings"));
    expect(body).toContain("positionSegHl(s)");
  });
  test("metrics.js usage 面板揭示后补定位高亮层", () => {
    expect(metrics).toContain('positionSegHl($("#usage-range"))');
  });
});

describe("metrics.js 复合 Tokens 展示", () => {
  test("汇总磁贴标题与脚注使用复合字段", () => {
    expect(metrics).toContain("Tokens（复合）");
    expect(metrics).toContain("summary?.tokens_total");
    expect(metrics).toContain("tokens_reasoning");
    expect(metrics).toContain("tokens_cache_write");
  });
  test("图例/坐标文案为复合 Tokens", () => {
    expect(metrics).toContain("复合 Tokens");
    expect(metrics).toContain("复合 Tokens/桶");
  });
});
