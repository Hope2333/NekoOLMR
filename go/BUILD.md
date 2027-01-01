# go/BUILD.md

> 由 `go/scripts/build.sh` 生成；重跑脚本即刷新本文件。

```text
go version: go version go1.27.5-X:nodwarf5 linux/amd64
GOOS/GOARCH: linux/amd64 linux/arm64 darwin/amd64 darwin/arm64 windows/amd64 windows/arm64
build: CGO_ENABLED=0 GOOS=$os GOARCH=$arch go build -trimpath -ldflags "-s -w" -o "$out" ./cmd/olmr-netctl
```

产物位于 `go/dist/<os>_<arch>/olmr-netctl[.exe]`，校验和见 `go/dist/SHA256SUMS`（`dist/` 不入库）。
