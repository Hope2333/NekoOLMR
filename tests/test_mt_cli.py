"""ocr/mt_cli.py 单测：子命令 parse → 调对 multi_tools 函数、参数透传、JSON 输出、异常码。"""
import io
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ocr"))

import mt_cli  # noqa: E402
import multi_tools  # noqa: E402


def fake(monkeypatch, name, ret=None):
    """把 multi_tools.<name> 换成记录调用的假实现。"""
    calls = []

    def _fn(*args, **kwargs):
        calls.append((args, kwargs))
        return ret if ret is not None else {"ok": True, "fn": name}

    monkeypatch.setattr(multi_tools, name, _fn, raising=False)
    return calls


def run(capsys, argv):
    rc = mt_cli.main(argv)
    out = capsys.readouterr()
    return rc, out


def test_help_exits_zero(capsys):
    with pytest.raises(SystemExit) as ei:
        mt_cli.main(["--help"])
    assert ei.value.code == 0
    text = capsys.readouterr().out
    assert "look-video" in text and "settings-set" in text


def test_no_subcommand_returns_2(capsys):
    rc, out = run(capsys, [])
    assert rc == 2
    assert "usage" in out.err.lower()


def test_engines_calls_multi_engines(monkeypatch, capsys):
    calls = fake(monkeypatch, "multi_engines")
    rc, out = run(capsys, ["engines"])
    assert rc == 0 and len(calls) == 1
    assert json.loads(out.out)["fn"] == "multi_engines"


def test_look_passthrough(monkeypatch, capsys):
    calls = fake(monkeypatch, "look")
    rc, out = run(capsys, ["look", "a.png", "b.png", "--prompt", "描述", "--model", "m1",
                           "--backend", "gateway"])
    assert rc == 0
    args, kwargs = calls[0]
    assert args == (["a.png", "b.png"],)
    assert kwargs == {"prompt": "描述", "model": "m1", "backend": "gateway"}


def test_look_minimal_omits_defaults(monkeypatch, capsys):
    calls = fake(monkeypatch, "look")
    assert mt_cli.main(["look", "a.png"]) == 0
    args, kwargs = calls[0]
    assert args == (["a.png"],) and kwargs == {}


def test_look_video_passthrough(monkeypatch, capsys):
    calls = fake(monkeypatch, "look_video")
    rc, _ = run(capsys, ["look-video", "v.mp4", "--prompt", "p", "--frames", "8",
                         "--fps", "2.5", "--out-dir", "/tmp/f"])
    assert rc == 0
    args, kwargs = calls[0]
    assert args == (["v.mp4"],)
    assert kwargs == {"prompt": "p", "frames": 8, "fps": 2.5, "out_dir": "/tmp/f"}


def test_missing_new_fn_returns_1(monkeypatch, capsys):
    monkeypatch.delattr(multi_tools, "look_video", raising=False)
    rc, out = run(capsys, ["look-video", "v.mp4"])
    assert rc == 1 and "look_video" in out.err and "未实现" in out.err


def test_nl_passthrough(monkeypatch, capsys):
    calls = fake(monkeypatch, "nl_process")
    rc, _ = run(capsys, ["nl", "hi", "--instruction", "翻译", "--model", "m"])
    assert rc == 0
    args, kwargs = calls[0]
    assert args == ("hi",)
    assert kwargs == {"instruction": "翻译", "model": "m"}


def test_ml_parses_json_payload(monkeypatch, capsys):
    calls = fake(monkeypatch, "ml_process")
    rc, _ = run(capsys, ["ml", '{"a": 1}', "--task", "repair"])
    assert rc == 0
    args, kwargs = calls[0]
    assert args == ({"a": 1},) and kwargs == {"task": "repair"}


def test_ml_string_fallback(monkeypatch, capsys):
    calls = fake(monkeypatch, "ml_process")
    assert mt_cli.main(["ml", "not-json"]) == 0
    args, kwargs = calls[0]
    assert args == ("not-json",) and kwargs == {}


def test_media_models(monkeypatch, capsys):
    calls = fake(monkeypatch, "media_models")
    rc, out = run(capsys, ["media-models"])
    assert rc == 0 and len(calls) == 1 and json.loads(out.out)["ok"] is True


def test_img_gen_passthrough(monkeypatch, capsys):
    calls = fake(monkeypatch, "img_gen")
    rc, _ = run(capsys, ["img-gen", "猫", "--model", "im", "--n", "2", "--size", "512x512",
                         "--out-dir", "/tmp/o"])
    assert rc == 0
    args, kwargs = calls[0]
    assert args == ("猫",)
    assert kwargs == {"model": "im", "n": 2, "size": "512x512", "out_dir": "/tmp/o"}


def test_img_edit_passthrough(monkeypatch, capsys):
    calls = fake(monkeypatch, "img_edit")
    rc, _ = run(capsys, ["img-edit", "a.png", "b.png", "--prompt", "改", "--out", "/tmp/x.png"])
    assert rc == 0
    args, kwargs = calls[0]
    assert args == (["a.png", "b.png"], "改")
    assert kwargs == {"out_path": "/tmp/x.png"}


def test_img_edit_requires_prompt(capsys):
    with pytest.raises(SystemExit) as ei:
        mt_cli.main(["img-edit", "a.png"])
    assert ei.value.code == 2


def test_vid_gen_passthrough(monkeypatch, capsys):
    calls = fake(monkeypatch, "vid_gen")
    rc, _ = run(capsys, ["vid-gen", "日落", "--duration", "5", "--ratio", "16:9",
                         "--image-url", "http://x/i.png", "--extra", '{"seed": 7}'])
    assert rc == 0
    args, kwargs = calls[0]
    assert args == ("日落",)
    assert kwargs == {"duration": "5", "ratio": "16:9", "image_url": "http://x/i.png",
                      "extra": {"seed": 7}}


def test_vid_gen_bad_extra_returns_1(monkeypatch, capsys):
    fake(monkeypatch, "vid_gen")
    rc, out = run(capsys, ["vid-gen", "x", "--extra", "{bad"])
    assert rc == 1 and "--extra" in out.err


def test_vid_status(monkeypatch, capsys):
    calls = fake(monkeypatch, "vid_status")
    rc, _ = run(capsys, ["vid-status", "vid_123", "--model", "vm"])
    assert rc == 0
    args, kwargs = calls[0]
    assert args == ("vid_123",) and kwargs == {"model": "vm"}


def test_settings_get(monkeypatch, capsys):
    calls = fake(monkeypatch, "settings_get")
    rc, _ = run(capsys, ["settings-get"])
    assert rc == 0 and len(calls) == 1


def test_settings_set_coercion(monkeypatch, capsys):
    calls = fake(monkeypatch, "settings_set")
    rc, _ = run(capsys, ["settings-set", "a=1", "b=1.5", "c=true", "d=hello"])
    assert rc == 0
    args, kwargs = calls[0]
    assert args == ({"a": 1, "b": 1.5, "c": True, "d": "hello"},)
    assert kwargs == {}


def test_settings_set_missing_eq_returns_1(monkeypatch, capsys):
    fake(monkeypatch, "settings_set")
    rc, out = run(capsys, ["settings-set", "novalue"])
    assert rc == 1 and "KEY=VALUE" in out.err


def test_exception_returns_1(monkeypatch, capsys):
    def boom(*a, **k):
        raise RuntimeError("gateway 503")

    monkeypatch.setattr(multi_tools, "multi_engines", boom, raising=False)
    rc, out = run(capsys, ["engines"])
    assert rc == 1 and out.err.strip() == "error: gateway 503"
