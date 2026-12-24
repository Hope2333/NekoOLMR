/* 图表数据整形纯函数单测：整窗 series → chart buckets / 24h spark 48 桶。 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { seriesToBuckets, sparkFromSeries, costMatchLabel } from "../../webui/ui/chart-data.js";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

describe("seriesToBuckets", () => {
  test("空/null → null（回退 calls 分桶）", () => {
    expect(seriesToBuckets(null)).toBeNull();
    expect(seriesToBuckets([])).toBeNull();
    expect(seriesToBuckets([{ n: 1 }])).toBeNull();
  });
  test("整窗 series 映射为 buckets 形状并保留全窗点", () => {
    const now = Math.floor(Date.now() / 1000);
    const series = Array.from({ length: 97 }, (_, i) => ({
      ts: now - (96 - i) * 900, n: i % 3, errors: i % 7 === 0 ? 1 : 0, avg_ms: 10 + i, p95_ms: 20 + i,
    }));
    const b = seriesToBuckets(series);
    expect(b.length).toBe(97);
    expect(b[0].t).toBe(series[0].ts);
    expect(b[96].n).toBe(0);
    expect(b[5]).toMatchObject({ t: series[5].ts, n: 2, err: 0, p95: 25 });
    expect(b[7].err).toBe(1);
  });
});

describe("sparkFromSeries", () => {
  const now = 1_800_000_000;
  const span = 86400;
  test("空 → null", () => {
    expect(sparkFromSeries(null, now, span, 48)).toBeNull();
    expect(sparkFromSeries([], now, span, 48)).toBeNull();
  });
  test("数据从窗口起点铺到终点（不是只在末尾）", () => {
    const series = Array.from({ length: 96 }, (_, i) => ({
      ts: now - span + i * 900, n: 1, errors: 0, p95_ms: 500 + i, avg_ms: 100,
    }));
    const r = sparkFromSeries(series, now, span, 48);
    expect(r.total).toBe(96);
    expect(r.counts[0]).toBe(2);      // 两 900s 进一个 30min 桶
    expect(r.counts[24]).toBe(2);     // 中点也有
    expect(r.counts[47]).toBe(2);     // 末尾也有
    expect(r.p95[0]).toBe(501); // 桶内 2 点取上分位
  });
  test("错误计数与 p95 汇总", () => {
    const series = [
      { ts: now - span + 100, n: 3, errors: 2, p95_ms: 800 },
      { ts: now - span + 200, n: 1, errors: 0, p95_ms: 300 },
    ];
    const r = sparkFromSeries(series, now, span, 48);
    expect(r.total).toBe(4);
    expect(r.errs[0]).toBe(2);
    expect(r.p95[0]).toBe(800);
    expect(r.p95[5]).toBeNull();
  });
});

describe("图表消费整窗 series（静态锚点）", () => {
  test("metrics.js renderChart 优先 seriesToBuckets", () => {
    const src = read("webui/ui/pages/metrics.js");
    expect(src).toMatch(/import \{[^}]*seriesToBuckets[^}]*\} from "\.\.\/chart-data\.js"/);
    expect(src).toContain("seriesToBuckets(metrics?.series) || bucketize(metrics?.calls");
  });
  test("overview.js sparkBuckets 优先 sparkFromSeries", () => {
    const src = read("webui/ui/pages/overview.js");
    expect(src).toMatch(/import \{[^}]*sparkFromSeries[^}]*\} from "\.\.\/chart-data\.js"/);
    expect(src).toContain("sparkFromSeries(state.metrics24h && state.metrics24h.series, now, span, BUCKETS)");
  });
});

describe("costMatchLabel 参考价匹配标签", () => {
  test("四种匹配类型映射中文", () => {
    expect(costMatchLabel("exact")).toBe("精确");
    expect(costMatchLabel("prefix")).toBe("前缀");
    expect(costMatchLabel("contains")).toBe("包含");
    expect(costMatchLabel("similar")).toBe("相似");
  });
  test("大小写与空白容错", () => {
    expect(costMatchLabel(" EXACT ")).toBe("精确");
  });
  test("空值回退相似，未知原样回退", () => {
    expect(costMatchLabel("")).toBe("相似");
    expect(costMatchLabel(null)).toBe("相似");
    expect(costMatchLabel("fuzzy")).toBe("fuzzy");
  });
});
