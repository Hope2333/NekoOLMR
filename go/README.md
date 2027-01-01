# go/ — NekoRouter net 层 Go 移植（P2.1）

Python `net/` 的逐包 Go 移植，作为 **库 + CLI** 与 Python 实现并存，**不接管生产**。
生产权威仍是 Python `net/`（网关 8100 的 mihomo 生命周期属主）；切换点见计划 P2.3/P4。
回滚路径：删除 `go/` 与 CI 中的 `go-net` job 即可，Python 侧零改动。

## 结构

```
go/
  cmd/olmr-netctl/       # 独立 CLI（库 + CLI 并存；不碰生产配置，除非显式传路径）
  net.go                 # 公共入口（版本/能力常量）
  internal/
    constants/           # 常量（端口/地址/路径/超时）
    store/               # config.yaml / state.json 读写与校验（net/store.py）
    linkparser/          # 分享链接 / 节点 YAML 解析（net/linkparser.py）
    genconfig/           # mihomo 配置生成 + 最小 YAML 发射器（net/genconfig.py）
    ipcheck/             # IP 段检查（net/ipcheck.py）
    nodeguard/           # 节点守卫（net/nodeguard.py）
    subscriptions/       # 订阅解析/更新（net/subscriptions.py）
    preflight/           # 启动前检查（net/preflight.py）
    process/             # 进程管理（unix/windows 分文件，net/process.py）
    supervisor/          # mihomo 监管（net/supervisor.py）
    ctlclient/           # mihomo REST 客户端（net/ctlclient.py）
    log/                 # 日志（net/log.py）
    deep/                # 深探（net/deep.py）
  scripts/build.sh       # 六目标交叉构建（CGO_ENABLED=0）
  ci/go-net-job.yml      # CI go-net job 草稿（待合并进 .github/workflows/ci.yml jobs:）
  # ADR 在仓库根 docs/ADR-0001-yaml-dependency.md（跨 go/ 与 Python net/ 的依赖决策）
  BUILD.md               # build.sh 生成的 go version + 命令记录
  testdata/              # golden fixtures（由 tools/export_net_goldens.py 导出）
```

## 模块映射（Python → Go）

| Python `net/` | Go 包 | 备注 |
|---|---|---|
| `constants.py` | `internal/constants` | 常量逐项对照 |
| `store.py` | `internal/store` | config/state 读写、校验、state.json 确定性编码 |
| `linkparser.py` | `internal/linkparser` | 分享链接解析 + 节点字典 → mihomo proxy |
| `genconfig.py` | `internal/genconfig` | 配置生成；`render_yaml` 用手写发射器保证与 PyYAML 逐字节一致 |
| `ipcheck.py` | `internal/ipcheck` | |
| `nodeguard.py` | `internal/nodeguard` | |
| `subscriptions.py` | `internal/subscriptions` | |
| `preflight.py` | `internal/preflight` | 依赖检查改为 `go list`/模块探测 |
| `process.py` | `internal/process` | 平台分文件 `platform_unix.go` / `platform_windows.go` |
| `supervisor.py` | `internal/supervisor` | |
| `ctlclient.py` | `internal/ctlclient` | mihomo REST 客户端 |
| `log.py` | `internal/log` | |
| `deep.py` | `internal/deep` | |

## 构建

```bash
cd go
go vet ./...
go test ./... -count=1
CGO_ENABLED=0 go build ./...
bash scripts/build.sh        # 六目标交叉构建 → go/dist/<os>_<arch>/olmr-netctl[.exe] + SHA256SUMS
```

`scripts/build.sh` 会同时刷新 `go/BUILD.md`（记录 `go version` 与命令）。`go/dist/` 已由 `go/.gitignore` 忽略。

## CLI：`olmr-netctl`

```
omlr-netctl genconfig --config <path> --state <path> [--ports k=v[,k=v]] [--enhanced-mode fake-ip|redir-host]
omlr-netctl genconfig < input.json       # 双跑 stdin 模式：{"config","state","ports","enhanced_mode"}
omlr-netctl validate-config <path>       # store.ValidateConfig，通过打印 ok
omlr-netctl parse-links <file|-> [--json]  # 默认输出 proxies: YAML 段；--json 输出完整结果
omlr-netctl state show <path>            # 只读，按 Python json.dumps(sort_keys=True, indent=2) 规范输出
```

- 只有 `genconfig` 显式传 `--config/--state` 时才读磁盘文件；未传时从 stdin 读 JSON，不触碰生产目录。
- `validate-config` / `state show` 只读；`state show` 不创建缺失文件。
- 退出码：0 成功；1 校验/解析/IO 失败（错误打到 stderr）；2 用法错误。

## 与 Python 的双跑对比

```bash
bash tools/compare_net_goldens.sh
```

依次执行：`tools/export_net_goldens.py --check`（golden 未漂移）→ `go test ./... -count=1`（全部 golden 断言）→
3 组实时输入（模板配置 / 双节点双绑定 / 端口覆盖+redir-host）上 Python `generate_config+render_yaml` 与
Go CLI 输出 `cmp` 逐字节一致。

## 依赖

唯一第三方依赖 `gopkg.in/yaml.v3 v3.0.1`（MIT/Apache-2.0），理由与退出条件见 `../docs/ADR-0001-yaml-dependency.md`。
CI 断言 `go list -m all` 第三方模块数 ≤ 3。
