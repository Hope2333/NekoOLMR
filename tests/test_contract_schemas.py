"""契约回归门禁（contract-export Todo 4 ②）：contracts/schemas/*.schema.json 族。

覆盖：
- 恰好 10 个 schema 文件
- 每个 JSON 合法且含 $schema / type / properties
- error.schema.json 的 anyOf ≥ 4 分支（openai/anthropic/ollama/gemini 四类错误体）
- billing / costing schema 顶层 required 非空
- schemas/README.md 映射表 ≥ 10 行且 10 个 schema 文件名全部被引用
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "contracts" / "schemas"
README = SCHEMAS / "README.md"


def _schema_files() -> list[Path]:
    return sorted(SCHEMAS.glob("*.schema.json"))


def _load(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


def test_exactly_10_schemas() -> None:
    files = _schema_files()
    assert len(files) == 10, f"应恰有 10 个 schema，实得 {len(files)}：{[f.name for f in files]}"


def test_each_schema_valid_json_with_required_keys() -> None:
    for path in _schema_files():
        doc = json.loads(path.read_text(encoding="utf-8"))  # JSON 合法
        assert isinstance(doc, dict), f"{path.name} 顶层应为 object"
        for key in ("$schema", "type", "properties"):
            assert key in doc, f"{path.name}: 缺少 {key!r}"
        assert doc["$schema"], f"{path.name}: $schema 为空"


def test_error_schema_anyof_min_4_branches() -> None:
    doc = _load("error.schema.json")
    branches = doc.get("anyOf") or []
    assert len(branches) >= 4, f"error.schema.json anyOf 分支 {len(branches)} < 4"


def test_billing_and_costing_required_nonempty() -> None:
    for name in ("billing.schema.json", "costing.schema.json"):
        doc = _load(name)
        assert doc.get("required"), f"{name}: 顶层 required 为空"


def test_readme_maps_all_10_schemas() -> None:
    lines = README.read_text(encoding="utf-8").splitlines()
    table_rows = [l for l in lines if l.startswith("|")]
    body = [l for l in table_rows if not re.fullmatch(r"\|[\s\-:|]+\|", l)]
    assert len(body) >= 10, f"README 映射表仅 {len(body)} 行（<10）"
    names = {p.name for p in _schema_files()}
    unmapped = [n for n in sorted(names) if not any(n in row for row in body)]
    assert not unmapped, f"README 映射表未覆盖 schema：{unmapped}"
