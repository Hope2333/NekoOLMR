/* 审计 round13 WebUI 修复回归（P2-10 / P2-11 / P2-12）。
 * P2-10 models.js refreshModelHealth 无调用 → renderModels 后调用 + 单飞防并发。
 * P2-11 metrics.js loadHistory/loadUsage 无请求序号 → 陈旧响应丢弃。
 * P2-12 calendar-picker.js mount 在 document 上挂监听无 dispose → 返回 destroy() 并在重挂前调用。
 * 行为断言用最小 stub（new Function 沙箱 / 伪 DOM），不依赖浏览器。 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { mountRangePicker } from "../../webui/ui/calendar-picker.js";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

function extract(src, re) {
  const m = src.match(re);
  if (!m) throw new Error(`未找到目标代码：${re}`);
  return m[0];
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/* ---------------------------------------------------------- P2-10 */

describe("P2-10 refreshModelHealth 接入渲染", () => {
  const models = read("webui/ui/pages/models.js");
  const html = read("webui/index.html");
  const bind = read("webui/ui/bind.js");

  test("功能仍在线（DOM/按钮/接口都在），不是死代码", () => {
    expect(html).toContain('id="model-health"');
    expect(html).toContain('id="model-unhide"');
    expect(bind).toContain('$("#model-unhide")?.addEventListener("click", unhideModels)');
  });

  test("renderModels 内调用 refreshModelHealth", () => {
    const body = extract(models, /function renderModels\(\)[\s\S]*?\n}\n/);
    expect(body).toContain("refreshModelHealth();");
  });

  test("单飞防并发 + 渲染健康状态；并发第二次调用不重复发请求", async () => {
    const fnSrc = extract(
      models,
      /let _modelHealthPending = false;[^\n]*\n(?:async )?function refreshModelHealth\(\)[\s\S]*?\n}\n/,
    );
    const el = { textContent: "", title: "" };
    const btn = { hidden: true };
    const $ = (sel) => (sel === "#model-health" ? el : sel === "#model-unhide" ? btn : null);
    let calls = 0;
    let gate = null;
    const fetchStub = () => {
      calls += 1;
      gate = deferred();
      return gate.promise;
    };
    const run = new Function("$", "fetch", `${fnSrc}\nreturn refreshModelHealth;`);
    const refresh = run($, fetchStub);
    const p1 = refresh();
    const p2 = refresh(); // 在途期间再调 → 复用/跳过，不再发请求
    expect(calls).toBe(1);
    gate.resolve({ ok: true, json: async () => ({ hidden: ["m-dead"], hide_after: 3, ttl_seconds: 600 }) });
    await Promise.all([p1, p2]);
    expect(calls).toBe(1);
    expect(el.textContent).toBe("已隐藏 1 个失败模型");
    expect(el.title).toContain("m-dead");
    expect(btn.hidden).toBe(false);
    // 完成后可再次刷新
    gate = null;
    const p3 = refresh();
    expect(calls).toBe(2);
    gate.resolve({ ok: true, json: async () => ({ hidden: [] }) });
    await p3;
    expect(el.textContent).toBe("");
    expect(btn.hidden).toBe(true);
  });

  test("请求失败时不抛错，清空面板", async () => {
    const fnSrc = extract(
      models,
      /let _modelHealthPending = false;[^\n]*\n(?:async )?function refreshModelHealth\(\)[\s\S]*?\n}\n/,
    );
    const el = { textContent: "x", title: "y" };
    const btn = { hidden: false };
    const $ = (sel) => (sel === "#model-health" ? el : sel === "#model-unhide" ? btn : null);
    const fetchStub = () => Promise.resolve({ ok: false, status: 500, json: async () => ({}) });
    const refresh = new Function("$", "fetch", `${fnSrc}\nreturn refreshModelHealth;`)($, fetchStub);
    await expect(refresh()).resolves.toBeUndefined();
    expect(el.textContent).toBe("");
    expect(btn.hidden).toBe(true);
  });
});

/* ---------------------------------------------------------- P2-11 */

