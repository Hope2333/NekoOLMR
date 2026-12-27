#!/usr/bin/env bun
/**
 * UI 审计：真实 Chromium 跑全页面 × 主题 × 视口，检查
 *   溢出(横向) / 骨架残留 / 空磁贴空卡 / console 异常 / 交互控件无可访问名称
 * 另加「结构卫生」每页一次（与主题/视口无关）：img 缺 alt / 可访问名称(含链接+图标按钮) /
 *   重复 id / 表单控件无标签 / 标题层级跳级 / landmark(main 缺失仅告警) / h1 存在
 *
 * 用法:
 *   bun tools/ui-audit.mjs                          # 全量（暗/亮/跟随系统 × 桌面/移动）
 *   bun tools/ui-audit.mjs --theme dark --viewport 1440
 *   bun tools/ui-audit.mjs --base http://127.0.0.1:8100 --pages overview,models
 *   bun tools/ui-audit.mjs --keep-shots --out .omo/evidence/ui-audit --json
 *   bun tools/ui-audit.mjs --update-baseline        # 写 baseline.json 供视觉回归比对
 *
 * 退出码: 0 全绿；1 有违例（用于 CI/终验门禁）
 */
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const CHROME = process.env.CHROME_BIN || "/usr/bin/chromium";
const ALL_PAGES = [
  "overview", "models", "media", "sessions", "metrics", "providers", "keys", "net", "teams",
  "investigate", "blueprints", "analysis", "nr", "components", "wsprobe",
];
// 设置页 7 面板逐面板巡检（与 index.html 的 [data-set] 一一对应）
const SET_PANES = ["rules", "apply", "global", "system", "appearance", "plugins", "ext"];
const THEMES = { dark: "dark", light: "light", auto: "light" };

function arg(name, dflt = null) {
  const i = process.argv.indexOf(`--${name}`);
  if (i === -1) return dflt;
  const v = process.argv[i + 1];
  return v && !v.startsWith("--") ? v : true;
}
const base = String(arg("base", "http://127.0.0.1:8100")).replace(/\/$/, "");
const pages = String(arg("pages", ALL_PAGES.join(","))).split(",").map((s) => s.trim()).filter(Boolean);
const outDir = String(arg("out", ".omo/evidence/ui-audit"));
const keepShots = !!arg("keep-shots", false);
const asJson = !!arg("json", false);
const onlyTheme = arg("theme", null);
const onlyViewport = arg("viewport", null) ? Number(arg("viewport")) : null;
const updateBaseline = !!arg("update-baseline", false);
const timeoutMs = Number(arg("timeout", 20000));

const VIEWPORTS = [
  { w: 1440, h: 1000, mobile: false },
  { w: 834, h: 1180, mobile: false },
  { w: 390, h: 820, mobile: true },
].filter((v) => !onlyViewport || v.w === onlyViewport);
const themes = Object.entries(THEMES).filter(([k]) => !onlyTheme || k === onlyTheme);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

class CDP {
  constructor(ws) {
    this.sock = new WebSocket(ws);
    this.id = 0;
    this.pend = new Map();
    this.errors = [];
    this.sock.addEventListener("message", (ev) => {
      const m = JSON.parse(ev.data);
      if (m.id && this.pend.has(m.id)) {
        const p = this.pend.get(m.id);
        this.pend.delete(m.id);
        m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result);
        return;
      }
      if (m.method === "Runtime.exceptionThrown") {
        this.errors.push(String(m.params.exceptionDetails?.exception?.description || JSON.stringify(m.params)).slice(0, 200));
      }
      if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") {
        this.errors.push(m.params.args.map((a) => a.value || a.description || "").join(" ").slice(0, 200));
      }
    });
  }
  ready() { return new Promise((r) => this.sock.addEventListener("open", r, { once: true })); }
  send(method, params = {}, sessionId) {
    return new Promise((res, rej) => {
      const i = ++this.id;
      this.pend.set(i, { res, rej });
      this.sock.send(JSON.stringify({ id: i, method, params, sessionId }));
    });
  }
}

