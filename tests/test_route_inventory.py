"""契约回归门禁（contract-export Todo 4 ①）：tools/route_inventory.py + contracts/routes.json。

覆盖：
- 子进程 `python tools/route_inventory.py --check` 退出 0（routes.json 与源码一致）
- routes.json 结构：count==89、meta 装饰器行数自洽、routes 按 (path, method) 有序
- 每条 route path 都出现在 docs/CONTRACT.md（0 缺失）
- `--check` 在漂移下退出 1：routes.json 被改动 / 源码新增一条路由 / 目标文件缺失
  （脚本不支持 --file，故按任务约定用 monkeypatch 模块内 OUT/SRC 指向临时路径，不碰生产文件）

离线、不启动服务。
"""
from __future__ import annotations

import importlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SCRIPT = ROOT / "tools" / "route_inventory.py"
ROUTES = ROOT / "contracts" / "routes.json"
CONTRACT_MD = ROOT / "docs" / "CONTRACT.md"

inv = importlib.import_module("tools.route_inventory")


def _load() -> dict:
    return json.loads(ROUTES.read_text(encoding="utf-8"))


def test_check_subprocess_exit_zero() -> None:
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--check"],
        capture_output=True, text=True, cwd=ROOT, timeout=60,
    )
    assert r.returncode == 0, f"route_inventory --check rc={r.returncode}\n{r.stdout}{r.stderr}"


def test_routes_json_count_and_meta() -> None:
    doc = _load()
    assert doc["count"] == 89
    assert doc["count"] == len(doc["routes"])
    meta = doc["meta"]
    assert meta["app_decorator_lines"] == 91
    assert meta["route_decorator_lines"] + meta["non_route_decorator_lines"] == meta["app_decorator_lines"]


def test_routes_sorted_by_path_method() -> None:
    routes = _load()["routes"]
    keys = [(r["path"], r["method"]) for r in routes]
    assert keys == sorted(keys), "routes 未按 (path, method) 排序"


def test_every_route_path_in_contract_md() -> None:
    md = CONTRACT_MD.read_text(encoding="utf-8")
    missing = [p for p in sorted({r["path"] for r in _load()["routes"]}) if p not in md]
    assert not missing, f"docs/CONTRACT.md 缺失路径 {len(missing)} 条：{missing[:10]}"


# --- --check 漂移 → exit 1（monkeypatch OUT/SRC 到临时路径，不改生产文件） ---

def test_check_exit_1_when_routes_json_tampered(tmp_path: Path, monkeypatch) -> None:
    doc = _load()
    doc["routes"] = doc["routes"][:-1]  # 掉一条
    doc["count"] = len(doc["routes"])
    bad = tmp_path / "routes.json"
    bad.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    monkeypatch.setattr(inv, "OUT", bad)
    assert inv.main(["--check"]) == 1


def test_check_exit_1_when_source_gains_route(tmp_path: Path, monkeypatch) -> None:
    src = ROOT / "gateway" / "gateway.py"
    fake = tmp_path / "gateway.py"
    fake.write_text(
        src.read_text(encoding="utf-8")
        + '\n@app.get("/__contract_drift_probe__")\ndef __contract_drift_probe__():\n    return {}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(inv, "SRC", fake)
    assert inv.main(["--check"]) == 1


def test_check_exit_1_when_routes_json_missing(tmp_path: Path, monkeypatch) -> None:
    # 脚本 FAIL 分支会 OUT.relative_to(ROOT)：OUT 必须在 ROOT 之下，故两者同指 tmp
    monkeypatch.setattr(inv, "ROOT", tmp_path)
    monkeypatch.setattr(inv, "OUT", tmp_path / "routes.json")
    assert inv.main(["--check"]) == 1
