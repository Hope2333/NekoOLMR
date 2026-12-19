/* 轮询退避单测（bun test tests/ui）——注入假时钟，无 DOM。
 *
 * 覆盖：基础间隔 / 失败翻倍 / 60s 封顶 / 成功后复位 / hidden 暂停 / stop 清理 /
 *       resolve(false) 视为失败。
 */
import { describe, expect, test } from "bun:test";
import { createPoller, nextDelay, POLL_MAX_MS } from "../../webui/ui/poller.js";

function fakeClock() {
  let seq = 0;
  const q = new Map();
  const setTimeout = (cb, ms) => { const id = ++seq; q.set(id, { cb, ms }); return id; };
  const clearTimeout = (id) => q.delete(id);
  const fire = async () => {
    const [id, t] = [...q.entries()][0];
    q.delete(id);
    await t.cb();
    return t.ms;
  };
  const nextMs = () => (q.size ? [...q.values()][0].ms : null);
  const pending = () => q.size;
  return { setTimeout, clearTimeout, fire, nextMs, pending };
}

describe("nextDelay", () => {
  test("基础间隔不翻倍", () => {
    expect(nextDelay(4000, 0)).toBe(4000);
    expect(nextDelay(6000, 0)).toBe(6000);
  });
  test("失败指数翻倍：8/16/32/60 封顶", () => {
    expect(nextDelay(4000, 1)).toBe(8000);
    expect(nextDelay(4000, 2)).toBe(16000);
    expect(nextDelay(4000, 3)).toBe(32000);
    expect(nextDelay(4000, 4)).toBe(POLL_MAX_MS);
    expect(nextDelay(4000, 9)).toBe(POLL_MAX_MS);
  });
});

describe("createPoller", () => {
  test("start 后按基础间隔调度", async () => {
    const clock = fakeClock();
    let calls = 0;
    const p = createPoller(async () => { calls += 1; }, 4000, clock);
    p.start();
    expect(clock.nextMs()).toBe(4000);
    await clock.fire();
    expect(calls).toBe(1);
    expect(clock.nextMs()).toBe(4000);
  });

  test("连续失败按 8→16→32→60s 退避并封顶", async () => {
    const clock = fakeClock();
    const errors = [];
    const p = createPoller(async () => { throw new Error("boom"); }, 4000, {
      ...clock, onError: (e) => errors.push(e.message),
    });
    p.start();
    const seen = [];
    for (let i = 0; i < 5; i += 1) {
      await clock.fire();
      seen.push(clock.nextMs());
    }
    expect(seen).toEqual([8000, 16000, 32000, 60000, 60000]);
    expect(errors.length).toBe(5);
    expect(p.fails).toBe(5);
  });

  test("成功一次立即回到基础间隔", async () => {
    const clock = fakeClock();
    let fail = true;
    const p = createPoller(async () => { if (fail) throw new Error("x"); }, 4000, clock);
    p.start();
    await clock.fire(); // 失败 → 8s
    await clock.fire(); // 失败 → 16s
    expect(p.fails).toBe(2);
    fail = false;
    await clock.fire(); // 成功 → 复位 4s
    expect(p.fails).toBe(0);
    expect(clock.nextMs()).toBe(4000);
  });

  test("resolve(false) 视为失败", async () => {
    const clock = fakeClock();
    const p = createPoller(async () => false, 6000, clock);
    p.start();
    await clock.fire();
    expect(p.fails).toBe(1);
    expect(clock.nextMs()).toBe(12000);
  });

  test("document.hidden 时暂停请求且保持基础间隔", async () => {
    const clock = fakeClock();
    let calls = 0;
    const p = createPoller(async () => { calls += 1; }, 4000, { ...clock, isHidden: () => true });
    p.start();
    await clock.fire();
    await clock.fire();
    expect(calls).toBe(0);
    expect(clock.nextMs()).toBe(4000);
    expect(p.fails).toBe(0);
  });

  test("stop 清理定时器且不再触发", async () => {
    const clock = fakeClock();
    let calls = 0;
    const p = createPoller(async () => { calls += 1; }, 4000, clock);
    p.start();
    p.stop();
    expect(clock.pending()).toBe(0);
    expect(p.active).toBe(false);
    expect(calls).toBe(0);
  });
});
