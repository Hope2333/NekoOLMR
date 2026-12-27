/* 模型抽屉「时段分价」编辑器 + 设置页提示：静态锚点单测（bun test tests/ui）。 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

describe("models.js 时段分价编辑器（静态）", () => {
  const src = read("webui/ui/pages/models.js");

  test("成本草稿读写 time_tiers / holidays / time_tz", () => {
    expect(src).toContain("time_tiers");
    expect(src).toContain("holidays");
    expect(src).toContain("time_tz");
    expect(src).toMatch(/draft\.cost\.time_tz/);
    expect(src).toMatch(/draft\.cost\.holidays/);
    expect(src).toMatch(/draft\.cost\.time_tiers/);
  });

  test("DOM 锚点：添加按钮 / 时段行 / 时区 / 节假日", () => {
    expect(src).toContain('id="me-tier-add"');
    expect(src).toContain('id="me-cost-tiers"');
    expect(src).toContain('data-me-tier="name"');
    expect(src).toContain('data-me-tier="default"');
    expect(src).toContain('data-me-tier="start"');
    expect(src).toContain('data-me-tier="end"');
    expect(src).toContain('data-me-tier="day"');
    expect(src).toContain('data-me-tier="multiplier"');
    expect(src).toContain("data-me-tier-price");
    expect(src).toContain("data-me-tier-del");
    expect(src).toContain("data-me-cost-tz");
    expect(src).toContain("data-me-cost-holidays");
    expect(src).toContain("时段分价（高峰/空闲）");
  });

  test("序列化与校验：default 互斥 / HH:MM / 倍率", () => {
    expect(src).toContain("function tierToCfg");
    expect(src).toContain("function validateTimeTiers");
    expect(src).toMatch(/兜底时段不得设开始\/结束时间/);
    expect(src).toMatch(/缺少开始\/结束时间/);
    expect(src).toMatch(/最多只能有一个兜底时段/);
    expect(src).toMatch(/倍率须为正数/);
    /* 勾选兜底时取消其它行 */
    expect(src).toMatch(/delete x\.default/);
  });

  test("saveModelEditor 校验在 POST 之前", () => {
    const save = src.slice(src.indexOf("async function saveModelEditor"));
    const errIdx = save.indexOf("validateTimeTiers");
    const postIdx = save.indexOf("update-model");
    expect(errIdx).toBeGreaterThan(-1);
    expect(postIdx).toBeGreaterThan(errIdx);
  });

  test("CSS：时段分价块 + 窄屏不溢出", () => {
    const css = read("webui/app.css");
    expect(css).toContain(".me-tier-block");
    expect(css).toContain(".me-tier-row");
    expect(css).toContain(".me-tier-prices");
    expect(css).toContain(".me-tier-foot");
  });
});

describe("设置 → 计费：时段分价提示（静态）", () => {
  const settings = read("webui/ui/pages/settings.js");
  const html = read("webui/index.html");
  test("提示文案出现在计费预览内", () => {
    expect(settings).toContain("时段分价");
    expect(settings).toContain("模型 → 编辑 → 成本 → 时段分价");
    expect(settings).toContain("指标 → 平台用量");
    expect(settings).toContain("billing-preview");
    expect(html + settings).toContain("时段分价");
  });
});
