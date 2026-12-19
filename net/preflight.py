"""启动预检（pre-flight）：运行时依赖与外部二进制的存在性检查。

职责（M1 todo 3）：
- 确认白名单运行时依赖（``aiohttp`` / ``PyYAML``）在**当前解释器**内可导入，缺失时给出
  ``.venv/bin/python -m pip install ...`` 的可读引导。
- 确认 mihomo 二进制存在；缺失时打印「先执行 ``bin/get-mihomo.sh``」引导。

设计约束
--------
- **非阻断**：预检只报告，不改退出码、不抛异常——缺二进制时 TUI/网关的其余能力仍可启动并
  给出可读提示（todo 6/7 在真正需要启动子进程时才硬失败）。
- **零网络、零副作用**：只做 ``importlib`` 探测与文件存在性检查，不下载、不创建文件。
- **可确定性验证**：查找路径可经参数或环境变量 ``NEKO_MIHOMO_BIN``（兼容旧名
  ``NEKOROUTER_MIHOMO_BIN``）覆盖，因此「缺二进制提示」的取证不依赖机器上是否真的装了 mihomo。
- **绝不回显凭证**：本模块不读取任何配置值（secret 在 ``run/state.json``，此处不碰）。

mihomo 二进制查找路径（按优先级）
---------------------------------
1. 环境变量 ``NEKO_MIHOMO_BIN``（旧名 ``NEKOROUTER_MIHOMO_BIN`` 兼容）指定的路径；
2. ``constants.MIHOMO_BIN``（默认 ``/usr/bin/mihomo``，与 constants/netctl 统一）；
3. ``~/.local/share/nekorouter/bin/mihomo``（计划 todo 4 ``bin/get-mihomo.sh`` 的安装位置）；
4. ``~/.local/share/nekorouter/mihomo/mihomo``（``store.mihomo_dir()`` 既有布局，向后兼容）；
5. ``PATH`` 中名为 ``mihomo`` 的可执行文件（``shutil.which``）。

> 注：计划 todo 4 的安装路径是 ``.../nekorouter/bin/mihomo``，而 ``store.ensure_runtime_dirs()``
> 建的是 ``.../nekorouter/mihomo/`` 子目录。两处布局不一致（已记录，本 todo 不修改 store.py），
> 故预检同时接受两种布局。
"""

from __future__ import annotations

import importlib.util
import os
import shutil
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from . import constants
from .store import data_dir

__all__ = [
    "MIHOMO_BINARY_NAME",
    "MIHOMO_BIN_ENV",
    "LEGACY_MIHOMO_BIN_ENV",
    "GET_MIHOMO_SCRIPT",
    "RUNTIME_REQUIREMENTS",
    "DEV_REQUIREMENTS",
    "RequirementCheck",
    "MihomoCheck",
    "mihomo_candidate_paths",
    "find_mihomo_binary",
    "check_runtime_requirements",
    "check_mihomo",
    "missing_requirement_hint",
    "missing_mihomo_hint",
]

# 外部二进制名（计划 todo 4 下载的即为该文件）
MIHOMO_BINARY_NAME = "mihomo"
# 显式覆盖查找路径的环境变量（运维 + 测试用）；与 constants/netctl 统一为 NEKO_MIHOMO_BIN
MIHOMO_BIN_ENV = "NEKO_MIHOMO_BIN"
# 旧环境变量名（兼容保留，新名优先）
LEGACY_MIHOMO_BIN_ENV = "NEKOROUTER_MIHOMO_BIN"
# 缺失时引导用户执行的脚本（仓库内相对路径）
GET_MIHOMO_SCRIPT = "bin/get-mihomo.sh"

# 依赖白名单：运行时仅 aiohttp + PyYAML（日志子系统只用 stdlib）；pytest 系仅 dev
RUNTIME_REQUIREMENTS: tuple[tuple[str, str], ...] = (
    ("aiohttp", "aiohttp"),
    ("yaml", "PyYAML"),
)
DEV_REQUIREMENTS: tuple[tuple[str, str], ...] = (
    ("pytest", "pytest"),
    ("pytest_asyncio", "pytest-asyncio"),
)


@dataclass(frozen=True)
class RequirementCheck:
    """单个依赖的探测结果。"""

    module: str
    package: str
    available: bool
    origin: str | None = None


@dataclass(frozen=True)
class MihomoCheck:
    """mihomo 二进制预检结果。"""

    found: bool
    path: Path | None
    searched: tuple[Path, ...]
    executable: bool = False

    @property
    def hint(self) -> str | None:
        """缺失（或不可执行）时的可读引导；一切正常时为 ``None``。"""
        if not self.found:
            return missing_mihomo_hint(self.searched)
        if not self.executable:
            return (
                f"nekorouter: mihomo 二进制 {self.path} 不可执行（缺少执行位）；"
                f"请执行 chmod 700 {self.path}，或重新运行 {GET_MIHOMO_SCRIPT}"
            )
        return None


