/* 平台用量卡（#usage，本项目自有记账）：纯聚合函数 + 静态锚点（bun test tests/ui）。 */
import { describe, expect, test } from "bun:test";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import {
  usageDaily, usageDailyColumns, usageDailyMax, usageDayOf, usageRows, usageTotals,
} from "../../webui/ui/chart-data.js";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

const localTs = (y, mo, d, h = 12) => Math.floor(new Date(y, mo - 1, d, h).getTime() / 1000);

const METRICS = {
  summary: {
    total: 12, errors: 1,
    tokens_in: 1000, tokens_out: 200, tokens_total: 1300,
    tokens_cached: 800, tokens_reasoning: 20,
  },
  cache: { cached_tokens: 800, prompt_tokens: 1000, hit_ratio: 0.8 },
  cost: { actual_usd: 0.5, theoretical_usd: 1.2, saved_usd: 0.7 },
  series: [
    { ts: localTs(2026, 12, 23, 9), n: 2, tokens_in: 100, tokens_out: 20, tokens_total: 120, tokens_cached: 80 },
    { ts: localTs(2026, 12, 23, 20), n: 3, tokens_in: 300, tokens_out: 60, tokens_total: 360, tokens_cached: 240 },
    { ts: localTs(2026, 12, 24, 9), n: 7, tokens_in: 600, tokens_out: 120, tokens_total: 820, tokens_cached: 480 },
  ],
};

describe("usageDayOf", () => {
  test("本地日期 mmdd/full", () => {
    expect(usageDayOf(localTs(2026, 1, 2, 0))).toEqual({ mmdd: "01-02", full: "2026-01-02" });
  });
});

describe("usageTotals", () => {
  test("tokens_total 优先，缺失回退 in+out；cache/cost 取顶层", () => {
    const t = usageTotals(METRICS);
    expect(t.calls).toBe(12);
    expect(t.tokensTotal).toBe(1300);
    expect(t.hitRatio).toBeCloseTo(0.8, 6);
    expect(t.costActualUsd).toBeCloseTo(0.5, 6);
    expect(t.costSavedUsd).toBeCloseTo(0.7, 6);
    expect(usageTotals({ summary: { tokens_in: 5, tokens_out: 7 } }).tokensTotal).toBe(12);
    expect(usageTotals(null).calls).toBe(0);
  });
});

describe("usageDaily", () => {
  test("按本地日期归并 series，并把 dim=time 的 cost_actual 合入", () => {
    const daily = usageDaily(METRICS.series, [
      { key: "12-23 09:00", cost_actual: 0.1 },
      { key: "12-23 20:00", cost_actual: 0.2 },
      { key: "12-24 09:00", cost_actual: 0.4 },
      { key: "12-24 10:00", cost_actual: 0.05 },
    ]);
    expect(daily.map((d) => d.label)).toEqual(["12-23", "12-24"]);
    expect(daily[0]).toMatchObject({ n: 5, tokens_in: 400, tokens_out: 80, tokens_total: 480, tokens_cached: 320 });
    expect(daily[0].cost).toBeCloseTo(0.3, 6);
    expect(daily[1]).toMatchObject({ n: 7, tokens_total: 820, tokens_cached: 480 });
    expect(daily[1].cost).toBeCloseTo(0.45, 6);
  });
  test("空/坏输入不崩", () => {
    expect(usageDaily(null, null)).toEqual([]);
    expect(usageDaily([{ ts: 0 }], [{ key: "bad", cost_actual: 1 }])).toEqual([]);
  });
});

describe("usageDailyMax", () => {
  test("cost 按汇率换算 / tokens / count / 空 → 0", () => {
    const daily = usageDaily(METRICS.series, []);
    expect(usageDailyMax(daily, "count")).toBe(7);
    expect(usageDailyMax(daily, "tokens")).toBe(820);
    expect(usageDailyMax(daily, "cost", 7.2)).toBeCloseTo(0, 6);
    expect(usageDailyMax([], "count")).toBe(0);
  });
});

describe("usageRows", () => {
  test("Tokens 合计缺省回退 in+out，按 n 降序", () => {
    const rows = usageRows([
      { key: "b", n: 2, tokens_in: 10, tokens_out: 5, cost_actual: 0.1 },
      { key: "a", n: 9, tokens_in: 1, tokens_out: 1, tokens_total: 99, tokens_cached: 3, cost_actual: 0.2 },
    ]);
    expect(rows.map((r) => r.key)).toEqual(["a", "b"]);
    expect(rows[0]).toMatchObject({ n: 9, tokensTotal: 99, tokensCached: 3 });
    expect(rows[1].tokensTotal).toBe(15);
    expect(usageRows(null)).toEqual([]);
  });
});

describe("usageDailyColumns", () => {
  test("6 列：日期/次数/入/出/合计/费用（按 billing 汇率换算）", () => {
    const cols = usageDailyColumns({ currency: "CNY", rate: 7.2 });
    expect(cols.map((c) => c.label)).toEqual(["日期", "次数", "tokens_in", "tokens_out", "tokens_total", "费用"]);
    expect(cols[5].key({ cost: 1 })).toBe("7.2000");
  });
});

describe("静态锚点", () => {
  test("index.html 含 #usage 卡及控件", () => {
    const html = read("webui/index.html");
    for (const id of ["usage", "usage-range", "usage-range-btn", "usage-range-text", "usage-cal", "usage-daily", "usage-daily-metric", "usage-model-body", "usage-account-body", "usage-refresh", "usage-export"]) {
      expect(html).toContain(`id="${id}"`);
    }
  });
  test("metrics.js 引用本网关接口并导出 load/wire", () => {
    const src = read("webui/ui/pages/metrics.js");
    expect(src).toContain("/api/ui/metrics");
    expect(src).toContain("/api/ui/analysis");
    expect(src).toContain("/api/ui/billing");
    expect(src).toMatch(/export\s*\{[^}]*loadUsage/);
    expect(src).toMatch(/export\s*\{[^}]*wireUsage/);
  });
  test("webui 不再引用 DeepSeek 官方用量端点", () => {
    const files = [];
    const walk = (dir) => {
      for (const name of readdirSync(dir)) {
        const p = join(dir, name);
        if (statSync(p).isDirectory()) walk(p);
        else if (/\.(js|html|css)$/.test(name)) files.push(p);
      }
    };
    walk(join(ROOT, "webui"));
    for (const f of files) {
      const src = readFileSync(f, "utf8");
      expect(src).not.toContain("billing/deepseek");
      expect(src).not.toContain("renderDeepSeekUsage");
      expect(src).not.toContain("ds-usage");
    }
  });
});