describe("P2-11 loadHistory 请求序号保护", () => {
  const metrics = read("webui/ui/pages/metrics.js");
  const fnSrc = extract(metrics, /let _historySeq = 0;\nasync function loadHistory\(\)[\s\S]*?\n}\n/);

  function setup() {
    let currentRange = { mode: "custom", since: 100, until: 200 };
    const fetches = [];
    const renders = [];
    const toasts = [];
    const hint = { textContent: "" };
    const $ = (sel) => (sel === "#hist-hint" ? hint : null);
    const jsonFetch = (url) => {
      const d = deferred();
      fetches.push({ url, ...d });
      return d.promise;
    };
    const sandbox = new Function(
      "$", "jsonFetch", "mqState", "mqHistoryQuery", "renderHistoryChart", "histFmtTs", "toast",
      `let histPoints = [];\n${fnSrc}\nreturn { loadHistory, getPoints: () => histPoints };`,
    );
    const api = sandbox(
      $,
      jsonFetch,
      () => currentRange,
      (r) => `since=${r.since}&until=${r.until}`,
      (d) => renders.push(d),
      (t) => String(t),
      (msg) => toasts.push(msg),
    );
    return { api, fetches, renders, toasts, setRange: (r) => { currentRange = r; } };
  }

  test("旧请求后到不覆盖新选区间结果", async () => {
    const { api, fetches, renders, setRange } = setup();
    const pOld = api.loadHistory();
    setRange({ mode: "custom", since: 300, until: 400 });
    const pNew = api.loadHistory();
    expect(fetches.length).toBe(2);
    expect(fetches[1].url).toContain("since=300");
    // 新请求先返回
    fetches[1].resolve({ n: 1, kind: "raw", series: [{ ts: 400, n: 1 }], stats: {}, since: 300, until: 400 });
    await pNew;
    expect(renders.length).toBe(1);
    expect(api.getPoints()).toEqual([{ ts: 400, n: 1 }]);
    // 旧请求后到 → 丢弃
    fetches[0].resolve({ n: 1, kind: "raw", series: [{ ts: 100, n: 9 }], stats: {}, since: 100, until: 200 });
    await pOld;
    expect(renders.length).toBe(1);
    expect(api.getPoints()).toEqual([{ ts: 400, n: 1 }]);
  });

  test("陈旧请求失败不弹错（toast 不触发）", async () => {
    const { api, fetches, toasts, setRange } = setup();
    const pOld = api.loadHistory();
    setRange({ mode: "custom", since: 300, until: 400 });
    const pNew = api.loadHistory();
    fetches[1].resolve({ n: 1, kind: "raw", series: [], stats: {} });
    await pNew;
    fetches[0].reject(new Error("boom"));
    await pOld;
    expect(toasts.length).toBe(0);
  });
});

describe("P2-11 loadUsage 请求序号保护", () => {
  const metrics = read("webui/ui/pages/metrics.js");
  const fnSrc = extract(metrics, /let _usageSeq = 0;\nasync function loadUsage\(\)[\s\S]*?\n}\n/);

  function setup() {
    const fetches = [];
    const renders = [];
    const empties = [];
    const status = { textContent: "" };
    const $ = (sel) => (sel === "#usage-stats" ? {} : sel === "#usage-status" ? status : null);
    const jsonFetch = (url) => {
      const d = deferred();
      fetches.push({ url, ...d });
      return d.promise;
    };
    const sandbox = new Function(
      "$", "jsonFetch", "mqRaw", "usageMetricsQuery", "usageAnalysisQuery", "usageRangeLabel",
      "usageRows", "usageDaily", "renderUsage", "usageEmpty",
      `let usageRangeState = { mode: "preset", window: 86400 };\n${fnSrc}\nreturn loadUsage;`,
    );
    const loadUsage = sandbox(
      $,
      jsonFetch,
      () => "null",
      () => "m",
      (dim) => `dim=${dim}`,
      () => "label",
      (rows) => rows || [],
      () => [],
      (data) => renders.push(data),
      (msg) => empties.push(msg),
    );
    return { loadUsage, fetches, renders, empties };
  }

  function resolveBatch(fetches, start, currency) {
    const batch = fetches.slice(start, start + 6);
    for (let i = 0; i < batch.length; i += 1) {
      batch[i].resolve(i === 0
        ? { billing: { currency, rate: 1, symbol: "$" }, series: [] }
        : { rows: [] });
    }
  }

  test("旧响应后到不覆盖新结果", async () => {
    const { loadUsage, fetches, renders } = setup();
    const pOld = loadUsage();
    const pNew = loadUsage();
    expect(fetches.length).toBe(12);
    resolveBatch(fetches, 6, "CNY");
    await pNew;
    expect(renders.length).toBe(1);
    expect(renders[0].billing.currency).toBe("CNY");
    resolveBatch(fetches, 0, "USD");
    await pOld;
    expect(renders.length).toBe(1);
    expect(renders[0].billing.currency).toBe("CNY");
  });

  test("陈旧请求失败不触发空态/错误状态", async () => {
    const { loadUsage, fetches, renders, empties } = setup();
    const pOld = loadUsage();
    const pNew = loadUsage();
    resolveBatch(fetches, 6, "CNY");
    await pNew;
    fetches[0].reject(new Error("boom"));
    await pOld;
    expect(renders.length).toBe(1);
    expect(empties.length).toBe(0);
  });
});

