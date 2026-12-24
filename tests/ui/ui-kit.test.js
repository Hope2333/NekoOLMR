/* UI 共享原语单测（ui.js）：segHTML / overlayDismissed / fmtBytesDec / fmtBytesBin / fmtAge / fmtUptime
 * + 静态守卫：页面不得再出现重复实现 / 手写空态行（investigate 带标签例外除外）。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import {
  fmtAge,
  fmtBytesBin,
  fmtBytesDec,
  fmtUptime,
  overlayDismissed,
  segHTML,
} from "../../webui/ui.js";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

describe("segHTML", () => {
  test("默认结构：seg + seg-hl + group + aria-label", () => {
    const html = segHTML({ options: [{ val: "a", label: "A" }] });
    expect(html).toContain('<div class="seg" role="group" aria-label="">');
    expect(html).toContain('<span class="seg-hl" aria-hidden="true"></span>');
    expect(html).toContain('<button type="button" data-val="a" aria-selected="false">A</button>');
  });
  test("value 匹配 → is-on + aria-selected=true（字符串比较）", () => {
    const html = segHTML({ options: [{ val: 7, label: "七" }], value: "7" });
    expect(html).toContain('data-val="7" class="is-on" aria-selected="true">七</button>');
  });
  test("cls / id / ariaLabel / role=tablist", () => {
    const html = segHTML({ id: "s1", cls: "is-sm", ariaLabel: "视图", role: "tablist", options: [] });
    expect(html).toContain('class="seg is-sm"');
    expect(html).toContain('id="s1"');
    expect(html).toContain('role="tablist"');
    expect(html).toContain('aria-label="视图"');
  });
  test("全量转义（val/label/id/ariaLabel）", () => {
    const html = segHTML({
      id: 'a"b',
      ariaLabel: "<x>",
      options: [{ val: '"><b>', label: "<&>" }],
    });
    expect(html).not.toContain("<b>");
    expect(html).not.toContain('id="a"b"');
    expect(html).toContain('id="a&quot;b"');
    expect(html).toContain("&lt;&amp;&gt;");
    expect(html).toContain("&quot;&gt;&lt;b&gt;");
  });
  test("未知 role 回退 group", () => {
    expect(segHTML({ role: "foo" })).toContain('role="group"');
  });
});

describe("overlayDismissed", () => {
  const el = {};
  test("backdrop（target === el）→ true", () => {
    expect(overlayDismissed(el, el, "[data-x-close]")).toBe(true);
  });
  test("关闭键（closest 命中）→ true", () => {
    const target = { closest: (sel) => (sel === "[data-x-close]" ? {} : null) };
    expect(overlayDismissed(target, el, "[data-x-close]")).toBe(true);
  });
  test("无关点击 → false", () => {
    const target = { closest: () => null };
    expect(overlayDismissed(target, el, "[data-x-close]")).toBe(false);
  });
  test("closeSel 为空 → 只认 backdrop", () => {
    const target = { closest: () => ({}) };
    expect(overlayDismissed(target, el, "")).toBe(false);
    expect(overlayDismissed(el, el, "")).toBe(true);
  });
  test("target 缺 closest 安全（无异常）", () => {
    expect(overlayDismissed({}, el, "[data-x-close]")).toBe(false);
    expect(overlayDismissed(null, el, "[data-x-close]")).toBe(false);
  });
});

describe("fmtBytesDec（十进制容量）", () => {
  test("零 / 负数 / 非法 → 0 B", () => {
    expect(fmtBytesDec(0)).toBe("0 B");
    expect(fmtBytesDec(-5)).toBe("0 B");
    expect(fmtBytesDec(null)).toBe("0 B");
  });
  test("KB / GB / TB", () => {
    expect(fmtBytesDec(906914)).toBe("906.9 KB");
    expect(fmtBytesDec(761219395584)).toBe("761.2 GB");
    expect(fmtBytesDec(1247970590720)).toBe("1.25 TB");
  });
});

describe("fmtBytesBin（二进制容量）", () => {
  test("B / KiB / MiB / GiB", () => {
    expect(fmtBytesBin(0)).toBe("0 B");
    expect(fmtBytesBin(500)).toBe("500 B");
    expect(fmtBytesBin(1024)).toBe("1.0 KiB");
    expect(fmtBytesBin(1048576)).toBe("1.0 MiB");
    expect(fmtBytesBin(1073741824)).toBe("1.00 GiB");
  });
});

describe("fmtAge（相对时间，floor + 可注入 now）", () => {
  test("空值 → —", () => {
    expect(fmtAge(null)).toBe("—");
    expect(fmtAge(0)).toBe("—");
  });
  test("分钟 / 小时 / 天边界", () => {
    const now = 1_800_000_000;
    expect(fmtAge(now - 30, now)).toBe("刚刚");
    expect(fmtAge(now - 60, now)).toBe("1 分钟前");
    expect(fmtAge(now - 3599, now)).toBe("59 分钟前");
    expect(fmtAge(now - 3600, now)).toBe("1 小时前");
    expect(fmtAge(now - 86399, now)).toBe("23 小时前");
    expect(fmtAge(now - 86400, now)).toBe("1 天前");
    expect(fmtAge(now - 3 * 86400, now)).toBe("3 天前");
  });
});

describe("fmtUptime", () => {
  test("秒 / 分 / 小时 / 天", () => {
    expect(fmtUptime(8)).toBe("8s");
    expect(fmtUptime(303)).toBe("5m 3s");
    expect(fmtUptime(7500)).toBe("2h 5m");
    expect(fmtUptime(273900)).toBe("3d 4h 5m");
    expect(fmtUptime(-1)).toBe("0s");
  });
});

describe("静态守卫：重复实现已迁除", () => {
  const providersSrc = read("webui/ui/pages/providers.js");
  const modelsSrc = read("webui/ui/pages/models.js");
  const storageSrc = read("webui/ui/pages/storage.js");
  const metricsSrc = read("webui/ui/pages/metrics.js");

  test("providers.js 不再手写 ev.target === ov", () => {
    expect(providersSrc).not.toContain("ev.target === ov");
    expect(providersSrc).toContain("overlayDismissed");
  });
  test("models.js 走 wireOverlayDismiss，不再逐按钮绑定", () => {
    expect(modelsSrc).toContain("wireOverlayDismiss");
    expect(modelsSrc).not.toContain('$$("[data-model-close]")');
  });
  test("storage.js / metrics.js 无本地 fmtBytes/fmtAge 实现", () => {
    for (const src of [storageSrc, metricsSrc]) {
      expect(src).not.toMatch(/function fmtBytes\(/);
      expect(src).not.toMatch(/function fmtAge\(/);
    }
  });
  test("pages/*.js 手写 <td class=\"empty\"> 仅剩 investigate 带标签例外", () => {
    const pages = ["analysis", "metrics", "net", "providers", "investigate", "wsprobe", "overview", "blueprints", "storage"];
    const offenders = [];
    for (const name of pages) {
      const src = read(`webui/ui/pages/${name}.js`);
      for (const line of src.split("\n")) {
        if (/<td[^>]*class="empty"/.test(line)) offenders.push(`${name}: ${line.trim()}`);
      }
    }
    expect(offenders.length).toBe(1);
    expect(offenders[0]).toContain("investigate:");
    expect(offenders[0]).toContain("<td>${label}</td>");
  });
});