let launchedProc = null;
let launchedDir = null;

/* P2 #12：launch 失败（超时/早退）与 main() 异常时 kill 已 spawn 的 chromium 并删 profile 目录，避免孤儿进程 + /tmp/ui-audit-prof-* 累积。成功路径保持原行为（main() 末尾 SIGKILL）。 */
function cleanupLaunch() {
  try { launchedProc?.kill("SIGKILL"); } catch { /* 已退出的进程 kill 为 no-op */ }
  try { if (launchedDir) fs.rmSync(launchedDir, { recursive: true, force: true }); } catch { /* 目录不存在则忽略 */ }
  launchedProc = null;
  launchedDir = null;
}

async function launch() {
  launchedDir = `/tmp/ui-audit-prof-${Date.now()}`;
  const proc = spawn(CHROME, [
    "--headless=new", "--disable-gpu", "--hide-scrollbars", "--remote-debugging-port=0",
    "--window-size=1440,1000", "--no-first-run", "--no-default-browser-check",
    `--user-data-dir=${launchedDir}`, "about:blank",
  ]);
  launchedProc = proc;
  let buf = "";
  try {
    return await new Promise((res, rej) => {
      const t = setTimeout(() => rej(new Error("chromium 启动超时")), 15000);
      proc.stderr.on("data", (d) => {
        buf += d.toString();
        const m = buf.match(/ws:\/\/[^\s]+/);
        if (m) { clearTimeout(t); res({ proc, ws: m[0] }); }
      });
      proc.on("exit", (c) => rej(new Error(`chromium 退出 ${c}`)));
    });
  } catch (e) {
    cleanupLaunch();
    throw e;
  }
}

const PROBE = `(() => {
  const a = document.querySelector(".page[data-active]");
  const de = document.scrollingElement;
  const stats = a ? [...a.querySelectorAll(".stat,.card")] : [];
  const unlabeled = a ? [...a.querySelectorAll("button,input,select,textarea")]
    .filter((el) => el.type !== "hidden")
    .filter((el) => {
      if (el.getAttribute("aria-hidden") === "true") return false;
      const name = (el.getAttribute("aria-label") || el.getAttribute("title") || el.textContent || "").trim();
      if (name) return false;
      if (el.tagName === "INPUT" || el.tagName === "TEXTAREA") {
        return !el.labels?.length && !el.getAttribute("placeholder");
      }
      return true;
    }).length : -1;
  return {
    page: a ? a.id : null,
    sw: de.scrollWidth, cw: de.clientWidth,
    sk: document.querySelectorAll(".sk").length,
    empty: stats.filter((e) => !e.innerText.trim()).length,
    unlabeled,
    title: document.querySelector("#page-title")?.textContent || "",
  };
})()`;

/* 结构卫生探针：每页跑一次（与主题/视口无关）。全部作用域限定在「当前激活页」，
 * 避免把隐藏页（CSS display:none、未初始化）里的控件/标题算进来造成误报。
 * 返回各违例计数，0 = 通过。landmark(main) 缺失只记录告警，不计失败。 */
