/* 费用币种结算纯函数 + 静态锚点单测：fmtMoney 自适应精度、符号、预算状态、按币种行。 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import {
  budgetState,
  byCurrencyRows,
  fmtMoney,
  fmtMoneyIn,
  symbolForCurrency,
} from "../../webui/ui/chart-data.js";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");
const USD = { currency: "USD", symbol: "$", rate: 1 };

describe("fmtMoney 自适应精度", () => {
  test("极小金额 < 0.01 → 4 位", () => {
    expect(fmtMoney(0.001, USD)).toBe("$0.0010");
    expect(fmtMoney(0.0004, USD)).toBe("$0.0004");
  });
  test("常规金额 → 2 位", () => {
    expect(fmtMoney(5.0, USD)).toBe("$5.00");
    expect(fmtMoney(19.9, USD)).toBe("$19.90");
  });
  test("千分位分组", () => {
    expect(fmtMoney(1234.5, USD)).toBe("$1,234.50");
    expect(fmtMoney(1234567.89, USD)).toBe("$1,234,567.89");
  });
  test("0 → 2 位", () => {
    expect(fmtMoney(0, USD)).toBe("$0.00");
  });
  test("按 billing 汇率换算并套符号", () => {
    expect(fmtMoney(10, { currency: "CNY", symbol: "¥", rate: 7.2 })).toBe("¥72.00");
    expect(fmtMoney(1, { currency: "CNY", symbol: "¥", rate: 7.2 })).toBe("¥7.20");
  });
});

describe("fmtMoneyIn（已是原生币种金额）", () => {
  test("符号按币种代码取，不再换算", () => {
    expect(fmtMoneyIn(10, "CNY")).toBe("¥10.00");
    expect(fmtMoneyIn(2.01, "USD")).toBe("US$2.01");
    expect(fmtMoneyIn(0.0004, "CNY")).toBe("¥0.0004");
  });
});

describe("symbolForCurrency", () => {
  test("已知币种符号", () => {
    expect(symbolForCurrency("USD")).toBe("US$");
    expect(symbolForCurrency("CNY")).toBe("¥");
    expect(symbolForCurrency("EUR")).toBe("€");
    expect(symbolForCurrency("JPY")).toBe("JP¥");
    expect(symbolForCurrency("HKD")).toBe("HK$");
    expect(symbolForCurrency("GBP")).toBe("£");
  });
  test("大小写无关 + 未知回退 $", () => {
    expect(symbolForCurrency("cny")).toBe("¥");
    expect(symbolForCurrency("XYZ")).toBe("$");
    expect(symbolForCurrency(null)).toBe("$");
    expect(symbolForCurrency(undefined)).toBe("$");
  });
});

describe("budgetState", () => {
  test("limit=0 → 关闭，pct=null", () => {
    const s = budgetState(19.86, 0);
    expect(s.enabled).toBe(false);
    expect(s.pct).toBeNull();
    expect(s.over).toBe(false);
    expect(s.warn).toBe(false);
  });
  test("50% 未预警", () => {
    const s = budgetState(5, 10);
    expect(s).toMatchObject({ enabled: true, pct: 50, over: false, warn: false });
  });
  test("80% 预警", () => {
    const s = budgetState(8, 10);
    expect(s).toMatchObject({ enabled: true, pct: 80, over: false, warn: true });
  });
  test("100% 超支", () => {
    const s = budgetState(10, 10);
    expect(s).toMatchObject({ enabled: true, pct: 100, over: true, warn: true });
  });
  test("120% 超支", () => {
    const s = budgetState(12, 10);
    expect(s).toMatchObject({ enabled: true, pct: 120, over: true, warn: true });
  });
  test("pct 四舍五入 2 位", () => {
    expect(budgetState(1, 3).pct).toBe(33.33);
  });
});

describe("byCurrencyRows", () => {
  test("按 actual_usd 降序并映射字段", () => {
    const rows = byCurrencyRows({
      CNY: { calls: 511, actual_native: 10.0, theoretical_native: 20.0, actual_usd: 1.39 },
      USD: { calls: 2000, actual_native: 2.01, theoretical_native: 5.0, actual_usd: 2.01 },
    });
    expect(rows.map((r) => r.currency)).toEqual(["USD", "CNY"]);
    expect(rows[0]).toMatchObject({ currency: "USD", calls: 2000, actual_native: 2.01, actual_usd: 2.01 });
    expect(rows[1]).toMatchObject({ currency: "CNY", calls: 511, actual_native: 10.0 });
  });
  test("空/无效输入 → []", () => {
    expect(byCurrencyRows(null)).toEqual([]);
    expect(byCurrencyRows(undefined)).toEqual([]);
    expect(byCurrencyRows({})).toEqual([]);
  });
});

describe("静态锚点", () => {
  test("metrics.js 拉取 /api/ui/settlement 并渲染结算条", () => {
    const js = read("webui/ui/pages/metrics.js");
    expect(js).toContain("/api/ui/settlement");
    expect(js).toContain("renderUsageSettlement");
    expect(js).toContain("byCurrencyRows");
  });
  test("analysis.js 渲染币种结算行", () => {
    const js = read("webui/ui/pages/analysis.js");
    expect(js).toContain("renderAnaSettlement");
    expect(js).toContain("byCurrencyRows");
  });
  test("settings.js 计费预览", () => {
    const js = read("webui/ui/pages/settings.js");
    expect(js).toContain("billing-preview");
    expect(js).toContain("wireBillingPreview");
  });
  test("index.html 含结算条/预览锚点（无回归）", () => {
    const html = read("webui/index.html");
    expect(html).toContain('id="usage-settlement"');
    expect(html).toContain('id="ana-settlement"');
    expect(html).toContain('id="ui-billing"');
    expect(html).toContain('id="usage-stats"');
    expect(html).toContain('id="usage-model-body"');
    expect(html).toContain('id="ana-tiles"');
  });
});
