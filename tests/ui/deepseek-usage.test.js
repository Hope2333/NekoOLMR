/* DeepSeek 平台用量卡：纯聚合/格式化函数 + 静态锚点（bun test tests/ui）。 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import {
  DS_DAILY_COLUMNS, dsCurrencyOrder, dsDailyMax, dsDailySeries, dsKeyRows, dsModelRows, dsMoneyParts, dsTotals,
} from "../../webui/ui/chart-data.js";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

const SNAP = {
  fetched_at: 1000,
  window: { start: 0, end: 2592000, days: 30, tz: "GMT+8" },
  balances: { USD: 0, CNY: 18.48 },
  total_costs: { CNY: 104.58 },
  currencies: ["CNY", "USD"],
  by_model: {
    "deepseek-flash": { requests: 18, tokens: { response: 160000, cache_hit: 1000000, cache_miss: 806, total: 1160806 }, cost: { CNY: 0.51 } },
    // total 缺失的模型：应回退为 response+cache_hit+cache_miss
    "deepseek-lite": { requests: 2, tokens: { response: 100, cache_hit: 0, cache_miss: 0 }, cost: { CNY: 0.02 } },
  },
  by_api_key: [
    { name: "prod", project: "neko", cost: { CNY: 0.51 }, models: { "deepseek-flash": { requests: 18, tokens: 1160806, cost: { CNY: 0.51 } } } },
  ],
  daily: [
    { ts: 2592000, requests: 10, tokens: 600000, cost: { CNY: 0.3 } },
    { ts: 2500000, requests: 8, tokens: 560806, cost: { CNY: 0.21 } },
  ],
};

describe("dsCurrencyOrder", () => {
  test("CNY→USD→其余，字母序补后", () => {
    expect(dsCurrencyOrder({ currencies: ["USD", "CNY", "JPY"] })).toEqual(["CNY", "USD", "JPY"]);
    expect(dsCurrencyOrder(["USD"])).toEqual(["USD"]);
  });
  test("空快照 → 空数组", () => {
    expect(dsCurrencyOrder(null)).toEqual([]);
  });
});

describe("dsMoneyParts", () => {
  test("{CUR:amt} 按主币种顺序摊平（零值保留）", () => {
    expect(dsMoneyParts({ USD: 0, CNY: 18.48 })).toEqual([
      { cur: "CNY", amount: 18.48 },
      { cur: "USD", amount: 0 },
    ]);
  });
  test("缺失/非对象 → 空数组", () => {
    expect(dsMoneyParts(null)).toEqual([]);
  });
});

describe("dsDailySeries / dsDailyMax", () => {
  test("按 ts 升序 + cost 跨币种求和 + 过滤 ts<=0", () => {
    const series = dsDailySeries([...SNAP.daily, { ts: 0, requests: 9, tokens: 9, cost: { CNY: 9 } }]);
    expect(series.map((d) => d.ts)).toEqual([2500000, 2592000]);
    expect(series[0].cost).toBeCloseTo(0.21, 6);
    expect(series[1].cost).toBeCloseTo(0.3, 6);
  });
  test("最大标度：cost 默认 / tokens 可选 / 空 → 0", () => {
    const series = dsDailySeries(SNAP.daily);
    expect(dsDailyMax(series)).toBeCloseTo(0.3, 6);
    expect(dsDailyMax(series, "tokens")).toBe(600000);
    expect(dsDailyMax([])).toBe(0);
  });
});

describe("dsTotals", () => {
  test("requests/tokens 求和 + 消费按币种累计 + 天数", () => {
    const t = dsTotals(SNAP);
    expect(t.requests).toBe(18);
    expect(t.tokens).toBe(1160806);
    expect(t.cost.CNY).toBeCloseTo(0.51, 6);
    expect(t.days).toBe(2);
  });
});

describe("dsModelRows / dsKeyRows", () => {
  test("模型行按费用降序 + total 缺失回退", () => {
    const rows = dsModelRows(SNAP.by_model);
    expect(rows[0].model).toBe("deepseek-flash");
    expect(rows[0].tokens).toBe(1160806);
    expect(rows[0].cost).toBeCloseTo(0.51, 6);
    const lite = rows.find((r) => r.model === "deepseek-lite");
    expect(lite.tokens).toBe(100); // response+cache_hit+cache_miss
  });
  test("API Key 行聚合 models 子表", () => {
    const rows = dsKeyRows(SNAP.by_api_key);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ name: "prod", project: "neko", requests: 18, tokens: 1160806 });
    expect(rows[0].cost).toBeCloseTo(0.51, 6);
  });
  test("空输入 → 空数组", () => {
    expect(dsModelRows(null)).toEqual([]);
    expect(dsKeyRows(null)).toEqual([]);
  });
});

describe("DS_DAILY_COLUMNS", () => {
  test("5 列且含 GMT+8 日期列", () => {
    expect(DS_DAILY_COLUMNS).toHaveLength(5);
    expect(DS_DAILY_COLUMNS.map((c) => c.label)).toContain("日期(GMT+8)");
  });
});

describe("静态锚点", () => {
  test("index.html 含用量卡与控件", () => {
    const html = read("webui/index.html");
    for (const id of ["ds-usage", "ds-refresh", "ds-export", "ds-daily", "ds-model-body", "ds-key-body", "ds-daily-metric"]) {
      expect(html).toContain(`id="${id}"`);
    }
  });
  test("metrics.js 引用后端接口并导出", () => {
    const src = read("webui/ui/pages/metrics.js");
    expect(src).toContain("/api/ui/billing/deepseek");
    expect(src).toMatch(/export\s*\{[^}]*loadDeepSeekUsage/);
    expect(src).toMatch(/export\s*\{[^}]*wireDeepSeekUsage/);
    expect(src).toContain("平台用量暂不可用");
  });
  test("core.js 切页时加载用量卡", () => {
    expect(read("webui/ui/core.js")).toContain("loadDeepSeekUsage");
  });
});
