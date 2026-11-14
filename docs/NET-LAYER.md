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

## 与 `NEKO_NET_DISABLED` 的关系

| 状态 | 网关行为 |
|---|---|
| `NEKO_NET_DISABLED=1`（当前生产位） | 网络层完全 no-op；`/api/net/*` GET 200+`available:false`、POST 503；`/v1/*` 不受影响 |
| 未设（cutover 后） | 网关启动 mihomo；网络层失效**只降级不传染**——mihomo 崩溃/缺二进制时 `/v1/*` 仍 200 |
| 自愈（todo 13） | 指数退避 3/6/12/30s，`net_restarts` 键计数 |
