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
  { id: "atlas", name: "地图", desc: "两级导航：左侧分组页签 + 页内目录 + 内容地图" },
  { id: "canvas", name: "画布", desc: "无固定导航，浮动工具岛，内容满幅" },
  { id: "terminal-dense", name: "高密度终端", desc: "等宽小字 + 状态行 + 键盘优先命令面板" },
  { id: "palette", name: "命令台", desc: "顶部搜索条 + 居中内容，无侧栏" },
  { id: "bento", name: "便当格", desc: "左窄栏 + 12 列便当网格，卡片可拖拽重排" },
  { id: "hud", name: "监控台", desc: "顶部 40px 导航 + 大数字卡 + 状态灯墙，仪表盘范式" },
  { id: "broadsheet", name: "报版", desc: "居中 masthead + CSS 多栏正文，报纸范式" },
  { id: "focus", name: "专注", desc: "单内容 720 居中 + 专注模式（⌘. 隐藏导航）" },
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
  ["atlas", "ocean", "solid", "underline"], ["canvas", "forest", "outline", "normal"],
  ["editorial", "slate", "solid", "underline"], ["top", "ice", "outline", "normal"],
  ["dock", "plum", "solid", "wide"], ["atlas", "rose", "band", "normal"],
  ["terminal", "amber", "solid", "wide"], ["canvas", "noir", "solid", "underline"],
  ["float", "ocean", "solid", "normal"], ["top", "prism", "outline", "wide"],
  ["rail", "paper", "band", "normal"], ["editorial", "forest", "solid", "normal"],
  ["atlas", "prism", "band", "underline"], ["terminal", "plum", "band", "normal"],
  ["canvas", "rose", "outline", "wide"], ["dock", "mint", "outline", "underline"],
  ["top", "slate", "band", "normal"], ["float", "paper", "solid", "underline"],
  ["rail", "neon", "band", "wide"], ["atlas", "ice", "solid", "normal"],
  ["editorial", "amber", "outline", "wide"], ["dock", "ice", "band", "underline"],
  ["terminal", "slate", "solid", "underline"], ["canvas", "mint", "band", "normal"],
  ["top", "forest", "solid", "underline"], ["float", "rose", "band", "wide"],
  ["dock", "paper", "solid", "underline"], ["atlas", "neon", "outline", "wide"],
  ["canvas", "ice", "solid", "normal"],
  ["terminal-dense", "mint", "solid", "wide"], ["terminal-dense", "slate", "band", "normal"],
  ["palette", "paper", "solid", "normal"], ["palette", "ocean", "outline", "wide"],
  ["bento", "prism", "outline", "normal"], ["bento", "noir", "solid", "wide"],
  ["hud", "prism", "solid", "normal"], ["hud", "noir", "solid", "wide"],
  ["broadsheet", "paper", "solid", "normal"], ["broadsheet", "slate", "solid", "underline"],
  ["focus", "paper", "solid", "normal"], ["focus", "mint", "outline", "normal"],
];

/* ---------------- 细节基表：按壳层 id 给每套预设一个「主题细节」默认组合 ----------------
 * 切预设主题 = 颜色 + 细节 + 壳层一起换。细节只按壳层区分（8 套互异），
 * 不再按 card/head 加变体；用户手调（cfg.details / patch.details）在 core.js 合并时覆盖本表。
 */
const SHELL_DETAILS = {
  rail:      { font: "system",  radius: 12, density: "comfort", lh: 1.6,  motion: 1, stroke: 1 },
  top:       { font: "system",  radius: 10, density: "comfort", lh: 1.58, motion: 1, stroke: 1 },
  dock:      { font: "system",  radius: 10, density: "comfort", lh: 1.6,  motion: 1, stroke: 1 },
  float:     { font: "rounded", radius: 18, density: "cozy",    lh: 1.68, motion: 2, stroke: 1 },
  editorial: { font: "serif",   radius: 20, density: "comfort", lh: 1.75, motion: 1, stroke: 1 },
  terminal:  { font: "mono",    radius: 0,  density: "compact", lh: 1.5,  motion: 0, stroke: 0 },
  atlas:     { font: "serif",   radius: 8,  density: "comfort", lh: 1.65, motion: 1, stroke: 1 },
  canvas:    { font: "rounded", radius: 16, density: "cozy",    lh: 1.66, motion: 2, stroke: 1 },
  "terminal-dense": { font: "mono", radius: 0, density: "compact", lh: 1.45, motion: 0, stroke: 0 },
  palette:   { font: "system",  radius: 12, density: "comfort",  lh: 1.6,  motion: 1, stroke: 1 },
  bento:     { font: "rounded", radius: 14, density: "cozy",    lh: 1.62, motion: 2, stroke: 1 },
  hud:       { font: "mono",    radius: 6,  density: "compact", lh: 1.5,  motion: 1, stroke: 1 },
  broadsheet:{ font: "serif",   radius: 2,  density: "comfort", lh: 1.62, motion: 0, stroke: 1 },
  focus:     { font: "serif",   radius: 4,  density: "comfort", lh: 1.7,  motion: 0, stroke: 0 },
};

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
    details: SHELL_DETAILS[shellId] || SHELL_DETAILS.rail,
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

