"""preflight 模块测试：依赖探测 + mihomo 二进制存在性提示（全部确定性，不依赖机器实况）。

要点：**不靠「本机恰好没装 mihomo」来验证提示**——一律经显式路径参数、
``NEKOROUTER_MIHOMO_BIN`` 环境变量或 monkeypatch 构造场景，因此与真实安装状态无关。
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from net import constants, preflight
from net.preflight import (
    GET_MIHOMO_SCRIPT,
    LEGACY_MIHOMO_BIN_ENV,
    MIHOMO_BIN_ENV,
    RequirementCheck,
    check_mihomo,
    check_runtime_requirements,
    find_mihomo_binary,
    mihomo_candidate_paths,
    missing_mihomo_hint,
    missing_requirement_hint,
)


def run_preflight() -> list[str]:
    """非阻断启动预检的汇编逻辑（原 nekorouter.__main__.run_preflight）。

    net 层刻意保持轻量，``run_preflight`` 本身属于 CLI 入口（``__main__``）编排，
    不随 ``net/preflight`` 迁入；此处按原实现内联，使预检测试仍可自洽运行。
    """
    warnings: list[str] = []
    missing = [item for item in preflight.check_runtime_requirements() if not item.available]
    if missing:
        warnings.append(preflight.missing_requirement_hint(missing))
    hint = preflight.check_mihomo().hint
    if hint is not None:
        warnings.append(hint)
    return warnings


@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    """把 HOME 指向 tmp，并清掉显式覆盖变量，使查找落到临时目录。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv(MIHOMO_BIN_ENV, raising=False)
    monkeypatch.delenv(LEGACY_MIHOMO_BIN_ENV, raising=False)
    # 隔离真实 /usr/bin/mihomo：默认回落常量指向 tmp 中不存在的路径
    monkeypatch.setattr(constants, "MIHOMO_BIN", str(home / "no-such-default-mihomo"))
    return home


def _make_executable(path):
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(stat.S_IRWXU)
    return path


# --- 查找路径 -----------------------------------------------------------------


def test_default_candidates_cover_both_layouts(fake_home):
    paths = mihomo_candidate_paths()
    assert paths[0] == fake_home / "no-such-default-mihomo"  # 回落 constants.MIHOMO_BIN
    assert paths[1] == fake_home / ".local/share/nekorouter/bin/mihomo"
    assert paths[2] == fake_home / ".local/share/nekorouter/mihomo/mihomo"


def test_explicit_path_short_circuits_candidates(fake_home):
    assert mihomo_candidate_paths("/tmp/elsewhere/mihomo") == (Path("/tmp/elsewhere/mihomo"),)


def test_env_var_overrides_candidates(fake_home, monkeypatch):
    monkeypatch.setenv(MIHOMO_BIN_ENV, "/tmp/from-env/mihomo")
    assert mihomo_candidate_paths() == (Path("/tmp/from-env/mihomo"),)


# --- 缺失场景（确定性） -------------------------------------------------------


def test_missing_explicit_path_yields_hint(fake_home, tmp_path):
    absent = tmp_path / "definitely-not-here" / "mihomo"
    assert find_mihomo_binary(absent) is None

    result = check_mihomo(absent)
    assert result.found is False
    assert result.path is None
    assert result.executable is False
    assert result.hint is not None
    assert GET_MIHOMO_SCRIPT in result.hint
    assert str(absent) in result.hint


def test_missing_hint_lists_searched_paths(fake_home):
    hint = missing_mihomo_hint()
    for path in mihomo_candidate_paths():
        assert str(path) in hint
    assert GET_MIHOMO_SCRIPT in hint


# --- 命中场景（tmp 造文件，绝不依赖真机安装） ---------------------------------


def test_found_executable_binary_has_no_hint(fake_home, tmp_path):
    binary = _make_executable(tmp_path / "mihomo")
    result = check_mihomo(binary)
    assert result.found is True
    assert result.path == binary
    assert result.executable is True
    assert result.hint is None


def test_found_but_not_executable_reports_chmod(fake_home, tmp_path):
    binary = tmp_path / "mihomo"
    binary.write_text("data", encoding="utf-8")
    binary.chmod(stat.S_IRUSR | stat.S_IWUSR)

    result = check_mihomo(binary)
    assert result.found is True
    assert result.executable is False
    assert result.hint is not None
    assert "chmod 700" in result.hint


def test_env_override_locates_installed_binary(fake_home, tmp_path, monkeypatch):
    binary = _make_executable(tmp_path / "custom-mihomo")
    monkeypatch.setenv(MIHOMO_BIN_ENV, str(binary))

    result = check_mihomo()
    assert result.found is True
    assert result.path == binary
    assert result.hint is None


