/* 审计 round13 P2-9：NekoRouter 打开再保存不得把用户 timeout_s 重置为 300。
 * 后端 stats_view 输出真实 timeout_s；前端渲染/提交用真实值；保存只 POST 明确变更字段。 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");
const nr = read("webui/ui/pages/nr.js");

function extract(src, re) {
  const m = src.match(re);
  if (!m) throw new Error(`未找到目标代码：${re}`);
  return m[0];
}

describe("P2-9 timeout_s 不重置", () => {
  test("refreshNr 把上游真实 timeout_s 传给表单（不再硬编码 300）", () => {
    const body = extract(nr, /async function refreshNr\(\)[\s\S]*?\n}\n/);
    expect(body).toContain("timeout_s: pluginCfg.upstream.timeout_s");
    expect(body).not.toContain("timeout_s: 300");
  });

  test("renderNrForm 渲染真实 timeout_s", () => {
    const fnSrc = extract(nr, /function renderNrForm\(conf\)[\s\S]*?\n}\n/);
    const host = { innerHTML: "" };
    const $ = (sel) => (sel === "#nr-form" ? host : null);
    const esc = (v) => String(v ?? "");
    const render = new Function("$", "esc", `${fnSrc}\nreturn renderNrForm;`)($, esc);
    render({ upstream_base: "https://x.test", proxy: "", api_key: "set", opencode_version: "1.18.30", timeout_s: 42 });
    expect(host.innerHTML).toContain('data-nrk="timeout_s"');
    expect(host.innerHTML).toContain('value="42"');
    expect(host.innerHTML).not.toContain('value="300"');
  });

  function setupSave(inputs) {
    const posts = [];
    const toasts = [];
    const document = { querySelectorAll: () => inputs };
    const jsonFetch = (url, opts) => {
      posts.push({ url, body: JSON.parse(opts.body) });
      return Promise.resolve({});
    };
    const toast = (msg) => toasts.push(msg);
    const fnSrc = extract(nr, /async function saveNrConfig\(\)[\s\S]*?\n}\n/);
    const save = new Function(
      "document", "jsonFetch", "toast", "refreshNr",
      `${fnSrc}\nreturn saveNrConfig;`,
    )(document, jsonFetch, toast, async () => {});
    return { save, posts, toasts };
  }

  test("未修改时保存不发 POST（不会把整包默认值写回）", async () => {
    const inputs = [
      { dataset: { nrk: "upstream_base" }, value: "https://x.test", defaultValue: "https://x.test" },
      { dataset: { nrk: "timeout_s" }, value: "42", defaultValue: "42" },
      { dataset: { nrk: "api_key" }, value: "", defaultValue: "" },
    ];
    const { save, posts, toasts } = setupSave(inputs);
    await save();
    expect(posts.length).toBe(0);
    expect(toasts).toContain("配置未变更");
  });

  test("只 POST 明确变更字段；timeout_s 转数字；空 api_key 不提交", async () => {
    const inputs = [
      { dataset: { nrk: "upstream_base" }, value: "https://x.test", defaultValue: "https://x.test" },
      { dataset: { nrk: "timeout_s" }, value: "90", defaultValue: "42" },
      { dataset: { nrk: "api_key" }, value: "", defaultValue: "" },
    ];
    const { save, posts, toasts } = setupSave(inputs);
    await save();
    expect(posts.length).toBe(1);
    expect(posts[0].url).toBe("/api/plugins/nekorouter/config");
    expect(posts[0].body).toEqual({ timeout_s: 90 });
    expect(toasts).toContain("配置已保存");
  });

  test("填写 api_key 时显式提交，其余未改字段不提交", async () => {
    const inputs = [
      { dataset: { nrk: "timeout_s" }, value: "42", defaultValue: "42" },
      { dataset: { nrk: "api_key" }, value: "sk-new", defaultValue: "" },
    ];
    const { save, posts } = setupSave(inputs);
    await save();
    expect(posts.length).toBe(1);
    expect(posts[0].body).toEqual({ api_key: "sk-new" });
  });
});
