/* 总览样式切换（Prism / Prism+）+ 设置系统 bool 开关：静态契约。
 * 纯静态断言（读源文件），行为由 CDP headless + ui-audit 覆盖。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync, existsSync } from "node:fs";
import { join } from "node:path";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

describe("外观 → 总览样式", () => {
  const html = read("webui/index.html");

  test("appearance pane 内有总览样式段控 #ovstyle-seg", () => {
    expect(html).toContain('id="ovstyle-seg"');
    const pane = html.slice(html.indexOf('data-setpane="appearance"'));
    const segStart = pane.indexOf('id="ovstyle-seg"');
    expect(segStart).toBeGreaterThan(-1);
    const seg = pane.slice(segStart, pane.indexOf("</div>", segStart));
    expect(seg).toContain('class="seg-hl"');
    expect(seg).toContain('data-val="prism"');
    expect(seg).toContain('data-val="prism-plus"');
    expect(seg).toContain(">Prism<");
    expect(seg).toContain(">Prism+<");
  });

  test("两套总览容器并存：#ov-plus 默认显示、#ov-legacy 默认隐藏", () => {
    expect(html).toContain('id="ov-plus"');
    expect(html).toContain('id="ov-legacy" hidden');
    // V3 的既有 id 仍唯一（legacy 用 ovl- 前缀，不重复）
    expect(html.split('id="stats"').length - 1).toBe(1);
    expect(html).not.toContain('id="ovl-stats"');
  });
});

describe("core.js · 样式分发", () => {
  const src = read("webui/ui/core.js");

  test("引入 legacy 渲染并保留 localStorage 键", () => {
    expect(src).toContain('from "./pages/overview-legacy.js"');
    expect(src).toContain("renderLegacy");
    expect(src).toContain("renderLegacyRecent");
    expect(src).toContain('"olmr.ovStyle"');
  });

  test("ovStyle 默认 prism-plus，prism 才走旧版", () => {
    expect(src).toMatch(/function ovStyle\(\)[\s\S]*?=== "prism" \? "prism" : "prism-plus"/);
    expect(src).toContain("function applyOverviewStyle");
    expect(src).toContain('plus.hidden = style === "prism"');
    expect(src).toContain('leg.hidden = style !== "prism"');
  });

  test("总览/指标刷新走分发函数", () => {
    expect(src).toContain("renderOverviewStyle(data)");
    expect(src).toContain("renderOverviewRecent(data)");
    expect(src).toMatch(/export \{[^}]*applyOverviewStyle/);
    expect(src).toMatch(/export \{[^}]*ovStyle/);
  });
});

describe("overview-legacy.js · 旧版渲染", () => {
  const src = read("webui/ui/pages/overview-legacy.js");

  test("文件存在且导出两个入口", () => {
    expect(existsSync(join(ROOT, "webui/ui/pages/overview-legacy.js"))).toBe(true);
    expect(src).toContain("export { renderLegacy, renderLegacyRecent };");
  });

  test("旧版模板用 ovl- 前缀 id，避免与 V3 冲突", () => {
    for (const id of ["ovl-stats", "ovl-probes", "ovl-online-grid", "ovl-online-hint", "ovl-recent-body", "ovl-recent-hint"]) {
      expect(src).toContain(`id="${id}"`);
    }
  });

  test("旧版磁贴含 trend 宽磁贴，且保留磁贴管理与探活按钮", () => {
    expect(src).toContain('const LEGACY_DEFAULTS = ["calls", "cache", "sess", "p95", "probes", "trend"]');
    expect(src).toContain('chart: true');
    expect(src).toContain('data-cmd="up"');
    expect(src).toContain('data-restore=');
    expect(src).toContain('data-act="probe-online"');
  });
});

describe("设置 → 系统 · bool 开关", () => {
  const src = read("webui/ui/pages/settings.js");

  test("refreshSettings 渲染 type=bool 为 .switch checkbox", () => {
    expect(src).toContain('if (i.type === "bool")');
    expect(src).toContain('<label class="switch"><input type="checkbox" data-setkey=');
    // 外层用 div.set-row 而非嵌套 label
    expect(src).toContain('<div class="set-row" title=');
  });

  test("saveSettings 对 checkbox 提交布尔 el.checked", () => {
    expect(src).toContain('el.type === "checkbox" ? el.checked : el.value');
  });

  test("外观段控 wireSeg/syncSeg 接到 #ovstyle-seg", () => {
    expect(src).toContain('wireSeg($("#ovstyle-seg"), (val) => applyOverviewStyle(val))');
    expect(src).toContain('syncSeg($("#ovstyle-seg")');
    expect(src).toMatch(/import \{[^}]*applyOverviewStyle[^}]*\} from "\.\.\/core\.js"/);
  });
});

describe("后端 lan_access（bool）静态契约", () => {
  test("前端开关对应 registry 键名 lan_access", () => {
    // 后端在 system 组暴露 lan_access(type=bool)；前端通过 data-setkey 动态渲染，无需硬编码
    const src = read("webui/ui/pages/settings.js");
    expect(src).toContain('data-setkey="${esc(i.key)}"');
  });
});