/* ---------------- 槽位拓扑：五槽模型（nav / toolbar / content / aside / overlay） ----------------
 * 每壳注册一张拓扑表，applyShell() 把它压成 CSS 变量，app.css 统一消费；
 * 后续新框架只需补一条表即可成型，不再堆 `[data-shell=...]` if-else。
 *
 * nav     导航槽：anchor 停靠语义 / pos 实际 position / size 主轴尺寸 / flow 主轴方向 / order 网格顺序
 * toolbar 工具槽：pos
 * content 内容槽：cols 网格列 / rows 网格行 / max 内容限宽 / mainPad 主体底部留白
 * aside   侧坞槽（预留：DOM 出现 .aside 即生效）
 * overlay 浮层槽：sheet / dialog / full
 *
 * 桌面为基准；tablet（768–1023）与 phone（<768）各覆盖差异，
 * 三端均只靠拓扑数据即可成型（移动端折叠为「底栏 / 顶栏 / 抽屉」槽位变体）。
 */
export const SLOT_NAMES = ["nav", "toolbar", "content", "aside", "overlay"];

const NAV = (nav) => ({ anchor: "left", pos: "sticky", size: "76px", flow: "column", order: "0", display: "flex", ...nav });const CONTENT = (content) => ({ cols: "76px 1fr", rows: "none", max: "none", mainPad: "0px", ...content });
const TOPO = (nav, content, extra = {}) => ({
  nav: NAV(nav),
  toolbar: { pos: "sticky-top", ...(extra.toolbar || {}) },
  content: CONTENT(content),
  aside: { pos: "none", size: "0px", ...(extra.aside || {}) },
  overlay: { mode: "sheet", ...(extra.overlay || {}) },
  tablet: {
    nav: NAV({ size: "56px", ...(extra.tablet?.nav || {}) }),
    content: CONTENT({ cols: "56px 1fr", ...(extra.tablet?.content || {}) }),
  },
  phone: {
    nav: NAV({ anchor: "bottom", pos: "fixed", size: "100%", flow: "row", ...(extra.phone?.nav || {}) }),
    content: CONTENT({ cols: "1fr", ...(extra.phone?.content || {}) }),
  },
  ...(extra.reserved ? { reserved: true } : {}),
});

