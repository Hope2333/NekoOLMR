/* P2 #10 回归（bun test tests/ui）：ktest/kdel 按钮 dataset 编解码往返，无 DOM。
 *
 * providers.js 的顶层 import 链（core.js → ui.js → …）在 node 环境求值即触
 * window/document，故 mock.module 替掉 core.js（providers.js 只从中取 13 个
 * 具名导出），只评 providers.js 本体的纯函数。
 *
 * 覆盖：普通名 / 账号名含 | / provider 名含 | / 双段含 | + 特殊字符 /
 *       旧式未编码 dataset 向后兼容 / 空 dataset / 编码产物可安全嵌 HTML 属性。
 */
import { describe, expect, test, mock } from "bun:test";

mock.module("../../webui/ui/core.js", () => ({
  $: () => null,
  askConfirm: async () => false,
  askText: async () => "",
  closeOverlay: () => {},
  emptyRow: () => "",
  overlayDismissed: () => false,
  wireOverlayDismiss: () => {},
  segHTML: () => "",
  fmtBytesDec: (n) => String(n),
  fmtBytesBin: (n) => String(n),
  fmtAge: () => "—",
  fmtUptime: (n) => String(n),
  esc: (s) => String(s),
  fmtCtx: (n) => String(n),
  jsonFetch: async () => ({}),
  openOverlay: () => {},
  pill: () => "",
  refreshOverview: async () => {},
  state: {},
  toast: () => {},
}));

const { keyBtnAttr, parseKeyBtnAttr } = await import("../../webui/ui/pages/providers.js");

describe("keyBtnAttr / parseKeyBtnAttr（ktest/kdel dataset 往返）", () => {
  test("普通名往返不变", () => {
    expect(parseKeyBtnAttr(keyBtnAttr("google-aistudio", "main"))).toEqual(["google-aistudio", "main"]);
  });

  test("账号名含 | 不错位（P2 #10 原缺陷）", () => {
    // 旧实现 "agnes|GH|main".split("|") → ["agnes","GH"] 错位；新实现逐段编码
    expect(parseKeyBtnAttr(keyBtnAttr("agnes", "GH|main"))).toEqual(["agnes", "GH|main"]);
  });

  test("provider 名含 | 也往返", () => {
    expect(parseKeyBtnAttr(keyBtnAttr("p|q", "acc"))).toEqual(["p|q", "acc"]);
  });

  test("双段均含 | 与 HTML 特殊字符", () => {
    const p = "a|&b", a = "c|d=e f'\"g";
    expect(parseKeyBtnAttr(keyBtnAttr(p, a))).toEqual([p, a]);
    // 编码产物只含 ASCII 安全字符，可直接嵌入双引号 HTML 属性（无 " < > /）
    const attr = keyBtnAttr(p, a);
    expect(attr).not.toMatch(/["<>/]/);
    // split("|") 恰好切出两段
    expect(attr.split("|")).toHaveLength(2);
  });

  test("旧式未编码 dataset 仍可解析（向后兼容）", () => {
    expect(parseKeyBtnAttr("prov|acc")).toEqual(["prov", "acc"]);
  });

  test("空 dataset → 两个空串", () => {
    expect(parseKeyBtnAttr("")).toEqual(["", ""]);
  });

  test("非法 percent 序列不抛（原样返回）", () => {
    expect(parseKeyBtnAttr("prov|%zz")).toEqual(["prov", "%zz"]);
  });
});