def _venv_python() -> str:
    """当前解释器的可读路径（用于拼接 pip 引导命令）；拿不到则退回 ``.venv/bin/python``。"""
    return os.environ.get("NEKOROUTER_PYTHON") or ".venv/bin/python"


def mihomo_candidate_paths(explicit: str | os.PathLike[str] | None = None) -> tuple[Path, ...]:
    """返回按优先级排列的 mihomo 查找路径（去重、保序）。

    :param explicit: 显式指定路径；给出时**只查它**（供确定性测试与 ``NEKO_MIHOMO_BIN``）。
        未给参数时依次看 ``NEKO_MIHOMO_BIN`` → 旧名 ``NEKOROUTER_MIHOMO_BIN``（兼容）；
        都未设置则先回落 ``constants.MIHOMO_BIN``（默认 ``/usr/bin/mihomo``），再查旧
        nekorouter 数据目录布局。
    """
    if explicit is None:
        explicit = (
            os.environ.get(MIHOMO_BIN_ENV)
            or os.environ.get(LEGACY_MIHOMO_BIN_ENV)
            or None
        )
    if explicit:
        return (Path(explicit).expanduser(),)
    candidates: list[Path] = []
    const_bin = getattr(constants, "MIHOMO_BIN", None)
    if const_bin:
        candidates.append(Path(str(const_bin)).expanduser())
    candidates.extend(
        (
            data_dir() / "bin" / MIHOMO_BINARY_NAME,
            data_dir() / "mihomo" / MIHOMO_BINARY_NAME,
        )
    )
    ordered: list[Path] = []
    seen: set[str] = set()
    for path in candidates:
        key = str(path)
        if key not in seen:
            seen.add(key)
            ordered.append(path)
    return tuple(ordered)


def find_mihomo_binary(explicit: str | os.PathLike[str] | None = None) -> Path | None:
    """查找 mihomo 二进制；找到返回路径，否则 ``None``。

    显式路径（参数或 ``NEKOROUTER_MIHOMO_BIN``）只做存在性判断、不回落其它候选，以免调用方的
    显式意图被别的候选掩盖；两者都未给出时按 :func:`mihomo_candidate_paths` 顺序查找，
    最后再试 ``PATH``。
    """
    candidates = mihomo_candidate_paths(explicit)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    # 走到这里说明查的是默认候选（显式路径时 candidates 长度为 1、无回落余地）
    if len(candidates) > 1:
        located = shutil.which(MIHOMO_BINARY_NAME)
        if located:
            return Path(located)
    return None


def check_mihomo(explicit: str | os.PathLike[str] | None = None) -> MihomoCheck:
    """执行 mihomo 二进制预检（纯文件系统操作，非阻断）。"""
    searched = mihomo_candidate_paths(explicit)
    found = find_mihomo_binary(explicit)
    if found is None:
        return MihomoCheck(found=False, path=None, searched=searched, executable=False)
    return MihomoCheck(
        found=True,
        path=found,
        searched=searched,
        executable=os.access(found, os.X_OK),
    )


def check_runtime_requirements(
    requirements: Sequence[tuple[str, str]] = RUNTIME_REQUIREMENTS,
) -> tuple[RequirementCheck, ...]:
    """探测各依赖是否可在当前解释器导入（``find_spec``，不执行模块顶层代码）。"""
    results: list[RequirementCheck] = []
    for module, package in requirements:
        try:
            spec = importlib.util.find_spec(module)
        except (ImportError, ValueError):
            spec = None
        results.append(
            RequirementCheck(
                module=module,
                package=package,
                available=spec is not None,
                origin=None if spec is None else (spec.origin or None),
            )
        )
    return tuple(results)


def missing_requirement_hint(missing: Iterable[RequirementCheck]) -> str:
    """缺失依赖的可读引导（单行，可安全落入日志）。"""
    names = ", ".join(item.package for item in missing)
    return (
        f"nekorouter: 缺少运行时依赖 {names}；请先执行 "
        f"`{_venv_python()} -m pip install aiohttp PyYAML pytest pytest-asyncio`"
    )


def missing_mihomo_hint(searched: Sequence[Path] | None = None) -> str:
    """缺 mihomo 二进制的可读引导（单行，可安全落入日志）。"""
    where = ", ".join(str(path) for path in (searched or mihomo_candidate_paths()))
    return (
        f"nekorouter: 未找到 mihomo 二进制（已查找：{where}）；"
        f"网络层暂不可用。请先执行 {GET_MIHOMO_SCRIPT} 下载安装。"
    )
