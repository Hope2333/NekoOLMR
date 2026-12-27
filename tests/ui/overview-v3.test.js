/* 总览页 V3 静态契约：5 KPI 磁贴 + 调用趋势/服务探活并排 + 在线后端/最近调用卡片化。
 * 纯静态断言（读源文件），无浏览器；行为验证由 CDP headless + ui-audit 覆盖。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

describe("总览 V3 · 磁贴集", () => {
  test("TILE_DEFAULTS 仅 5 个 KPI，去掉旧 trend/gpu/tier", () => {
    const src = read("webui/ui/core.js");
    const m = src.match(/const TILE_DEFAULTS = \[([^\]]*)\]/);
    expect(m).toBeTruthy();
    const keys = m[1].match(/"[^"]+"/g).map((s) => s.replace(/"/g, ""));
    expect(keys).toEqual(["calls", "cache", "sess", "p95", "probes"]);
    for (const dead of ["trend", "gpu", "tier"]) expect(keys).not.toContain(dead);
  });

  test("loadTiles 过滤旧版残留键", () => {
    const src = read("webui/ui/core.js");
    expect(src).toContain(".filter((k) => TILE_DEFAULTS.includes(k))");
  });
});

describe("index.html · 总览结构", () => {
  const html = read("webui/index.html");

  test("保留全部既有 id", () => {
    for (const id of ["stats", "probes", "online-grid", "online-hint", "recent-body", "recent-hint"]) {
      expect(html).toContain(`id="${id}"`);
    }
  });

  test("新增趋势卡 / 探活卡容器", () => {
    expect(html).toContain('id="trend-card"');
    expect(html).toContain('id="trend-body"');
    expect(html).toContain('id="trend-sub"');
    expect(html).toContain('id="trend-total"');
    expect(html).toContain('id="probe-card"');
    expect(html).toContain("调用趋势 · 24H");
  });

  test("最近调用卡片化（#recent-hint 位于卡片头部内）", () => {
    expect(html).toContain('class="card flush ov-recent"');
    expect(html).toContain("ov-recent-head");
    expect(html).toContain("ov-recent-table");
  });
});

describe("overview.js · V3 渲染", () => {
  const src = read("webui/ui/pages/overview.js");

  test("KPI 磁贴带 .stat.kpi + 图标片 + 脚注色调", () => {
    expect(src).toContain('el.className = "stat kpi"');
    expect(src).toContain("kpi-icon");
    expect(src).toContain("tone-${d.tone}");
  });

  test("5 个 KPI 键齐全，旧 trend 宽磁贴已移除", () => {
    expect(src).toContain('label: "调用（窗口内）"');
    expect(src).toContain('label: "缓存命中"');
    expect(src).toContain('label: "活跃会话"');
    expect(src).toContain('label: "P95 延迟"');
    expect(src).toContain('label: "服务探活"');
    for (const ic of ["activity", "zap", "message", "clock", "shield"]) {
      expect(src).toContain(`icon: "${ic}"`);
    }
    expect(src).not.toContain("chart: true");
  });

  test("调用趋势卡渲染函数已导出", () => {
    expect(src).toContain("function renderTrendCard");
    expect(src).toMatch(/export \{[^}]*renderTrendCard/);
  });

  test("趋势图含 y 轴刻度、5 网格线与空心数据点", () => {
    expect(src).toContain("spark-canvas");
    expect(src).toContain('class="spark-y"');
    expect(src).toContain('class="spark-dot"');
    expect(src).toContain("峰值 P95");
    expect(src).toContain("for (let g = 0; g < 5; g++)");
  });

  test("探活卡新行结构 + 后端标签推导", () => {
    expect(src).toContain("function probeTag");
    expect(src).toContain("probe-id");
    expect(src).toContain("probe-bar");
  });

  test("在线后端保留 probe-online 按钮行为与新行结构", () => {
    expect(src).toContain('data-act="probe-online"');
    expect(src).toContain("online-lines");
    expect(src).toContain("online-top");
  });
});
