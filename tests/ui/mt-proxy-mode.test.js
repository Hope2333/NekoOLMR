/* T7 提供者绕行（proxy_mode 四态）静态 + 纯函数校验。
 * webui/ui/proxy-mode.js 无 DOM/无 import，可直接 import；
 * net.js / providers.js 顶层依赖 core.js（触 DOM），故对源码做静态断言。
 * 校验点：四态标签 / 默认 inherit / always 缺 proxy 提示 / proxy 脱敏 / provider 级生效模式 /
 *         网络页与提供者编辑器同源保存（/api/ui/providers op=update）。
 */
import { describe, expect, test } from "bun:test";
import fs from "node:fs";
import path from "node:path";
import {
  DEFAULT_PROXY_MODE,
  PROXY_MODES,
  PROXY_MODE_LABELS,
  effectiveProxyMode,
  maskProxyValue,
  normalizeProxyMode,
  providerProxyModeCfg,
  proxyModeHint,
  proxyModeRows,
} from "../../webui/ui/proxy-mode.js";

const root = path.resolve(import.meta.dir, "../..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");
const netJs = read("webui/ui/pages/net.js");
const providersJs = read("webui/ui/pages/providers.js");
const indexHtml = read("webui/index.html");
const appCss = read("webui/app.css");

describe("四态纯逻辑", () => {
  test("四态与中文标签齐全，顺序与后端 D3 一致", () => {
    expect(PROXY_MODES).toEqual(["inherit", "direct", "always", "on_error"]);
    for (const m of PROXY_MODES) expect(PROXY_MODE_LABELS[m]).toBeTruthy();
    expect(PROXY_MODE_LABELS.direct).toBe("直连");
    expect(PROXY_MODE_LABELS.on_error).toBe("失败再代理");
  });

  test("默认 inherit；非法值回落默认", () => {
    expect(DEFAULT_PROXY_MODE).toBe("inherit");
    expect(normalizeProxyMode(undefined)).toBe("inherit");
    expect(normalizeProxyMode("bogus")).toBe("inherit");
    expect(normalizeProxyMode("always")).toBe("always");
  });

  test("always 缺 proxy 给出可执行提示，有 proxy 则回落到四态说明", () => {
    const warn = proxyModeHint("always", "");
    expect(warn).toContain("需要已配置 proxy");
    expect(proxyModeHint("always", "http://127.0.0.1:7890")).not.toContain("需要已配置 proxy");
    expect(proxyModeHint("direct", "")).toContain("永不走代理");
  });
});

describe("proxy 脱敏", () => {
  test("user:pass@host → user:***@host", () => {
    expect(maskProxyValue("user:pass@host")).toBe("user:***@host");
  });

  test("带协议与端口保留协议/主机/端口，仅打码密码", () => {
    expect(maskProxyValue("http://user:pw@127.0.0.1:7890")).toBe("http://user:***@127.0.0.1:7890");
    expect(maskProxyValue("socks5://u:p@h:1080")).toBe("socks5://u:***@h:1080");
  });

  test("无凭据 / 空值原样返回", () => {
    expect(maskProxyValue("http://127.0.0.1:7890")).toBe("http://127.0.0.1:7890");
    expect(maskProxyValue("")).toBe("");
    expect(maskProxyValue(null)).toBe("");
  });
});

describe("生效模式与保存 payload", () => {
  test("provider 显式模式优先；inherit 回落全局默认", () => {
    expect(effectiveProxyMode({ proxy_mode: "direct" }, "always")).toBe("direct");
    expect(effectiveProxyMode({ proxy_mode: "inherit" }, "always")).toBe("always");
    expect(effectiveProxyMode({}, "on_error")).toBe("on_error");
    expect(effectiveProxyMode({ proxy_mode: "bogus" }, "direct")).toBe("direct");
  });

  test("provider 基座整体回写但丢 models，proxy_mode 落基座", () => {
    const cfg = providerProxyModeCfg({ id: "p", base_url: "https://x/v1", models: { a: {} }, proxy: "http://h:1" }, "always");
    expect(cfg.models).toBeUndefined();
    expect(cfg.proxy_mode).toBe("always");
    expect(cfg.base_url).toBe("https://x/v1");
    expect(cfg.proxy).toBe("http://h:1");
    expect(providerProxyModeCfg({ id: "p" }, "bogus").proxy_mode).toBe("inherit");
  });

  test("列表行：提供者显示名 / 当前模式 / 作用域 / 脱敏 proxy / 模型数", () => {
    const rows = proxyModeRows({
      settings: { net_proxy_mode: "direct" },
      providers: {
        a: { provider_display_name: "Agnes", proxy: "http://u:p@h:7890", models: { m1: {}, m2: {} } },
        b: { display_name: "B", proxy_mode: "on_error", models: { m3: {} } },
      },
    });
    expect(rows.length).toBe(2);
    const a = rows.find((r) => r.pid === "a");
    expect(a.name).toBe("Agnes");
    expect(a.mode).toBe("direct");
    expect(a.scope).toBe("global");
    expect(a.proxy).toBe("http://u:***@h:7890");
    expect(a.models).toBe(2);
    const b = rows.find((r) => r.pid === "b");
    expect(b.mode).toBe("on_error");
    expect(b.scope).toBe("provider");
  });
});

describe("UI 接线（静态）", () => {
  test("网络页有绕行卡：全局 seg 四按钮 + 在线提供者表体", () => {
    expect(indexHtml).toContain('id="net-bypass"');
    expect(indexHtml).toContain('id="net-bypass-seg"');
    for (const m of PROXY_MODES) expect(indexHtml).toContain(`data-val="${m}"`);
    expect(indexHtml).toContain('id="net-bypass-body"');
  });

  test("网络页保存走 provider 基座 update + 全局默认 settings 键 net_proxy_mode", () => {
    expect(netJs).toContain('"/api/ui/providers"');
    expect(netJs).toContain('op: "update"');
    expect(netJs).toContain("net_proxy_mode");
    expect(netJs).toContain("providerProxyModeCfg");
    expect(netJs).toContain("proxyModeRows");
  });

  test("提供者编辑器有 proxy_mode 四态 select，且同源写入 provider", () => {
    expect(providersJs).toContain("proxy_mode");
    expect(providersJs).toContain("REG_SELECT_OPTS");
    expect(providersJs).toContain("data-kind=\"select\"");
    expect(providersJs).toContain('"/api/ui/providers"');
    expect(providersJs).toContain("providerProxyModeCfg");
    // proxy_mode 不得混入模型 cfg（模型 cfg 走 update-model 整体替换）
    expect(providersJs).toContain("delete out.proxy_mode");
  });

  test("样式复用卡片/seg 类，不新造主题变量", () => {
    expect(appCss).toContain(".net-bypass");
    expect(appCss).toContain(".net-bypass-global");
  });
});
