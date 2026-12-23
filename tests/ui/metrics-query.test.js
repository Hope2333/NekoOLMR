/* 指标页整页查询系统：查询状态 / 历史图几何 / 汇总 纯函数 + 静态锚点。 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import {
  histBucketFor, histGeometry, histSummary, mqHistoryQuery, mqMetricsQuery, mqRangeSecs, parseMqRange,
} from "../../webui/ui/chart-data.js";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

describe("parseMqRange", () => {
  test("空/非法 → 默认 24h preset", () => {
    expect(parseMqRange(null)).toEqual({ mode: "preset", window: 86400 });
    expect(parseMqRange("not json")).toEqual({ mode: "preset", window: 86400 });
    expect(parseMqRange({ mode: "preset", window: 0 })).toEqual({ mode: "preset", window: 86400 });
    expect(parseMqRange({ mode: "custom", since: 10, until: 5 })).toEqual({ mode: "preset", window: 86400 });
  });
  test("preset / custom 原样还原", () => {
    expect(parseMqRange('{"mode":"preset","window":3600}')).toEqual({ mode: "preset", window: 3600 });
    expect(parseMqRange({ mode: "custom", since: 100, until: 500 })).toEqual({ mode: "custom", since: 100, until: 500 });
  });
});

describe("查询 → 接口 query string", () => {
  const now = 1_800_000_000;
  test("preset 走 window", () => {
    const r = parseMqRange({ mode: "preset", window: 21600 });
    expect(mqRangeSecs(r, now)).toEqual({ since: now - 21600, until: now });
    expect(mqMetricsQuery(r, now)).toBe("window=21600");
    expect(mqHistoryQuery(r, now)).toBe(`since=${now - 21600}&until=${now}&bucket=60`);
  });
  test("custom 走 since/until（主接口带 window 兜底）", () => {
    const r = { mode: "custom", since: now - 172800, until: now };
    expect(mqMetricsQuery(r, now)).toBe(`window=172800&since=${now - 172800}&until=${now}`);
    expect(mqHistoryQuery(r, now)).toBe(`since=${now - 172800}&until=${now}&bucket=3600`);
  });
});

describe("histBucketFor", () => {
  test("≤1d 60s / ≤7d 3600s / 更大 21600s", () => {
    expect(histBucketFor(900)).toBe(60);
    expect(histBucketFor(86400)).toBe(60);
    expect(histBucketFor(86401)).toBe(3600);
    expect(histBucketFor(604800)).toBe(3600);
    expect(histBucketFor(2592000)).toBe(21600);
  });
});

describe("histGeometry", () => {
  const pts = Array.from({ length: 5 }, (_, i) => ({ ts: 1000 + i * 60, n: i + 1, avg_ms: 10 + i, p95_ms: 20 + i * 2 }));
  test("宽 ≥320、坐标在绘图区内、索引夹紧", () => {
    const g = histGeometry(pts, 200, 100);
    expect(g.W).toBe(320);
    expect(g.X(1000)).toBeCloseTo(g.padL, 5);
    expect(g.X(1240)).toBeCloseTo(g.W - g.padR, 5);
    expect(g.YMs(g.maxMs)).toBeCloseTo(g.padT, 5);
    expect(g.YMs(0)).toBeCloseTo(g.baseY, 5);
    expect(g.YN(g.maxN)).toBeCloseTo(g.padT, 5);
    expect(g.indexAt(0)).toBe(0);
    expect(g.indexAt(g.W)).toBe(4);
    expect(g.indexAt(-999)).toBe(0);
  });
  test("空点集不抛", () => {
    const g = histGeometry([], 720, 170);
    expect(g.x1).toBe(g.x0 + 1);
    expect(g.indexAt(400)).toBe(0);
  });
});

describe("histSummary", () => {
  test("总调用 / 错误总数 / P95 峰值 / 加权均值", () => {
    const r = histSummary([
      { n: 2, errors: 1, avg_ms: 10, p95_ms: 40 },
      { n: 6, errors: 0, avg_ms: 30, p95_ms: 60 },
      { n: 0, errors: 2, avg_ms: 0, p95_ms: 0 },
    ]);
    expect(r.total).toBe(8);
    expect(r.errTotal).toBe(3);
    expect(r.p95Peak).toBe(60);
    expect(r.avg).toBe(25); // (10*2 + 30*6) / 8
  });
});

describe("静态锚点", () => {
  test("index.html 查询栏 + 历史图/表，无旧 metrics-window", () => {
    const html = read("webui/index.html");
    for (const id of ["mq-preset", "mq-apply", "mq-export", "hist-series", "hist-table", "mq-range-btn", "mq-cal"]) {
      expect(html).toContain(`id="${id}"`);
    }
    expect(html).not.toContain('id="metrics-window"');
    expect(html).not.toContain('id="hist-range"');
  });
  test("metrics.js 用 olmr.mqRange，renderHistoryChart 含 4 系列", () => {
    const src = read("webui/ui/pages/metrics.js");
    expect(src).toContain("olmr.mqRange");
    for (const k of ['S.has("calls")', 'S.has("latency")', 'S.has("p95")', 'S.has("errors")']) {
      expect(src).toContain(k);
    }
    expect(src).toContain("histGeometry(pts, width, height)");
    expect(src).toContain("renderHistTable(pts)");
    expect(src).toContain("olmr.histSeries");
  });
  test("bind.js 不再引用 metrics-window / metricsWindow", () => {
    const src = read("webui/ui/bind.js");
    expect(src).not.toContain("metrics-window");
    expect(src).not.toContain("metricsWindow");
  });
  test("core.js refreshMetrics 走查询状态（preset/custom 兼容回退）", () => {
    const src = read("webui/ui/core.js");
    expect(src).toContain("mqMetricsQuery(range)");
    expect(src).toContain("指标接口暂不支持自定义区间");
  });
});
