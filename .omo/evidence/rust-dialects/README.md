# rust-dialects 证据索引（P1.3）

计划：`.omo/plans/rust-dialects.md`（T1–T5，F1–F3）。
基线：`git rev-parse --short HEAD` = `a985e98`（T5 采集时；T1–T4 实现提交 `cf1a8d7`/`d886c03` 等已合入）。
工作区既有 `M gateway/registry.json`（其它会话）与未跟踪的其它 `.omo/evidence/*` 未触碰。

## T5（2027-01-02，本机实跑）

| 文件 | 命令 | 退出码 / 关键行 | 结论 |
|---|---|---|---|
| `T5-check-sh.txt` | `sh rust/scripts/check.sh` | `EXIT=0`，末行 `RUST CHECK OK`；`SUMMARY total=15 passed=15 failed=0` | 一键脚本（check → test → release build → conformance 15 探针）全过 |
| `T5-conformance-rust.json` | `python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip,error_unknown_model,error_bad_json,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut,v1beta_models --json-out …` | `SUMMARY total=15 passed=15 failed=0`，exit 0 | Rust 15/15 |
| `T5-conformance-python.json` | `~/.venvs/neko-test/bin/python tools/conformance.py --impl python --only <同 15 条> --json-out …` | `SUMMARY total=15 passed=15 failed=0`，exit 0 | Python 对照组 15/15 |
| `T5-conformance-rust-full.json` | `python3 tools/conformance.py --impl rust --json-out …` | exit 1（预期）；`SUMMARY total=22 passed=15 failed=7`；failed 集合 = `{net_status, ui_analysis, ui_billing, ui_metrics, ui_metrics_history, ui_settlement, ui_storage}` | 7 个预期失败 id（归 P1.5/P2），无额外失败 |
| `T5-pytest.txt` | `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_conformance.py tests/test_gp_scope.py tests/test_anthropic_tools.py tests/test_media_only_chat.py -q` | `42 passed, 1 warning`，`EXIT=0` | Python 门禁全绿 |
| `T5-rss.txt` | `rust/target/release/olmr-gateway --config gateway/registry.json --port 8299 & sleep 1; ps -o rss= -p $!; kill $!` | `RSS_KIB=5840`（上限 98304 KiB） | 空闲 RSS 5.7 MiB < 96 MiB（A9） |

其它验收（未单独落文件，实跑输出）：
- `~/.venvs/neko-test/bin/python tools/route_inventory.py --check` → `OK: routes.json 一致（count=89, decorator_lines=91）`，exit 0。
- `~/.venvs/neko-test/bin/python tools/export_contract.py --check` → `[check] OK：contracts/fixtures 与重新生成结果逐字节一致`，exit 0。
- `grep -c "v1beta_models" rust/scripts/check.sh` → `1`。
- 结束后 `ss -ltn | grep 8199` 无残留；`pgrep -x olmr-gateway` 无进程。
- 保护路径未改动：`git diff --stat -- contracts/schemas contracts/fixtures contracts/routes.json contracts/conformance/probes.json contracts/conformance/registry.json tools/conformance.py` 为空；`gateway/registry.json` 的 `M` 为采集前既有改动。

## T1–T4（实现已合入，T5 补采证据）

| 文件 | 命令 | 退出码 / 关键行 | 结论 |
|---|---|---|---|
| `T1-cargo-test.txt` | `cargo test --manifest-path rust/Cargo.toml -p olmr-gateway --test dialect_errors --test gp_scope` | `EXIT=0`，10 passed + 13 passed | 多方言错误形状 + GP 作用域/团组选择全绿 |
| `T2-cargo-test.txt` | `cargo test --manifest-path rust/Cargo.toml -p olmr-gateway --test gemini --test gp_mirror` | `EXIT=0`，15 passed + 11 passed | `/v1beta/*` Gemini + `/GP` 镜像全绿 |
| `T2-conformance-v1beta.json` | `python3 tools/conformance.py --impl rust --only v1beta_models --json-out …` | `SUMMARY total=1 passed=1 failed=0`，exit 0 | `v1beta_models` 探针绿 |
| `T3-cargo-test.txt` | `cargo test --manifest-path rust/Cargo.toml -p olmr-gateway --test completions --test responses` | `EXIT=0`，11 passed + 11 passed | `/v1/completions` + `/v1/responses` 全绿 |
| `T4-cargo-test.txt` | `cargo test --manifest-path rust/Cargo.toml -p olmr-gateway --test anthropic --test count_tokens` | `EXIT=0`，16 passed + 7 passed | `/v1/messages`（tools + 流式）+ `count_tokens` 全绿 |

## 环境与口径

- `--impl python` 与 `tools/route_inventory.py` / `tools/export_contract.py` 必须用 `~/.venvs/neko-test/bin/python`（系统 `python3` 缺依赖）；`--impl rust` 用系统 `python3` 即可（运行器纯 stdlib）。
- 本机 `cargo 1.101.0`（系统包，无 `rustup`）；**交叉目标未在本计划验证**（musl/darwin/windows 仅 CI 项）。
- `completions` / `responses` / `messages`（含 `count_tokens`）不在 conformance 探针内，以 `rust/crates/olmr-gateway/tests/{completions,responses,anthropic,count_tokens}.rs` 单测 + Python 转换函数对照为证。
- 证据无真密钥：`grep -riE 'sk-[a-z0-9]{8,}' .omo/evidence/rust-dialects/` 无命中。
- 文档改动：`rust/scripts/check.sh`（`--only` 15 条 + 注释）、`contracts/conformance/README.md`（范围段 + 示例）、`rust/README.md`（新增「P1.3 范围」段，不删既有）。

## 复现命令

```sh
sh rust/scripts/check.sh
python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip,error_unknown_model,error_bad_json,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut,v1beta_models
~/.venvs/neko-test/bin/python tools/conformance.py --impl python --only health,root,v1_models,etag_304,ui_overview,gzip,error_unknown_model,error_bad_json,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut,v1beta_models
python3 tools/conformance.py --impl rust
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_conformance.py tests/test_gp_scope.py tests/test_anthropic_tools.py tests/test_media_only_chat.py -q
~/.venvs/neko-test/bin/python tools/route_inventory.py --check
~/.venvs/neko-test/bin/python tools/export_contract.py --check
```
