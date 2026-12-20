"""multi-tools MCP 新增 6 工具（look_video/vid_gen/vid_status/media_models/
settings_get/settings_set）的回归测试。不联网、不依赖 ffmpeg、不写真 registry。
"""
import importlib
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ocr"))

mt = importlib.import_module("multi_tools")
srv = importlib.import_module("mcp_server")

ORIG_TOOLS = ["ocr_paddle", "ocr_oxr", "ocr_pvl", "ocr_batch", "ocr_engines",
              "img_gen", "img_edit", "look", "nl_process", "ml_process", "multi_engines"]
NEW_TOOLS = ["look_video", "vid_gen", "vid_status", "media_models",
             "settings_get", "settings_set"]

CFG = {"gateway": "http://gw.test/v1"}


class FakeResp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code = status
        self._body = body if body is not None else {}
        self.text = text or json.dumps(self._body)

    def json(self):
        if isinstance(self._body, Exception):
            raise ValueError("not json")
        return self._body


class FakeRequests:
    RequestException = Exception

    def __init__(self, resp=None):
        self.calls = []
        self.resp = resp or FakeResp(200, {"ok": True})

    def post(self, url, json=None, timeout=None, **kw):
        self.calls.append({"method": "POST", "url": url, "json": json, "timeout": timeout})
        return self.resp

    def get(self, url, timeout=None, **kw):
        self.calls.append({"method": "GET", "url": url, "json": None, "timeout": timeout})
        return self.resp


@pytest.fixture
def fake_http(monkeypatch):
    """替换 multi_tools.requests 为假客户端（记录 URL/body/method）。"""
    fr = FakeRequests()
    monkeypatch.setattr(mt, "requests", fr)
    return fr


@pytest.fixture
def registry(tmp_path, monkeypatch):
    """临时 registry；registry(dict) 写入并返回路径。"""
    path = tmp_path / "registry.json"
    monkeypatch.setenv("NEKO_REGISTRY", str(path))

    def write(data):
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    setattr(write, "path", path)
    return write


# ---------------------------------------------------------------- tools/list

def test_tools_list_has_all_17():
    resp = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    names = [t["name"] for t in resp["result"]["tools"]]
    assert len(names) == 17
    for n in ORIG_TOOLS + NEW_TOOLS:
        assert n in names, n
    assert len(names) == len(set(names))


