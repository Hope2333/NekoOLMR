/* 平台用量查询范围：跟随全局 / 预设 / 自定义 —— 纯函数 + 静态锚点（bun test tests/ui）。 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fmtRangeLabel } from "../../webui/ui/calendar-picker.js";
import {
  parseUsageRange, usageAnalysisQuery, usageMetricsQuery, usageRangeLabel, usageRangeSpec, USAGE_PRESETS,
} from "../../webui/ui/chart-data.js";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

const NOW = 1_800_000_000;

describe("USAGE_PRESETS", () => {
  test("保留 24h / 3日 / 7日 三个预设", () => {
    expect(USAGE_PRESETS).toEqual([86400, 259200, 604800]);
  });
});

describe("parseUsageRange", () => {
  test("旧值：纯数字 / 数字字符串 → preset", () => {
    expect(parseUsageRange(259200)).toEqual({ mode: "preset", window: 259200 });
    expect(parseUsageRange("259200")).toEqual({ mode: "preset", window: 259200 });
    expect(parseUsageRange('"259200"')).toEqual({ mode: "preset", window: 259200 });
  });
  test("follow / preset / custom 原样还原", () => {
    expect(parseUsageRange({ mode: "follow" })).toEqual({ mode: "follow" });
    expect(parseUsageRange('{"mode":"follow"}')).toEqual({ mode: "follow" });
    expect(parseUsageRange({ mode: "preset", window: 3600 })).toEqual({ mode: "preset", window: 3600 });
    expect(parseUsageRange({ mode: "custom", since: 100, until: 500 })).toEqual({ mode: "custom", since: 100, until: 500 });
    expect(parseUsageRange('{"mode":"custom","since":100,"until":500}')).toEqual({ mode: "custom", since: 100, until: 500 });
  });
  test("非法一律回退 follow", () => {
    expect(parseUsageRange(null)).toEqual({ mode: "follow" });
    expect(parseUsageRange(undefined)).toEqual({ mode: "follow" });
    expect(parseUsageRange("not json")).toEqual({ mode: "follow" });
    expect(parseUsageRange({ mode: "custom", since: 5, until: 5 })).toEqual({ mode: "follow" });
    expect(parseUsageRange({ mode: "preset", window: 0 })).toEqual({ mode: "follow" });
    expect(parseUsageRange({ mode: "weird" })).toEqual({ mode: "follow" });
  });
});

describe("usageRangeSpec", () => {
  const mqCustom = { mode: "custom", since: NOW - 200000, until: NOW };
  test("follow + 全局 preset → preset window", () => {
    expect(usageRangeSpec({ mode: "follow" }, { mode: "preset", window: 3600 }, NOW)).toEqual({ kind: "preset", window: 3600 });
  });
  test("follow + 全局 custom → custom", () => {
    expect(usageRangeSpec({ mode: "follow" }, mqCustom, NOW)).toEqual({ kind: "custom", since: mqCustom.since, until: mqCustom.until });
  });
  test("preset / custom 直接映射", () => {
    expect(usageRangeSpec({ mode: "preset", window: 86400 }, null, NOW)).toEqual({ kind: "preset", window: 86400 });
    expect(usageRangeSpec({ mode: "custom", since: 100, until: 500 }, null, NOW)).toEqual({ kind: "custom", since: 100, until: 500 });
  });
});

describe("usageMetricsQuery", () => {
  test("preset → window + bucket=3600", () => {
    expect(usageMetricsQuery({ mode: "preset", window: 86400 }, null, NOW)).toBe("window=86400&bucket=3600");
  });
  test("custom → window=span & since & until & bucket=3600", () => {
    const r = { mode: "custom", since: NOW - 172800, until: NOW };
    expect(usageMetricsQuery(r, null, NOW)).toBe(`window=172800&since=${NOW - 172800}&until=${NOW}&bucket=3600`);
  });
  test("follow 走全局区间", () => {
    expect(usageMetricsQuery({ mode: "follow" }, { mode: "preset", window: 3600 }, NOW)).toBe("window=3600&bucket=3600");
  });
});

describe("usageAnalysisQuery", () => {
  test("preset → dim + window（不带 bucket）", () => {
    expect(usageAnalysisQuery("model", { mode: "preset", window: 259200 }, null, NOW)).toBe("dim=model&window=259200");
  });
  test("custom → dim + window + since + until", () => {
    const r = { mode: "custom", since: NOW - 86400, until: NOW };
    expect(usageAnalysisQuery("time", r, null, NOW)).toBe(`dim=time&window=86400&since=${NOW - 86400}&until=${NOW}`);
  });
  test("follow + 全局 custom → custom 拼串", () => {
    const mq = { mode: "custom", since: NOW - 3600, until: NOW };
    expect(usageAnalysisQuery("account", { mode: "follow" }, mq, NOW)).toBe(`dim=account&window=3600&since=${NOW - 3600}&until=${NOW}`);
  });
});

describe("usageRangeLabel", () => {
  test("preset 人话标签", () => {
    expect(usageRangeLabel({ mode: "preset", window: 86400 }, null, NOW)).toBe("24 小时");
    expect(usageRangeLabel({ mode: "preset", window: 259200 }, null, NOW)).toBe("3 日");
    expect(usageRangeLabel({ mode: "preset", window: 604800 }, null, NOW)).toBe("7 日");
  });
  test("follow + 全局 preset → 跟随全局 · 近 X", () => {
    expect(usageRangeLabel({ mode: "follow" }, { mode: "preset", window: 3600 }, NOW)).toBe("跟随全局 · 1 小时");
    expect(usageRangeLabel({ mode: "follow" }, { mode: "preset", window: 900 }, NOW)).toBe("跟随全局 · 15 分钟");
    expect(usageRangeLabel({ mode: "follow" }, null, NOW)).toBe("跟随全局 · 24 小时");
  });
  test("follow + 全局 custom → 跟随全局 · 区间", () => {
    const mq = { mode: "custom", since: NOW - 7200, until: NOW };
    expect(usageRangeLabel({ mode: "follow" }, mq, NOW)).toBe(`跟随全局 · ${fmtRangeLabel(mq.since, mq.until)}`);
  });
  test("custom → 自定义 区间", () => {
    const r = { mode: "custom", since: NOW - 7200, until: NOW };
    expect(usageRangeLabel(r, null, NOW)).toBe(`自定义 ${fmtRangeLabel(r.since, r.until)}`);
  });
});

describe("静态锚点", () => {
  test("index.html 含 5 键 seg + 范围按钮 + 弹层锚点", () => {
    const html = read("webui/index.html");
    for (const id of ["usage-range", "usage-range-btn", "usage-range-text", "usage-cal"]) {
      expect(html).toContain(`id="${id}"`);
    }
    expect(html).toContain('data-val="follow"');
    expect(html).toContain('data-val="custom"');
  });
  test("metrics.js 消费用量范围纯函数", () => {
    const src = read("webui/ui/pages/metrics.js");
    expect(src).toContain("parseUsageRange");
    expect(src).toContain("usageMetricsQuery");
    expect(src).toContain("usageAnalysisQuery");
    expect(src).toContain("usageRangeLabel");
    expect(src).toContain('idPrefix: "usage-"');
  });
});