const STRUCT = `(() => {
  const a = document.querySelector(".page[data-active]");
  if (!a) return { error: "no active page" };
  // 1) 图片替代文本：所有 img 必须有 alt 属性（装饰性也应 alt=""）
  const imgNoAlt = [...document.querySelectorAll("img")]
    .filter((el) => el.getAttribute("alt") === null).length;
  // 2) 可访问名称：交互控件需有可见文本或 aria-label/title（图标按钮必须有 aria-label/title）
  const ctrl = [...a.querySelectorAll("button,a,input,select,textarea")]
    .filter((el) => el.type !== "hidden" && el.getAttribute("aria-hidden") !== "true")
    .filter((el) => !el.closest("[hidden]"));
  const a11yNoName = ctrl.filter((el) => {
    const name = (el.getAttribute("aria-label") || el.getAttribute("title") || el.textContent || "").trim();
    if (name) return false;
    if (el.tagName === "INPUT" || el.tagName === "TEXTAREA") {
      return !el.labels?.length && !el.getAttribute("placeholder");
    }
    return true;
  }).length;
  const iconNoLabel = [...a.querySelectorAll("button")]
    .filter((b) => !b.textContent.trim() && b.querySelector("svg"))
    .filter((b) => !(b.getAttribute("aria-label") || b.getAttribute("title"))).length;
  // 3) 重复 id（同页唯一）
  const seen = {}, dupIds = [];
  for (const el of a.querySelectorAll("[id]")) {
    if (seen[el.id]) { if (!dupIds.includes(el.id)) dupIds.push(el.id); } else seen[el.id] = 1;
  }
  // 4) 表单控件标签（放宽：aria-label / placeholder / labels 任一即可）
  const formUnlabeled = [...a.querySelectorAll("input,select,textarea")]
    .filter((el) => el.type !== "hidden" && !el.closest("[hidden]"))
    .filter((el) => !(el.getAttribute("aria-label") || el.getAttribute("placeholder")) && !(el.labels && el.labels.length))
    .length;
  // 5) 标题层级：激活页内不得向上跳级（h2→h4 之类）；h1 至少存在一个（document 级）
  const lv = [...a.querySelectorAll("h1,h2,h3,h4,h5,h6")].map((h) => +h.tagName[1]);
  let headingSkip = 0, prev = 0;
  for (const l of lv) { if (prev && l - prev > 1) headingSkip++; prev = l; }
  const h1 = document.querySelectorAll("h1").length;
  // 6) landmark：main / role=main（缺失仅告警）
  const hasMain = !!document.querySelector("main,[role=main]");
  return { imgNoAlt, a11yNoName, iconNoLabel, dupIds, formUnlabeled, headingSkip, h1, hasMain };
})()`;

async function evaluate(cdp, sessionId, expr) {
  const r = await cdp.send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }, sessionId);
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.text || "eval failed");
  return r.result?.value;
}

