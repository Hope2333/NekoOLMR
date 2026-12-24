/* t937 回归（bun test tests/ui）：钥匙页分组下拉 + 提供者页视图纯函数，无 DOM。
 *
 * providers.js 的顶层 import 链（core.js → ui.js → …）在 node 环境求值即触
 * window/document，故 mock.module 替掉 core.js（providers.js 只从中取 13 个
 * 具名导出），只评 providers.js 本体的纯函数。
 *
 * 覆盖：新旧 providers 形状归一 / 别名 label 回退 / groups 原序 + 未分组末尾 /
 *       空组与未知组归属 / optgroup 渲染（selected） / 卡片元信息合并 /
 *       update 整对象替换前的只读字段剥离。
 */
import { describe, expect, test, mock } from "bun:test";

mock.module("../../webui/ui/core.js", () => ({
  $: () => null,
  $$: () => [],
  act: () => 0,
  askConfirm: async () => false,
  skeleton: () => "",
  fmtInt: (n) => String(n),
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

const {
  normalizeProviderEntry,
  normalizeProviders,
  normalizeGroups,
  providerOptionLabel,
  groupProviderOptions,
  providerOptgroupsHtml,
  providerCards,
  providerCfgForUpdate,
  keyBtnAttr,
  parseKeyBtnAttr,
} = await import("../../webui/ui/pages/providers.js");

describe("normalizeProviderEntry / normalizeProviders（新旧形状兼容）", () => {
  test("旧形状：字符串 id → 完整默认元信息", () => {
    expect(normalizeProviderEntry("agnes")).toEqual({ id: "agnes", label: "agnes", group: "", enabled: true, builtin: false });
  });

  test("新形状：对象字段映射", () => {
    expect(normalizeProviderEntry({ id: "p1", label: "P1", provider_group: "g1", enabled: false, builtin: true }))
      .toEqual({ id: "p1", label: "P1", group: "g1", enabled: false, builtin: true });
  });

  test("label 回退：无 label 时用 provider_display_name，再回退 id", () => {
    expect(normalizeProviderEntry({ id: "x", provider_display_name: "X 名" }).label).toBe("X 名");
    expect(normalizeProviderEntry({ id: "y" }).label).toBe("y");
  });

  test("normalizeProviders：合并 keys 行里缺失的 provider，并按 label 排序", () => {
    const out = normalizeProviders([{ id: "b", label: "Beta" }, { id: "a", label: "Alpha" }], [{ provider: "c" }]);
    expect(out.map((p) => p.id)).toEqual(["a", "b", "c"]);
  });
});

describe("normalizeGroups", () => {
  test("字符串与对象混用", () => {
    expect(normalizeGroups(["g1", { id: "g2", name: "备用" }])).toEqual([
      { id: "g1", name: "g1" },
      { id: "g2", name: "备用" },
    ]);
  });

  test("缺省 / 非法值 → 空数组", () => {
    expect(normalizeGroups(undefined)).toEqual([]);
    expect(normalizeGroups([{ name: "" }])).toEqual([]);
  });
});

describe("providerOptionLabel（别名优先）", () => {
  test("label != id 显示别名；label == id 只显示 id", () => {
    expect(providerOptionLabel({ id: "agnes", label: "Agnes" })).toBe("Agnes");
    expect(providerOptionLabel({ id: "agnes", label: "agnes" })).toBe("agnes");
    expect(providerOptionLabel({ id: "agnes" })).toBe("agnes");
  });
});

describe("groupProviderOptions（optgroup 结构 / 顺序 / 未分组末尾）", () => {
  const groups = [{ id: "g2", name: "备用" }, { id: "g1", name: "主力" }];
  const providers = [
    { id: "a", label: "A", group: "g1" },
    { id: "b", label: "B", group: "g2" },
    { id: "c", label: "C" },
  ];

  test("groups 原序 + 未分组（id='')末尾", () => {
    const out = groupProviderOptions(groups, providers);
    expect(out.map((g) => g.name)).toEqual(["备用", "主力", "未分组"]);
    expect(out.map((g) => g.id)).toEqual(["g2", "g1", ""]);
  });

  test("组内只放归属该组的提供者", () => {
    const out = groupProviderOptions(groups, providers);
    expect(out[0].providers.map((p) => p.id)).toEqual(["b"]);
    expect(out[1].providers.map((p) => p.id)).toEqual(["a"]);
    expect(out[2].providers.map((p) => p.id)).toEqual(["c"]);
  });

  test("未知分组 id 归入未分组；空组不进下拉", () => {
    const out = groupProviderOptions([{ id: "g1", name: "主力" }, { id: "g9", name: "空组" }], [
      { id: "a", label: "A", group: "g1" },
      { id: "x", label: "X", group: "ghost" },
    ]);
    expect(out.map((g) => g.id)).toEqual(["g1", ""]);
    expect(out[1].providers.map((p) => p.id)).toEqual(["x"]);
  });

  test("optgroup HTML：label + 别名文本 + selected", () => {
    const html = providerOptgroupsHtml(groups, providers, "b");
    expect(html).toContain('<optgroup label="备用">');
    expect(html).toContain('<option value="b" selected>B</option>');
    expect(html).toContain('<optgroup label="未分组">');
  });
});

describe("providerCards（提供者页卡片合并）", () => {
  test("keys 元信息补 group/enabled/builtin，模型数来自 providers_view", () => {
    const [card] = providerCards(
      { p: { base_url: "https://x/v1", provider_display_name: "P 名", models: { m1: {}, m2: {} } } },
      [{ id: "p", label: "P 名", provider_group: "g1", enabled: false, builtin: true }],
    );
    expect(card.id).toBe("p");
    expect(card.group).toBe("g1");
    expect(card.enabled).toBe(false);
    expect(card.builtin).toBe(true);
    expect(card.model_count).toBe(2);
    expect(card.raw.base_url).toBe("https://x/v1");
  });
});

describe("providerCfgForUpdate（update 整对象替换前剥离只读字段）", () => {
  test("去掉 models/health/overrides/builtin/id，保留 accounts/base_url/provider_group", () => {
    const cfg = providerCfgForUpdate({
      id: "p",
      base_url: "https://x/v1",
      accounts: [{ name: "主", key_path: "~/.secrets/k" }],
      provider_group: "g1",
      models: { m1: {} },
      health: ["ok"],
      overrides: ["ctx"],
      builtin: true,
      count: 3,
    });
    expect(cfg).toEqual({
      base_url: "https://x/v1",
      accounts: [{ name: "主", key_path: "~/.secrets/k" }],
      provider_group: "g1",
    });
  });
});

describe("keyBtnAttr 往返（kedit 复用同一编码）", () => {
  test("帐号名含 | 仍可还原", () => {
    expect(parseKeyBtnAttr(keyBtnAttr("p|1", "a|b"))).toEqual(["p|1", "a|b"]);
  });
});
