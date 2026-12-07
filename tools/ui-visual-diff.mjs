#!/usr/bin/env bun
/**
 * 视觉回归比对：重拍截图 → 与基线 PNG 做逐像素比对（容差内视为通过）。
 *
 * 用法:
 *   bun tools/ui-visual-diff.mjs                      # 全量比对（暗/亮 × 桌面/移动）
 *   bun tools/ui-visual-diff.mjs --theme dark --viewport 1440
 *   bun tools/ui-visual-diff.mjs --threshold 0.01     # 差异像素占比上限（默认 0.5%）
 *
 * 基线目录默认 .omo/evidence/ui-audit（由 tools/ui-audit.mjs --keep-shots 生成）。
 * 退出码: 0 全部在阈值内；2 有条目超阈值；1 运行错误。
 */
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";

const arg = (name, dflt = null) => {
  const i = process.argv.indexOf(`--${name}`);
  if (i === -1) return dflt;
  const v = process.argv[i + 1];
  return v && !v.startsWith("--") ? v : true;
};

const baseline = path.resolve(String(arg("baseline", ".omo/evidence/ui-audit")));
const threshold = Number(arg("threshold", 0.005));
const theme = arg("theme", null);
const viewport = arg("viewport", null);
const keep = !!arg("keep-shots", true);
/* 实时数据页不参与像素门禁（数字/探活状态每次都在变；其结构与控件由 ui-audit 覆盖） */
const DEFAULT_IGNORE = ["overview", "keys", "metrics", "analysis", "investigate", "sessions", "wsprobe", "nr"];
const ignore = String(arg("ignore", DEFAULT_IGNORE.join(","))).split(",").map((s) => s.trim()).filter(Boolean);

const cur = fs.mkdtempSync(path.join(os.tmpdir(), "ui-diff-"));

/* ---------- PNG 解码（8bit RGB/RGBA，非隔行） ---------- */
function decodePng(buf) {
  let pos = 8;
  let w = 0, h = 0, colorType = 0;
  const idat = [];
  while (pos < buf.length) {
    const len = buf.readUInt32BE(pos); pos += 4;
    const type = buf.toString("ascii", pos, pos + 4); pos += 4;
    const data = buf.subarray(pos, pos + len); pos += len + 4;
    if (type === "IHDR") {
      w = data.readUInt32BE(0); h = data.readUInt32BE(4);
      const depth = data[8]; colorType = data[9]; const interlace = data[12];
      if (depth !== 8 || interlace !== 0 || !(colorType === 2 || colorType === 6)) {
        throw new Error(`unsupported png ${w}x${h} depth=${depth} ct=${colorType} il=${interlace}`);
      }
    } else if (type === "IDAT") idat.push(data);
    else if (type === "IEND") break;
  }
  const bpp = colorType === 6 ? 4 : 3;
  const raw = zlib.inflateSync(Buffer.concat(idat));
  const stride = w * bpp;
  const out = Buffer.alloc(stride * h);
  let ip = 0;
  for (let y = 0; y < h; y++) {
    const ft = raw[ip++];
    const row = raw.subarray(ip, ip + stride); ip += stride;
    const o = y * stride, prev = (y - 1) * stride;
    for (let x = 0; x < stride; x++) {
      const a = x >= bpp ? out[o + x - bpp] : 0;
      const b = y > 0 ? out[prev + x] : 0;
      const c = x >= bpp && y > 0 ? out[prev + x - bpp] : 0;
      let v = row[x];
      if (ft === 1) v += a;
      else if (ft === 2) v += b;
      else if (ft === 3) v += (a + b) >> 1;
      else if (ft === 4) {
        const p = a + b - c, pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
        v += pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
      }
      out[o + x] = v & 0xff;
    }
  }
  return { w, h, bpp, data: out };
}

function diffRatio(a, b) {
  if (a.w !== b.w || a.h !== b.h) return { ratio: 1, note: `size ${a.w}x${a.h} vs ${b.w}x${b.h}` };
  const n = a.w * a.h;
  let bad = 0;
  for (let i = 0; i < n; i++) {
    const o = i * a.bpp, o2 = i * b.bpp;
    const d = Math.max(
      Math.abs(a.data[o] - b.data[o2]),
      Math.abs(a.data[o + 1] - b.data[o2 + 1]),
      Math.abs(a.data[o + 2] - b.data[o2 + 2]),
    );
    if (d > 8) bad++;
  }
  return { ratio: bad / n };
}

/* ---------- 重拍 ---------- */
const args = ["tools/ui-audit.mjs", "--keep-shots", "--out", cur, "--json"];
if (theme) args.push("--theme", String(theme));
if (viewport) args.push("--viewport", String(viewport));
const r = spawnSync("bun", args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"], timeout: 15 * 60 * 1000 });
if (r.error) { console.error("审计运行失败:", r.error.message); process.exit(1); }

/* 审计退出码 1 = 有违例，仍然可以比对截图；只要求截图存在 */
const files = fs.readdirSync(cur).filter((f) => f.endsWith(".png"))
  .filter((f) => !ignore.some((k) => f.includes(`-${k}.png`)))
  .sort();
const skipped = fs.readdirSync(cur).filter((f) => f.endsWith(".png")).length - files.length;
if (!files.length) { console.error("没有生成截图：", r.stderr?.slice(0, 400)); process.exit(1); }

let over = 0, missing = 0;
const rows = [];
for (const f of files) {
  const bp = path.join(baseline, f);
  if (!fs.existsSync(bp)) { missing++; rows.push({ file: f, status: "no-baseline" }); continue; }
  const a = decodePng(fs.readFileSync(bp));
  const b = decodePng(fs.readFileSync(path.join(cur, f)));
  const { ratio, note } = diffRatio(a, b);
  const ok = ratio <= threshold;
  if (!ok) over++;
  rows.push({ file: f, ratio: +(ratio * 100).toFixed(2), ok, note });
}

for (const row of rows.sort((x, y) => (y.ratio || 0) - (x.ratio || 0))) {
  if (row.status) console.log(`  ?  ${row.file}  ${row.status}`);
  else console.log(`  ${row.ok ? "✓" : "✗"}  ${row.file}  差异 ${row.ratio}%${row.note ? "  (" + row.note + ")" : ""}`);
}
if (!keep) fs.rmSync(cur, { recursive: true, force: true });

console.log(`\n视觉回归：${files.length} 张（跳过动态页 ${skipped}），超阈值 ${over}，无基线 ${missing}（阈值 ${(threshold * 100).toFixed(2)}%）`);
process.exit(over ? 2 : 0);