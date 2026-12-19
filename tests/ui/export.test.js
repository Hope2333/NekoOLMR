/* 导出纯函数单测：CSV 转义 / BOM / 表头顺序 / 空值 / 文件名格式 / 下载封装。 */
import { describe, expect, test } from "bun:test";
import { csvCell, downloadText, timestampName, toCsv } from "../../webui/ui/export.js";

describe("csvCell 转义", () => {
  test("逗号包引号", () => {
    expect(csvCell("a,b")).toBe('"a,b"');
  });
  test("引号翻倍并包引号", () => {
    expect(csvCell('say "hi"')).toBe('"say ""hi"""');
  });
  test("换行包引号", () => {
    expect(csvCell("line1\nline2")).toBe('"line1\nline2"');
    expect(csvCell("cr\rlf")).toBe('"cr\rlf"');
  });
  test("空值 → 空串，普通值原样", () => {
    expect(csvCell(null)).toBe("");
    expect(csvCell(undefined)).toBe("");
    expect(csvCell(0)).toBe("0");
    expect(csvCell("plain")).toBe("plain");
  });
});

describe("toCsv", () => {
  const rows = [
    { key: "m1", n: 3, cost: 0.5 },
    { key: "m,2", n: 0, cost: null },
  ];
  const cols = [
    { key: "key", label: "维度" },
    { key: "n", label: "调用" },
    { key: (r) => Number(r.cost || 0).toFixed(2), label: "费用" },
  ];
  test("带 BOM 且 CRLF 行尾", () => {
    const out = toCsv(rows, cols);
    expect(out.charCodeAt(0)).toBe(0xfeff);
    expect(out.includes("\r\n")).toBe(true);
  });
  test("表头顺序与标签一致", () => {
    const head = toCsv([], cols).slice(1).split("\r\n")[0];
    expect(head).toBe("维度,调用,费用");
  });
  test("行值转义 + 空值 + 函数列", () => {
    const lines = toCsv(rows, cols).slice(1).split("\r\n");
    expect(lines[1]).toBe("m1,3,0.50");
    expect(lines[2]).toBe('"m,2",0,0.00');
  });
  test("空行集只有表头", () => {
    expect(toCsv([], cols).slice(1).split("\r\n")).toEqual(["维度,调用,费用"]);
  });
  test("字符串列名 = key = label", () => {
    expect(toCsv([{ a: 1, b: 2 }], ["a", "b"]).slice(1).split("\r\n")).toEqual(["a,b", "1,2"]);
  });
});

describe("timestampName", () => {
  test("文件名格式 neko-<prefix>-YYYYMMDD-HHmmss.ext", () => {
    const name = timestampName("analysis-model", "csv", new Date(2026, 11, 20, 9, 5, 3));
    expect(name).toBe("neko-analysis-model-20261220-090503.csv");
    expect(/^neko-analysis-model-\d{8}-\d{6}\.csv$/.test(timestampName("analysis-model"))).toBe(true);
  });
});

describe("downloadText", () => {
  test("构造 Blob/URL 并返回文件名（stub DOM）", async () => {
    const calls = [];
    const realDoc = globalThis.document;
    const realCreate = URL.createObjectURL;
    const realRevoke = URL.revokeObjectURL;
    let blobArgs = null;
    const anchor = { click: () => calls.push("click"), remove: () => calls.push("remove") };
    globalThis.document = {
      createElement: (tag) => {
        calls.push(`create:${tag}`);
        return anchor;
      },
      body: { appendChild: (el) => calls.push(`append:${el === anchor}`) },
    };
    URL.createObjectURL = (blob) => {
      blobArgs = blob;
      calls.push("createURL");
      return "blob:test";
    };
    URL.revokeObjectURL = () => calls.push("revokeURL");
    try {
      const out = downloadText("x.csv", "a,b\r\n1,2", "text/csv;charset=utf-8");
      expect(out).toBe("x.csv");
      expect(blobArgs instanceof Blob).toBe(true);
      expect(blobArgs.type).toBe("text/csv;charset=utf-8");
      expect(anchor.download).toBe("x.csv");
      expect(anchor.href).toBe("blob:test");
      expect(calls).toContain("click");
      await new Promise((r) => setTimeout(r, 10));
      expect(calls).toContain("revokeURL");
    } finally {
      globalThis.document = realDoc;
      URL.createObjectURL = realCreate;
      URL.revokeObjectURL = realRevoke;
    }
  });
});
