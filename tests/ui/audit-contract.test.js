/* 契约测试：审计门禁清单必须与运行时路由/设置面板严格一致（04 要案 A9）。
 * 防止新增路由（如 media/components）或被漏掉的路由绕过 ui-audit。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

function arrayOf(src, name) {
  const m = src.match(new RegExp(`const\\s+${name}\\s*=\\s*\\[([\\s\\S]*?)\\];`));
  if (!m) throw new Error(`未找到 ${name}`);
  return [...m[1].matchAll(/"([^"]+)"/g)].map((x) => x[1]);
}

describe("ui-audit 门禁契约", () => {
  const core = read("webui/ui/core.js");
  const audit = read("tools/ui-audit.mjs");
  const html = read("webui/index.html");

  const titles = [...core.match(/const TITLES = \{([\s\S]*?)\n\};/)[1].matchAll(/^\s*([a-z0-9_]+)\s*:/gm)].map((m) => m[1]);
  const allPages = arrayOf(audit, "ALL_PAGES");
  const setPanes = arrayOf(audit, "SET_PANES");
  const htmlPanes = [...html.matchAll(/data-setpane="([^"]+)"/g)].map((m) => m[1]);
  const htmlSetBtns = [...html.matchAll(/data-set="([^"]+)"/g)].map((m) => m[1]);

  test("ALL_PAGES 与 core.js TITLES 完全一致（15 路由）", () => {
    expect([...allPages].sort()).toEqual([...titles].sort());
    expect(allPages.length).toBe(15);
    expect(allPages).toContain("media");
    expect(allPages).toContain("components");
    expect(new Set(allPages).size).toBe(allPages.length);
  });

  test("SET_PANES 与 index.html 的 7 个设置面板一一对应", () => {
    expect([...setPanes].sort()).toEqual([...new Set(htmlPanes)].sort());
    expect(setPanes.length).toBe(7);
    expect([...new Set(htmlSetBtns)].sort()).toEqual([...setPanes].sort());
  });

  test("ui-audit 对 blueprints 逐面板巡检（SET_PANES 遍历）", () => {
    expect(audit).toContain('data-set="${pane}"');
    expect(audit).toContain("for (const pane of SET_PANES)");
  });
});
