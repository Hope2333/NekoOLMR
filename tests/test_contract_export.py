"""契约回归门禁（contract-export Todo 4 ③）：tools/export_contract.py 离线导出器。

覆盖：
- `--out <tmp>` 跑两次：文件集合与字节逐一致（确定性）
- `--check` 对仓内 contracts/fixtures 退出 0（逐字节一致 + schema 校验 + 敏感串自检）
- manifest.json 的 sha256 与各 fixture 文件内容逐项一致
- manifest.schema_count==10、route_count==89
- fixtures（含 manifest 内无密钥值）不出现 api_key / sk- / bearer 明文
- 生产 gateway/registry.json 的 sha256 在导出前后不变（只读）
- 用导出器同一份轻量 validate + README 映射（validate_fixtures）逐个 fixture 校验通过

离线、不启动真实服务（导出器内部 TestClient + 临时 registry 副本 + 禁网）。
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

EXPORT = ROOT / "tools" / "export_contract.py"
PROD_REGISTRY = ROOT / "gateway" / "registry.json"
# 与 tools/export_contract.py 的 _SENSITIVE_RE 同口径
SENSITIVE = re.compile(r"api_key|sk-[A-Za-z0-9]|bearer", re.IGNORECASE)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run_export(out_dir: Path) -> None:
    r = subprocess.run(
        [sys.executable, str(EXPORT), "--out", str(out_dir)],
        capture_output=True, text=True, cwd=ROOT, timeout=120,
    )
    assert r.returncode == 0, f"export_contract --out {out_dir} rc={r.returncode}\n{r.stdout}\n{r.stderr}"


@pytest.fixture(scope="module")
def export_runs(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path, str]:
    """两次 `--out <tmp>` 导出 + 导出前生产 registry sha（只读捕获）。"""
    base = tmp_path_factory.mktemp("contract-export")
    prod_sha_before = _sha256(PROD_REGISTRY)
    d1, d2 = base / "run1", base / "run2"
    _run_export(d1)
    _run_export(d2)
    return d1, d2, prod_sha_before


def _fixture_files(d: Path) -> list[Path]:
    return sorted(p for p in d.glob("*.json") if p.name != "manifest.json")


def test_two_runs_file_set_and_bytes_identical(export_runs: tuple[Path, Path, str]) -> None:
    d1, d2, _ = export_runs
    names1 = [p.name for p in _fixture_files(d1)]
    names2 = [p.name for p in _fixture_files(d2)]
    assert names1 and names1 == names2, f"两次运行文件集合不一致：\n{names1}\n{names2}"
    for name in names1:
        assert (d1 / name).read_bytes() == (d2 / name).read_bytes(), f"{name} 两次运行字节不一致"


def test_check_exit_zero(export_runs: tuple[Path, Path, str]) -> None:
    # --check 会重新生成到临时目录并与仓内 contracts/fixtures 逐字节比较（内部含 schema 校验）
    r = subprocess.run(
        [sys.executable, str(EXPORT), "--check"],
        capture_output=True, text=True, cwd=ROOT, timeout=120,
    )
    assert r.returncode == 0, f"export_contract --check rc={r.returncode}\n{r.stdout}\n{r.stderr}"


def test_manifest_sha256_match_files(export_runs: tuple[Path, Path, str]) -> None:
    d1, _, _ = export_runs
    manifest: dict[str, Any] = json.loads((d1 / "manifest.json").read_text(encoding="utf-8"))
    files: dict[str, str] = manifest["files"]
    actual_names = [p.name for p in _fixture_files(d1)]
    assert sorted(files) == actual_names, "manifest.files 键集与实际 fixture 文件不一致"
    for name, sha in files.items():
        assert _sha256(d1 / name) == sha, f"{name}: manifest sha256 与文件内容不符"


def test_manifest_counts(export_runs: tuple[Path, Path, str]) -> None:
    d1, _, _ = export_runs
    manifest = json.loads((d1 / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema_count"] == 10
    assert manifest["route_count"] == 89


def test_no_sensitive_strings_in_fixtures(export_runs: tuple[Path, Path, str]) -> None:
    d1, _, _ = export_runs
    for p in sorted(d1.glob("*.json")):
        hits = [m.group(0) for m in SENSITIVE.finditer(p.read_text(encoding="utf-8"))]
        assert not hits, f"{p.name} 出现敏感明文 {hits[:5]}"


def test_prod_registry_sha_unchanged(export_runs: tuple[Path, Path, str]) -> None:
    d1, d2, prod_sha_before = export_runs
    del d1, d2
    assert _sha256(PROD_REGISTRY) == prod_sha_before, "生产 gateway/registry.json 在导出期间被改动"


def test_fixtures_validate_against_schemas(export_runs: tuple[Path, Path, str]) -> None:
    # 复用导出器同一份轻量校验器与 README 映射（每个 schema 至少校验一个 fixture）
    import tools.export_contract as ec

    d1, _, _ = export_runs
    fixtures = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in _fixture_files(d1)}
    schemas = ec.load_schemas()
    # 只读生产 registry 内容（导出器在临时副本上校验，内容等价）
    registry_copy = json.loads(PROD_REGISTRY.read_text(encoding="utf-8"))
    errors = ec.validate_fixtures(fixtures, registry_copy, schemas)
    assert not errors, "\n".join(errors[:20])
