#!/bin/sh
# P2.4 T2 Go 平台门禁脚本（仿 rust/scripts/check.sh 风格；CI 与本地同命令）。
#
# 步骤：① gofmt -l 清零 → ② go vet ./... → ③ go test ./... -count=1 →
#       ④ 六目标交叉构建 olmr-netctl + olmr-capctl 到 dist/<os>_<arch>/
#       （构建命令与 .github/workflows/ci.yml go-net 六目标循环同形，
#       CGO_ENABLED=0 -trimpath -ldflags "-s -w"）→
#       ⑤ stripped-PATH 降级冒烟（断言 JSON 可解析、顶层三键、11 能力键、
#       每 probe available==false 或（linux 且 id==fs_mounts））→
#       ⑥ ~/.venvs/neko-test/bin/python tools/compare_capabilities.py --check
#       （P2.4 T3 未合入前以 -f 守卫跳过；合入后必跑）→
#       ⑦ echo PLATFORM CHECK OK。
#
# 用法：sh go/scripts/platform-check.sh（任意目录均可；脚本自行定位仓库根）。
# 只写被 gitignore 的 go/dist/ 与 mktemp 临时目录；不安装服务、不碰
# ~/.local/share/，无网络操作。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
GO_DIR="$ROOT/go"
cd "$GO_DIR"

# ① gofmt：任何未格式化文件即失败
UNFMT="$(gofmt -l .)"
if [ -n "$UNFMT" ]; then
  echo "platform-check: gofmt -l 非空，需先 gofmt -w：" >&2
  printf '%s\n' "$UNFMT" >&2
  exit 1
fi
echo "gofmt ok"

# ② go vet
go vet ./...
echo "go vet ok"

# ③ 全模块测试
go test ./... -count=1
echo "go test ok"

# ④ 六目标交叉构建（T2 白名单：olmr-netctl + olmr-capctl；
#    olmr-gateway 由 P2.3 的 build.sh/CI 循环负责，本脚本不重建它）
for os in linux darwin windows; do
  for arch in amd64 arm64; do
    ext=""
    if [ "$os" = "windows" ]; then
      ext=".exe"
    fi
    for cmd in olmr-netctl olmr-capctl; do
      out="dist/${os}_${arch}/${cmd}${ext}"
      mkdir -p "dist/${os}_${arch}"
      CGO_ENABLED=0 GOOS="$os" GOARCH="$arch" go build -trimpath -ldflags "-s -w" -o "$out" "./cmd/$cmd"
      test -f "$out"
    done
  done
done
echo "6 targets x 2 binaries ok"

# ⑤ stripped-PATH 降级冒烟：剥离 PATH 后跑能力探测，必须 exit 0 且 11 键
#    全降级（linux 下 fs_mounts 读 /proc/mounts + Statfs，不依赖 PATH，
#    是唯一允许的 available==true）。另把 NEKO_REPO_ROOT 钉到空目录，
#    使 paddle_worker 等「文件存在性」探测一并降级——在配置了 paddle 的
#    宿主上断言仍确定性成立（CI 机器无 paddle 配置，行为一致）。
EMPTY="$(mktemp -d)"
FAKE_ROOT="$(mktemp -d)"
trap 'rm -rf "$EMPTY" "$FAKE_ROOT"' EXIT
go build -o "$EMPTY/capctl" ./cmd/olmr-capctl
PATH="$EMPTY" NEKO_REPO_ROOT="$FAKE_ROOT" "$EMPTY/capctl" capabilities --all --json > "$EMPTY/snapshot.json"
python3 - "$EMPTY/snapshot.json" <<'PY'
import json, sys
host_linux = sys.platform.startswith("linux")
with open(sys.argv[1]) as f:
    d = json.load(f)
assert set(d) == {"schema_version", "platform", "capabilities"}, "top-level keys"
caps = d["capabilities"]
assert len(caps) == 11, f"expected 11 capabilities, got {len(caps)}"
for cid, p in caps.items():
    if p["available"]:
        assert host_linux and cid == "fs_mounts", \
            f"{cid} unexpectedly available under stripped PATH"
print("stripped-PATH degradation ok")
PY

# ⑥ Python↔Go 对拍守卫（T3 合入后 -f 必真，脚本自动跑满）
if [ -f "$ROOT/tools/compare_capabilities.py" ]; then
  "$HOME/.venvs/neko-test/bin/python" "$ROOT/tools/compare_capabilities.py" --check
else
  echo "compare_capabilities.py 未合入（T3 守卫跳过）"
fi

# ⑦
echo "PLATFORM CHECK OK"
