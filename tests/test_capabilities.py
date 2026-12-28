"""gateway/capabilities.py 探测与降级语义单元测试（P0.3 T2）。

覆盖：
1. 二进制缺失 → available False / reason missing_binary，probe_all 仍返回全部键
2. which 命中但执行抛 FileNotFoundError / TimeoutExpired → run_cmd None、reason 相应
3. darwin 下 fs_mounts → not_supported_platform
4. 所有 subprocess.run 抛异常时 probe_all 不抛且每个能力 available False
5. probe_all 快照通过 contracts/capabilities/capabilities.schema.json 校验
6. TTL 缓存（两次 probe_all 只调一次底层探测）
"""
import importlib
import json
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
capabilities = importlib.import_module("gateway.capabilities")

EXPECTED_IDS = (
    "gpu",
    "fs_mounts",
    "compsize",
    "zfs",
    "ffmpeg",
    "ffprobe",
    "git",
    "chromium",
    "xz",
    "paddle_worker",
    "service_manager",
)
PROBE_KEYS = {"available", "reason", "tool_path", "version", "detail"}
REASONS = {
    "missing_binary",
    "not_supported_platform",
    "timeout",
    "nonzero_exit",
    "parse_error",
    "probe_failed",
}


@pytest.fixture(autouse=True)
def _clean_cache():
    capabilities.clear_cache()
    yield
    capabilities.clear_cache()


def _all_unavailable(snap):
    assert set(snap["capabilities"]) == set(EXPECTED_IDS)
    for name, probe in snap["capabilities"].items():
        assert set(probe) == PROBE_KEYS, name
        assert probe["available"] is False, name
        assert probe["reason"] in REASONS, name
        assert probe["reason"] != "missing_binary" or probe["tool_path"] is None


# ---------------------------------------------------------------- 1. 缺失

def test_capabilities_constant_matches_contract():
    assert tuple(capabilities.CAPABILITIES) == EXPECTED_IDS
    schema = json.loads(
        (ROOT / "contracts" / "capabilities" / "capabilities.schema.json").read_text(
            encoding="utf-8"
        )
    )
    assert set(schema["properties"]["capabilities"]["required"]) == set(EXPECTED_IDS)


def test_missing_binary_marks_unavailable_and_probe_all_keeps_keys(monkeypatch):
    monkeypatch.setattr(capabilities, "_which", lambda b: None)
    monkeypatch.delenv("CHROME_BIN", raising=False)
    capabilities.clear_cache()

    for name in ("gpu", "compsize", "zfs", "ffmpeg", "ffprobe", "git", "xz",
                 "service_manager", "chromium"):
        p = capabilities.probe(name)
        assert p["available"] is False, name
        assert p["reason"] == "missing_binary", name
        assert p["tool_path"] is None, name

    snap = capabilities.probe_all()
    assert set(snap["capabilities"]) == set(EXPECTED_IDS)
    assert snap["schema_version"] == "1"
    for name in ("gpu", "ffmpeg", "git", "xz", "chromium", "service_manager"):
        assert snap["capabilities"][name]["reason"] == "missing_binary"


def test_probe_unknown_name_is_probe_failed():
    p = capabilities.probe("no_such_capability")
    assert p["available"] is False
    assert p["reason"] == "probe_failed"
    assert p["detail"] == {}


# ---------------------------------------------------------------- 2. 执行失败

def test_run_cmd_which_hit_but_exec_raises_filenotfound(monkeypatch):
    monkeypatch.setattr(capabilities, "_which", lambda b: "/usr/bin/ffmpeg")

    def boom(*a, **k):
        raise FileNotFoundError("ffmpeg vanished")

    monkeypatch.setattr(subprocess, "run", boom)
    capabilities.clear_cache()

    assert capabilities.run_cmd("ffmpeg", ["ffmpeg", "-version"], 5.0) is None
    assert capabilities.last_reason("ffmpeg") == "missing_binary"
    assert capabilities.probe("ffmpeg")["reason"] == "missing_binary"


