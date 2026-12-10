/* 设计语言包：壳层（结构）× 皮肤（语气）。
 * 壳层改变布局范式（导航位置、内容宽度、卡片形态），皮肤改变字体/圆角/色彩。
 * 组合 id = `${shell}-${skin}`，共 8×6=48 套，主力展示 20+。
 */

const SANS = 'system-ui, -apple-system, "Segoe UI", "Noto Sans CJK SC", sans-serif';
const SERIF = '"Noto Serif CJK SC", Georgia, "Times New Roman", serif';
const MONO = 'ui-monospace, "JetBrains Mono", "Cascadia Code", Menlo, monospace';
const GROTESK = '"Helvetica Neue", "Nimbus Sans", Arial, sans-serif';
const HUMANIST = 'Cantarell, "Source Sans 3", "Noto Sans", system-ui, sans-serif';
const R = (sm, md, lg, full = "999px") => ({ sm, md, lg, full });

/* ---------------- 壳层：结构化布局范式 ---------------- */
export const SHELLS = [
  { id: "rail", name: "侧栏", desc: "左侧图标栏 + 居中内容（经典）" },
  { id: "top", name: "顶栏", desc: "导航移到顶部横向条，内容全宽" },
  { id: "dock", name: "右坞", desc: "导航停靠右侧，内容左对齐更宽" },
  { id: "float", name: "浮岛", desc: "底部悬浮胶囊导航，页面满幅" },
  { id: "editorial", name: "杂志", desc: "隐藏侧栏，窄栏居中，衬线大标题" },
  { id: "terminal", name: "终端", desc: "窄等宽侧条 + 全幅表格，零圆角" },
  { id: "magazine", name: "目录", desc: "左侧文字目录（无图标），大标题版式" },
  { id: "canvas", name: "画布", desc: "无固定导航，浮动工具岛，内容满幅" },
];

/* ---------------- 皮肤：字体/圆角/密度/色彩 ---------------- */
export const SKINS = [
  { id: "prism", name: "棱镜", group: "基础", desc: "中性冷灰 · 等宽数值",
    sans: SANS, display: SANS, mono: MONO, radius: R("8px", "12px", "16px"), base: "13px",
    page: "28px 32px 96px", line: "1.55", track: "0", weight: "650", border: "1",
    accentDark: "#9ec5ff", accentLight: "#3385ff", bgDark: "#0f0f13", bgLight: "#f6f6f9" },

  { id: "paper", name: "纸面", group: "排版", desc: "衬线标题 · 奶油纸底",
    sans: HUMANIST, display: SERIF, mono: MONO, radius: R("4px", "6px", "10px"), base: "13.5px",
    page: "32px 40px 104px", line: "1.62", track: "-0.012em", weight: "600", border: "1",
    accentDark: "#e8c07d", accentLight: "#8a5a14", bgDark: "#12100d", bgLight: "#faf7f1" },

  { id: "noir", name: "夜金", group: "气质", desc: "近黑 · 金色强调 · 硬朗",
    sans: SANS, display: SERIF, mono: MONO, radius: R("6px", "9px", "14px"), base: "13px",
    page: "32px 36px 100px", line: "1.6", track: "-0.008em", weight: "600", border: "1",
    accentDark: "#d9b46a", accentLight: "#8a6a19", bgDark: "#08090b", bgLight: "#f7f4ee" },

  { id: "neon", name: "霓虹", group: "气质", desc: "品红强调 · 全等宽",
    sans: SANS, display: MONO, mono: MONO, radius: R("2px", "4px", "6px"), base: "13px",
    page: "26px 30px 92px", line: "1.55", track: "0.01em", weight: "700", border: "1",
    accentDark: "#ff6ad5", accentLight: "#b5179e", bgDark: "#05060a", bgLight: "#f7f0f8" },

  { id: "forest", name: "森林", group: "配色", desc: "苔绿 · 沉静 · 中等圆角",
    sans: SANS, display: SANS, mono: MONO, radius: R("9px", "12px", "17px"), base: "13px",
    page: "30px 34px 100px", line: "1.6", track: "0", weight: "620", border: "1",
    accentDark: "#8fd9a8", accentLight: "#1f7a48", bgDark: "#0c1210", bgLight: "#f2f7f3" },

  { id: "ocean", name: "海洋", group: "配色", desc: "青蓝 · 冷静 · 大留白",
    sans: HUMANIST, display: HUMANIST, mono: MONO, radius: R("12px", "18px", "26px"), base: "14px",
    page: "40px 48px 118px", line: "1.7", track: "0.001em", weight: "600", border: "1",
    accentDark: "#84d6e8", accentLight: "#0d6d80", bgDark: "#0a1214", bgLight: "#f1f7f8" },
  { id: "plum", name: "梅子", group: "配色", desc: "梅紫 · 浓郁 · 中等圆角",
    sans: HUMANIST, display: HUMANIST, mono: MONO, radius: R("10px", "14px", "20px"), base: "13.5px",
    page: "32px 36px 104px", line: "1.62", track: "0.001em", weight: "620", border: "1",
    accentDark: "#d9a7ff", accentLight: "#7a2fae", bgDark: "#130f18", bgLight: "#faf4fd" },

  { id: "amber", name: "琥珀", group: "配色", desc: "琥珀金 · 温暖 · 紧凑",
    sans: SANS, display: SANS, mono: MONO, radius: R("7px", "10px", "15px"), base: "12.5px",
    page: "26px 30px 96px", line: "1.52", track: "0.004em", weight: "660", border: "1",
    accentDark: "#ffc46b", accentLight: "#8f5c00", bgDark: "#14110a", bgLight: "#fdf7ea" },

  { id: "slate", name: "石板", group: "结构", desc: "冷灰 · 工业 · 直角偏硬",
    sans: GROTESK, display: GROTESK, mono: MONO, radius: R("2px", "3px", "5px"), base: "12.5px",
    page: "22px 26px 90px", line: "1.5", track: "0.008em", weight: "700", border: "2",
    accentDark: "#a8b6c4", accentLight: "#3f4a55", bgDark: "#0c0e10", bgLight: "#f1f3f5" },

  { id: "mint", name: "薄荷", group: "配色", desc: "薄荷绿 · 清透 · 大圆角",
    sans: SANS, display: SANS, mono: MONO, radius: R("14px", "20px", "28px"), base: "13.5px",
    page: "34px 38px 108px", line: "1.66", track: "0", weight: "600", border: "1",
    accentDark: "#7ff0cf", accentLight: "#0b7a63", bgDark: "#08110f", bgLight: "#f0fbf8" },

  { id: "rose", name: "玫瑰", group: "配色", desc: "玫瑰粉 · 柔和 · 轻衬线标题",
    sans: HUMANIST, display: SERIF, mono: MONO, radius: R("12px", "17px", "24px"), base: "14px",
    page: "36px 40px 110px", line: "1.68", track: "-0.004em", weight: "600", border: "1",
    accentDark: "#ff9db5", accentLight: "#b02149", bgDark: "#140d10", bgLight: "#fdf2f5" },

  { id: "ice", name: "冰蓝", group: "配色", desc: "冰蓝 · 极简 · 超细边框",
    sans: GROTESK, display: GROTESK, mono: MONO, radius: R("6px", "9px", "13px"), base: "13px",
    page: "30px 34px 100px", line: "1.58", track: "-0.01em", weight: "600", border: "1",
    accentDark: "#a8e0ff", accentLight: "#0b6a9e", bgDark: "#081016", bgLight: "#f4fafe" },

];

