/* 主显示名（display_name）编辑/绑定静态契约单测。
 *
 * 覆盖：
 *   1. 抽屉 draft 初始化 display_name，保存时写入/清空 display_name；
 *   2. 本地/路由模型「显示名」入口（renameModelDisplay → askText → /api/ui/registry）；
 *   3. 搜索/排序按显示名；模型列表/用量/分析按显示名展示；
 *   4. core.js modelDisplayName 助手存在并导出。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const ROOT = join(import.meta.dir, "..", "..");
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

const core = read("webui/ui/core.js");
const models = read("webui/ui/pages/models.js");
const bind = read("webui/ui/bind.js");
const metrics = read("webui/ui/pages/metrics.js");
const analysis = read("webui/ui/pages/analysis.js");

describe("模型抽屉主显示名", () => {
  test("draft 初始化 display_name", () => {
    expect(models).toContain('display_name: ent.display_name || ""');
  });
  test("保存时写入/删除 display_name", () => {
    expect(models).toContain('const dn = String(d.display_name ?? "").trim();');
    expect(models).toContain("if (dn) cfg.display_name = dn;");
    expect(models).toContain("else delete cfg.display_name;");
  });
  test("主显示名 placeholder 用模型 ID（st.model）", () => {
    expect(models).toContain('textCtl("display_name", st.model)');
  });
  test("保存后刷新总览（/v1/models 显示名同源）", () => {
    expect(models).toMatch(/refreshProvidersData\(\), refreshOverview\(\)/);
  });
});

describe("本地/路由模型显示名入口", () => {
  test("renameModelDisplay 走 askText + POST /api/ui/registry update-model", () => {
    expect(models).toContain("async function renameModelDisplay(id)");
    expect(models).toContain('askText("主显示名"');
    expect(models).toContain('jsonFetch("/api/ui/registry"');
    expect(models).toContain('op: "update-model", name: id, cfg');
    expect(models).toContain("renameModelDisplay,"); // 导出
  });
  test("模型行渲染「显示名」按钮（非 provider 子条目）", () => {
    expect(models).toContain('data-act="rename"');
    expect(models).toContain("!meta && !model.plugin");
  });
  test("bind.js 处理 rename action", () => {
    expect(bind).toContain("renameModelDisplay");
    expect(bind).toContain('btn.dataset.act === "rename"');
  });
});

describe("显示名绑定到展示/搜索/排序", () => {
  test("core.js 导出 modelDisplayName", () => {
    expect(core).toContain("function modelDisplayName(id)");
    expect(core).toMatch(/export \{[^}]*modelDisplayName/);
  });
  test("模型搜索含 display_name / name", () => {
    expect(models).toContain("model.name, model.display_name");
    expect(models).toContain("regCfg.display_name");
  });
  test("默认排序按显示名", () => {
    expect(models).toContain('String(a.name || a.id).localeCompare(String(b.name || b.id))');
  });
  test("用量按模型表与分析页按模型维度使用显示名", () => {
    expect(metrics).toContain("modelDisplayName(r.key)");
    expect(analysis).toContain("modelDisplayName");
    expect(analysis).toContain('anaState.dim === "model" ? modelDisplayName(r.key) : String(r.key)');
  });
});