def test_legacy_env_var_still_compatible(fake_home, tmp_path, monkeypatch):
    binary = _make_executable(tmp_path / "legacy-mihomo")
    monkeypatch.setenv(LEGACY_MIHOMO_BIN_ENV, str(binary))

    assert mihomo_candidate_paths() == (binary,)
    assert check_mihomo().path == binary


def test_new_env_var_preferred_over_legacy(fake_home, tmp_path, monkeypatch):
    new = _make_executable(tmp_path / "new-mihomo")
    old = _make_executable(tmp_path / "old-mihomo")
    monkeypatch.setenv(MIHOMO_BIN_ENV, str(new))
    monkeypatch.setenv(LEGACY_MIHOMO_BIN_ENV, str(old))

    assert check_mihomo().path == new


def test_constants_mihomo_bin_fallback(fake_home, tmp_path, monkeypatch):
    binary = _make_executable(tmp_path / "const-mihomo")
    monkeypatch.setattr(constants, "MIHOMO_BIN", str(binary))

    result = check_mihomo()
    assert result.found is True and result.path == binary and result.hint is None


def test_default_layout_binary_is_found(fake_home):
    target = fake_home / ".local/share/nekorouter/bin/mihomo"
    target.parent.mkdir(parents=True)
    _make_executable(target)

    result = check_mihomo()
    assert result.found is True
    assert result.path == target
    assert result.hint is None


def test_store_layout_binary_is_found_as_fallback(fake_home):
    target = fake_home / ".local/share/nekorouter/mihomo/mihomo"
    target.parent.mkdir(parents=True)
    _make_executable(target)

    assert find_mihomo_binary() == target


# --- 依赖探测 -----------------------------------------------------------------


def test_runtime_requirements_are_importable():
    checks = check_runtime_requirements()
    assert [item.package for item in checks] == ["aiohttp", "PyYAML"]
    assert all(item.available for item in checks)


def test_requirement_probe_reports_missing_module():
    checks = check_runtime_requirements((("json", "json"), ("definitely_missing_xyz", "definitely-missing")))
    by_module = {item.module: item for item in checks}
    assert by_module["json"].available is True
    assert by_module["definitely_missing_xyz"].available is False
    assert by_module["definitely_missing_xyz"].origin is None


def test_missing_requirement_hint_names_packages_and_pip():
    hint = missing_requirement_hint(
        [RequirementCheck(module="aiohttp", package="aiohttp", available=False)]
    )
    assert "aiohttp" in hint
    assert "-m pip install" in hint


# --- run_preflight（非阻断汇编，monkeypatch 构造） ----------------------------


def test_run_preflight_empty_when_all_ready(monkeypatch, tmp_path):
    binary = _make_executable(tmp_path / "mihomo")
    monkeypatch.setattr(
        preflight, "check_runtime_requirements", lambda reqs=preflight.RUNTIME_REQUIREMENTS: ()
    )
    monkeypatch.setattr(
        preflight,
        "check_mihomo",
        lambda explicit=None: preflight.MihomoCheck(found=True, path=binary, searched=(binary,), executable=True),
    )
    assert run_preflight() == []


def test_run_preflight_collects_dependency_and_binary_hints(monkeypatch, tmp_path):
    monkeypatch.setattr(
        preflight,
        "check_runtime_requirements",
        lambda reqs=preflight.RUNTIME_REQUIREMENTS: (
            RequirementCheck(module="aiohttp", package="aiohttp", available=False),
        ),
    )
    monkeypatch.setattr(preflight, "check_mihomo", lambda explicit=None: check_mihomo(tmp_path / "absent"))

    warnings = run_preflight()
    assert len(warnings) == 2
    assert "aiohttp" in warnings[0]
    assert GET_MIHOMO_SCRIPT in warnings[1]


def test_preflight_does_not_touch_state_secret(fake_home):
    """预检不得读取 run/state.json（凭证隔离）。"""
    state = fake_home / ".local/share/nekorouter/run/state.json"
    state.parent.mkdir(parents=True)
    state.write_text('{"msg_seq": 1, "secret": "deadbeef"}', encoding="utf-8")
    before = os.stat(state)

    check_mihomo()
    check_runtime_requirements()

    assert state.read_text(encoding="utf-8") == '{"msg_seq": 1, "secret": "deadbeef"}'
    assert os.stat(state).st_mtime_ns == before.st_mtime_ns