/* ---------------------------------------------------------- P2-12 */

describe("P2-12 calendar-picker destroy()", () => {
  const cal = read("webui/ui/calendar-picker.js");
  const metrics = read("webui/ui/pages/metrics.js");

  function fakeTarget() {
    const listeners = new Map();
    return {
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, new Set());
        listeners.get(type).add(fn);
      },
      removeEventListener(type, fn) {
        listeners.get(type)?.delete(fn);
      },
      count(type) {
        return listeners.get(type)?.size || 0;
      },
      fire(type, ev = {}) {
        for (const fn of [...(listeners.get(type) || [])]) fn(ev);
      },
    };
  }

  function fakeDom() {
    const btn = Object.assign(fakeTarget(), {
      querySelector: () => null,
      setAttribute() {},
      contains: () => false,
      focus() {},
    });
    const pop = Object.assign(fakeTarget(), {
      hidden: true,
      innerHTML: "",
      contains: () => false,
      querySelector: () => null,
    });
    const doc = Object.assign(fakeTarget(), {
      nodeType: 9,
      querySelector: (sel) => (sel === "#mq-range-btn" ? btn : sel === "#mq-cal" ? pop : null),
    });
    return { doc, btn, pop };
  }

  test("destroy 移除 document/按钮/弹层监听器，且之后 open 为 no-op", () => {
    const { doc, btn, pop } = fakeDom();
    const picker = mountRangePicker(doc, { onChange() {} });
    expect(typeof picker.destroy).toBe("function");
    expect(doc.count("keydown")).toBe(1);
    expect(doc.count("pointerdown")).toBe(1);
    expect(btn.count("click")).toBe(1);
    expect(pop.count("click")).toBe(1);

    picker.open();
    expect(pop.hidden).toBe(false);
    doc.fire("keydown", { key: "Escape" });
    expect(pop.hidden).toBe(true);

    picker.destroy();
    expect(doc.count("keydown")).toBe(0);
    expect(doc.count("pointerdown")).toBe(0);
    expect(btn.count("click")).toBe(0);
    expect(pop.count("click")).toBe(0);

    picker.open();
    expect(pop.hidden).toBe(true); // 销毁后不再打开
    doc.fire("keydown", { key: "Escape" });
    doc.fire("pointerdown", { target: {} });
    expect(pop.hidden).toBe(true);
  });

  test("重挂前 destroy：监听器数量不累积", () => {
    const { doc, btn, pop } = fakeDom();
    const p1 = mountRangePicker(doc, {});
    p1.destroy();
    const p2 = mountRangePicker(doc, {});
    expect(doc.count("keydown")).toBe(1);
    expect(doc.count("pointerdown")).toBe(1);
    expect(btn.count("click")).toBe(1);
    expect(pop.count("click")).toBe(1);
    p2.destroy();
    expect(doc.count("keydown")).toBe(0);
    expect(doc.count("pointerdown")).toBe(0);
  });

  test("无锚点时也返回 destroy 空实现", () => {
    const doc = Object.assign(fakeTarget(), { nodeType: 9, querySelector: () => null });
    const picker = mountRangePicker(doc, {});
    expect(() => picker.destroy()).not.toThrow();
    expect(doc.count("keydown")).toBe(0);
  });

  test("metrics.js 两个挂载点重挂前先 destroy", () => {
    expect(cal).toContain("function destroy()");
    expect(cal).toContain("doc.removeEventListener(\"keydown\", onDocKeydown)");
    expect(cal).toContain("doc.removeEventListener(\"pointerdown\", onDocPointerdown)");
    expect(metrics).toContain("window.__mqPicker?.destroy?.();");
    expect(metrics).toContain("usagePicker?.destroy?.();");
  });
});
