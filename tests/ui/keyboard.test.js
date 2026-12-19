/* 键盘可达性单测：非 <button> 的 role="button" 元素需 Enter/Space 激活。
 *
 * 1. isActivationKey 纯函数映射；
 * 2. wireActivation 绑定 keydown 并阻止默认行为；
 * 3. 静态校验：唯一 role="button" 模板（providers 组折叠）在 bind.js 有键盘分支。
 */
import { describe, expect, test } from "bun:test";
import fs from "node:fs";
import path from "node:path";
import { isActivationKey, wireActivation } from "../../webui/ui/a11y.js";

const uiDir = path.resolve(import.meta.dir, "../../webui/ui");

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

describe("源码静态校验", () => {
  test("role=button 的 span 在 bind.js 有 Enter/Space 键盘分支", () => {
    const providers = fs.readFileSync(path.join(uiDir, "pages/providers.js"), "utf8");
    const bind = fs.readFileSync(path.join(uiDir, "bind.js"), "utf8");
    expect(providers).toContain('class="grp-toggle"');
    expect(providers).toContain('role="button"');
    expect(providers).toContain('tabindex="0"');
    expect(bind).toContain('closest?.(".grp-toggle[data-grp]")');
    expect(bind).toContain("isActivationKey(event.key)");
  });
});
