/* NekoOLMR WebUI · export.js — 纯前端数据导出（CSV / 文本下载），不新增后端端点。 */

/** CSV 单元格转义：含逗号 / 引号 / 换行时用双引号包裹，内部引号翻倍。 */
function csvCell(value) {
  if (value === null || value === undefined) return "";
  const s = String(value);
  return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

/**
 * toCsv(rows, columns) → 带 UTF-8 BOM 的 CSV 文本（CRLF 行尾，Excel 打开中文不乱码）。
 * columns: 数组，元素为 { key, label } 或字符串；key 也可是 (row) => value 函数。
 */
function toCsv(rows, columns) {
  const cols = (columns || []).map((c) => (typeof c === "string" ? { key: c, label: c } : c));
  const label = (c) => String(c.label ?? c.key);
  const pick = (c, row) => (typeof c.key === "function" ? c.key(row) : row?.[c.key]);
  const lines = [cols.map((c) => csvCell(label(c))).join(",")];
  for (const row of rows || []) lines.push(cols.map((c) => csvCell(pick(c, row))).join(","));
  return `\uFEFF${lines.join("\r\n")}`;
}

/** 生成稳定可读的文件名：neko-<prefix>-YYYYMMDD-HHmmss.<ext>（本地时间）。 */
function timestampName(prefix, ext = "csv", now = new Date()) {
  const p = (v) => String(v).padStart(2, "0");
  const stamp = `${now.getFullYear()}${p(now.getMonth() + 1)}${p(now.getDate())}-${p(now.getHours())}${p(now.getMinutes())}${p(now.getSeconds())}`;
  return `neko-${prefix}-${stamp}.${ext}`;
}

/** downloadText(filename, text, mime)：Blob + a[download] 触发浏览器下载；返回文件名或 null。 */
function downloadText(filename, text, mime = "text/csv;charset=utf-8") {
  if (typeof Blob === "undefined" || typeof URL === "undefined" || typeof document === "undefined") return null;
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
  return filename;
}

export { csvCell, downloadText, timestampName, toCsv };
