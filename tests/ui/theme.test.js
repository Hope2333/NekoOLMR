/* 主题数学单测（bun test tests/ui）—— 纯函数，无 DOM。 */
import { describe, expect, test } from "bun:test";
import {
  ACCENT_SWATCHES, PALETTES, PRESETS, RAMP_COUNTS, RAMP_KINDS, THEME_DEFAULT,
  accentRamp, themeVars, _contrast, _lum, _toHsl, _hx, _rgb,
} from "../../webui/ui/theme-math.js";

const cfgOf = (preset, extra = {}) => ({
  mode: "dark",
  palette: preset.palette || "default",
  rampKind: "deep",
  rampCount: 10,
  pureBlack: false,
  eink: false,
  dark: { ...THEME_DEFAULT.dark, ...preset.dark },
  light: { ...THEME_DEFAULT.light, ...preset.light },
  ...extra,
});

const hueDist = (a, b) => {
  const d = Math.abs(a - b) % 360;
  return d > 180 ? 360 - d : d;
};

describe("颜色基础", () => {
  test("黑白对比 = 21，同色对比 = 1", () => {
    expect(_contrast("#ffffff", "#000000")).toBeCloseTo(21, 0);
    expect(_contrast("#123456", "#123456")).toBe(1);
  });
  test("hex 解析严格（非法回退）", () => {
    expect(_hx("#AABBCC", "#000000")).toBe("#aabbcc");
    expect(_hx("nope", "#123456")).toBe("#123456");
    expect(_rgb("#010203")).toEqual([1, 2, 3]);
  });
});

describe("色阶", () => {
  test("阶数 5/8/10/12/16 全部生效", () => {
    for (const n of RAMP_COUNTS) {
      expect(accentRamp("#9ec5ff", true, "deep", n).length).toBe(n);
      expect(accentRamp("#3385ff", false, "deep", n).length).toBe(n);
    }
  });
  test("色阶族存在且三族可区分", () => {
    expect(RAMP_KINDS.map((k) => k.id)).toEqual(["deep", "light", "gray"]);
    const d = accentRamp("#9ec5ff", true, "deep", 10).map((x) => x.color);
    const g = accentRamp("#9ec5ff", true, "gray", 10).map((x) => x.color);
    expect(d).not.toEqual(g);
  });
  test("深色系亮度单调且跨度足够（暗/亮）", () => {
    for (const dark of [true, false]) {
      const ls = accentRamp("#9ec5ff", dark, "deep", 10).map((x) => _lum(x.color));
      for (let i = 1; i < ls.length; i++) expect(ls[i]).toBeLessThan(ls[i - 1]);
      expect(ls[0] - ls[ls.length - 1]).toBeGreaterThan(0.2);
    }
  });
  test("灰色系饱和度低（通道差小）", () => {
    for (const dark of [true, false]) {
      for (const { color } of accentRamp("#ff9d76", dark, "gray", 10)) {
        const [r, g, b] = _rgb(color);
        expect(Math.max(r, g, b) - Math.min(r, g, b)).toBeLessThanOrEqual(34);
      }
    }
  });
});

describe("themeVars 不变量（全部预设 × 暗/亮）", () => {
  const presets = PRESETS;
  test("预设 8 套、id 唯一、双模式有色", () => {
    expect(presets.length).toBe(8);
    expect(new Set(presets.map((p) => p.id)).size).toBe(presets.length);
    for (const p of presets) {
      expect(_hx(p.dark.accent, "#000000")).toMatch(/^#[0-9a-f]{6}$/);
      expect(_hx(p.light.accent, "#000000")).toMatch(/^#[0-9a-f]{6}$/);
    }
  });
  test("正文对比 ≥3、选中填充白/黑字 ≥4.5、语义色 ≥4.5", () => {
    for (const p of presets) {
      for (const dark of [true, false]) {
        const { vars } = themeVars(cfgOf(p), dark);
        const surface = vars["--surface"];
        expect(_contrast(vars["--primary"], surface)).toBeGreaterThanOrEqual(3);
        expect(_contrast(vars["--on-surface"], surface)).toBeGreaterThanOrEqual(4.5);
        expect(_contrast(vars["--primary-fill"], vars["--on-primary-fill"])).toBeGreaterThanOrEqual(4.5);
        expect(_contrast(vars["--warning"], surface)).toBeGreaterThanOrEqual(4.5);
        expect(_contrast(vars["--error"], surface)).toBeGreaterThanOrEqual(4.5);
        for (const key of ["--surface-container", "--outline", "--outline-variant", "--primary-container", "--on-primary-container"]) {
          expect(vars[key]).toBeTruthy();
        }
      }
    }
  });
  test("成功色固定、不随预设变化", () => {
    for (const dark of [true, false]) {
      const vals = presets.map((p) => themeVars(cfgOf(p), dark).vars["--success"]);
      expect(new Set(vals).size).toBe(1);
      expect(vals[0]).toBe(dark ? "#4ec47a" : "#17743a");
    }
  });
  test("警告/错误与主题色色相距离 ≥20°（日落）", () => {
    const sunset = PRESETS.find((p) => p.id === "sunset");
    for (const dark of [true, false]) {
      const { vars } = themeVars(cfgOf(sunset), dark);
      const hAcc = _toHsl(vars["--primary"]).h;
      for (const key of ["--warning", "--error"]) {
        expect(hueDist(_toHsl(vars[key]).h, hAcc)).toBeGreaterThanOrEqual(20);
      }
    }
  });
  test("纯黑 / 墨水屏覆盖背景", () => {
    const p = PRESETS.find((x) => x.id === "prism");
    expect(themeVars(cfgOf(p, { pureBlack: true }), true).vars["--surface"]).toBe("#000000");
    expect(themeVars(cfgOf(p, { eink: true }), false).vars["--surface"]).toBe("#ffffff");
  });
  test("浅色族：文字保留锚色、填充随所选色", () => {
    const p = PRESETS.find((x) => x.id === "prism");
    const cfg = cfgOf(p, { rampKind: "light" });
    const theme = themeVars(cfg, true);
    expect(theme.vars["--primary"].toLowerCase()).toBe(cfg.dark.baseAccent.toLowerCase());
    const picked = themeVars({ ...cfg, dark: { ...cfg.dark, accent: "#1e3760" } }, true);
    expect(picked.vars["--primary-fill"]).not.toBe(theme.vars["--primary-fill"]);
  });
});

describe("数据表完整性", () => {
  test("色板 7 色、配色模式 6 种、默认 token 齐全", () => {
    expect(ACCENT_SWATCHES.length).toBe(7);
    expect(PALETTES.map((p) => p.id)).toEqual(["default", "vivid", "contrast", "grayA", "grayB", "grayC"]);
    for (const k of ["accent", "baseAccent", "bg"]) expect(THEME_DEFAULT.dark[k]).toBeTruthy();
    expect(THEME_DEFAULT.rampKind).toBe("deep");
    expect(THEME_DEFAULT.rampCount).toBe(10);
  });
});