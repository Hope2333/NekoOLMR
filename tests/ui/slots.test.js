/* 布局槽位系统单测（bun test tests/ui）—— 纯函数，无 DOM。
 *
 * 覆盖：
 *   1. 14 框架（8 既有 + 6 预留）拓扑表字段完整、id 唯一；
 *   2. 非法壳名回退 rail 的纯逻辑；
 *   3. shellVars() 纯函数输出：变量齐全、三端齐全、非法名等价 rail。
 */
import { describe, expect, test } from "bun:test";
import {
  SHELLS, SHELL_TOPOLOGY, SLOT_NAMES, resolveShell, shellVars,
} from "../../webui/ui/designs.js";

const SHELL_IDS = SHELLS.map((s) => s.id);
const RESERVED_IDS = ["split", "sidebar", "command", "workbench"];

describe("槽位拓扑表完整性", () => {
  test("18 个框架：8 既有 + 2 批次一 + bento + hud + broadsheet + 5 预留，id 唯一", () => {
    const ids = Object.keys(SHELL_TOPOLOGY);
    expect(ids.length).toBe(18);
    expect(new Set(ids).size).toBe(18);
    for (const id of SHELL_IDS) expect(ids).toContain(id);
    for (const id of RESERVED_IDS) expect(ids).toContain(id);
    // bento 已从预留转入实现（T11），不再是 reserved
    expect(ids).toContain("bento");
    expect(SHELL_TOPOLOGY.bento.reserved).toBeUndefined();
    // focus 已从预留转入实现（T14），不再是 reserved
    expect(ids).toContain("focus");
    expect(SHELL_TOPOLOGY.focus.reserved).toBeUndefined();
  });
  test("五槽齐全（nav/toolbar/content/aside/overlay）", () => {
    expect(SLOT_NAMES).toEqual(["nav", "toolbar", "content", "aside", "overlay"]);
    for (const [id, t] of Object.entries(SHELL_TOPOLOGY)) {
      for (const slot of SLOT_NAMES) expect(t[slot]).toBeTruthy();
      // 槽内契约字段
      for (const k of ["anchor", "pos", "size", "flow", "order", "display"]) expect(t.nav[k]).toBeDefined();
      expect(t.toolbar.pos).toBeTruthy();
      for (const k of ["cols", "rows", "max", "mainPad"]) expect(t.content[k]).toBeDefined();
      expect(t.aside.pos).toBeTruthy();
      expect(t.aside.size).toBeDefined();
      expect(t.overlay.mode).toBeTruthy();
      // 三端变体（平板 / 手机）也有完整 nav + content
      for (const end of ["tablet", "phone"]) {
        expect(t[end].nav.pos).toBeTruthy();
        expect(t[end].nav.size).toBeDefined();
        expect(t[end].content.cols).toBeTruthy();
        expect(t[end].content.max).toBeDefined();
      }
      // 预留位有标记，既有壳没有
      expect(!!t.reserved).toBe(RESERVED_IDS.includes(id));
    }
  });
  test("既有 8 壳桌面拓扑对齐当前 CSS 值", () => {
    expect(SHELL_TOPOLOGY.rail.content.cols).toBe("76px 1fr");
    expect(SHELL_TOPOLOGY.top.content.cols).toBe("1fr");
    expect(SHELL_TOPOLOGY.dock.content.cols).toBe("1fr 76px");
    expect(SHELL_TOPOLOGY.float.content.cols).toBe("1fr");
    expect(SHELL_TOPOLOGY.editorial.content.max).toBe("980px");
    expect(SHELL_TOPOLOGY.terminal.content.cols).toBe("56px 1fr");
    expect(SHELL_TOPOLOGY.atlas.content.cols).toBe("236px 1fr");
    expect(SHELL_TOPOLOGY.canvas.content.cols).toBe("1fr");
    // 平板 / 手机差异
    expect(SHELL_TOPOLOGY.rail.tablet.nav.size).toBe("56px");
    expect(SHELL_TOPOLOGY.atlas.tablet.content.cols).toBe("200px 1fr");
    expect(SHELL_TOPOLOGY.terminal.tablet.nav.size).toBe("48px");
    expect(SHELL_TOPOLOGY.editorial.phone.nav.display).toBe("none");
    expect(SHELL_TOPOLOGY.float.phone.nav.anchor).toBe("float");
  });
});

describe("回退逻辑", () => {
  test("合法壳名原样返回", () => {
    expect(resolveShell("top")).toEqual({ id: "top", fallback: false });
    expect(resolveShell("canvas")).toEqual({ id: "canvas", fallback: false });
    for (const id of SHELL_IDS) expect(resolveShell(id)).toEqual({ id, fallback: false });
  });
  test("旧存储兼容：magazine → atlas（不回退）", () => {
    expect(resolveShell("magazine")).toEqual({ id: "atlas", fallback: false });
  });
  test("非法 / 缺失 / 非字符串 → rail + fallback", () => {
    for (const bad of ["nope", "", null, undefined, 0, {}, "constructor", "__proto__"]) {
      expect(resolveShell(bad)).toEqual({ id: "rail", fallback: true });
    }
  });
  test("预留 6 位是合法拓扑（可被后续框架接入）", () => {
    for (const id of RESERVED_IDS) expect(resolveShell(id)).toEqual({ id, fallback: false });
  });
});

describe("shellVars 纯函数输出", () => {
  test("每个壳都产出完整变量集（桌面 + 平板 + 手机）", () => {
    const base = Object.keys(shellVars("rail")).sort();
    expect(base.length).toBeGreaterThanOrEqual(25);
    for (const id of Object.keys(SHELL_TOPOLOGY)) {
      const vars = shellVars(id);
      expect(Object.keys(vars).sort()).toEqual(base);
      for (const v of Object.values(vars)) expect(typeof v).toBe("string");
    }
    const v = shellVars("dock");
    expect(v["--slot-grid"]).toBe("1fr 76px");
    expect(v["--slot-nav-pos"]).toBe("sticky");
    expect(v["--slot-nav-order"]).toBe("2");
    expect(v["--slot-tablet-grid"]).toBe("1fr 56px");
    expect(v["--slot-phone-grid"]).toBe("1fr");
    expect(v["--slot-content-max"]).toBe("none");
    const e = shellVars("editorial");
    expect(e["--slot-nav-display"]).toBe("none");
    expect(e["--slot-content-max"]).toBe("980px");
    expect(e["--slot-phone-nav-display"]).toBe("none");
    expect(e["--slot-tablet-content-max"]).toBe("760px");
  });
  test("非法壳名变量输出等价 rail", () => {
    expect(shellVars("nope")).toEqual(shellVars("rail"));
    expect(shellVars(undefined)).toEqual(shellVars("rail"));
  });
  test("桌面/平板/手机变量互相独立，不与既有 --rail 冲突", () => {
    const v = shellVars("rail");
    expect(v["--slot-grid"]).toBe("76px 1fr");
    expect(v["--slot-tablet-grid"]).toBe("56px 1fr");
    expect(v["--slot-phone-grid"]).toBe("1fr");
    expect(Object.keys(v).every((k) => k.startsWith("--slot-"))).toBe(true);
  });
});
