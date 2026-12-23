/* T15 皮肤引擎单测（bun test tests/ui）—— 纯函数，无 DOM。
 * 覆盖：六图案输出含 <svg、buildSkin 四变量、none→'none'、toDataUri 前缀、单变量与整体长度 <10240。 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import {
  toDataUri, PATTERNS, NOISE_TILE, PAPER_TILE, SKINS, SKIN_IDS, skinById, SKIN_DEFAULT, buildSkin,
} from "../../webui/ui/skins.js";

const PATTERN_IDS = ["grid", "dots", "hex", "wave", "contour", "circuit"];
const SKIN_VARS = ["--skin-pattern", "--skin-material", "--skin-opacity", "--skin-speed"];

describe("skin patterns（六瓦图案）", () => {
  test("六类图案导出齐全", () => {
    for (const id of PATTERN_IDS) expect(typeof PATTERNS[id]).toBe("function");
    expect(Object.keys(PATTERNS).sort()).toEqual([...PATTERN_IDS].sort());
  });

  test.each(PATTERN_IDS)("图案 %s 输出含 <svg 且为 SVG data URI", (id) => {
    const svg = PATTERNS[id]({});
    expect(svg).toContain("<svg");
    expect(svg).toContain("http://www.w3.org/2000/svg");
    expect(svg).toContain("currentColor"); // 与颜色正交：靠 currentColor 着色
    const uri = toDataUri(svg);
    expect(uri.startsWith("data:image/svg+xml,")).toBe(true);
    expect(uri).not.toContain("#"); // # 必须被编码（%23）
  });

  test("图案入参生效（scale 改变瓦尺寸）", () => {
    expect(PATTERNS.grid({ scale: 48 })).toContain('width="48"');
    expect(PATTERNS.dots({ r: 3 })).toContain('r="3"');
  });
});

describe("buildSkin 四变量", () => {
  test("返回恰好 4 个 --skin-* 变量", () => {
    const v = buildSkin({ pattern: "hex", material: "noise", opacity: 0.2, speed: 30 });
    expect(Object.keys(v).sort()).toEqual([...SKIN_VARS].sort());
  });

  test("pattern/material 包成合法 CSS url(\"data:image/svg+xml,...\")", () => {
    const v = buildSkin({ pattern: "wave", material: "paper" });
    expect(v["--skin-pattern"].startsWith('url("data:image/svg+xml,')).toBe(true);
    expect(v["--skin-material"].startsWith('url("data:image/svg+xml,')).toBe(true);
    expect(v["--skin-pattern"].endsWith('")')).toBe(true);
  });

  test("none → 'none'（pattern 与 material 各自独立回退）", () => {
    const v = buildSkin({ pattern: "none", material: "none" });
    expect(v["--skin-pattern"]).toBe("none");
    expect(v["--skin-material"]).toBe("none");
  });

  test("opacity/speed 正确落值，speed<=0 归零", () => {
    expect(buildSkin({ pattern: "dots", opacity: 0.35, speed: 12 })["--skin-opacity"]).toBe("0.35");
    expect(buildSkin({ pattern: "dots", speed: 12 })["--skin-speed"]).toBe("12");
    expect(buildSkin({ pattern: "dots", speed: 0 })["--skin-speed"]).toBe("0");
  });

  test("单变量与整体长度均 <10240（预算约束）", () => {
    const v = buildSkin({ pattern: "contour", material: "noise" });
    for (const k of SKIN_VARS) expect(v[k].length).toBeLessThan(10240);
    expect(JSON.stringify(v).length).toBeLessThan(10240);
  });
});

describe("示范皮肤与材质", () => {
  test("6 套示范皮肤 + none，SKIN_DEFAULT='none'", () => {
    expect(SKINS.length).toBe(6);
    expect(SKIN_IDS).toEqual(["none", ...SKINS.map((s) => s.id)]);
    expect(SKIN_DEFAULT).toBe("none");
    expect(new Set(SKINS.map((s) => s.id)).size).toBe(6);
  });

  test("每套皮肤 buildSkin 输出合法且 <10KB", () => {
    for (const s of SKINS) {
      const v = buildSkin(s.cfg);
      expect(v["--skin-pattern"].startsWith('url("data:image/svg+xml,')).toBe(true);
      expect(JSON.stringify(v).length).toBeLessThan(10240);
    }
  });

  test("skinById / 材质 tile 非空且为 data URI 源", () => {
    expect(skinById("hex").id).toBe("hex");
    expect(skinById("nope")).toBeNull();
    for (const t of [NOISE_TILE, PAPER_TILE]) {
      expect(t).toContain("feTurbulence");
      expect(t).toContain("128");
      expect(toDataUri(t).startsWith("data:image/svg+xml,")).toBe(true);
    }
  });
});

describe("app.css 皮肤层规则（reduced-motion 关动效）", () => {
  const css = readFileSync(fileURLToPath(new URL("../../webui/app.css", import.meta.url)), "utf8");

  test("三层 .skin-layer/.skin-noise/.skin-motion 均定义", () => {
    expect(css).toContain(".skin-layer");
    expect(css).toContain(".skin-noise");
    expect(css).toContain(".skin-motion");
  });

  test("动效仅 transform/opacity（keyframes 内不含 background-position/left/top 等布局属性）", () => {
    for (const kf of ["skin-drift", "skin-breathe", "skin-scan"]) {
      const i = css.indexOf(`@keyframes ${kf}`);
      expect(i).toBeGreaterThan(-1);
      const body = css.slice(i, css.indexOf("}", i) + 1);
      expect(body).not.toMatch(/background-position|left|top|right|bottom|width|height|margin/);
    }
  });

  test("reduced-motion 下 .skin-motion 动效关闭（animation:none）", () => {
    expect(css).toContain("prefers-reduced-motion");
    // 取含 .skin-motion 的 reduced-motion 块（文件末尾可能另有其它 reduced-motion 规则）
    const blocks = css.split("prefers-reduced-motion").slice(1).map((tail) => tail.slice(0, tail.indexOf("}") + 1));
    const block = blocks.find((b) => b.includes(".skin-motion")) || "";
    expect(block).toContain(".skin-motion");
    expect(block).toMatch(/animation:\s*none/);
  });

  test("skin-layer 用 var(--on-surface-variant) 注入 currentColor（不读 accent/bg 等主题色）", () => {
    const i = css.indexOf(".skin-layer {");
    const block = css.slice(i, css.indexOf("}", i) + 1);
    expect(block).toContain("color: var(--on-surface-variant)"); // 供 SVG currentColor 着色
    expect(block).not.toMatch(/--accent|--primary|var\(--bg\)/); // 与颜色主题正交
  });
});
