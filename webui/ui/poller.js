/* 轮询退避：成功按基础间隔，失败指数退避（base→2×base→4×base…封顶 maxMs）。
 *
 * 纯逻辑 + 注入时钟，bun 测试无需 DOM/真实计时器：
 *   createPoller(fn, 4000, { isHidden, setTimeout, clearTimeout, maxMs, onError })
 * fn 抛出异常或 resolve(false) 视为一次失败；成功后 fails 归零、立即回到基础间隔。
 * document.hidden 时跳过 fn（与旧 setInterval 门控一致），不消耗退避次数。
 */

export const POLL_MAX_MS = 60000;

/** 第 fails 次失败后的等待时长；fails=0 即基础间隔。 */
export function nextDelay(baseMs, fails, maxMs = POLL_MAX_MS) {
  if (!fails || fails < 0) return baseMs;
  return Math.min(baseMs * 2 ** fails, maxMs);
}

export function createPoller(fn, baseMs, opts = {}) {
  const maxMs = opts.maxMs ?? POLL_MAX_MS;
  const isHidden = opts.isHidden ?? (() => typeof document !== "undefined" && Boolean(document.hidden));
  const setT = opts.setTimeout ?? ((cb, ms) => setTimeout(cb, ms));
  const clearT = opts.clearTimeout ?? ((id) => clearTimeout(id));
  const onError = opts.onError ?? null;

  let fails = 0;
  let delay = baseMs;
  let timer = null;
  let stopped = true;

  function schedule(ms) {
    if (stopped) return;
    delay = ms;
    timer = setT(tick, ms);
  }

  async function tick() {
    timer = null;
    if (stopped) return;
    if (isHidden()) {
      // 页面隐藏：不请求，保持基础节奏等回前台；不计失败、不动退避
      schedule(baseMs);
      return;
    }
    try {
      const result = await fn();
      if (result === false) throw new Error("poll returned false");
      fails = 0;
    } catch (err) {
      fails += 1;
      if (onError) onError(err);
    }
    schedule(nextDelay(baseMs, fails, maxMs));
  }

  return {
    start() {
      if (!stopped) return;
      stopped = false;
      schedule(baseMs);
    },
    stop() {
      stopped = true;
      if (timer !== null) {
        clearT(timer);
        timer = null;
      }
    },
    /** 外部触发一次（如 visibilitychange 回前台）：保留当前退避档位。 */
    kick() {
      if (stopped) return;
      if (timer !== null) {
        clearT(timer);
        timer = null;
      }
      schedule(isHidden() ? baseMs : nextDelay(baseMs, fails, maxMs));
    },
    get delay() { return delay; },
    get fails() { return fails; },
    get active() { return !stopped; },
    tick,
  };
}
