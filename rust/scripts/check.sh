#!/bin/sh
# P1.3 Rust 网关本地检查：cargo check → cargo test → release 构建 → conformance 15 探针子集。
# 用法：sh rust/scripts/check.sh（任意目录均可；脚本自行定位仓库根）。
# 缺 cargo 时不阻断 Python 门禁：打印提示并 exit 0（见 rust/README.md）。
set -eu

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"

if ! command -v cargo >/dev/null 2>&1; then
  echo "cargo 未安装（工具链缺失，跳过 Rust 检查）"
  exit 0
fi

MANIFEST="rust/Cargo.toml"

cargo check --workspace --manifest-path "$MANIFEST"
cargo test --workspace --manifest-path "$MANIFEST"
cargo build --release --manifest-path "$MANIFEST" -p olmr-gateway
python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip,error_unknown_model,error_bad_json,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut,v1beta_models

echo "RUST CHECK OK"
