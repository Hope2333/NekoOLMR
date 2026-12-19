/* 键盘可达性小工具：非 <button> 的可点击元素（role="button" + tabindex）
 * 必须支持 Enter/Space 激活。纯函数，便于 bun 单测。 */

export const ACTIVATION_KEYS = ["Enter", " ", "Spacebar"];

export function isActivationKey(key) {
  return ACTIVATION_KEYS.includes(key);
}

/** 给元素绑定 Enter/Space → 回调（默认阻止滚动/提交等默认行为）。 */
export function wireActivation(el, onActivate) {
  if (!el || typeof el.addEventListener !== "function") return;
  el.addEventListener("keydown", (ev) => {
    if (!isActivationKey(ev.key)) return;
    ev.preventDefault();
    onActivate(ev);
  });
}
