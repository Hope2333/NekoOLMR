/* 键盘可达性单测：非 <button> 的 role="button" 元素需 Enter/Space 激活。
 *
 * 1. isActivationKey 纯函数映射；
 * 2. wireActivation 绑定 keydown 并阻止默认行为；
 * 3. grp-toggle 键盘激活：驱动真实 toggleGroupKey 逻辑（给定输入→分组集合副作用），
 *    不再断言源码字面字符串。
 */
import { describe, expect, test } from "bun:test";
import { isActivationKey, wireActivation } from "../../webui/ui/a11y.js";
import { toggleGroupKey } from "../../webui/ui/pure.js";

describe("isActivationKey", () => {
  test("Enter / Space 是激活键", () => {
    expect(isActivationKey("Enter")).toBe(true);
    expect(isActivationKey(" ")).toBe(true);
  });
  test("其他键不激活", () => {
    for (const k of ["a", "Tab", "Escape", "ArrowDown"]) expect(isActivationKey(k)).toBe(false);
  });
});

describe("wireActivation", () => {
  test("Enter/Space 触发回调并 preventDefault", () => {
    let handler = null;
    const el = { addEventListener: (type, fn) => { if (type === "keydown") handler = fn; } };
    let hits = 0;
    wireActivation(el, () => { hits += 1; });
    let prevented = 0;
    const ev = { key: "Enter", preventDefault: () => { prevented += 1; } };
    handler(ev);
    handler({ key: " ", preventDefault: () => { prevented += 1; } });
    handler({ key: "a", preventDefault: () => { prevented += 1; } });
    expect(hits).toBe(2);
    expect(prevented).toBe(2);
  });
});

describe("grp-toggle 键盘激活（行为）", () => {
  // 事件目标桩：closest 只在命中 toggle 选择器时返回带 data-grp 的元素。
  const toggle = (grp) => ({ closest: (sel) => (sel === ".grp-toggle[data-grp]" ? { dataset: { grp } } : null) });

  test("Enter / Space 切换分组集合，非激活键不切换", () => {
    const groups = new Set(["a"]);
    // Enter：收起（删除）
    expect(toggleGroupKey(toggle("a"), "Enter", groups)).toBe("a");
    expect(groups.has("a")).toBe(false);
    // Space：再展开（加入）
    expect(toggleGroupKey(toggle("a"), " ", groups)).toBe("a");
    expect(groups.has("a")).toBe(true);
    // 非激活键：无副作用
    expect(toggleGroupKey(toggle("a"), "a", groups)).toBe(null);
    expect(groups.has("a")).toBe(true);
    // 非 toggle 目标：返回 null
    expect(toggleGroupKey({ closest: () => null }, "Enter", groups)).toBe(null);
  });
});
