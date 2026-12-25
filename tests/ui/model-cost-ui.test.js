/* 成本表单升级 + 参考价查询 + 汇率绑定面板：静态锚点单测（bun test tests/ui）。 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

describe("models.js 成本区升级（静态）", () => {
  const src = read("webui/ui/pages/models.js");
  test("四字段输入 + 币种 select", () => {
    expect(src).toContain('data-me-cost="cache_read"');
    expect(src).toContain('data-me-cost="cache_write"');
    expect(src).toContain("data-me-cost-currency");
    expect(src).toContain('data-me-cost="input"');
    expect(src).toContain('data-me-cost="output"');
  });
  test("参考价查询端点与匹配标签", () => {
    expect(src).toContain("/api/ui/model-cost-db");
    expect(src).toContain('id="me-cost-query"');
    expect(src).toContain('id="me-cost-lookup"');
    expect(src).toContain('id="me-cost-matches"');
    expect(src).toContain("costMatchLabel");
    expect(src).toContain("无参考");
  });
  test("填入逻辑写回成本草稿与输入框", () => {
    expect(src).toContain('["currency", "input", "output", "cache_read", "cache_write"]');
    expect(src).toContain('["input", "output", "cache_read", "cache_write"]');
    expect(src).toMatch(/c\[k\] = m\[k\]/);
  });
  test("保存成本带 currency", () => {
    expect(src).toMatch(/draft\.cost\.currency/);
    expect(src).toMatch(/const cost = \{\};/);
  });
  test("CNY 原生表单（每百万 token）", () => {
    expect(src).toContain('id="me-cny-form"');
    expect(src).toContain('data-me-cny="input"');
    expect(src).toContain('data-me-cny="output"');
    expect(src).toContain('data-me-cny="cache_read"');
    expect(src).toContain('data-me-cny="cache_write"');
    expect(src).toContain('id="me-cny-convert"');
    expect(src).toContain('id="me-cny-apply"');
    expect(src).toContain("/api/ui/billing");
    expect(src).toContain("billing?.usd_to_cny");
    expect(src).toContain("derived");
    const css = read("webui/app.css");
    expect(css).toContain(".me-cny-form");
    expect(css).toContain(".me-cny-actions");
  });
  test("成本区单元格类 + CSS 2×2 网格", () => {
    const css = read("webui/app.css");
    expect(css).toContain(".me-cost-grid");
    expect(css).toContain("repeat(2, minmax(0, 1fr))");
    expect(css).toContain("@media (max-width: 520px)");
  });
});

describe("settings.js 汇率绑定面板（静态）", () => {
  const src = read("webui/ui/pages/settings.js");
  test("刷新按钮 + POST 端点 + Content-Type", () => {
    expect(src).toContain('id="billing-fx-refresh"');
    expect(src).toContain("/api/ui/billing/fx/refresh");
    expect(src).toContain("Content-Type");
    expect(src).toContain('body: "{}"');
  });
  test("预览含来源文案（自定义/外部上游）与状态派生", () => {
    expect(src).toContain("外部上游（open.er-api.com）");
    expect(src).toContain("自定义绑定");
    expect(src).toContain("fx_source");
    expect(src).toMatch(/fx\.stale/);
    expect(src).toMatch(/fx\.fetched_at/);
    expect(src).toMatch(/fx\.error/);
    expect(src).toMatch(/fx\.sources/);
  });
  test("保存 billing 后重拉设置刷新预览", () => {
    expect(src).toContain('[data-group="billing"]');
    expect(src).toMatch(/await refreshSettings\(\)/);
  });
  test("外部上游时预览用生效汇率 bill.rates（非自定义输入）", () => {
    expect(src).toContain("bill.rates");
    expect(src).toMatch(/upRate\("CNY"\)/);
    expect(src).toContain("（外部上游）");
  });
});
