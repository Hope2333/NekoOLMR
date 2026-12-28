/* 回归：命令面板 run() 只能执行一次动作（审计 round13 P1-2）。
 * 旧实现同时调用 opts.onRun(c) 与 c.action()，而 core.js 的 onRun 本身又调 c.action →
 * 每个命令执行两遍（主题跳两档、刷新发两次请求）。
 * 本测对源码做契约断言（DOM 面板需浏览器环境，纯字符串断言足够锁定此回归）。 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const HERE = dirname(fileURLToPath(import.meta.url));
const SRC = readFileSync(join(HERE, "../../webui/ui/command-palette.js"), "utf8");

describe("command-palette 单次执行契约", () => {
  test("不再出现 onRun 与 action 双调用", () => {
    expect(SRC).not.toMatch(/opts\.onRun\s*&&\s*opts\.onRun\(c\)\s*;\s*c\.action\s*&&\s*c\.action\(\)/);
    expect(SRC).not.toContain("opts.onRun && opts.onRun(c);");
  });
  test("两处 run() 都是 onRun 优先、否则 action 的互斥分支", () => {
    const hits = SRC.match(/if \(opts\.onRun\) opts\.onRun\(c\);\s*\n\s*else if \(c\.action\) c\.action\(\);/g) || [];
    expect(hits.length).toBe(2);
  });
  test("core.js 的 onRun 是否调用 c.action 与面板互斥约定一致（每命令一次）", () => {
    const core = readFileSync(join(HERE, "../../webui/ui/core.js"), "utf8");
    // core 两处 onRun 均传调 c.action?.()；面板走 onRun 分支后不再重复调用 c.action
    expect(core).toMatch(/onRun: \(c\) => c\.action\?\.\(\)/);
  });
});