/* ---------------- 组合：策划 35 套（每套唯一结构×皮肤×卡型×标题） ---------------- */
const PRESETS = [
  ["rail", "prism", "solid", "normal"], ["top", "paper", "solid", "normal"],
  ["dock", "noir", "outline", "normal"], ["float", "neon", "solid", "wide"],
  ["editorial", "paper", "solid", "normal"], ["terminal", "mint", "band", "wide"],
  ["magazine", "ocean", "solid", "underline"], ["canvas", "forest", "outline", "normal"],
  ["editorial", "slate", "solid", "underline"], ["top", "ice", "outline", "normal"],
  ["dock", "plum", "solid", "wide"], ["magazine", "rose", "band", "normal"],
  ["terminal", "amber", "solid", "wide"], ["canvas", "noir", "solid", "underline"],
  ["float", "ocean", "solid", "normal"], ["top", "prism", "outline", "wide"],
  ["rail", "paper", "band", "normal"], ["editorial", "forest", "solid", "normal"],
  ["magazine", "prism", "band", "underline"], ["terminal", "plum", "band", "normal"],
  ["canvas", "rose", "outline", "wide"], ["dock", "mint", "outline", "underline"],
  ["top", "slate", "band", "normal"], ["float", "paper", "solid", "underline"],
  ["rail", "neon", "band", "wide"], ["magazine", "ice", "solid", "normal"],
  ["editorial", "amber", "outline", "wide"], ["dock", "ice", "band", "underline"],
  ["terminal", "slate", "solid", "underline"], ["canvas", "mint", "band", "normal"],
  ["top", "forest", "solid", "underline"], ["float", "rose", "band", "wide"],
  ["dock", "paper", "solid", "underline"], ["magazine", "neon", "outline", "wide"],
  ["canvas", "ice", "solid", "normal"],
];

const CARD_NAME = { solid: "", outline: " · 描边卡", band: " · 通栏卡" };
const HEAD_NAME = { normal: "", wide: " · 宽字标题", underline: " · 底栏标题" };

export const DESIGNS = PRESETS.map(([shellId, skinId, card, head], i) => {
  const sh = SHELLS.find((x) => x.id === shellId);
  const sk = SKINS.find((x) => x.id === skinId);
  return {
    ...sk,
    id: `${shellId}-${skinId}-${i + 1}`,
    name: `${sh.name} · ${sk.name}${CARD_NAME[card] || ""}${HEAD_NAME[head] || ""}`,
    shell: shellId, shellName: sh.name,
    skin: skinId, skinName: sk.name,
    card, head,
    group: sh.name,
    desc: `${sh.desc}；${sk.desc}`,
  };
});

export const DESIGN_DEFAULT = "rail-prism-1";

export function designById(id) {
  return DESIGNS.find((d) => d.id === id) || DESIGNS[0];
}

export function designVars(d) {
  return {
    "--font-sans": d.sans,
    "--font-display": d.display,
    "--font-mono": d.mono,
    "--r-sm": d.radius.sm,
    "--r-md": d.radius.md,
    "--r-lg": d.radius.lg,
    "--r-full": d.radius.full,
    "--base-size": d.base,
    "--page-pad": d.page,
    "--line-height": d.line,
    "--tracking": d.track,
    "--heading-weight": d.weight,
    "--card-border": `${d.border}px`,
  };
}
