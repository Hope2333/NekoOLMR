# rust-policy-retry 证据索引（P1.4）

计划：`.omo/plans/rust-policy-retry.md`（T1–T5，F1–F3）。
基线：`git rev-parse --short HEAD` = `df8c334`（T5 采集时；T1–T4 实现提交 `b981cbb`…`5cd9e91`）。
工作区既有 `M gateway/registry.json`（其它会话）与未跟踪的其它 `.omo/evidence/*` 未触碰。

## T5（2027-01-02，本机实跑）

| 文件 | 命令 | 退出码 / 关键行 | 结论 |
|---|---|---|---|
| `T5-check-sh.txt` | `sh rust/scripts/check.sh` | `EXIT=0`，末行 `RUST CHECK OK`；`SUMMARY total=14 passed=14 failed=0` | 一键脚本（check → test → release build → conformance 14 探针）全过 |
| `T5-conformance-rust.json` | `python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip,error_unknown_model,error_bad_json,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut --json-out …` | `SUMMARY total=14 passed=14 failed=0`，exit 0 | Rust 14/14 |
| （同上，连跑第 2 次） | 同命令 `--json-out /tmp/T5-conformance-rust-run2.json` | `SUMMARY total=14 passed=14 failed=0`，exit 0 | 可复现（连跑两次均 14/14） |
| `T5-conformance-python.json` | `~/.venvs/neko-test/bin/python tools/conformance.py --impl python --only <同 14 条> --json-out …` | `SUMMARY total=14 passed=14 failed=0`，exit 0 | Python 对照组 14/14 |
| `T5-conformance-rust-full.json` | `python3 tools/conformance.py --impl rust --json-out …` | exit 1（预期）；`SUMMARY total=22 passed=14 failed=8`；failed 集合 = `{net_status, ui_analysis, ui_billing, ui_metrics, ui_metrics_history, ui_settlement, ui_storage, v1beta_models}` | 8 个预期失败 id，无额外失败 |
| `T5-cargo-test.txt` | `cargo test --workspace --manifest-path rust/Cargo.toml` | `EXIT=0`，18 个 `test result: ok`，合计 185 passed / 0 failed | 全工作区单测/集成测试全绿 |
| `T5-pytest.txt` | `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_policy.py tests/test_limits.py tests/test_hedge_pool.py tests/test_retry_budget.py tests/test_retry_unlimited.py tests/test_transport_retry.py tests/test_policy_global.py tests/test_policy_integration.py tests/test_bluegraph.py -q` | `94 passed, 1 warning`，`EXIT=0` | Python 门禁全绿 |
| `T1-check-contract.json` | `python3 tools/check_contract.py --out .omo/evidence/rust-policy-retry/T1-check-contract.json` | exit 0，`"ok": true`、`"errors": []` | 契约检查通过 |
| `T5-replay-diff.txt` | `~/.venvs/neko-test/bin/python tools/replay_diff.py` | `EXIT=0`（`"schema": "olmr-replay-golden-v1"`） | 回放 golden 无差异 |
| `T5-rss.txt` | `rust/target/release/olmr-gateway --config gateway/registry.json --port 8299 & sleep 1; ps -o rss= -p $!; kill $!` | `RSS_KIB=5292`（上限 98304 KiB） | 空闲 RSS 5.2 MiB < 96 MiB（A9） |

## T1–T4（实现已合入，T5 补采证据）

| 文件 | 命令 | 退出码 / 关键行 | 结论 |
|---|---|---|---|
| `T1.txt` | T1 交付说明（t1242） | — | bluegraph.rs + policy.rs + 单测交付记录 |
| `T1-cargo-test.txt` | `cargo test --manifest-path rust/Cargo.toml -p olmr-gateway --test bluegraph_compile --test policy_engine` | `EXIT=0`，16 passed + 17 passed | T1 两个测试目标全绿（33） |
| `T2-cargo-test.txt` | `cargo test --manifest-path rust/Cargo.toml -p olmr-gateway --test limits` | `EXIT=0`，19 passed | 本地限流桶/cooldown 全绿 |
| `T3-cargo-test.txt` | `cargo test --manifest-path rust/Cargo.toml -p olmr-gateway --test retry_integration` | `EXIT=0`，19 passed | 重试循环接线全绿 |
| `T3-conformance-rust-8.json` | `python3 tools/conformance.py --impl rust --only error_bad_json,error_unknown_model,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut --json-out …` | `SUMMARY total=8 passed=8 failed=0`，exit 0 | T3 8 条探针全过 |
| `T4-cargo-test.txt` | `cargo test --manifest-path rust/Cargo.toml -p olmr-gateway --test hedge_budget` | `EXIT=0`，13 passed | hedge/adaptive/预算全绿 |

## 环境与口径

- `--impl python` 与 `tools/replay_diff.py` 必须用 `~/.venvs/neko-test/bin/python`（系统 `python3` 缺依赖）；`--impl rust` 用系统 `python3` 即可（运行器纯 stdlib）。
- 本机 `cargo 1.101.0`（系统包，无 `rustup`）；**交叉目标未在本计划验证**（musl/darwin/windows 仅 CI 项）。
- 直接依赖（`cargo tree -p olmr-gateway --depth 1`）：`axum/flate2/futures-util/olmr-registry/reqwest/serde/serde_json/sha1/tokio`（9 个，与 P1.2 一致，P1.4 无新增）；`cargo tree | grep -iE 'openssl|native-tls|libz-sys'` 无命中。
- 证据无密钥：`grep -riE 'sk-[a-z0-9]{8,}' .omo/evidence/rust-policy-retry/` 无命中（未出现 `sk-conf-dummy` 之外的任何密钥）。
- 保护路径未改动：`git diff --stat -- contracts/schemas contracts/fixtures contracts/routes.json contracts/conformance/probes.json contracts/conformance/registry.json tools/conformance.py` 为空；`gateway/registry.json` 的 `M` 为采集前既有改动。
- 结束后 `ss -ltn | grep 8199` 与 `pgrep -fa olmr-gateway` 无残留。

## 复现命令

```sh
sh rust/scripts/check.sh
python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip,error_unknown_model,error_bad_json,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut
~/.venvs/neko-test/bin/python tools/conformance.py --impl python --only health,root,v1_models,etag_304,ui_overview,gzip,error_unknown_model,error_bad_json,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut
python3 tools/conformance.py --impl rust
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_policy.py tests/test_limits.py tests/test_hedge_pool.py tests/test_retry_budget.py tests/test_retry_unlimited.py tests/test_transport_retry.py tests/test_policy_global.py tests/test_policy_integration.py tests/test_bluegraph.py -q
python3 tools/check_contract.py --out /tmp/cc.json
~/.venvs/neko-test/bin/python tools/replay_diff.py
```
