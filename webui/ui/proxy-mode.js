/* 提供者绕行（proxy_mode）——纯函数：无状态、不发请求、不碰 DOM。
 * 与 gateway/proxy_mode.py 四态同口径（D3）：inherit / direct / always / on_error。
 * 网络页「提供者绕行」卡与提供者编辑器共用本模块（P8：同一保存端点）。
 */

export const PROXY_MODES = ["inherit", "direct", "always", "on_error"];
export const DEFAULT_PROXY_MODE = "inherit";

export const PROXY_MODE_LABELS = {
  inherit: "沿用代理",
  direct: "直连",
  always: "始终代理",
  on_error: "失败再代理",
};

export const PROXY_MODE_NOTES = {
  inherit: "沿用全局默认与 proxy 设置",
  direct: "永不走代理（内网 / 同机服务）",
  always: "强制走代理，需已配置 proxy",
  on_error: "先直连，连接级失败时用代理重试一次",
};

export function isProxyMode(value) {
  return PROXY_MODES.includes(String(value ?? ""));
}

export function normalizeProxyMode(value, fallback = DEFAULT_PROXY_MODE) {
  return isProxyMode(value) ? String(value) : fallback;
}

export function proxyModeLabel(value) {
  return PROXY_MODE_LABELS[normalizeProxyMode(value)];
}

/** 模式提示语；always 缺 proxy 时给出告警（后端会 400）。 */
export function proxyModeHint(mode, proxy) {
  const v = normalizeProxyMode(mode);
  if (v === "always" && !String(proxy ?? "").trim()) {
    return "始终代理需要已配置 proxy（如 http://127.0.0.1:7890），否则保存会失败";
  }
  return PROXY_MODE_NOTES[v];
}

/** proxy 值脱敏：user:pass@host → user:***@host（保留协议与端口）。 */
export function maskProxyValue(value) {
  const s = String(value ?? "").trim();
  if (!s) return "";
  return s.replace(/(^|\/\/)([^/@\s:]+):([^@\s/]+)@/g, (_m, lead, user) => `${lead}${user}:***@`);
}

/** 提供者实际生效模式：provider.proxy_mode（非 inherit）优先，否则回落全局默认。 */
export function effectiveProxyMode(cfg, globalDefault) {
  const g = normalizeProxyMode(globalDefault);
  const own = cfg && cfg.proxy_mode;
  if (isProxyMode(own) && own !== DEFAULT_PROXY_MODE) return own;
  return g;
}

/** 保存 payload：provider 基座整体回写 + proxy_mode（丢 models，避免子条目被整体替换）。 */
export function providerProxyModeCfg(base, mode) {
  const { models: _models, ...rest } = base || {};
  return { ...rest, proxy_mode: normalizeProxyMode(mode) };
}

/** 网络页表格数据：只列在线提供者（providers 视图即在线后端）。 */
export function proxyModeRows(registry) {
  const reg = registry || {};
  const g = normalizeProxyMode((reg.settings || {}).net_proxy_mode);
  return Object.entries(reg.providers || {}).map(([pid, pv]) => {
    const mode = effectiveProxyMode(pv, g);
    return {
      pid,
      name: pv.provider_display_name || pv.display_name || pid,
      own: isProxyMode(pv.proxy_mode) ? String(pv.proxy_mode) : "",
      mode,
      scope: isProxyMode(pv.proxy_mode) ? "provider" : "global",
      proxy: maskProxyValue(pv.proxy),
      hasProxy: Boolean(String(pv.proxy ?? "").trim()),
      models: Object.keys(pv.models || {}).length,
      hint: proxyModeHint(mode, pv.proxy),
    };
  });
}
