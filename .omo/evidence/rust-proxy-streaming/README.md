# rust-proxy-streaming 证据索引（P1.2 T1–T5）

日期：2027-01-02；仓库 `~/Projects/NekoOLMR`；计划 `.omo/plans/rust-proxy-streaming.md`。
说明：`--impl python` 必须用 `~/.venvs/neko-test/bin/python`（系统 python3 缺 uvicorn）；
`--impl rust` 用系统 `python3` 即可。本机 `cargo 1.101.0`、无 `rustup`；交叉目标（musl/darwin/windows）未在本计划验证。

## 文件索引

| 文件 | 对应 | 命令 | 退出码 | 结论 |
|---|---|---|---|---|
| `T1.txt` | T1（errors + proxy 纯逻辑） | 见文件头 | 0 | 单测全绿 |
| `T1-cargo-test.txt` | T1 复跑 | `cargo test -p olmr-gateway --manifest-path rust/Cargo.toml` | 0 | 全绿 |
| `T2.txt` | T2（上游池 + 路由 + 代理） | 见文件头 | 0 | 单测全绿 |
| `T2-cargo-test.txt` | T2 复跑 | `cargo test -p olmr-gateway --manifest-path rust/Cargo.toml --test upstream_pool` | 0 | 17 passed |
| `T2-cargo-tree.txt` | T2 依赖门禁 | `cargo tree -p olmr-gateway --depth 1`；`cargo tree \| grep -iE 'openssl\|native-tls\|libz-sys'` | 0 / grep 1 | 9 个直接依赖含 `reqwest 0.12.28`；无 openssl/native-tls/libz-sys |
| `T3.txt` | T3（非流式 chat + gzip） | 见文件头 | 0 | 单测全绿 |
| `T3-conformance-error_bad_json.json` | T3 复跑 | `python3 tools/conformance.py --impl rust --only error_bad_json --json-out …` | 0 | 1/1 |
| `T4.txt` | T4（SSE 转发） | 见文件头 | 0 | 单测全绿 |
| `T4-conformance-sse.json` | T4 复跑 | `python3 tools/conformance.py --impl rust --only sse_ok,fault_cut,fault_slow,fault_hang,fault_429,fault_500 --json-out …` | 0 | 6/6 |
| `T5-conformance-rust.json` | T5 14 探针 | `python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip,error_unknown_model,error_bad_json,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut --json-out …` | 0 | `SUMMARY total=14 passed=14 failed=0` |
| `T5-conformance-python.json` | T5 Python 基线 | `~/.venvs/neko-test/bin/python tools/conformance.py --impl python --only <同上 14 条> --json-out …` | 0 | `SUMMARY total=14 passed=14 failed=0` |
| `T5-conformance-rust-full.json` | T5 全量 22 | `python3 tools/conformance.py --impl rust --json-out …` | 1（预期） | `total=22 passed=14 failed=8`；failed 集合 = `{v1beta_models, ui_metrics, ui_analysis, ui_billing, ui_settlement, net_status, ui_metrics_history, ui_storage}`，无额外失败 |
| `T5-pytest.txt` | T5 pytest | `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_conformance.py tests/test_stream_premature_eof.py tests/test_proxy_mode.py tests/test_upstream_pool_connect_limit.py tests/test_gzip_etag.py -q` | 0 | 43 passed |
| `T5-check-sh.txt` | T5 一键检查 | `sh rust/scripts/check.sh` | 0 | 末行 `RUST CHECK OK`（14/14） |
| `T5-rss.txt` | T5 QA 内存 | `rust/target/release/olmr-gateway --config gateway/registry.json --port 8299 & sleep 1; ps -o rss= -p $!; kill $!` | — | 空闲 RSS 5672 KiB < 98304 KiB（A9 ≤ 96 MiB） |

## 其它验收

- `~/.venvs/neko-test/bin/python tools/route_inventory.py --check` → exit 0
- `~/.venvs/neko-test/bin/python tools/export_contract.py --check` → exit 0
- `grep -c "error_unknown_model" rust/scripts/check.sh` → 1
- 残留：`ss -ltn | grep -E '8199|8299'` 无命中；`pgrep -x olmr-gateway` 无命中
- 冻结契约：`git diff --stat -- gateway/ contracts/schemas contracts/fixtures contracts/routes.json contracts/conformance/probes.json contracts/conformance/registry.json tools/conformance.py` 仅 `gateway/registry.json`（会话前既有 `M`，未触碰）
- 证据无密钥：`grep -riE 'sk-[a-z0-9]{8,}' .omo/evidence/rust-proxy-streaming/` 无命中（沙盒 key 为 `sk-conf-dummy`）

## 结论

P1.2 T5 全部 Acceptance 通过：14 条探针 Rust 与 Python 均 14/14；全量 22 条 failed 集合恰为 8 个预期 id；
`check.sh` 末行 `RUST CHECK OK`；pytest 43 passed；route_inventory/export_contract 均 exit 0；无端口/进程残留。