export const SHELL_TOPOLOGY = {
  /* 8 个既有壳：桌面值对齐当前 app.css，三端变体即折叠行为 */
  rail: TOPO(
    { anchor: "left", pos: "sticky", size: "76px", flow: "column" },
    { cols: "76px 1fr" },
  ),
  top: TOPO(
    { anchor: "top", pos: "sticky", size: "100%", flow: "row" },
    { cols: "1fr", rows: "auto 1fr" },
    {
      tablet: { nav: { anchor: "top", pos: "sticky", size: "100%", flow: "row" }, content: { cols: "1fr", rows: "auto 1fr" } },
      phone: { nav: { anchor: "top", pos: "sticky", size: "100%", flow: "row" }, content: { cols: "1fr", rows: "auto 1fr" } },
    },
  ),
  dock: TOPO(
    { anchor: "right", pos: "sticky", size: "76px", flow: "column", order: "2" },
    { cols: "1fr 76px" },
    { tablet: { nav: { anchor: "right", pos: "sticky", size: "56px", order: "2" }, content: { cols: "1fr 56px" } } },
  ),
  float: TOPO(
    { anchor: "bottom", pos: "fixed", size: "auto", flow: "row" },
    { cols: "1fr", mainPad: "110px" },
    {
      tablet: { nav: { anchor: "bottom", pos: "fixed", size: "auto", flow: "row" }, content: { cols: "1fr", mainPad: "118px" } },
      phone: { nav: { anchor: "float", pos: "fixed", size: "60px", flow: "column" }, content: { cols: "1fr", mainPad: "0px" } },
    },
  ),
  editorial: TOPO(
    { anchor: "none", pos: "static", size: "0px", display: "none" },
    { cols: "1fr", max: "980px" },
    {
      tablet: { nav: { display: "none", pos: "static", size: "0px" }, content: { cols: "1fr", max: "760px" } },
      phone: { nav: { display: "none", pos: "static", size: "0px" }, content: { cols: "1fr", max: "none" } },
    },
  ),
  terminal: TOPO(
    { anchor: "left", pos: "sticky", size: "56px", flow: "column" },
    { cols: "56px 1fr" },
    {
      tablet: { nav: { size: "48px" }, content: { cols: "48px 1fr" } },
      phone: { nav: { anchor: "top", pos: "sticky", size: "100%", flow: "row" }, content: { cols: "1fr", rows: "auto 1fr" } },
    },
  ),
  atlas: TOPO(
    { anchor: "left", pos: "sticky", size: "236px", flow: "column" },
    { cols: "236px 1fr", max: "1120px" },
    {
      tablet: { nav: { size: "200px" }, content: { cols: "200px 1fr" } },
      phone: { nav: { anchor: "top", pos: "static", size: "100%", flow: "row" }, content: { cols: "1fr", max: "none" } },
    },
  ),
  canvas: TOPO(
    { anchor: "float", pos: "fixed", size: "auto", flow: "column" },
    { cols: "1fr" },
    {
      tablet: { nav: { anchor: "float", pos: "fixed", size: "auto", flow: "row" } },
      phone: { nav: { anchor: "float", pos: "fixed", size: "56px", flow: "column" } },
    },
  ),

  /* 6 个预留框架位：先把拓扑补齐，后续实现只需接 DOM / 微调，不再改槽位机制 */
  /* T11 便当格：左窄栏 64 + 12 列便当网格（仅总览页启用 bento 排列） */
  bento: TOPO(
    { anchor: "left", pos: "sticky", size: "64px", flow: "column" },
    { cols: "64px 1fr", max: "1320px" },
    {
      tablet: {
        nav: { anchor: "left", pos: "sticky", size: "56px", flow: "column" },
        content: { cols: "56px 1fr", max: "none" },
      },
      phone: {
        nav: { anchor: "top", pos: "sticky", size: "100%", flow: "row" },
        content: { cols: "1fr", max: "none" },
      },
    },
  ),
  split: TOPO({ anchor: "left", pos: "sticky", size: "72px", flow: "column" }, { cols: "72px 1fr" }, { reserved: true }),
  sidebar: TOPO({ anchor: "left", pos: "sticky", size: "240px", flow: "column" }, { cols: "240px 1fr" }, { reserved: true }),
  focus: TOPO({ anchor: "left", pos: "static", size: "200px", display: "flex" }, { cols: "200px 1fr", max: "720px" }, { detail: { "content-max": "720px", "content-pad": "24px", "crumb-size": "12px" } }),
  command: TOPO({ anchor: "top", pos: "sticky", size: "100%", flow: "row" }, { cols: "1fr" }, { reserved: true }),
  workbench: TOPO({ anchor: "left", pos: "sticky", size: "64px", flow: "column" }, { cols: "64px 1fr" }, { reserved: true }),

  /* 批次一实现：高密度终端（T9）+ 命令台（T10），完整拓扑、非预留 */
  "terminal-dense": TOPO(
    { anchor: "left", pos: "sticky", size: "48px", flow: "column" },
    { cols: "48px 1fr" },
    {
      aside: { pos: "sticky", size: "280px" },
      overlay: { mode: "modal" },
      tablet: {
        nav: { anchor: "left", pos: "sticky", size: "48px", flow: "column" },
        content: { cols: "48px 1fr" },
      },
      phone: {
        nav: { anchor: "bottom", pos: "fixed", size: "100%", flow: "row" },
        content: { cols: "1fr" },
      },
    },
  ),
  palette: TOPO(
    { anchor: "none", pos: "static", size: "0px", display: "none" },
    { cols: "1fr", max: "1100px" },
    {
      overlay: { mode: "modal" },
      tablet: {
        nav: { display: "none", pos: "static", size: "0px" },
        content: { cols: "1fr", max: "1100px" },
      },
      phone: {
        nav: { display: "none", pos: "static", size: "0px" },
        content: { cols: "1fr", max: "none" },
      },
    },
  ),

  /* T12 监控台：顶部 40px 文字导航 + 满幅内容（大数字卡 + 状态灯墙） */
  hud: TOPO(
    { anchor: "top", pos: "sticky", size: "100%", flow: "row" },
    { cols: "1fr", rows: "auto 1fr", max: "none" },
    {
      tablet: { nav: { anchor: "top", pos: "sticky", size: "100%", flow: "row" }, content: { cols: "1fr", rows: "auto 1fr" } },
      phone: { nav: { anchor: "top", pos: "sticky", size: "100%", flow: "row" }, content: { cols: "1fr", rows: "auto 1fr" } },
    },
  ),

  /* T13 报版：顶部居中 masthead（52px）+ CSS 多栏正文 */
  broadsheet: TOPO(
    { anchor: "top", pos: "sticky", size: "100%", flow: "row" },
    { cols: "1fr", rows: "auto 1fr", max: "1440px" },
    {
      tablet: { nav: { anchor: "top", pos: "sticky", size: "100%", flow: "row" }, content: { cols: "1fr", rows: "auto 1fr", max: "1440px" } },
      phone: { nav: { anchor: "top", pos: "sticky", size: "100%", flow: "row" }, content: { cols: "1fr", rows: "auto 1fr", max: "none" } },
    },
  ),
};

