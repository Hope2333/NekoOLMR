/* canvas 停靠面板单测（bun test tests/ui）—— 纯函数，无 DOM。 */
import { describe, expect, test } from "bun:test";
import {
  CANVAS_DEFAULT, clampDock, dockClasses, isMobileViewport, normalizeCanvasCfg,
} from "../../webui/ui/canvas-dock.js";

describe("normalizeCanvasCfg", () => {
  test("空输入回落到默认值", () => {
    expect(normalizeCanvasCfg(undefined)).toEqual(CANVAS_DEFAULT);
    expect(normalizeCanvasCfg({})).toEqual(CANVAS_DEFAULT);
  });
  test("非法 dock 回退 float", () => {
    expect(normalizeCanvasCfg({ dock: "diagonal" }).dock).toBe("float");
    expect(normalizeCanvasCfg({ dock: "left" }).dock).toBe("left");
  });
  test("size / thick clamp 到合法区间并取整", () => {
    expect(normalizeCanvasCfg({ size: 10 }).size).toBe(200);
    expect(normalizeCanvasCfg({ size: 9999 }).size).toBe(420);
    expect(normalizeCanvasCfg({ thick: 1 }).thick).toBe(44);
    expect(normalizeCanvasCfg({ thick: 999 }).thick).toBe(88);
    expect(normalizeCanvasCfg({ size: 261.6 }).size).toBe(262);
  });
  test("collapsed 布尔化，x/y 保留 null 或数值", () => {
    expect(normalizeCanvasCfg({ collapsed: 1 }).collapsed).toBe(true);
    expect(normalizeCanvasCfg({ collapsed: 0 }).collapsed).toBe(false);
    expect(normalizeCanvasCfg({ x: null, y: undefined }).x).toBe(null);
    expect(normalizeCanvasCfg({ x: "120.4", y: 88 }).x).toBe(120);
    expect(normalizeCanvasCfg({ x: "nope" }).x).toBe(null);
  });
});

describe("clampDock", () => {
  test("float 夹紧到视口内（含负坐标与越过右下）", () => {
    expect(clampDock("float", -50, -80, 268, 56, 1440, 900)).toEqual({ x: 0, y: 0 });
    expect(clampDock("float", 5000, 5000, 268, 56, 1440, 900)).toEqual({ x: 1172, y: 632 });
    expect(clampDock("float", 100, 120, 268, 56, 1440, 900)).toEqual({ x: 100, y: 120 });
  });
  test("float 默认位在右下安全区（null 坐标）", () => {
    const p = clampDock("float", null, null, 268, 56, 1440, 900);
    expect(p).toEqual({ x: 16, y: 616 });
  });
  test("非 float dock 无自由坐标", () => {
    expect(clampDock("left", 500, 500, 56, 56, 1440, 900)).toEqual({ x: null, y: null });
    expect(clampDock("bottom", 0, 0, 268, 56, 1440, 900)).toEqual({ x: null, y: null });
  });
  test("小视口不会算出负的可用范围", () => {
    const p = clampDock("float", 30, 30, 420, 56, 320, 480);
    expect(p).toEqual({ x: 0, y: 30 });
  });
});

describe("isMobileViewport", () => {
  test("600 / 601 边界", () => {
    expect(isMobileViewport(600)).toBe(true);
    expect(isMobileViewport(601)).toBe(false);
    expect(isMobileViewport(390)).toBe(true);
    expect(isMobileViewport(1440)).toBe(false);
    expect(isMobileViewport("nope")).toBe(false);
  });
});

describe("dockClasses", () => {
  test("各停靠状态类名", () => {
    expect(dockClasses({ dock: "left" })).toEqual(["cd-dock", "cd-left"]);
    expect(dockClasses({ dock: "top" })).toEqual(["cd-dock", "cd-top"]);
    expect(dockClasses({ dock: "float" })).toEqual(["cd-dock", "cd-float"]);
    expect(dockClasses({ dock: "bogus" })).toEqual(["cd-dock", "cd-float"]);
  });
  test("collapsed 追加状态类", () => {
    expect(dockClasses({ dock: "right", collapsed: true })).toEqual(["cd-dock", "cd-right", "cd-collapsed"]);
    expect(dockClasses({ dock: "float", collapsed: 1 })).toEqual(["cd-dock", "cd-float", "cd-collapsed"]);
  });
});
