/* 交互模式（专家/新手）单测（bun test tests/ui）—— 纯逻辑，无 DOM。
 *
 * 覆盖：
 *   1. NOVICE_PAGES 恰好 5 页且语义正确；
 *   2. isNovicePage 判定（metrics/sessions/net 等对新手隐藏）；
 *   3. audienceGate 安全默认：新手落在隐藏页回总览，可达页原地停留，专家模式零变化；
 *   4. normalizeAudience 把任何非 novice 取值归一到 expert（安全默认）。
 */
import { describe, expect, test } from "bun:test";
import {
  AUDIENCE_KEY, audienceGate, isNovicePage, normalizeAudience, NOVICE_PAGES,
} from "../../webui/ui/audience.js";

describe("NOVICE_PAGES", () => {
  test("恰好 5 页", () => {
    expect(NOVICE_PAGES.length).toBe(5);
  });
  test("含总览/模型/提供者/钥匙/设置（设置页=blueprints）", () => {
    for (const p of ["overview", "models", "providers", "keys", "blueprints"]) {
      expect(NOVICE_PAGES).toContain(p);
    }
  });
});

describe("isNovicePage", () => {
  test("5 个可达页为 true", () => {
    for (const p of NOVICE_PAGES) expect(isNovicePage(p)).toBe(true);
  });
  test("设置页 blueprints 对新手可达（TITLES.blueprints=设置）", () => {
    expect(isNovicePage("blueprints")).toBe(true);
  });
  test("隐藏页为 false（指标/会话/分析/网络/团组/调查）", () => {
    for (const p of ["metrics", "sessions", "analysis", "net", "teams", "investigate"]) {
      expect(isNovicePage(p)).toBe(false);
    }
  });
  test("非法页名为 false", () => {
    expect(isNovicePage("nonexistent")).toBe(false);
    expect(isNovicePage(undefined)).toBe(false);
  });
});

describe("audienceGate 安全默认", () => {
  test("新手落在隐藏页 → 回总览", () => {
    expect(audienceGate("novice", "metrics")).toBe("overview");
    expect(audienceGate("novice", "sessions")).toBe("overview");
    expect(audienceGate("novice", "net")).toBe("overview");
  });
  test("新手落在可达页 → 原地停留", () => {
    for (const p of NOVICE_PAGES) expect(audienceGate("novice", p)).toBe(p);
  });
  test("专家模式任何页都零变化", () => {
    for (const p of ["overview", "metrics", "sessions", "net", "investigate"]) {
      expect(audienceGate("expert", p)).toBe(p);
    }
  });
});

describe("normalizeAudience", () => {
  test("仅 novice 视为新手", () => {
    expect(normalizeAudience("novice")).toBe("novice");
  });
  test("任何非 novice 取值归一到 expert（含空/undefined/篡改值）", () => {
    expect(normalizeAudience("expert")).toBe("expert");
    expect(normalizeAudience("")).toBe("expert");
    expect(normalizeAudience(undefined)).toBe("expert");
    expect(normalizeAudience("hacker")).toBe("expert");
  });
});

describe("持久化键", () => {
  test("AUDIENCE_KEY 与既有 localStorage 键一致", () => {
    expect(AUDIENCE_KEY).toBe("olmr.audience");
  });
});