/** 非法壳名 → rail 回退纯逻辑（applyShell 负责落 DOM 与告警）。
 * magazine → atlas：旧 localStorage 存的是 magazine，迁移后仍能解析，不触发回退告警。 */
export function resolveShell(id) {
  if (id === "magazine") return { id: "atlas", fallback: false }; // 旧存储兼容
  return typeof id === "string" && Object.hasOwn(SHELL_TOPOLOGY, id)
    ? { id, fallback: false }
    : { id: "rail", fallback: true };
}

/** 拓扑表 → CSS 变量（纯函数）。桌面 + 平板 + 手机三套变量一次产出，
 * app.css 用媒体查询各取所需（无需 JS 监听视口）。 */
export function shellVars(id) {
  const t = (typeof id === "string" && Object.hasOwn(SHELL_TOPOLOGY, id)) ? SHELL_TOPOLOGY[id] : SHELL_TOPOLOGY.rail;
  const tb = t.tablet;
  const ph = t.phone;
  return {
    "--slot-grid": t.content.cols,
    "--slot-rows": t.content.rows,
    "--slot-nav-anchor": t.nav.anchor,
    "--slot-nav-pos": t.nav.pos,
    "--slot-nav-size": t.nav.size,
    "--slot-nav-flow": t.nav.flow,
    "--slot-nav-order": t.nav.order,
    "--slot-nav-display": t.nav.display,
    "--slot-toolbar-pos": t.toolbar.pos,
    "--slot-content-max": t.content.max,
    "--slot-main-pad": t.content.mainPad,
    "--slot-aside-pos": t.aside.pos,
    "--slot-aside-size": t.aside.size,
    "--slot-overlay-mode": t.overlay.mode,
    "--slot-tablet-grid": tb.content.cols,
    "--slot-tablet-rows": tb.content.rows,
    "--slot-tablet-nav-pos": tb.nav.pos,
    "--slot-tablet-nav-size": tb.nav.size,
    "--slot-tablet-nav-flow": tb.nav.flow,
    "--slot-tablet-nav-display": tb.nav.display,
    "--slot-tablet-content-max": tb.content.max,
    "--slot-tablet-main-pad": tb.content.mainPad,
    "--slot-phone-grid": ph.content.cols,
    "--slot-phone-rows": ph.content.rows,
    "--slot-phone-nav-pos": ph.nav.pos,
    "--slot-phone-nav-size": ph.nav.size,
    "--slot-phone-nav-flow": ph.nav.flow,
    "--slot-phone-nav-display": ph.nav.display,
    "--slot-phone-content-max": ph.content.max,
    "--slot-phone-main-pad": ph.content.mainPad,
  };
}
