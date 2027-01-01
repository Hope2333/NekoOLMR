# NET-LAYER — mihomo 出站代理网关托管说明

NekoOLMR 网关（8100）在网络层能力上线后，成为 mihomo 出站代理的**生命周期属主**：
订阅解析 → 配置生成 → 节点池健康 → 进程监管 → 出口核查。mihomo 不再由手写
systemd unit + 脚本维护；legacy unit 降级为 **fallback**（网关接管时自动让位）。

## 接管

1. 网关启动时（`gateway/netctl.py` lifespan 接线）：
   - 写哨兵 `~/.local/share/neko-olmr/net/.gateway-owned`；
   - 从 `config/net.json` 读取 `mihomo_bin` / 端口 / 订阅源，生成配置到
     `~/.local/share/neko-olmr/net/` 并拉起 mihomo（`net/process.py`）。
2. legacy unit `nekorouter-mihomo.service`（`deploy/systemd/`，已降级）带
   `ConditionPathExists=!%h/.local/share/neko-olmr/net/.gateway-owned`——
   哨兵存在时该 unit 的任何 start 都会被 systemd 跳过（实测：condtest 副本
   `ConditionResult=no`，mihomo 未启动）。
3. 生产 cutover（当前**未执行**，由 F3 后统一做）：
   `systemctl --user stop nekorouter-mihomo`（释放 7890/9090）→
   移除 `~/.config/neko-olmr/gateway.env` 中 `NEKO_NET_DISABLED=1` →
   `systemctl --user restart llm-gateway` → 网关接管 mihomo。

## 回滚

```sh
rm ~/.local/share/neko-olmr/net/.gateway-owned
# 可选：恢复 legacy 环境位
echo 'NEKO_NET_DISABLED=1' >> ~/.config/neko-olmr/gateway.env
systemctl --user restart llm-gateway          # 网关降级位（网络层不启动 mihomo）
systemctl --user start nekorouter-mihomo      # legacy mihomo 重新可用（哨兵已删）
```

## 端口表

| 端口 | 用途 | 状态 |
|---|---|---|
| 7890 | mihomo mixed（HTTP+SOCKS），网关/在线后端 `proxy` 指向 | **在用** |
| 7891 | legacy `socks-port` | **已弃用**（`config/net.json` `socks_port: null`；新配置不再生成） |
| 7891+ | 每 binding 独立 listener（NekoRouter 设计基址 `LISTENER_BASE_PORT`） | 按 `bindings` 配置启用 |
| 9090 | mihomo 外部控制器（EC，仅 127.0.0.1） | **在用** |

> 端口冲突裁决：NekoRouter `genconfig` 的 listener 基址 7891 与 legacy socks-port
> 7891 正面冲突——新配置取消 socks-port，listener 独占 7891+（见 t4 双 ValueError 实测）。

## 订阅源与优先级

`config/net.json` → `subscription_sources`（小 priority = 优先）：

1. `flclash`（file，priority 1）：`~/.local/share/com.follow.clash/profiles/342551272508887040.yaml`
   （FlClash 当前 profile，164 节点）
2. `nekorouter`（url，priority 2）：`http://132.226.169.119/clash.yaml`（无 token；
   若上游未来带 token，改由 env 注入，**token 永不入库**）

刷新：`refresh.interval_s=3600` 定时热刷（todo 12）；手动 `POST /api/net/refresh`。

## 运维端点（`/api/net/*`，全量 14 个）

全部委托 `gateway/netctl.py` 单例，**不写 registry**；GET 在降级态 200 + `available:false`，
POST 在降级态 503 + 中文提示（`switch`/`refresh`/`ip` 走显式 503 守卫，其余返回 `{ok:false,error}`）。

| 端点 | 方法 | 语义 |
|---|---|---|
| `/api/net/status` | GET | 总览：可用性/进程/端口/EC/节点计数/出口 |
| `/api/net/nodes` | GET | 节点列表（name/type/alive/delay_ms/selected/group） |
| `/api/net/groups` | GET | 代理组（Selector/URLTest/…）与当前选中项 |
| `/api/net/bindings` | GET | binding 列表：名称/出口节点/监听端口 |
| `/api/net/bindings` | POST | 设置 binding 出口节点（`node` 空串 = DIRECT） |
| `/api/net/logs` | GET | mihomo 日志尾部（`?tail=` 1..2000） |
| `/api/net/subscriptions` | GET | 订阅源 + 最近刷新历史 |
| `/api/net/subscriptions/refresh` | POST | 按源热刷订阅并热载（`source` 可选） |
| `/api/net/probe` | POST | 并发探测节点延迟（`nodes`/`timeout_ms`） |
| `/api/net/switch` | POST | 切换节点（可指定 group） |
| `/api/net/refresh` | POST | 热刷订阅并重载（等价 subscriptions/refresh 的总入口） |
| `/api/net/ip` | POST | 出口 IP 检测 |
| `/api/net/action` | POST | start / stop / restart 网络层 |
| `/api/net/contract-drift` | GET | 只读：registry 声明模型 vs 上游 `/models` 实际（missing/extra） |

