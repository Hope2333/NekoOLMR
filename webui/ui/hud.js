/* T12 监控台（hud）：纯函数（无 DOM、无依赖，可 node 单测）。
 *
 *   hudLampState(o)  单个在线后端/节点 → 灯状态 { cls, label }。
 *     绿=ok / 琥珀=slow / 红=fail / 灰=未探(idle)。
 *     灯色必须伴随文本状态（AA 不靠颜色），cls 同时驱动方灯底色与同义文字色。
 *
 * renderHud（DOM 侧：大数字卡 + 状态灯墙）留在 pages/overview.js，
 * 复用其 sparkBuckets / sparkPath / fmtInt / esc 等裸名工具。
 */

/** 纯函数：在线后端/节点 → { cls, label }。不修改入参。
 * 判定优先级：无 probe=未探 → probe 不可达/state fail=fail → degraded/cooling=slow → 其余=ok。 */
export function hudLampState(o) {
  const p = o && o.probe;
  if (!p) return { cls: "is-idle", label: "未探" };
  const st = o.state;
  if (!p.ok) return { cls: "is-fail", label: "fail" };
  if (st === "fail") return { cls: "is-fail", label: "fail" };
  if (st === "degraded" || st === "cooling") return { cls: "is-slow", label: "slow" };
  return { cls: "is-ok", label: "ok" };
}
