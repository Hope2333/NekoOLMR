/* 扩展 pane（multi-tool 六模态）静态校验。
 * settings.js 依赖 DOM（core.js 顶层触 DOM），无法在 bun 里 import，
 * 故对源码做静态断言，与 keyboard.test.js 同风格。
 * 校验点：真实 settings API 键名 / 二选一与禁用逻辑 / 原图禁用 / 模板渲染函数 / 保存接线。
 */
import { describe, expect, test } from "bun:test";
import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dir, "../..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");
const settingsJs = read("webui/ui/pages/settings.js");
const indexHtml = read("webui/index.html");
const appCss = read("webui/app.css");

const IMG_KEYS = [
  "img_mode", "img_format", "img_container", "img_encoder", "img_size_mode",
  "img_bitrate_kbps", "img_ratio_pct", "img_original_max_mib",
];
const VIDEO_KEYS = [
  "vid_frame_mode", "vid_fps", "vid_frames", "vid_container", "vid_encoder",
  "vid_size_mode", "vid_bitrate_kbps", "vid_ratio_pct", "vid_source_max_mib",
  "vid_process_timeout_s",
];
const GEN_KEYS = [
  "gen_img_size", "gen_img_n", "gen_img_model", "gen_edit_model",
  "gen_vid_duration", "gen_vid_fps", "gen_vid_resolution",
];

describe("扩展 pane 结构（index.html）", () => {
  test("ext pane 含 ext-tools-body 容器与 ext-save/ext-status", () => {
    expect(indexHtml).toContain('data-set="ext"');
    expect(indexHtml).toContain('id="ext-tools-body"');
    expect(indexHtml).toContain('id="ext-save"');
    expect(indexHtml).toContain('id="ext-status"');
  });
});

describe("键名与 settings API 一致（不自造 key）", () => {
  test("图像理解全部真键被渲染", () => {
    for (const k of IMG_KEYS) expect(settingsJs).toContain(`"${k}"`);
  });
  test("视频理解全部真键被渲染", () => {
    for (const k of VIDEO_KEYS) expect(settingsJs).toContain(`"${k}"`);
  });
  test("生成类全部真键被渲染", () => {
    for (const k of GEN_KEYS) expect(settingsJs).toContain(`"${k}"`);
  });
  test("未凭空造 图生视频 / video-gen 设置键", () => {
    expect(settingsJs).not.toMatch(/gen_vid_model|gen_img2vid|vid_gen_model/);
  });
});

describe("二选一与禁用逻辑", () => {
  test("extImgDisables：原图禁用全部体积控制", () => {
    expect(settingsJs).toContain("function extImgDisables");
    expect(settingsJs).toContain('const original = mode === "original"');
    expect(settingsJs).toContain("bitrate: original || sizeMode");
    expect(settingsJs).toContain("ratio: original || sizeMode");
  });
  test("extVideoDisables：fps|frames 未选中禁用", () => {
    expect(settingsJs).toContain("function extVideoDisables");
    expect(settingsJs).toContain('fps: frameMode !== "fps"');
    expect(settingsJs).toContain('frames: frameMode !== "frames"');
  });
  test("syncExtControls 施加 disabled 与 is-locked", () => {
    expect(settingsJs).toContain("function syncExtControls");
    expect(settingsJs).toContain("el.disabled = on");
    expect(settingsJs).toContain('classList.toggle("is-locked", on)');
    expect(settingsJs).toContain('lockSeg("img_size_mode", img.sizeMode)');
  });
});

describe("模板渲染与保存接线", () => {
  test("渲染函数与卡片/段控/滑条模板存在", () => {
    for (const fn of ["renderExtPane", "mtCard", "mtSegRow", "mtRangeRow", "mtSelectRow", "mtNumRow"]) {
      expect(settingsJs).toContain(`function ${fn}`);
    }
  });
  test("模型 select 选项取自 registry.image_models", () => {
    expect(settingsJs).toContain("Object.keys(registry.image_models)");
    expect(settingsJs).toContain("/api/ui/registry");
  });
  test("ext 保存走同一 settings 端点并作用域隔离", () => {
    expect(settingsJs).toContain('saveSettings($("#ext-status"), $("#ext-tools-body"))');
    expect(settingsJs).toContain('saveSettings($("#set-status"), $("#set-form"))');
    expect(settingsJs).toContain('jsonFetch("/api/ui/settings"');
  });
});

describe("样式与降级提示", () => {
  test("app.css 定义 .ext-range 系列", () => {
    expect(appCss).toContain(".ext-range {");
    expect(appCss).toContain('.ext-range input[type="range"]');
    expect(appCss).toContain(".ext-range.is-locked");
  });
  test("无 ffmpeg 降级中文提示存在", () => {
    expect(settingsJs).toContain("无 ffmpeg");
    expect(settingsJs).toContain("降级为抽帧 JPEG");
  });
});