## 与 `NEKO_NET_DISABLED` 的关系

| 状态 | 网关行为 |
|---|---|
| `NEKO_NET_DISABLED=1`（当前生产位） | 网络层完全 no-op；`/api/net/*` GET 200+`available:false`、POST 503；`/v1/*` 不受影响 |
| 未设（cutover 后） | 网关启动 mihomo；网络层失效**只降级不传染**——mihomo 崩溃/缺二进制时 `/v1/*` 仍 200 |
| 自愈（todo 13） | 指数退避 3/6/12/30s，`net_restarts` 键计数 |

## nekomo（P3.1）

mihomo v1.19.36 的裁剪 fork（去掉 gvisor/TUN/未用出站协议/传输/插件/sniffer/rule-providers/geodata，
保留 mixed 入站、http+TLS 出站、DIRECT、select 组、dns fake-ip/redir-host、external-controller+secret、
`proxy-providers`（空）、`-t` 校验入口）。

- **仓库**：`https://github.com/Hope2333/nekomo`（GPL-3.0 衍生，保留上游历史）
- **基线**：上游 `MetaCubeX/mihomo` tag `v1.19.36` = commit `d3dadabf36a8bc9b957f3b023e2b41d47cc17cd0`；
  本仓附注标签 `baseline-1.19.36`
- **开关**：设置环境变量 `NEKO_MIHOMO_BIN=<nekomo 二进制路径>` 即切换（既有变量，
  `net/constants.py:24`、`net/preflight.py:62`、`gateway/netctl.py:133` 均已读取；
  **NekoOLMR 零代码改动**）。优先级：`NEKO_MIHOMO_BIN` → 旧名 `NEKOROUTER_MIHOMO_BIN` →
  `constants.MIHOMO_BIN`（默认 `/usr/bin/mihomo`）→ 数据目录 → `PATH`
- **回滚**：`unset NEKO_MIHOMO_BIN`（或显式 `NEKO_MIHOMO_BIN=/usr/bin/mihomo`）即回落生产
  `/usr/bin/mihomo`；网关/生产 mihomo 无需重启以外的任何文件改动
- **当前状态**：默认仍为 `/usr/bin/mihomo`（P3.1 不替换生产二进制）；`NEKO_MIHOMO_BIN` 需在
  网关进程环境中设置（systemd/`gateway.env`）才对网关生效
- **兼容实测（T3，证据 `.omo/evidence/nekomo-go-fork/T3-*.txt`）**：
  - `-t` 校验：`net/genconfig.py` `validate_config(mihomo=...)` 对合成配置 `ok=True`、
    `fallback=False`（fake-ip 原生支持）；fake-ip 被拒场景（输出含 `fake-ip` 子串）两条二进制
    均触发回退 `redir-host` 且复验通过；单次校验 <0.05s（远低于 30s 超时）
  - 启动/就绪：隔离沙盒（`HOME`/`-d`/`-f`/临时端口/随机 secret）`nekomo -d <run> -f <cfg>` 启动，
    `GET /version` 2xx；注意 `/version` 可能在 `/proxies` 初始化完成前即应答（约 0.1s 内就绪），
    就绪后如立即读 `/proxies` 需轮询至 select 组出现
  - controller：`GET /version`、`GET /proxies`（Selector `all`/`now`/`type`）、
    `PUT /proxies/<binding>`（合法节点 2xx；不存在节点 400 不静默成功）、
    `GET /proxies/<name>/delay`（`{"delay": <number>}`）、`PUT /configs?force=true`（`path` 必须位于
    `-d` home 目录内）、`GET /proxies/{name}`、`GET /connections` 全部通过；`net/nodeguard.py`
    `L1Probe`/`L2Probe`/`NodeGuard.refresh` 注入临时实例通过
