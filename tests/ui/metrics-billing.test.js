/* 日历时间选择器纯函数 + 计费换算纯函数 + 静态锚点。 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { applyTime, combineLocal, fmtDateShort, fmtRangeLabel, monthMatrix } from "../../webui/ui/calendar-picker.js";
import { fxAmount, fxSymbol } from "../../webui/ui/chart-data.js";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

describe("monthMatrix", () => {
  test("42 格 + 首格星期正确（周日起始）", () => {
    const jan = monthMatrix(2024, 0); // 2024-01，1 号为周一
    expect(jan.length).toBe(42);
    expect(jan[0].weekday).toBe(0); // 补位 2023-12-31 周日
    expect(jan[0].key).toBe("2023-12-31");
    expect(jan[0].inMonth).toBe(false);
    expect(jan.find((c) => c.key === "2024-01-01").inMonth).toBe(true);
    const jun = monthMatrix(2024, 5); // 2024-06，1 号为周六
    expect(jun.length).toBe(42);
    expect(jun[0].weekday).toBe(0);
    expect(jun.find((c) => c.key === "2024-06-01").weekday).toBe(6);
  });
});

describe("combineLocal / applyTime", () => {
  test("组合本地日期 + 时间 → epoch 秒", () => {
    const s = combineLocal("2024-01-15", "13:45");
    const d = new Date(s * 1000);
    expect(d.getFullYear()).toBe(2024);
    expect(d.getMonth()).toBe(0);
    expect(d.getDate()).toBe(15);
    expect(d.getHours()).toBe(13);
    expect(d.getMinutes()).toBe(45);
  });
  test("applyTime 保留日期仅改时间", () => {
    const base = combineLocal("2024-03-09", "08:00");
    const r = applyTime(base, "22:30");
    const d = new Date(r * 1000);
    expect(d.getDate()).toBe(9);
    expect(d.getHours()).toBe(22);
    expect(d.getMinutes()).toBe(30);
  });
});

describe("fmtRangeLabel / fmtDateShort", () => {
  test("MM-DD HH:MM 起止标签", () => {
    const a = combineLocal("2024-12-23", "14:00");
    const b = combineLocal("2024-12-24", "03:00");
    expect(fmtDateShort(a)).toBe("12-23 14:00");
    expect(fmtRangeLabel(a, b)).toBe("12-23 14:00 → 12-24 03:00");
  });
});

describe("fx 换算", () => {
  const billing = { currency: "CNY", rate: 7.2, symbol: "¥", rates: { CNY: 7.2, JPY: 150 } };
  test("USD→CNY 金额与 symbol", () => {
    expect(fxAmount(1, billing)).toBeCloseTo(7.2, 6);
    expect(fxSymbol(billing)).toBe("¥");
    expect(fxAmount(0.5, billing)).toBeCloseTo(3.6, 6);
  });
  test("缺省 rate=1 / symbol=$", () => {
    expect(fxAmount(2, null)).toBe(2);
    expect(fxSymbol(null)).toBe("$");
  });
  test("rate 缺失时回退 rates[currency]", () => {
    expect(fxAmount(1, { currency: "JPY", rates: { JPY: 150 } })).toBe(150);
  });
});

describe("静态锚点", () => {
  test("index.html 日历选择器 + 指标 seg", () => {
    const html = read("webui/index.html");
    for (const id of ["mq-range-btn", "mq-cal", "mq-metric"]) expect(html).toContain(`id="${id}"`);
  });
  test("metrics.js 偏好 + token + 时段", () => {
    const src = read("webui/ui/pages/metrics.js");
    expect(src).toContain("olmr.mqMetric");
    expect(src).toContain("tokens_in");
    expect(src).toContain("by_time_tier");
  });
  test("settings.js 支持 select 类型", () => {
    const src = read("webui/ui/pages/settings.js");
    expect(src).toMatch(/type\s*===\s*"select"/);
  });
});
