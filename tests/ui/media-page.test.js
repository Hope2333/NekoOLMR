import { expect, test, mock } from "bun:test";

/* media.js imports only from core.js; mock it so the import chain never touches
   window/document under Node (same technique as providers-page.test.js).
   Use the SAME superset as providers-page.test.js so the global mock.module
   registry stays compatible with every other tests/ui file. */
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
  esc: (s) => String(s ?? ""),
  fmtCtx: (n) => String(n),
  jsonFetch: async () => ({}),
  openOverlay: () => {},
  pill: (text, cls = "") => `<span class="pill ${cls}">${text}</span>`,
  refreshOverview: async () => {},
  state: {},
  toast: () => {},
}));

const { mediaRows, providerLabelFor } = await import("../../webui/ui/pages/media.js");

test("mediaRows merges image + video models and sorts by kind then id", () => {
  const reg = {
    image_models: {
      "zeta-image": { kind: "image", provider: "agnes", upstream_model: "agnes-image-2.5-flash" },
      "alpha-image": { kind: "image", provider: "google-aistudio", upstream_model: "gemini-2.5-flash-image" },
      "mid-image": { kind: "image", provider: "sensenova", upstream_model: "sensenova-u1.6-lite" },
    },
    video_models: {
      "v-beta": { kind: "video", provider: "agnes", upstream_model: "agnes-video-2" },
      "v-alpha": { kind: "video", provider: "agnes", upstream_model: "agnes-video-1" },
    },
  };
  const rows = mediaRows(reg);
  expect(rows.length).toBe(5);
  // image group first, id-sorted, then video group
  expect(rows.map((r) => r.id)).toEqual([
    "alpha-image", "mid-image", "zeta-image", "v-alpha", "v-beta",
  ]);
  expect(rows[0].kindLabel).toBe("图像");
  expect(rows[0].kind).toBe("image");
  expect(rows[3].kindLabel).toBe("视频");
  expect(rows[3].kind).toBe("video");
  expect(rows[0].upstream_model).toBe("gemini-2.5-flash-image");
});

test("mediaRows accepts array sections too", () => {
  const reg = {
    image_models: [{ id: "a", kind: "image" }],
    video_models: [{ id: "b", kind: "video" }],
  };
  expect(mediaRows(reg).map((r) => r.id)).toEqual(["a", "b"]);
});

test("mediaRows returns [] for empty / missing registry", () => {
  expect(mediaRows(undefined)).toEqual([]);
  expect(mediaRows(null)).toEqual([]);
  expect(mediaRows({})).toEqual([]);
  expect(mediaRows({ image_models: null, video_models: null })).toEqual([]);
});

test("providerLabelFor resolves by provider_id then by label then raw", () => {
  const providers = {
    providers: {
      "apihub-agnes-ai-com": { provider_display_name: "Agnes", display_name: "Agnes AI" },
      "token-sensenova-cn": { display_name: "SenseNova" },
    },
  };
  expect(providerLabelFor({ provider_id: "apihub-agnes-ai-com" }, providers)).toBe("Agnes");
  expect(providerLabelFor({ provider_id: "token-sensenova-cn" }, providers)).toBe("SenseNova");
  // label match ("agnes" == provider_display_name lowercased)
  expect(providerLabelFor({ provider: "agnes" }, providers)).toBe("Agnes");
  // unknown provider_id falls back to provider label
  expect(providerLabelFor({ provider: "unknown-x", provider_id: "no-such" }, providers)).toBe("unknown-x");
  // nothing → empty
  expect(providerLabelFor({}, {})).toBe("");
});
