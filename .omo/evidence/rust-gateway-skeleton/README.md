# rust-gateway-skeleton 证据索引（P1.1）

计划：`.omo/plans/rust-gateway-skeleton.md`（T1–T5，F1–F3）。
基线：`git rev-parse --short HEAD` 见各 T*.txt 头部（T5 采集时 HEAD = `d176f28`）。
工作区既有 `M gateway/registry.json` 与未跟踪 `.omo/evidence/*` 未触碰。

## T5（2027-01-02，本机实跑）

| 文件 | 命令 | 退出码 / 关键行 | 结论 |
|---|---|---|---|
| `T5-cargo-check.txt` | `cargo check --workspace --manifest-path rust/Cargo.toml` | `EXIT=0`，`Finished dev profile` | 全工作区检查通过 |
| `T5-cargo-test.txt` | `cargo test --workspace --manifest-path rust/Cargo.toml` | `EXIT=0`，全部 `test result: ok` | 单测全绿（olmr-registry + olmr-gateway lib/integration） |
| `T5-check.txt` | `sh rust/scripts/check.sh` | `EXIT=0`，末行 `RUST CHECK OK` | 一键脚本：check → test → release build → conformance 6 探针全过 |
| `T5-conformance-rust.json` | `python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip --json-out …` | `SUMMARY total=6 passed=6 failed=0`，exit 0 | P1.1 只读探针子集 6/6 |
| `T5-file-ldd.txt` | `file` / `ldd rust/target/release/olmr-gateway` | 本机产物为 **动态 glibc**（`ELF 64-bit LSB pie executable, x86-64 … dynamically linked … not stripped`） | 如实记录：本机无 rustup，无法装 musl 目标；静态断言仅在 CI 的 musl 项执行 |
| `T5-ci-matrix.txt` | `.github/workflows/ci.yml` 新增 `rust-skeleton` job 原文 | `git diff --stat` = 64 行新增 / 0 行删除；`yaml.safe_load` 通过，jobs = `ci, platform-capabilities, rust-skeleton`，matrix 5 项 | 仅新增 job，既有 job 未改动 |

YAML 校验：`~/.venvs/neko-test/bin/python -c "import yaml; d=yaml.safe_load(open('.github/workflows/ci.yml')); …"` → exit 0，`rust-skeleton` matrix 5 项（`x86_64-unknown-linux-musl`、`aarch64-unknown-linux-musl`（linker `aarch64-linux-gnu-gcc`）、`aarch64-apple-darwin`（macos-14）、`x86_64-apple-darwin`（macos-13）、`x86_64-pc-windows-msvc`（`continue-on-error: true`））；`grep -c "statically linked" .github/workflows/ci.yml` = 2。

**CI 未在本机执行**（无 GitHub Actions runner）；Windows 项为 best-effort（`continue-on-error: true`）。
CI 的 musl 静态断言：`file <bin> | grep -q 'statically linked'` 与 `ldd <bin> 2>&1 | grep -q 'not a dynamic executable'`（计划 §1 目标 5 的「ldd 报 not a dynamic executable」口径；T5 行内 `! ldd … | grep -q` 与括号注释矛盾，按目标 5 取正向断言）。CI 不含 `systemctl`/`launchctl`/`schtasks`。

本地验证未做交叉目标编译（`which rustup` 空）；`cargo fmt --check` / `clippy` 未纳入 `check.sh`（计划 T5 未要求，且本机无 rustup 组件管理）。

## T1–T4（既有，2026-12-29）

| 文件 | 内容 |
|---|---|
| `T1.txt` | 工作区骨架 + registry 快照/热读：`cargo check` 0；`olmr-registry` 8 passed；直接依赖 serde/serde_json；`rust/DEPS.md` 落盘 |
| `T2.txt` | `/health` `/` `/v1/models` + 弱 ETag：olmr-gateway 10 + 7 passed、olmr-registry 8 passed；conformance 4/4；直接依赖 axum/tokio/serde/serde_json/sha1 |
| `T3.txt` | 静态 `/ui` `/outputs` + overview 骨架 + gzip：lib 10 + readonly_api 7 + static_and_overview 14 + registry 8 passed；conformance 6/6；`contracts/` 零改动；flate2 纯 Rust |
| `T4.txt` + `T4-conformance-rust.json` / `T4-conformance-python.json` / `T4-conformance-rust-full.json` | `--impl rust` 接入：rust 子集 6/6、python 对照组 6/6、全量 22 条 6 passed / 16 failed（失败集 == 非 P1.1 的 16 个探针）；pytest `tests/test_conformance.py` 16 passed；`route_inventory --check`、`export_contract --check` exit 0 |

## 复现命令

```sh
sh rust/scripts/check.sh
python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip
```