def test_run_cmd_which_hit_but_exec_times_out(monkeypatch):
    monkeypatch.setattr(capabilities, "_which", lambda b: "/usr/bin/ffmpeg")

    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=5.0)

    monkeypatch.setattr(subprocess, "run", boom)
    capabilities.clear_cache()

    assert capabilities.run_cmd("ffmpeg", ["ffmpeg", "-version"], 5.0) is None
    assert capabilities.last_reason("ffmpeg") == "timeout"
    assert capabilities.probe("ffmpeg")["reason"] == "timeout"


def test_run_cmd_oserror_is_probe_failed(monkeypatch):
    monkeypatch.setattr(capabilities, "_which", lambda b: "/usr/bin/git")

    def boom(*a, **k):
        raise OSError("exec format error")

    monkeypatch.setattr(subprocess, "run", boom)
    capabilities.clear_cache()

    assert capabilities.run_cmd("git", ["git", "--version"], 3.0) is None
    assert capabilities.last_reason("git") == "probe_failed"


def test_run_cmd_nonzero_returns_proc_and_records_reason(monkeypatch):
    monkeypatch.setattr(capabilities, "_which", lambda b: "/usr/bin/git")

    def fake_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 128, "", "fatal")

    monkeypatch.setattr(subprocess, "run", fake_run)
    capabilities.clear_cache()

    proc = capabilities.run_cmd("git", ["git", "-C", ".", "rev-parse"], 3.0)
    assert proc is not None
    assert proc.returncode == 128
    assert capabilities.last_reason("git") == "nonzero_exit"


def test_run_cmd_unknown_name_returns_none():
    assert capabilities.run_cmd("bogus", ["true"], 1.0) is None
    assert capabilities.last_reason("bogus") == "probe_failed"


def test_run_cmd_missing_binary_returns_none(monkeypatch):
    monkeypatch.setattr(capabilities, "_which", lambda b: None)
    capabilities.clear_cache()
    assert capabilities.run_cmd("xz", ["xz", "--version"], 1.0) is None
    assert capabilities.last_reason("xz") == "missing_binary"


# ---------------------------------------------------------------- 3. 平台

def test_fs_mounts_darwin_not_supported_platform(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")

    def no_open(*a, **k):
        raise FileNotFoundError("/proc/mounts")

    monkeypatch.setattr("builtins.open", no_open)
    capabilities.clear_cache()

    p = capabilities.probe("fs_mounts")
    assert p["available"] is False
    assert p["reason"] == "not_supported_platform"
    assert capabilities.probe("compsize")["reason"] == "not_supported_platform"
    assert capabilities.probe_all()["platform"]["os"] == "darwin"


def test_win32_platform_matrix_reasons(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(capabilities, "_which", lambda b: None)
    monkeypatch.delenv("CHROME_BIN", raising=False)
    capabilities.clear_cache()

    snap = capabilities.probe_all()
    assert snap["platform"]["os"] == "win32"
    for name in ("fs_mounts", "compsize", "zfs", "paddle_worker"):
        assert snap["capabilities"][name]["available"] is False
        assert snap["capabilities"][name]["reason"] == "not_supported_platform"
    assert snap["capabilities"]["service_manager"]["detail"]["manager"] == "schtasks"


def test_import_module_with_sys_platform_win32_does_not_crash():
    # 先导入 stdlib shutil（其在 win32 平台下会 import _winapi），
    # 再把 sys.platform 改成 win32 后导入 capabilities，验证模块顶层无 POSIX-only 常量求值。
    code = (
        "import sys, shutil; sys.platform = 'win32'; "
        "from gateway import capabilities as c; "
        "print(c.probe_all()['platform']['os'])"
    )
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT)}
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=str(ROOT), env=env,
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "win32"


# ---------------------------------------------------------------- 4. 全失败不抛

