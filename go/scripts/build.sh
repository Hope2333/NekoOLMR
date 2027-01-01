#!/usr/bin/env bash
# Cross-build omlr-netctl for 3 OS x 2 arch (P2.1 T5).
#
# Usage: bash go/scripts/build.sh
# Output: go/dist/<os>_<arch>/olmr-netctl[.exe] + go/dist/SHA256SUMS
# Also regenerates go/BUILD.md with the go version and exact commands used.
#
# Pure Go (CGO_ENABLED=0): no external runtime dependencies.
set -euo pipefail

GO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$GO_DIR"

OUT_DIR="dist"
TARGETS=(
  "linux amd64"
  "linux arm64"
  "darwin amd64"
  "darwin arm64"
  "windows amd64"
  "windows arm64"
)

rm -rf "$OUT_DIR"
mkdir -p "$OUT_DIR"

GO_VERSION="$(go version)"
BUILD_CMD='CGO_ENABLED=0 GOOS=$os GOARCH=$arch go build -trimpath -ldflags "-s -w" -o "$out" ./cmd/olmr-netctl'

for target in "${TARGETS[@]}"; do
  read -r os arch <<<"$target"
  dir="$OUT_DIR/${os}_${arch}"
  mkdir -p "$dir"
  bin="olmr-netctl"
  if [ "$os" = "windows" ]; then
    bin="olmr-netctl.exe"
  fi
  out="$dir/$bin"
  CGO_ENABLED=0 GOOS="$os" GOARCH="$arch" go build -trimpath -ldflags "-s -w" -o "$out" ./cmd/olmr-netctl
  if [ ! -f "$out" ]; then
    echo "build.sh: 缺少产物 $out" >&2
    exit 1
  fi
  echo "built $out"
done

(
  cd "$OUT_DIR"
  if command -v sha256sum >/dev/null 2>&1; then
    find . -type f -name 'olmr-netctl*' | LC_ALL=C sort | xargs sha256sum > SHA256SUMS
  else
    find . -type f -name 'olmr-netctl*' | LC_ALL=C sort | xargs shasum -a 256 > SHA256SUMS
  fi
)
echo "checksums: $GO_DIR/$OUT_DIR/SHA256SUMS"

# BUILD.md: 记录 go version 与构建命令（确定性内容，不含时间戳）。
{
  echo "# go/BUILD.md"
  echo
  echo "> 由 \`go/scripts/build.sh\` 生成；重跑脚本即刷新本文件。"
  echo
  echo '```text'
  echo "go version: $GO_VERSION"
  echo "GOOS/GOARCH: linux/amd64 linux/arm64 darwin/amd64 darwin/arm64 windows/amd64 windows/arm64"
  echo "build: $BUILD_CMD"
  echo '```'
  echo
  echo "产物位于 \`go/dist/<os>_<arch>/olmr-netctl[.exe]\`，校验和见 \`go/dist/SHA256SUMS\`（\`dist/\` 不入库）。"
} > BUILD.md

echo "6 targets ok"
