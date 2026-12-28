/* 列表组件（R14）：表格 ↔ 卡片自适应。
 * 纯函数 listViewMode 单测 + 结构锚点（index.html 标记、app.css 卡片样式、bind.js 接线）。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { listViewMode } from "../../webui/ui/list-view.js";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

describe("listViewMode", () => {
  test("容器宽于表格最小宽 → table", () => {
    expect(listViewMode(1200, 960)).toBe("table");
    expect(listViewMode(960, 960)).toBe("table");
  });
  test("容器窄于表格最小宽 → cards", () => {
    expect(listViewMode(800, 960)).toBe("cards");
    expect(listViewMode(390, 960)).toBe("cards");
  });
  test("隐藏页/非法值 → table（不误切）", () => {
    expect(listViewMode(0, 960)).toBe("table");
    expect(listViewMode(-1, 960)).toBe("table");
    expect(listViewMode(800, 0)).toBe("table");
    expect(listViewMode(undefined, 960)).toBe("table");
    expect(listViewMode("800", "960")).toBe("cards");
  });
});

describe("结构锚点", () => {
  test("index.html 模型/媒体表包装器挂 data-list-auto + data-list-min", () => {
    const html = read("webui/index.html");
    const hits = html.match(/class="table-wrap models-table-wrap" data-list-auto data-list-min="960"/g) || [];
    expect(hits.length).toBeGreaterThanOrEqual(2);
  });
  test("app.css 定义 .is-cards 卡片式与 td::before attr(data-label)", () => {
    const css = read("webui/app.css");
    expect(css).toContain(".table-wrap.is-cards table.data thead { display: none; }");
    expect(css).toContain("content: attr(data-label);");
    expect(css).toContain(".table-wrap.is-cards .models-table { min-width: 0;");
    expect(css).toContain(".table-wrap.is-cards table.data tbody td.chk::before { content: none; }");
  });
  test("bind.js 接入 wireAutoList", () => {
    const js = read("webui/ui/bind.js");
    expect(js).toContain('import { wireAutoList } from "./list-view.js"');
    expect(js).toContain("wireAutoList();");
  });
  test("list-view.js 导出纯函数与挂载器", () => {
    const js = read("webui/ui/list-view.js");
    for (const fn of ["listViewMode", "headerLabels", "labelTable", "applyListView", "wireAutoList"]) {
      expect(js).toContain(`export function ${fn}`);
    }
    expect(js).toContain("MutationObserver");
    expect(js).toContain("ResizeObserver");
  });
  test("UI-FRAMEWORK 登记 R14", () => {
    expect(read("docs/UI-FRAMEWORK.md")).toContain("R14 列表组件");
  });
});