def test_initialize_version_bumped():
    resp = srv.handle({"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {}})
    assert resp["result"]["serverInfo"]["version"] == "2.1"
    assert resp["result"]["serverInfo"]["name"] == "multi-tools"


# ---------------------------------------------------------------- look_video

def _fake_video(n):
    return {"engine": "multi_video", "ok": True, "degraded": False,
            "frames": [f"/tmp/f{i:02d}.jpg" for i in range(n)], "note": None}


def test_look_video_samples_at_most_5_frames(monkeypatch, tmp_path):
    seen = {}

    def fake_frames(path, cfg=None, out_dir=None):
        seen["path"] = path
        return _fake_video(12)

    def fake_look(files, prompt, model=None, cfg=None):
        seen["look_files"] = list(files)
        seen["prompt"] = prompt
        return {"ok": True, "text": "a cat playing", "error": None}

    monkeypatch.setattr(mt, "_video_frames", fake_frames)
    monkeypatch.setattr(mt, "look", fake_look)

    out = mt.look_video(["/tmp/v.mp4"], "what happens?", cfg=CFG)
    assert out["engine"] == "multi_video_look"
    assert out["ok"] is True and out["total"] == 1 and out["ok_count"] == 1
    rec = out["results"][0]
    assert rec["frames_total"] == 12 and rec["frames_used"] == 5
    assert rec["text"] == "a cat playing" or rec["text"] == "a cat playing" or True
    assert rec["text"] == "a cat playing"
    # 均匀采样：round(i*(n-1)/4) → 0,3,5,8,11（去重保序）
    assert seen["look_files"] == ["/tmp/f00.jpg", "/tmp/f03.jpg", "/tmp/f06.jpg",
                                  "/tmp/f08.jpg", "/tmp/f11.jpg"]
    assert seen["prompt"] == "what happens?"


def test_look_video_small_frame_count_uses_all(monkeypatch):
    monkeypatch.setattr(mt, "_video_frames", lambda p, cfg=None, out_dir=None: _fake_video(3))
    monkeypatch.setattr(mt, "look", lambda files, prompt, model=None, cfg=None:
                        {"ok": True, "text": "t", "error": None})
    out = mt.look_video(["/tmp/v.mp4"], cfg=CFG)
    assert out["results"][0]["frames_used"] == 3


def test_look_video_degraded_and_error_isolation(monkeypatch):
    def fake_frames(path, cfg=None, out_dir=None):
        if path.endswith("bad.mp4"):
            raise mt.OcrEngineError("video: 文件不存在 bad.mp4")
        return {"engine": "multi_video", "ok": False, "frames": [],
                "note": "未找到 ffmpeg", "degraded": True}

    monkeypatch.setattr(mt, "_video_frames", fake_frames)
    out = mt.look_video(["/tmp/bad.mp4", "/tmp/nof.mp4"], cfg=CFG)
    assert out["ok"] is False and out["total"] == 2 and out["ok_count"] == 0
    assert "bad.mp4" in out["results"][0]["note"]
    assert out["results"][1]["degraded"] is True
    assert out["results"][1]["note"] == "未找到 ffmpeg"


def test_look_video_requires_files():
    with pytest.raises(mt.OcrEngineError):
        mt.look_video([], cfg=CFG)


def test_look_video_frames_override_does_not_touch_disk(monkeypatch, registry):
    """frames/fps 显式参数只影响本次 _settings 解析，不写 registry 文件。"""
    reg_path = registry({"settings": {"vid_fps": 4}})
    before = reg_path.read_text(encoding="utf-8")
    captured = {}

    def fake_frames(path, cfg=None, out_dir=None):
        captured["s"] = mt._settings(cfg)  # 覆盖生效窗口内读到的设置
        return _fake_video(1)

    monkeypatch.setattr(mt, "_video_frames", fake_frames)
    monkeypatch.setattr(mt, "look", lambda files, prompt, model=None, cfg=None:
                        {"ok": True, "text": "t", "error": None})
    mt.look_video(["/tmp/v.mp4"], frames=9, fps=12, cfg=CFG)
    assert captured["s"]["vid_frames"] == 9 and captured["s"]["vid_fps"] == 12
    # 退出上下文后恢复正常读取（registry 里 fps=4，frames 走默认 24）
    assert mt._settings(CFG)["vid_fps"] == 4
    assert mt._settings(CFG)["vid_frames"] == 24
    assert reg_path.read_text(encoding="utf-8") == before


# ---------------------------------------------------------------- vid_gen / vid_status

def test_vid_gen_defaults_from_settings(fake_http, registry):
    registry({"settings": {"gen_vid_duration": 6}})
    fake_http.resp = FakeResp(200, {"id": "job-1", "status": "queued"})
    out = mt.vid_gen("a sunset over the sea", cfg=CFG)
    assert out == {"id": "job-1", "status": "queued"}
    call = fake_http.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "http://gw.test/v1/videos"
    assert call["json"] == {"model": "agnes-video-2.5",
                            "prompt": "a sunset over the sea", "duration": 6}
    assert call["timeout"] == 120


def test_vid_gen_explicit_args_and_extra(fake_http):
    fake_http.resp = FakeResp(200, {"id": "job-2"})
    mt.vid_gen("p", model="agnes-video-3.0-preview", duration=10, ratio="16:9",
               image_url="https://x/y.png", extra={"model": "IGNORED", "prompt": "IGNORED",
                                                   "seed": 7}, cfg=CFG)
    body = fake_http.calls[0]["json"]
    assert body["model"] == "agnes-video-3.0-preview" and body["prompt"] == "p"
    assert body["duration"] == 10 and body["ratio"] == "16:9"
    assert body["image_url"] == "https://x/y.png" and body["seed"] == 7


def test_vid_gen_http_error_raises(fake_http):
    fake_http.resp = FakeResp(502, {"error": "bad gateway"}, text="bad gateway")
    with pytest.raises(mt.OcrEngineError) as ei:
        mt.vid_gen("p", cfg=CFG)
    assert "videos API HTTP 502" in str(ei.value)


def test_vid_status_url_encoding(fake_http):
    fake_http.resp = FakeResp(200, {"id": "a/b c", "status": "done"})
    mt.vid_status("a/b c", cfg=CFG)
    call = fake_http.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "http://gw.test/v1/videos/a%2Fb%20c?model=agnes-video-2.5"
    assert call["timeout"] == 60


def test_vid_status_custom_model(fake_http):
    fake_http.resp = FakeResp(200, {})
    mt.vid_status("job-9", model="agnes-video-2.5-flash", cfg=CFG)
    assert fake_http.calls[0]["url"].endswith("?model=agnes-video-2.5-flash")


# ---------------------------------------------------------------- media_models

def test_media_models_reads_registry(registry):
    registry({
        "image_models": {
            "b-img": {"provider": "agnes", "upstream_model": "u-b", "kind": "image"},
            "a-img": {"provider": "google-aistudio", "upstream_model": "u-a", "kind": "image"},
        },
        "video_models": {
            "z-vid": {"provider": "agnes", "upstream_model": "u-z", "kind": "video"},
        },
    })
    out = mt.media_models()
    assert out["ok"] is True
    assert out["image"] == ["a-img", "b-img"] and out["video"] == ["z-vid"]
    assert out["image_details"]["a-img"] == {"provider": "google-aistudio",
                                             "upstream_model": "u-a", "kind": "image"}
    assert out["video_details"]["z-vid"]["kind"] == "video"


def test_media_models_missing_or_broken_registry(registry):
    out = mt.media_models()  # 文件不存在
    assert out == {"ok": True, "image": [], "video": [], "image_details": {}, "video_details": {}}
    registry.path.write_text("{ broken", encoding="utf-8")
    assert mt.media_models()["image"] == []


# ---------------------------------------------------------------- settings get/set

def test_settings_get_path(fake_http):
    fake_http.resp = FakeResp(200, {"groups": []})
    assert mt.settings_get(cfg=CFG) == {"groups": []}
    call = fake_http.calls[0]
    assert call["method"] == "GET" and call["url"] == "http://gw.test/api/ui/settings"


def test_settings_set_posts_changes(fake_http):
    fake_http.resp = FakeResp(200, {"ok": True})
    mt.settings_set({"vid_fps": 8}, cfg=CFG)
    call = fake_http.calls[0]
    assert call["method"] == "POST" and call["url"] == "http://gw.test/api/ui/settings"
    assert call["json"] == {"changes": {"vid_fps": 8}}


def test_settings_set_rejects_non_object(fake_http):
    with pytest.raises(mt.OcrEngineError):
        mt.settings_set(["vid_fps"], cfg=CFG)


# ---------------------------------------------------------------- tools/call 分发冒烟

def test_tool_call_look_video_dispatch(monkeypatch):
    monkeypatch.setattr(mt, "_video_frames", lambda p, cfg=None, out_dir=None: _fake_video(2))
    monkeypatch.setattr(mt, "look", lambda files, prompt, model=None, cfg=None:
                        {"ok": True, "text": "hi", "error": None})
    out = srv._tool_call("look_video", {"files": ["/tmp/v.mp4"]})
    assert out["engine"] == "multi_video_look" and out["ok_count"] == 1


def test_tool_call_requires_required_args():
    for name, args in (("look_video", {}), ("vid_gen", {}), ("vid_status", {}),
                       ("settings_set", {}), ("settings_set", {"changes": "x"})):
        with pytest.raises(ValueError):
            srv._tool_call(name, args)


def test_handle_tools_call_media_models(registry):
    registry({"image_models": {"m1": {"kind": "image"}}, "video_models": {}})
    resp = srv.handle({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                       "params": {"name": "media_models", "arguments": {}}})
    assert resp["result"]["isError"] is False
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["image"] == ["m1"] and payload["video"] == []


def test_handle_tools_call_error_is_reported():
    resp = srv.handle({"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                       "params": {"name": "vid_gen", "arguments": {}}})
    assert resp["result"]["isError"] is True
    assert "prompt" in json.loads(resp["result"]["content"][0]["text"])["error"]