def test_all_subprocess_raise_probe_all_never_throws_and_all_false(monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("no subprocess for you")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(capabilities, "_which", lambda b: None)
    monkeypatch.delenv("CHROME_BIN", raising=False)

    def no_open(*a, **k):
        raise FileNotFoundError("no file")

    monkeypatch.setattr("builtins.open", no_open)
    capabilities.clear_cache()

    snap = capabilities.probe_all()
    _all_unavailable(snap)


def test_subprocess_only_failure_probe_all_never_throws(monkeypatch):
    def boom(*a, **k):
        raise subprocess.SubprocessError("all subprocess.run fail")

    monkeypatch.setattr(subprocess, "run", boom)
    capabilities.clear_cache()

    snap = capabilities.probe_all()  # 不抛
    assert set(snap["capabilities"]) == set(EXPECTED_IDS)
    for name in ("gpu", "ffmpeg", "ffprobe", "git", "xz", "service_manager"):
        assert snap["capabilities"][name]["available"] is False, name
        assert snap["capabilities"][name]["reason"] in REASONS, name


# ---------------------------------------------------------------- 5. 契约校验

def test_probe_all_snapshot_passes_contract_schema():
    tools_dir = str(ROOT / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    export_contract = importlib.import_module("export_contract")

    schema = json.loads(
        (ROOT / "contracts" / "capabilities" / "capabilities.schema.json").read_text(
            encoding="utf-8"
        )
    )
    capabilities.clear_cache()
    snap = capabilities.probe_all()
    errs = export_contract.validate(schema, snap)
    assert errs == []
    assert set(snap["capabilities"]) == set(EXPECTED_IDS)
    assert snap["platform"]["os"] in ("linux", "darwin", "win32")


# ---------------------------------------------------------------- 6. TTL 缓存

def test_probe_all_uses_ttl_cache(monkeypatch):
    calls = {"n": 0}
    real_probe = capabilities._PROBES["git"]

    def counting_probe():
        calls["n"] += 1
        return real_probe()

    monkeypatch.setitem(capabilities._PROBES, "git", counting_probe)
    monkeypatch.setattr(capabilities, "_which", lambda b: None)
    capabilities.clear_cache()

    snap1 = capabilities.probe_all()
    snap2 = capabilities.probe_all()
    assert calls["n"] == 1
    assert snap1["capabilities"]["git"]["reason"] == "missing_binary"
    assert snap2["capabilities"]["git"]["reason"] == "missing_binary"

    # 让 git 缓存过期 → 第三次调用重新探测
    ts, val = capabilities._CACHE["git"]
    capabilities._CACHE["git"] = (ts - capabilities.TTL_SECONDS - 1.0, val)
    capabilities.probe_all()
    assert calls["n"] == 2


def test_clear_cache_resets_state(monkeypatch):
    monkeypatch.setattr(capabilities, "_which", lambda b: None)
    capabilities.clear_cache()
    capabilities.probe("git")
    assert "git" in capabilities._CACHE
    capabilities.clear_cache()
    assert capabilities._CACHE == {}
    assert capabilities._WHICH == {}
    assert capabilities._REASONS == {}


# ---------------------------------------------------------------- 其它能力语义

def test_chromium_env_chrome_bin(tmp_path, monkeypatch):
    exe = tmp_path / "chromium"
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("CHROME_BIN", str(exe))
    monkeypatch.setattr(capabilities, "_which", lambda b: None)
    capabilities.clear_cache()

    p = capabilities.probe("chromium")
    assert p["available"] is True
    assert p["reason"] is None
    assert p["tool_path"] == str(exe)
    assert p["detail"]["source"] == "env:CHROME_BIN"


def test_probe_all_probe_objects_follow_reason_invariant():
    capabilities.clear_cache()
    snap = capabilities.probe_all()
    for name, probe in snap["capabilities"].items():
        assert set(probe) == PROBE_KEYS, name
        if probe["available"]:
            assert probe["reason"] is None, name
        else:
            assert probe["reason"] in REASONS, name
