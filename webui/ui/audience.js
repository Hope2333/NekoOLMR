/* NekoOLMR WebUI · audience.js — 交互模式（专家/新手）纯逻辑，无 DOM。
 *
 * 新手模式收敛到 5 个可达页（总览 / 模型 / 提供者 / 钥匙 / 设置），
 * 其余页对新手隐藏；专家模式完全等于现状（零变化）。
 * providers / keys 在 UI 里是 page-models 的标签页（data-mtab），
 * 导航时仍走 #page-models，故二者都算新手可达。
 */

export const NOVICE_PAGES = ["overview", "models", "providers", "keys", "blueprints"];

export const AUDIENCE_KEY = "olmr.audience";

/** 归一 audience 取值：仅 "novice" 视为新手，其余一律 expert（安全默认）。 */
export function normalizeAudience(v) {
  return v === "novice" ? "novice" : "expert";
}

/** 该页是否对新手开放。 */
export function isNovicePage(name) {
  return NOVICE_PAGES.includes(name);
}

/** 给定 audience 与当前页，返回应停留的页（新手落在隐藏页则回总览）。 */
export function audienceGate(mode, page) {
  if (normalizeAudience(mode) !== "novice") return page;
  return isNovicePage(page) ? page : "overview";
}
