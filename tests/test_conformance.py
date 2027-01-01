"""conformance 黑盒运行器回归（P0.2 T4）：tools/conformance.py + contracts/conformance/probes.json。

快速、离线：不起真实网关、不访问外网。
- probes.json 结构合法、id 唯一、expect.status 齐备、schema 引用均存在
- parse_sse 帧解析单测（多帧/多 data 行/注释帧/\\r\\n 归一/空流）
- run_probe 的 SSE 帧断言（ok 流、缺 DONE、error 帧、空流）：内起 stdlib ThreadingHTTPServer 桩
- 桩检测（自检有效性）：/v1/models 回坏数据 + /health 200，subprocess 跑运行器
  `--base http://127.0.0.1:<port> --only health,v1_models --json-out <tmp>`
  → exit 1、报告 failed 含 v1_models、passed 含 health；`--only` 过滤与报告结构
- 回归测试入口与证据：`contracts/conformance/README.md`「回归测试」节
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
CONF_PATH = ROOT / "tools" / "conformance.py"
PROBES_PATH = ROOT / "contracts" / "conformance" / "probes.json"
SCHEMAS_DIR = ROOT / "contracts" / "schemas"


def _load_conf_module() -> Any:
    spec = importlib.util.spec_from_file_location("neko_conformance_under_test", CONF_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CONF = _load_conf_module()
PROBES: list[dict[str, Any]] = CONF.load_probes(Path(PROBES_PATH))
_IDS = [p["id"] for p in PROBES]


def _load_schemas() -> tuple[dict[str, dict[str, Any]], Any]:
    """经运行器同路（_load_contract_module）取单源 schema 表 + validate，不复制校验器。"""
    mod = CONF._load_contract_module()
    return mod.load_schemas(), mod.validate


def test_probes_shape():
    doc = json.loads(Path(PROBES_PATH).read_text(encoding="utf-8"))
    assert isinstance(doc, dict) and doc["version"] == 1
    assert isinstance(doc["probes"], list) and len(doc["probes"]) >= 12
    assert len(doc["probes"]) == len(_IDS) == len(set(_IDS))
    for p in PROBES:
        for key in ("id", "method", "path", "expect"):
            assert key in p, f"{p.get('id')}: 缺 {key}"
        assert isinstance(p["expect"], dict) and "status" in p["expect"]


def test_probes_schema_refs_exist():
    for p in PROBES:
        exp = p["expect"]
        names = []
        if "schema" in exp:
            names.append(exp["schema"])
        names.extend(it["schema"] for it in exp.get("schema_items") or [])
        for name in names:
            assert (SCHEMAS_DIR / f"{name}.schema.json").is_file(), f"{p['id']}: 缺 schema {name}"


def test_probes_unknown_expect_key_rejected(tmp_path: Path):
    doc = json.loads(Path(PROBES_PATH).read_text(encoding="utf-8"))
    bad = json.loads(json.dumps(doc))
    bad["probes"][0]["expect"]["nope"] = True
    f = tmp_path / "probes.json"
    f.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="未实现的检查键"):
        CONF.load_probes(f)


def test_probes_duplicate_id_rejected(tmp_path: Path):
    doc = json.loads(Path(PROBES_PATH).read_text(encoding="utf-8"))
    dup = json.loads(json.dumps(doc))
    dup["probes"].append(dict(dup["probes"][0]))
    f = tmp_path / "probes.json"
    f.write_text(json.dumps(dup), encoding="utf-8")
    with pytest.raises(ValueError, match="重复"):
        CONF.load_probes(f)


# --------------------------------------------------------------------------- #
# parse_sse 帧解析单测
# --------------------------------------------------------------------------- #
def test_parse_sse_multi_frame_and_done():
    raw = b'data: {"a": 1}\n\ndata: {"b": 2}\n\ndata: [DONE]\n\n'
    assert CONF.parse_sse(raw) == ['{"a": 1}', '{"b": 2}', "[DONE]"]


def test_parse_sse_multiline_data_and_crlf():
    raw = b'data: {"x":\r\ndata: 1}\r\n\r\ndata: [DONE]\r\n\r\n'
    assert CONF.parse_sse(raw) == ['{"x":\n1}', "[DONE]"]


def test_parse_sse_skips_comment_and_event_only_frames():
    raw = b": keepalive\n\nevent: ping\n\ndata: {}\n\n"
    assert CONF.parse_sse(raw) == ["{}"]
    assert CONF.parse_sse(b"") == []


def test_parse_sse_optional_space_after_colon():
    assert CONF.parse_sse(b"data:{}\n\ndata: [DONE]\n\n") == ["{}", "[DONE]"]


# --------------------------------------------------------------------------- #
# 通用 stdlib 桩
# --------------------------------------------------------------------------- #
class _Stub:
    def __init__(self, routes: dict[str, tuple[int, dict[str, str], bytes]]):
        self.routes = routes
        self.requests: list[str] = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self):
                stub.requests.append(self.path)
                status, headers, body = stub.routes.get(
                    self.path, (404, {"Content-Type": "text/plain"}, b"not found")
                )
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = _serve
            do_POST = _serve

            def log_message(self, *args):  # 静默
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def sse_stub():
    routes: dict[str, tuple[int, dict[str, str], bytes]] = {
        "/sse-ok": (
            200,
            {"Content-Type": "text/event-stream"},
            b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n',
        ),
        "/sse-nodone": (
            200,
            {"Content-Type": "text/event-stream"},
            b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n',
        ),
        "/sse-err": (
            200,
            {"Content-Type": "text/event-stream"},
            b'data: {"error":{"message":"x","type":"upstream_error"}}\n\ndata: [DONE]\n\n',
        ),
        "/sse-empty": (200, {"Content-Type": "text/event-stream"}, b""),
    }
    s = _Stub(routes)
    yield s
    s.close()


def _sse_probe(path: str, **sse: Any) -> dict[str, Any]:
    return {
        "id": "t_sse",
        "method": "POST",
        "path": path,
        "body": {"stream": True},
        "expect": {"status": 200, "sse": {"min_data_frames": 1, "require_done": True, **sse}},
    }


def _failed_check_names(result: dict[str, Any]) -> set[str]:
    return {c["name"] for c in result["checks"] if not c["ok"]}


def test_run_probe_sse_ok_stream(sse_stub):
    schemas, validate = _load_schemas()
    res = CONF.run_probe(_sse_probe("/sse-ok"), sse_stub.base, schemas, validate, 3.0)
    assert res["ok"] is True, res["checks"]
    assert _failed_check_names(res) == set()


def test_run_probe_sse_missing_done_fails(sse_stub):
    schemas, validate = _load_schemas()
    res = CONF.run_probe(_sse_probe("/sse-nodone"), sse_stub.base, schemas, validate, 3.0)
    assert res["ok"] is False
    assert "sse.require_done" in _failed_check_names(res)


def test_run_probe_sse_error_frame_checks(sse_stub):
    schemas, validate = _load_schemas()
    # 要求 error 帧：/sse-err 通过；/sse-ok 失败在 sse.require_error_frame
    r_ok = CONF.run_probe(
        _sse_probe("/sse-err", require_error_frame=True), sse_stub.base, schemas, validate, 3.0
    )
    assert r_ok["ok"] is True, r_ok["checks"]
    r_bad = CONF.run_probe(
        _sse_probe("/sse-ok", require_error_frame=True), sse_stub.base, schemas, validate, 3.0
    )
    assert r_bad["ok"] is False
    assert "sse.require_error_frame" in _failed_check_names(r_bad)
    # 未声明 require_error_frame/allow_error_frames 时出现 error 帧 → sse.error_frames 失败
    r_unexp = CONF.run_probe(_sse_probe("/sse-err"), sse_stub.base, schemas, validate, 3.0)
    assert r_unexp["ok"] is False
    assert "sse.error_frames" in _failed_check_names(r_unexp)


def test_run_probe_sse_empty_stream_fails(sse_stub):
    schemas, validate = _load_schemas()
    res = CONF.run_probe(_sse_probe("/sse-empty"), sse_stub.base, schemas, validate, 3.0)
    assert res["ok"] is False
    failed = _failed_check_names(res)
    assert "sse.min_data_frames" in failed
    assert "sse.require_done" in failed


# --------------------------------------------------------------------------- #
# 桩检测（自检有效性）+ --only / --json-out 报告结构
# --------------------------------------------------------------------------- #
@pytest.fixture()
def bad_models_stub():
    s = _Stub(
        {
            "/health": (200, {"Content-Type": "application/json"}, b'{"status": "ok"}'),
            # 故意违约：data 元素不是 model-card 对象
            "/v1/models": (200, {"Content-Type": "application/json"}, b'{"object": "list", "data": ["bad"]}'),
        }
    )
    yield s
    s.close()


def test_stub_detection_bad_models_and_report(bad_models_stub, tmp_path: Path):
    out = tmp_path / "report.json"
    cmd = [
        sys.executable,
        str(CONF_PATH),
        "--base", bad_models_stub.base,
        "--only", "health,v1_models",
        "--json-out", str(out),
        "--timeout", "5",
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert p.returncode == 1, f"rc={p.returncode}\nstdout={p.stdout}\nstderr={p.stderr}"
    report = json.loads(out.read_text(encoding="utf-8"))
    # 报告结构
    for key in ("impl", "base", "started_at", "elapsed_seconds", "probes", "summary"):
        assert key in report, f"报告缺键 {key}"
    assert report["impl"] == "base"
    assert report["base"] == bad_models_stub.base
    assert report["summary"]["total"] == 2
    assert report["summary"]["passed"] == 1
    assert report["summary"]["failed"] == 1
    # --only 过滤：只跑了两个探针
    assert [r["id"] for r in report["probes"]] == ["health", "v1_models"]
    passed_ids = [r["id"] for r in report["probes"] if r["ok"]]
    failed_ids = [r["id"] for r in report["probes"] if not r["ok"]]
    assert passed_ids == ["health"]
    assert failed_ids == ["v1_models"]
    v1 = next(r for r in report["probes"] if r["id"] == "v1_models")
    assert any(not c["ok"] for c in v1["checks"])
    # 每个探针带 method/path/status/checks
    for r in report["probes"]:
        assert r["method"] == "GET" and r["path"].startswith("/")
        assert isinstance(r["checks"], list) and r["checks"]
    # 桩收到了被请求的路径，且没有多余探针请求
    assert set(bad_models_stub.requests) == {"/health", "/v1/models"}


def test_impl_rust_parsed_without_starting_process():
    # 离线：仅解析 CLI，不启动任何进程/沙盒
    args = CONF.build_parser().parse_args(["--impl", "rust"])
    assert args.impl == "rust"
    assert args.cmd is None and args.base is None
    # 既有 choices 保持
    assert CONF.build_parser().parse_args(["--impl", "python"]).impl == "python"
    assert CONF.build_parser().parse_args(["--cmd", "x"]).cmd == "x"
    with pytest.raises(SystemExit):
        CONF.build_parser().parse_args(["--impl", "go"])


def test_only_unknown_probe_id_rejected(bad_models_stub, tmp_path: Path):
    cmd = [
        sys.executable,
        str(CONF_PATH),
        "--base", bad_models_stub.base,
        "--only", "no_such_probe",
        "--json-out", str(tmp_path / "r.json"),
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert p.returncode == 2
    assert "no_such_probe" in p.stderr


def test_only_filter_narrows_requests(bad_models_stub, tmp_path: Path):
    out = tmp_path / "report.json"
    cmd = [
        sys.executable,
        str(CONF_PATH),
        "--base", bad_models_stub.base,
        "--only", "health",
        "--json-out", str(out),
        "--timeout", "5",
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, f"stdout={p.stdout}\nstderr={p.stderr}"
    report = json.loads(out.read_text(encoding="utf-8"))
    assert [r["id"] for r in report["probes"]] == ["health"]
    assert report["summary"] == {"total": 1, "passed": 1, "failed": 0, "skipped": 0}
    assert bad_models_stub.requests == ["/health"]