async function main() {
  const { proc, ws } = await launch();
  const cdp = new CDP(ws);
  await cdp.ready();
  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
  await cdp.send("Page.enable", {}, sessionId);
  await cdp.send("Runtime.enable", {}, sessionId);

  if (keepShots) fs.mkdirSync(outDir, { recursive: true });
  const rows = [];
  const results = [];
  const warnings = [];
  let structDone = false; // 结构卫生每页只跑一次（首个主题×视口组合内）
  for (const vp of VIEWPORTS) {
    await cdp.send("Emulation.setDeviceMetricsOverride",
      { width: vp.w, height: vp.h, deviceScaleFactor: 1, mobile: vp.mobile }, sessionId);
    for (const [themeName, scheme] of themes) {
      await cdp.send("Emulation.setEmulatedMedia",
        { features: [{ name: "prefers-color-scheme", value: scheme }] }, sessionId);
      cdp.errors.length = 0;
      await cdp.send("Page.navigate", { url: `${base}/ui` }, sessionId);
      await sleep(1600);
      await evaluate(cdp, sessionId,
        `localStorage.setItem("olmr.themecfg", JSON.stringify({mode:"${themeName}",accent:"#9ec5ff",bgDark:"#0f0f13",bgLight:"#f6f6f9",palette:"default"}))`);
      await cdp.send("Page.reload", {}, sessionId);
      await sleep(1500);
      for (const name of pages) {
        await evaluate(cdp, sessionId, `location.hash="#${name}"`);
        await sleep(600);
        let r;
        try {
          r = await Promise.race([
            evaluate(cdp, sessionId, PROBE),
            new Promise((_, rej) => setTimeout(() => rej(new Error("probe 超时")), timeoutMs)),
          ]);
        } catch (e) {
          r = { page: null, sw: 0, cw: 0, sk: -1, empty: -1, unlabeled: -1, title: "", error: String(e.message) };
        }
        const bad = !r.page || r.sw > r.cw + 1 || r.sk > 0 || r.empty > 0 || r.unlabeled > 0 || r.error;
        const row = { theme: themeName, viewport: vp.w, name, ...r, bad: !!bad };
        rows.push(row);
        results.push(row);
        if (keepShots) {
          try {
            const shot = await cdp.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false }, sessionId);
            fs.writeFileSync(path.join(outDir, `${themeName}-${vp.w}-${name}.png`), Buffer.from(shot.data, "base64"));
          } catch { /* 截图失败不致命 */ }
        }
        if (!asJson) {
          const flags = [
            r.page ? "" : "PAGE!",
            r.sw > r.cw + 1 ? "OVERFLOW" : "",
            r.sk > 0 ? `SK=${r.sk}` : "",
            r.empty > 0 ? `EMPTY=${r.empty}` : "",
            r.unlabeled > 0 ? `A11Y=${r.unlabeled}` : "",
            r.error ? `ERR=${r.error}` : "",
          ].filter(Boolean).join(" ");
          console.log(`${themeName.padEnd(5)} ${String(vp.w).padEnd(4)} ${name.padEnd(12)} ${String(r.page || "-").padEnd(16)} sw=${r.sw} cw=${r.cw} ${flags}${flags ? "  <<<" : ""}`);
        }
        if (!structDone) {
          let s;
          try {
            s = await Promise.race([
              evaluate(cdp, sessionId, STRUCT),
              new Promise((_, rej) => setTimeout(() => rej(new Error("struct 超时")), timeoutMs)),
            ]);
          } catch (e) {
            s = { error: String(e.message) };
          }
          const dupN = Array.isArray(s.dupIds) ? s.dupIds.length : 0;
          const sbad = !!s.error || s.imgNoAlt > 0 || s.a11yNoName > 0 || s.iconNoLabel > 0
            || dupN > 0 || s.formUnlabeled > 0 || s.headingSkip > 0 || s.h1 === 0;
          const srow = { theme: themeName, viewport: vp.w, name, check: "struct", ...s, warn: !s.hasMain, bad: !!sbad };
          rows.push(srow);
          results.push(srow);
          if (!s.hasMain) warnings.push(`${themeName}/${vp.w}/${name} 缺 main landmark`);
          if (!asJson) {
            const sflags = [
              s.error ? `ERR=${s.error}` : "",
              s.imgNoAlt > 0 ? `IMG=${s.imgNoAlt}` : "",
              s.a11yNoName > 0 ? `NAME=${s.a11yNoName}` : "",
              s.iconNoLabel > 0 ? `ICON=${s.iconNoLabel}` : "",
              dupN > 0 ? `DUP=${dupN}` : "",
              s.formUnlabeled > 0 ? `FORM=${s.formUnlabeled}` : "",
              s.headingSkip > 0 ? `HEAD=${s.headingSkip}` : "",
              s.h1 === 0 ? "H1=0" : "",
            ].filter(Boolean).join(" ");
            const wflag = s.hasMain ? "" : "MAIN!";
            console.log(`${themeName.padEnd(5)} ${String(vp.w).padEnd(4)} ${name.padEnd(12)} STRUCT img=${s.imgNoAlt} name=${s.a11yNoName} icon=${s.iconNoLabel} dup=${dupN} form=${s.formUnlabeled} head=${s.headingSkip} h1=${s.h1} main=${s.hasMain ? "ok" : "WARN"}${sbad || wflag ? "  <<<" : ""}${sflags ? " " + sflags : ""}`);
          }
        }
        if (name === "blueprints") {
          // 设置 7 面板逐面板巡检：点 [data-set] 切换后跑同一 PROBE
          for (const pane of SET_PANES) {
            await evaluate(cdp, sessionId, `document.querySelector('[data-set="${pane}"]')?.click()`);
            await sleep(450);
            let pr;
            try {
              pr = await Promise.race([
                evaluate(cdp, sessionId, PROBE),
                new Promise((_, rej) => setTimeout(() => rej(new Error("probe 超时")), timeoutMs)),
              ]);
            } catch (e) {
              pr = { page: null, sw: 0, cw: 0, sk: -1, empty: -1, unlabeled: -1, title: "", error: String(e.message) };
            }
            const pbad = !pr.page || pr.sw > pr.cw + 1 || pr.sk > 0 || pr.empty > 0 || pr.unlabeled > 0 || pr.error;
            const prow = { theme: themeName, viewport: vp.w, name: `blueprints:${pane}`, check: "settings-pane", ...pr, bad: !!pbad };
            rows.push(prow);
            results.push(prow);
            if (keepShots) {
              try {
                const shot = await cdp.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false }, sessionId);
                fs.writeFileSync(path.join(outDir, `${themeName}-${vp.w}-blueprints_${pane}.png`), Buffer.from(shot.data, "base64"));
              } catch { /* 截图失败不致命 */ }
            }
            if (!asJson) {
              const flags = [
                pr.page ? "" : "PAGE!",
                pr.sw > pr.cw + 1 ? "OVERFLOW" : "",
                pr.sk > 0 ? `SK=${pr.sk}` : "",
                pr.empty > 0 ? `EMPTY=${pr.empty}` : "",
                pr.unlabeled > 0 ? `A11Y=${pr.unlabeled}` : "",
                pr.error ? `ERR=${pr.error}` : "",
              ].filter(Boolean).join(" ");
              console.log(`${themeName.padEnd(5)} ${String(vp.w).padEnd(4)} set:${pane.padEnd(11)} ${String(pr.page || "-").padEnd(16)} sw=${pr.sw} cw=${pr.cw} ${flags}${flags ? "  <<<" : ""}`);
            }
          }
        }
      }
      if (!structDone) structDone = true;
      if (!asJson) console.log(`${themeName} ${vp.w} console_errors=${cdp.errors.length}`, cdp.errors.slice(0, 4));
      if (cdp.errors.length) {
        rows.push({ theme: themeName, viewport: vp.w, name: "__console__", errors: cdp.errors.slice(0, 8), bad: true });
        results.push({ theme: themeName, viewport: vp.w, name: "__console__", errors: cdp.errors.slice(0, 8), bad: true });
      }
    }
  }

  const bad = results.filter((r) => r.bad);
  if (keepShots) {
    const summary = {
      base, generatedAt: new Date().toISOString(), viewports: VIEWPORTS.map((v) => v.w),
      themes: themes.map(([k]) => k), pages, bad: bad.length, rows,
    };
    fs.writeFileSync(path.join(outDir, "report.json"), JSON.stringify(summary, null, 2));
    if (updateBaseline) fs.writeFileSync(path.join(outDir, "baseline.json"), JSON.stringify(summary, null, 2));
  }
  if (asJson) console.log(JSON.stringify({ bad: bad.length, warnings, rows: results }, null, 2));
  else {
    const structRows = results.filter((r) => r.check === "struct");
    const st = structRows.reduce((m, r) => {
      m.img += r.imgNoAlt || 0; m.name += r.a11yNoName || 0; m.icon += r.iconNoLabel || 0;
      m.dup += (r.dupIds?.length || 0); m.form += r.formUnlabeled || 0; m.head += r.headingSkip || 0;
      if (r.h1 === 0) m.h1zero++; return m;
    }, { img: 0, name: 0, icon: 0, dup: 0, form: 0, head: 0, h1zero: 0 });
    console.log(`\n结构卫生（${structRows.length} 项，每页 1 次）: img缺alt=${st.img} 无名称=${st.name} 图标无label=${st.icon} 重复id=${st.dup} 表单无标签=${st.form} 标题跳级=${st.head} 无h1页=${st.h1zero} | 告警: ${warnings.length ? warnings.join("; ") : "无"}`);
  }
  console.log(`\n${bad.length === 0 ? "AUDIT OK" : `AUDIT FAIL: ${bad.length} 项违例`}（${results.length} 检查）`);
  cdp.sock.close();
  proc.kill("SIGKILL");
  process.exit(bad.length ? 1 : 0);
}

main().catch((e) => { console.error("AUDIT ERROR:", e.message); cleanupLaunch(); process.exit(2); });