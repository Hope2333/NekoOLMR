"""图像/视频专用模型走 chat 时应返回明确 400（不落到上游 model_missing）。"""
import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as gw  # noqa: E402

CLIENT = TestClient(gw.app)  # 不 with：不触 lifespan


def _has_image_model() -> str:
    return next(iter(gw.IMAGE_MODELS))


def test_openai_chat_rejects_image_model():
    name = _has_image_model()
    r = CLIENT.post("/v1/chat/completions", json={"model": name, "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 400
    err = r.json()["error"]
    assert err["type"] == "invalid_request_error"
    assert "图像模型" in err["message"] and "/v1/images" in err["message"]


def test_anthropic_rejects_image_model():
    name = _has_image_model()
    r = CLIENT.post("/v1/messages", json={"model": name, "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 400
    assert r.json()["error"]["type"] == "invalid_request_error"


def test_responses_rejects_image_model():
    name = _has_image_model()
    r = CLIENT.post("/v1/responses", json={"model": name, "input": "hi"})
    assert r.status_code == 400


def test_gemini_rejects_image_model():
    name = _has_image_model()
    r = CLIENT.post(f"/v1beta/models/{name}:generateContent", json={"contents": [{"parts": [{"text": "hi"}]}]})
    assert r.status_code == 400
    assert r.json()["error"]["status"] == "INVALID_ARGUMENT"


def test_unknown_model_still_goes_upstream():
    # 回归：非图像模型不被误拦（未知模型交由上游判定）
    assert gw._media_only_kind("definitely-not-a-model") is None
