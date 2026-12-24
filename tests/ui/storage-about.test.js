/* 设置·系统：存储与缓存管理 + 关于（分级展开）单测。
 *
 * fmtBytes/fmtAge/fmtUptime 已上移 ui.js（无 DOM 依赖），直接 import 真跑；
 * storage.js 仍依赖 core.js（含 DOM），parseZfsDetail/describeCompression/targetCount
 * 用括号配平抽源码在 Function 沙箱里执行——真跑逻辑，不是纯 grep。
 * 另加 index.html / settings.js / app.css 的静态锚点断言。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fmtAge as uiFmtAge, fmtBytesDec, fmtUptime as uiFmtUptime } from "../../webui/ui.js";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

const storageSrc = read("webui/ui/pages/storage.js");
const indexHtml = read("webui/index.html");
const settingsSrc = read("webui/ui/pages/settings.js");
const cssSrc = read("webui/app.css");

// 从源码里按大括号配平抽取一个函数定义。
function extractFn(src, name) {
  const start = src.indexOf(`function ${name}(`);
  if (start < 0) throw new Error(`未找到函数 ${name}`);
  const open = src.indexOf("{", start);
  let depth = 0;
  for (let i = open; i < src.length; i += 1) {
    if (src[i] === "{") depth += 1;
    else if (src[i] === "}") {
      depth -= 1;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error(`函数 ${name} 大括号不配平`);
}

const fnSrc = [
  extractFn(storageSrc, "parseZfsDetail"),
  extractFn(storageSrc, "describeCompression"),
  extractFn(storageSrc, "targetCount"),
].join("\n");

// eslint-disable-next-line no-new-func
const sandbox = new Function("fmtBytes", `${fnSrc}; return { parseZfsDetail, describeCompression, targetCount };`)(fmtBytesDec);
// fmt* 来自 ui.js 单一实现（与 storage.js 运行时同一份）。
const lib = { ...sandbox, fmtBytes: fmtBytesDec, fmtAge: uiFmtAge, fmtUptime: uiFmtUptime };

describe("fmtBytes（十进制容量）", () => {
  test("零 / 负数 / 非法 → 0 B", () => {
    expect(lib.fmtBytes(0)).toBe("0 B");
    expect(lib.fmtBytes(-5)).toBe("0 B");
    expect(lib.fmtBytes(null)).toBe("0 B");
  });
  test("KB / GB / TB 取值与示例一致", () => {
    expect(lib.fmtBytes(906914)).toBe("906.9 KB");
    expect(lib.fmtBytes(761219395584)).toBe("761.2 GB");
    expect(lib.fmtBytes(1247970590720)).toBe("1.25 TB");
  });
});

describe("fmtAge（相对时间）", () => {
  test("空值 → —", () => {
    expect(lib.fmtAge(null)).toBe("—");
    expect(lib.fmtAge(0)).toBe("—");
  });
  test("分钟 / 小时 / 天", () => {
    const now = 1_800_000_000;
    expect(lib.fmtAge(now - 120, now)).toBe("2 分钟前");
    expect(lib.fmtAge(now - 7200, now)).toBe("2 小时前");
    expect(lib.fmtAge(now - 3 * 86400, now)).toBe("3 天前");
  });
});

describe("fmtUptime", () => {
  test("秒 / 分 / 小时 / 天", () => {
    expect(lib.fmtUptime(8)).toBe("8s");
    expect(lib.fmtUptime(303)).toBe("5m 3s");
    expect(lib.fmtUptime(7500)).toBe("2h 5m");
    expect(lib.fmtUptime(273900)).toBe("3d 4h 5m");
  });
});

describe("parseZfsDetail", () => {
  test("值\\t属性 → 数字对象", () => {
    const out = lib.parseZfsDetail("1.36\tcompressratio\n761219395584\tused\n1025220141568\tlogicalused\n");
    expect(out).toEqual({ compressratio: 1.36, used: 761219395584, logicalused: 1025220141568 });
  });
  test("非文本 / 空行安全", () => {
    expect(lib.parseZfsDetail(null)).toEqual({});
    expect(lib.parseZfsDetail("\n\n")).toEqual({});
  });
});

describe("describeCompression", () => {
  test("zfs → 压缩比 · 已用 · 逻辑", () => {
    const text = lib.describeCompression(
      { stdout: "1.36\tcompressratio\n761219395584\tused\n1025220141568\tlogicalused\n" },
      "zfs"
    );
    expect(text).toBe("压缩比 1.36 · 已用 761.2 GB · 逻辑 1.03 TB");
  });
  test("btrfs TOTAL 行", () => {
    const out = lib.describeCompression({ stdout: "TOTAL 2.10 1.5G 3.0G\n" }, "btrfs");
    expect(out).toBe("TOTAL 2.10 1.5G 3.0G");
  });
  test("未知文件系统 / 空 detail → 空串（回退 <pre>）", () => {
    expect(lib.describeCompression({ stdout: "x" }, "ext4")).toBe("");
    expect(lib.describeCompression(null, "zfs")).toBe("");
  });
});

describe("targetCount", () => {
  test("按 kind 取计数与单位", () => {
    expect(lib.targetCount({ kind: "files", files: 30 })).toBe("30 个文件");
    expect(lib.targetCount({ kind: "lines", lines: 253 })).toBe("253 行");
    expect(lib.targetCount({ kind: "entries", entries: 24987 })).toBe("24,987 条");
  });
});

describe("静态锚点", () => {
  test("index.html system pane 含 storage / about 区块", () => {
    for (const id of ["storage-sec", "about-sec", "storage-body", "about-body"]) {
      expect(indexHtml).toContain(`id="${id}"`);
    }
  });
  test("settings.js 接入 storage 模块并刷新", () => {
    expect(settingsSrc).toContain('from "./storage.js"');
    expect(settingsSrc).toContain("refreshStorage()");
    expect(settingsSrc).toContain("refreshAbout()");
    expect(settingsSrc).toContain("wireStorage()");
  });
  test("storage.js 导出 refresh / wire / 纯函数", () => {
    const exp = storageSrc.slice(storageSrc.indexOf("export {"));
    for (const name of ["refreshStorage", "refreshAbout", "wireStorage", "fmtBytes", "parseZfsDetail"]) {
      expect(exp).toContain(name);
    }
  });
  test("about 默认居中（is-center + justify-content:center）", () => {
    expect(storageSrc).toContain("is-center");
    expect(cssSrc).toContain(".about-card.is-open");
    expect(cssSrc).toContain("justify-content: center");
  });
  test("prune 走 POST /api/ui/storage + 实验性角标", () => {
    expect(storageSrc).toContain('method: "POST"');
    expect(storageSrc).toContain("op: \"prune\"");
    expect(storageSrc).toContain("实验性");
  });
});
