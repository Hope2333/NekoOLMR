/* 预设捆绑主题细节单测（bun test tests/ui）—— 纯逻辑，无浏览器。
 *
 * 覆盖：
 *   1. 35 套预设每套都带 details 对象；
 *   2. 各壳系细节基表按语义取值（terminal / editorial / magazine）；
 *   3. 合并优先级：用户手调（patch.details）赢过预设 details，预设单独时生效。
 */
import { describe, expect, test } from "bun:test";
import { DESIGNS, designById } from "../../webui/ui/designs.js";
import { detailVars } from "../../webui/ui/theme-math.js";

describe("预设捆绑主题细节", () => {
  test("35 套预设每套都有 details 对象", () => {
    expect(DESIGNS.length).toBe(35);
    for (const d of DESIGNS) {
      expect(d.details).toBeInstanceOf(Object);
      expect(typeof d.details.radius).toBe("number");
    }
  });

  test("terminal 系：mono 字体 + 零圆角 + 零动效", () => {
    const t = designById(DESIGNS.find((x) => x.shell === "terminal").id);
    expect(t.details.font).toBe("mono");
    expect(t.details.radius).toBe(0);
    expect(t.details.motion).toBe(0);
  });

  test("editorial 系：serif 字体 + lh 1.75 + 圆角 20", () => {
    const e = designById(DESIGNS.find((x) => x.shell === "editorial").id);
    expect(e.details.font).toBe("serif");
    expect(e.details.lh).toBe(1.75);
    expect(e.details.radius).toBe(20);
  });

  test("magazine 系：serif 字体 + 圆角 8", () => {
    const m = designById(DESIGNS.find((x) => x.shell === "magazine").id);
    expect(m.details.font).toBe("serif");
    expect(m.details.radius).toBe(8);
  });

  test("合并优先级：用户值赢过预设，预设单独时生效", () => {
    const t = DESIGNS.find((x) => x.shell === "terminal");
    // 预设生效（radius 0 → --r-lg 0px）
    expect(detailVars(t.details)["--r-lg"]).toBe("0px");
    // 用户手调覆盖（radius 9 赢过预设 0）
    expect(detailVars({ ...t.details, radius: 9 })["--r-lg"]).toBe("9px");
  });
});
