/* NekoOLMR WebUI · pure.js — 无 DOM / 网络依赖的纯逻辑，供 bun 单测与
 * Python 回归（经 bun 子进程）驱动真实行为，避免断言源码字面字符串。 */
import { isActivationKey } from "./a11y.js";

/** grp-toggle 键盘激活：给定事件目标与按键，切换 groups 集合并返回组名（未命中返回 null）。 */
export function toggleGroupKey(target, key, groups) {
  if (!target || !isActivationKey(key)) return null;
  const grpEl = target.closest?.(".grp-toggle[data-grp]");
  if (!grpEl) return null;
  const g = grpEl.dataset.grp;
  groups.has(g) ? groups.delete(g) : groups.add(g);
  return g;
}

/** 慢响应守卫：响应携带的 seq 落后于当前计数器即为过期（应丢弃）。 */
export function isStaleMetrics(seq, current) {
  return seq !== current;
}

/** 首屏/boot 主题解析：URL ?theme= 合法则优先，否则返回 null（调用方回落到持久配置）。 */
export function themeFromSearch(search) {
  const req = new URLSearchParams(search || "").get("theme");
  return req === "dark" || req === "light" || req === "amoled" ? req : null;
}

/** 积木图标/标题的转义输出（esc 由调用方注入，保持本模块无依赖）。 */
export function escBlockMeta(meta, esc) {
  return {
    ico: esc(String(meta?.ico ?? "?")),
    title: esc(String(meta?.title ?? "?")),
  };
}

/** 关闭 overlay 时是否把焦点归还 prev：仅当焦点已不在被关闭元素内（且不落在 body）才抢。 */
export function shouldRestoreFocus(el, active, body) {
  return !active || active === body || el.contains(active);
}

/** 蓝图保存体：合并节点图 + ctx 范围 + 文本模式派生字段（retry/limits/notify）。 */
export function mergeBpSpec(graph, lo, hi, extra) {
  const spec = {
    graph: JSON.parse(JSON.stringify(graph)),
    ctx_range: [Number(lo || 0), Number(hi || 0)],
  };
  if (extra) {
    for (const k of ["retry", "limits", "notify"]) {
      if (extra[k] && Object.keys(extra[k]).length) spec[k] = JSON.parse(JSON.stringify(extra[k]));
    }
  }
  return spec;
}
