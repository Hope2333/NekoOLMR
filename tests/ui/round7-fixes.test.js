/* Round7 前端审计修复的静态/纯函数断言（bun test tests/ui）。
 * 覆盖：--muted 三主题定义、服务端数据 esc、门户节流/防抖、轮询门控、
 *       hud keyed、按需加载、无障碍、focus 切壳清理；esc 走真逻辑。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { esc } from "../../webui/ui.js";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

describe("P1#1 --muted 三主题定义", () => {
  test("app.css 在 :root / light / amoled 各定义 --muted", () => {
    const css = read("webui/app.css");
    const hits = css.match(/--muted:/g) || [];
    expect(hits.length).toBeGreaterThanOrEqual(3);
    expect(css).toContain("--muted: var(--on-surface-variant);");
  });
});

describe("P2#5 rules 读取失败提示", () => {
  test("openRules 失败时有横幅/提示文案", () => {
    const src = read("webui/ui/pages/rules.js");
    expect(src).toContain("规则读取失败，以下为默认值");
    expect(src).toContain('role="alert"');
  });
});

describe("P2#16 服务端数据转义", () => {
  test("rules child_overrides 经 esc 输出", () => {
    expect(read("webui/ui/pages/rules.js")).toContain("esc(String((p.child_overrides");
  });
  test("models 继承占位符经 esc", () => {
    const src = read("webui/ui/pages/models.js");
    expect(src).toContain('esc("继承 " + (b[key]');
    expect(src).toContain('esc("继承 " + (b.cost?.[key]');
  });
  test("settings 设置值/默认经 esc", () => {
    const src = read("webui/ui/pages/settings.js");
    expect(src).toContain('value="${esc(i.value ?? "")}"');
    expect(src).toContain('默认 ${esc(i.default ?? "—")}');
  });
  test("blueprints inspector 数字经 esc", () => {
    expect(read("webui/ui/pages/blueprints.js")).toContain('value="${esc(p[key] ?? "")}"');
  });
});

describe("P2#3/4/5 blueprints", () => {
  test("拖拽 rAF 节流：bpScheduleRender + requestAnimationFrame", () => {
    const src = read("webui/ui/pages/blueprints.js");
    expect(src).toContain("function bpScheduleRender()");
    expect(src).toContain("requestAnimationFrame(() =>");
    expect(src).toContain("bpScheduleRender();");
  });
  test("validate 300ms 防抖：bpPreviewNow + setTimeout", () => {
    const src = read("webui/ui/pages/blueprints.js");
    expect(src).toContain("async function bpPreviewNow()");
    expect(src).toContain("setTimeout(bpPreviewNow, 300)");
  });
  test("删除后仅在列表为空时清空表单（状态一致）", () => {
    expect(read("webui/ui/pages/blueprints.js")).toContain(
      "if (!(state.blueprints || []).length) bpFillForm(null);",
    );
  });
  test("团组探活 await 后按 id 重查节点", () => {
    const src = read("webui/ui/pages/blueprints.js");
    expect(src).toContain("#teams-grid [data-team=");
    expect(src).toContain("CSS.escape(teamId)");
  });
});

describe("P2#6 overview 轮询门控", () => {
  test("非 overview/sessions 只更新 state.overview", () => {
    expect(read("webui/ui/bind.js")).toContain(
      'refreshOverview(state.nav === "overview" || state.nav === "sessions")',
    );
    expect(read("webui/ui/core.js")).toContain("if (render) {");
  });
});

describe("P2#10 config-modes mousemove", () => {
  test("rAF 节流 + 复用行高 helper", () => {
    const src = read("webui/ui/pages/config-modes.js");
    expect(src).toContain("function cfgLineHeight(ta)");
    expect(src).toContain("mmRaf = requestAnimationFrame(");
    expect(src).toContain("Math.floor(y / cfgLineHeight(ta))");
  });
});

describe("P2#11 overview hud keyed", () => {
  test("KPI/灯墙按 key 复用元素", () => {
    const src = read("webui/ui/pages/overview.js");
    expect(src).toContain("el.dataset.hk = k.key");
    expect(src).toContain("el.dataset.lk = l.name");
    expect(src).toContain('host.querySelector(".hud-kpis")');
  });
});

describe("P2#12 metrics 历史按需加载", () => {
  test("wireHist 不再模块加载即拉取；指标页进入时触发", () => {
    const src = read("webui/ui/pages/metrics.js");
    const body = src.slice(src.indexOf("function wireHist()"), src.indexOf("export {"));
    expect(body.includes("\n  loadHistory();\n")).toBe(false);
    expect(read("webui/ui/core.js")).toContain("loadHistory();");
  });
});

describe("P2#13/14 无障碍", () => {
  test("apis-filter 有 aria-label", () => {
    expect(read("webui/index.html")).toContain('id="apis-filter" class="ctrl" aria-label="搜索 API"');
  });
  test("bp-pick select 有 aria-label", () => {
    expect(read("webui/ui/pages/settings.js")).toContain("data-bp-pick aria-label=");
  });
  test("seg 容器 role=group 一致；会话 tablist 含调查", () => {
    const html = read("webui/index.html");
    expect(html).toContain('id="ana-dim" role="group"');
    expect(html).toContain('id="inv-kind" role="group"');
    expect(html).toContain('id="theme-seg" role="group"');
    expect(html).toContain('id="sess-tabs" role="tablist" aria-label="会话 · 指标 · 分析 · 调查"');
  });
});

describe("P2#15 focus 切壳清理", () => {
  test("applyShell 切出 focus 时移除 focus-zen/zone/crumb", () => {
    const src = read("webui/ui/core.js");
    expect(src).toContain('document.body.classList.remove("focus-zen")');
    expect(src).toContain('document.querySelector(".focus-zone")?.remove()');
    expect(src).toContain('document.querySelector(".focus-crumb")?.remove()');
  });
});

describe("纯函数 esc（真逻辑）", () => {
  test("转义 5 个 HTML 元字符", () => {
    expect(esc(`a&b<c>d"e'f`)).toBe("a&amp;b&lt;c&gt;d&quot;e&#39;f");
  });
  test("非字符串经 String() 归一，null/undefined 变空串", () => {
    expect(esc(0)).toBe("0");
    expect(esc(null)).toBe("");
    expect(esc(undefined)).toBe("");
  });
});
