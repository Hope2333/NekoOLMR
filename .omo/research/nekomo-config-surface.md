# P3.1 前置研究：nekomo 配置面与节点协议清单

- 仓库：`~/Projects/NekoOLMR`，HEAD `200e3af`
- 取证时间：2026-12-28
- 范围：只读调查（读源码 + 读现有运行态配置 + 进程/端口快照），未改任何配置/服务
- 脱敏约定：节点名、服务器地址、密码/密钥、订阅 URL 一律不落盘；本文中地址写作 `<redacted>`，binding/组/监听器名写作 `<binding>`。唯一出现的 `://` 是本机控制端点 `http://127.0.0.1:9090`（自检见文末）。

---

## 1. mihomo 二进制现状

### 1.1 二进制（实测）

| 项 | 值 |
|---|---|
| 路径 (`which mihomo`) | `/usr/bin/mihomo` |
| 权限/属主 | `-rwxr-xr-x root root`（mtime 2026-10-22 04:48） |
| 大小 | `61418104` 字节（约 58.6 MiB） |
| sha256 | `216d50c9675261b0e2ac54180477042936b81c4614ad0a1cf84989829a228ee6` |
| `mihomo -v` | `Mihomo Meta 1.19.33 linux amd64 with go1.27.3-X:nodwarf5 2026-10-21 20:48:37+00:00` |
| build tags | `Use tags: with_gvisor` |

证据：命令输出见本会话；版本行与 tags 来自 `mihomo -v`。

### 1.2 运行进程（实测）

- `pgrep -af mihomo` → `pid=370916`，命令行：
  `/usr/bin/mihomo -d /home/miao/.local/share/neko-olmr/net/run -f /home/miao/.local/share/neko-olmr/net/run/mihomo.yaml`
- 监听（`ss -ltnp`）：
  - `127.0.0.1:7890`（fd=8）—— mixed-port
  - `127.0.0.1:7891`（fd=6）—— binding listener
  - `127.0.0.1:9090`（fd=3）—— external-controller
- 内存：`ps -o rss= -p 370916` → **40812 KB**（约 39.9 MiB；对照迁移草案 A9 的「空闲 ≤6 MiB」目标差距明显，见 §6）
- 启动命令构造：`net/process.py:224` `cmd = [str(binary), "-d", str(run_dir), "-f", str(config_path), *extra_args]`；配置校验命令：`net/genconfig.py:262-267` `mihomo -t -d <run> -f <config>`（30s 超时）。

---

## 2. NekoOLMR net 配置面

### 2.1 `net/genconfig.py` 生成的 yaml 顶层键与结构

`generate_config()` 返回的字典（`net/genconfig.py:216-237`），键序即写盘顺序（`sort_keys=False`，`render_yaml` `net/genconfig.py:239-242`）：

| 顶层键 | 结构/值 | 出处 |
|---|---|---|
| `bind-address` | `127.0.0.1`（全局兜底） | `net/genconfig.py:65,217` |
| `mixed-port` | `7890` | `net/genconfig.py:60,218` |
| `external-controller` | `127.0.0.1:9090` | `net/genconfig.py:61,219` |
| `secret` | `state["secret"]`（64 位 hex） | `net/genconfig.py:220`；生成见 `net/store.py:596-602,606-609` |
| `geo-auto-update` | `false` | `net/genconfig.py:221` |
| `mode` | `"rule"` | `net/genconfig.py:222` |
| `log-level` | `"info"` | `net/genconfig.py:223` |
| `ipv6` | `false` | `net/genconfig.py:224` |
| `dns` | `{enable: true, nameserver: [223.5.5.5, 119.29.29.29], ipv6: false, enhanced-mode: fake-ip|redir-host}` | `net/genconfig.py:63,225-230`；`fake-ip` 不被支持时回退 `redir-host` 重生成并复验（`net/genconfig.py:289-305`） |
| `proxies` | 列表：直接透传 store `nodes[]` 的 `_mihomo` 字典（缺省取 `item` 本身） | `net/genconfig.py:179` |
| `proxy-groups` | 每 binding 一个 `{name: <binding>, type: select, proxies: ["DIRECT", *全部节点名]}`；binding 名与节点名冲突则报错 | `net/genconfig.py:183-189` |
| `proxy-providers` | 每 subscription 一个 `provider-<i>: {type: http, url, interval: 86400}`（当前 subscriptions 为空 → `{}`） | `net/genconfig.py:64,207-214` |
| `rules` | `["MATCH,GLOBAL"]` | `net/genconfig.py:234-235` |
| `listeners` | 每 binding 一个 `{name: <binding>, type: mixed, port: 7891+i, listen: 127.0.0.1, bind-address: 127.0.0.1, udp: true, proxy: <binding>}` | `net/genconfig.py:191-205`；端口分配 `net/genconfig.py:126-148` |

补充：
- 头部注释写入 fake-ip 语义与「所有监听显式 127.0.0.1」安全红线（`net/genconfig.py:72-79`）。
- 落盘：目录 0700、文件 0600、原子替换（`net/genconfig.py:68-69,102-124,244-256`），路径缺省 `STATE_DIR/run/mihomo.yaml`（`net/genconfig.py:253`，`STATE_DIR = ~/.local/share/neko-olmr/net` 见 `net/constants.py`）。
- 顶层没有 `tun`、`sniffer`、`rule-providers`、`hosts`、`geodata-mode`、`profile` 等键（代码未写，实测 yaml 亦无）。

### 2.2 现有 store 配置 `~/.local/share/neko-olmr/net/config.yaml`（只报结构）

- 大小 35617 字节；顶层键 12 个：`router, models, bindings, nodes, subscriptions, api_keys, attach, health, privacy, logging, cache, notify`
- `nodes`：list，161 项；每项外层键 `_mihomo, name, source`；`_mihomo` 键 `name, port, server, skip-cert-verify, sni, tls, type`
- `bindings`：dict，1 项；值键 `node`（1 个 binding）
- `subscriptions`：list，0 项；`api_keys`：list，0 项
- `router` 键：`listen, port, retry, translate_responses, passthrough_session_header`（值：127.0.0.1:8317，retry 2）
- `attach` 键：`port, path`；`health` 键：`probe_interval, pool_size, muse_probe, ip_ttl, free_tier_rotate_ttl`；`privacy` 键：`https_only, body_variation, per_ip_sessions, redact_logs`

### 2.3 现有运行态 yaml `~/.local/share/neko-olmr/net/run/mihomo.yaml`（只报结构与计数）

- 大小 28456 字节，权限 0600（目录 `run/` 0700）
- 顶层键 14 个：`bind-address, mixed-port, external-controller, secret, geo-auto-update, mode, log-level, ipv6, dns, proxies, proxy-groups, proxy-providers, rules, listeners`
- 实际值：`bind-address=127.0.0.1`、`mixed-port=7890`、`external-controller=127.0.0.1:9090`、`secret` 长度 64（值脱敏）、`geo-auto-update=false`、`mode=rule`、`log-level=info`、`ipv6=false`
- `dns`：`{enable: true, nameserver: [223.5.5.5, 119.29.29.29], ipv6: false, enhanced-mode: fake-ip}`
- `proxies`：list，161 项（字段见 §3）
- `proxy-groups`：list，1 项：`{name: <binding>, type: select, proxies: 162 项}`（`DIRECT` + 161 节点）
- `proxy-providers`：dict，0 项（`{}`）
- `rules`：list，1 项：`["MATCH,GLOBAL"]`
- `listeners`：list，1 项：`{name: <binding>, type: mixed, port: 7891, listen: 127.0.0.1, bind-address: 127.0.0.1, udp: true, proxy: <binding>}`
- 同目录 `run/state.json` 键：`msg_seq, secret, sessions, usage`（`secret` 长度 64，值脱敏；`sessions={}`、`usage={bindings:{}, models:{}}`）
- 同目录 `run/subscription-history.jsonl`：2 条记录，字段 `ts, source, total, alive, reload, error`；两条均 `total=161, alive=161, reload=hot, error=null`，`source=flclash`
- `net/mihomo/` 目录为空（无额外缓存配置）

---

## 3. 节点协议清单（去重统计，已脱敏）

数据源：`~/.local/share/neko-olmr/net/run/mihomo.yaml` 的 `proxies`（与 store `config.yaml` 的 `nodes[]._mihomo` 一致，均 161 项）。

### 3.1 `type` 计数

| type | 数量 | 占比 |
|---|---|---|
| `http` | **161** | 100% |
| `vless` / `vmess` / `trojan` / `ss` / `ssr` / `hysteria2` / `tuic` / `anytls` / `socks5` / `wireguard` | 0 | 0% |

结论：当前配置全部是 **HTTP 代理（type=http）+ TLS**，没有 vless/vmess/trojan/ss/hysteria2 等。

### 3.2 字段出现次数（keys union）

| 字段 | 出现次数 |
|---|---|
| `name` | 161 |
| `type` | 161 |
| `server` | 161（值一律 `<redacted>`） |
| `port` | 161 |
| `tls` | 161 |
| `skip-cert-verify` | 161 |
| `sni` | 161 |

### 3.3 能力标志计数

| 标志 | 出现/取值 |
|---|---|
| `tls` | `true` × 161 |
| `skip-cert-verify` | `true` × 161 |
| `sni` | 存在 × 161 |
| `ws-opts` / `grpc-opts` / `network` | 0 |
| `reality` / `reality-opts` | 0 |
| `plugin` / `plugin-opts` | 0 |
| `obfs` / `obfs-password` | 0 |
| `flow` / `client-fingerprint` / `udp` / `alpn` / `servername` | 0 |

### 3.4 warp / 直接节点

- `proxies` 中无 warp、无 `DIRECT` 节点项（`DIRECT` 只作为 selector 组 `proxies` 列表的首项出现，1 次）。
- 无 `proxy-providers` 条目。

### 3.5 导入侧支持面（对照，非当前节点）

`net/linkparser.py` 声明 `SUPPORTED_SCHEMES = ("vmess", "vless", "ss", "ssr", "trojan", "hysteria2", "tuic")`（`net/linkparser.py:159`），即「未来订阅可能出现」的协议集合；但**当前 store/运行态中这些类型的节点数为 0**。

---

## 4. 节点协议等价的边界（P3.3 Rust 实现边界）

按 §3 实测，NekoOLMR 当前实际用到的出站协议/特性集合：

1. **出站代理类型**：仅 `http`，且固定带 `tls: true`、`sni`、`skip-cert-verify: true`（即 HTTPS 代理 / HTTP CONNECT over TLS）。
2. **内置出站**：`DIRECT`（selector 组兜底 + `MATCH,GLOBAL` 规则路径依赖 GLOBAL 选择器）。
3. **入站**：`mixed`（listener，`udp: true`，127.0.0.1:7891）+ `mixed-port` 7890（mihomo 对 mixed 端口同时接受 HTTP/SOCKS）。
4. **路由**：`mode: rule` + 单条 `rules: ["MATCH,GLOBAL"]`（全部流量走 GLOBAL 选择器）；无 rule-providers、无自定义规则列表。
5. **代理组**：`type: select`，选项 `DIRECT` + 全量节点。
6. **DNS**：`enhanced-mode: fake-ip`（回退候选 `redir-host`），`nameserver` 两个国内公共 DNS，`ipv6: false`。
7. **控制面**：external-controller 127.0.0.1:9090 + `secret` Bearer（见 §5）。
8. **订阅/provider**：`proxy-providers` 为空；订阅刷新走 `net/subscriptions.py` 自行拉取并写 store，不经 mihomo provider。
9. **未使用特性**（当前配置面为零）：TUN/utun、gvisor、sniffer、rule-providers、geodata 规则集、vmess/vless/trojan/ss/ssr/hysteria2/tuic/anytls、reality、ws/grpc 传输、plugin/obfs。

待确认点（标「待 P3.1 实测」）：
- 「未来订阅」是否会出现 `net/linkparser.py:159` 支持的 7 种协议——需 P3.1 从实际订阅源拉取并统计，或由用户裁定边界；当前证据只能证明运行态 161 个节点全是 `http`。
- `mihomo` 对 `http` + `tls: true` 的具体实现语义（是否支持 HTTP/2、CONNECT 行为、UDP over HTTP 代理是否可用——listener 写了 `udp: true` 但 http 代理是否承载 UDP 需实测）。

---

## 5. external-controller 使用面

### 5.1 鉴权与 secret 来源

- 客户端：`MihomoClient`（`net/ctlclient.py:30-106`），同步 urllib，5s 超时（`net/ctlclient.py:25`）。
- 鉴权：`Authorization: Bearer <secret>`（`net/ctlclient.py:39-45`），仅当 secret 非空时加头。
- secret 来源：`store.load_state()["secret"]`，由 `net/store.py:596-602,606-609` 一次生成（32 字节 → 64 hex）并持久化在 `STATE_DIR/run/state.json`；调用方注入：
  - `gateway/netctl.py:219-222` `_client()`：`secret = store.load_state(self._state_path)["secret"]`
  - `gateway/netctl.py:162` 启动就绪轮询
  - `net/process.py:150-153` 默认读 `STATE_DIR/run/state.json`
  - `net/subscriptions.py:474-476` 热载 client
  - `gateway/gateway.py:2286` 定时订阅热刷传 `secret=str(state.get("secret", ""))`
- base URL：`net/constants.py` `EC_URL = "http://127.0.0.1:9090"`；`net/ctlclient.py:24` `DEFAULT_BASE_URL = EC_URL`。

### 5.2 实际调用的 controller 端点

| 方法与路径 | 用途 | 文件:行 |
|---|---|---|
| `GET /version` | 启动/重启后就绪轮询（忽略响应体） | `net/process.py:158`；`gateway/netctl.py:169` |
| `GET /proxies` | 全部代理与 selector 组（节点列表/分组视图/切换前查组） | `net/ctlclient.py:92-94`；调用方 `gateway/netctl.py:225-233,254-261`、`net/nodeguard.py:111-119` |
| `GET /proxies/{name}` | 单个代理/组详情（客户端已封装；**仓库内无调用点**） | `net/ctlclient.py:96-98` |
| `PUT /proxies/{name}` body `{"name": <目标节点>}` | 切换 selector 选中项 | `net/ctlclient.py:100-102`；调用方 `gateway/netctl.py:244-274`、`net/nodeguard.py:132,389` |
| `GET /proxies/{name}/delay?timeout=<ms>&url=<探测URL>` | L1 轻探测延迟（nodeguard）/ 批量探测（/api/net/probe） | `net/nodeguard.py:92-101`；`gateway/netctl.py:349-372` |
| `GET /connections` | 当前活动连接（客户端已封装；**仓库内无调用点**） | `net/ctlclient.py:104-106` |
| `PUT /configs?force=true` body `{"path": <临时 yaml>}` | 订阅刷新热载 | `net/subscriptions.py:465-477`（默认 reload 实现） |

未使用：`GET /configs`、`GET /rules`、`GET /providers/*`、`GET /memory`、`GET /traffic`、`GET /logs`、`PUT /configs` 以外的 configs 子路径（`grep` 全仓无命中）。

### 5.3 响应字段消费面（Rust controller 兼容所需）

- `/proxies` 响应：取 `proxies` 映射；每项消费 `type`（判断 `"Selector"`/`"Fallback"`/`"URLTest"`）、`all`（选项列表）、`now`（当前选中）、`history`/`extra.<group>.history`（末条 `delay`）——`gateway/netctl.py:375-395`、`net/nodeguard.py:113-119`、`gateway/gateway.py:11037-11053`。
- `/proxies/{name}/delay` 响应：`{"delay": <number>}` —— `net/nodeguard.py:101-107`、`gateway/netctl.py:366-369`。
- `/version` 响应：忽略，只看 HTTP 2xx —— `net/process.py:158-160`、`gateway/netctl.py:169-172`。
- `/configs?force=true` 响应：只看 2xx（`net/ctlclient.py:61-68`）。

### 5.4 网关 `/api/net/*` 入口（调用面）

`gateway/gateway.py:11011-11360`：`/api/net/groups`(11055)、`/api/net/probe`(11064)、`/api/net/subscriptions`(11077)、`/api/net/subscriptions/refresh`(11086)、`/api/net/bindings`(11098/11107)、`/api/net/logs`(11123)、`/api/net/action`(11132)、`/api/net/status`(11142)、`/api/net/nodes`(11202)、`/api/net/switch`(11234)、`/api/net/refresh`(11255)、`/api/net/ip`(11279)、`/api/net/contract-drift`(11349)；全部委托 `gateway/netctl.py` 的 `netlayer` 单例。`/api/net/` 列入 CSRF JSON 前缀（`gateway/gateway.py:6487`）。

---

## 6. 结论/建议

### 6.1 P3.1（Go fork 裁剪）保留 / 可去候选

| 特性 | 建议 | 依据 |
|---|---|---|
| `with_gvisor` 构建标签 / gvisor 网络栈 | **可去**（候选裁剪） | 配置面无 `tun`，全仓 grep 无 tun/gvisor/tproxy/redirect 使用；`mihomo -v` 显示当前带 `with_gvisor` |
| TUN / utun 入站 | **可去** | genconfig 未写 `tun` 键；监听只有 mixed-port + mixed listener |
| vmess/vless/trojan/ss/ssr/hysteria2/tuic/anytls/wireguard 出站 | **可去（待 P3.1 确认订阅面）** | 当前 161 节点 100% `http`+tls；但 `net/linkparser.py:159` 支持 7 种 scheme，需确认是否还有未接入订阅 → 「待 P3.1 实测」 |
| reality / ws / grpc / plugin / obfs 传输与插件 | **可去（待 P3.1 确认）** | 当前字段计数均为 0 |
| sniffer / rule-providers / geodata 规则集 | **可去（待 P3.1 确认）** | 配置面未写；`geo-auto-update: false` |
| DNS fake-ip / redir-host | **必须保留** | `net/genconfig.py:225-230` 写入；`net/genconfig.py:289-305` 有回退逻辑；运行态为 `fake-ip` |
| mixed 入站（mixed-port 7890 + listeners mixed/udp） | **必须保留** | `net/genconfig.py:191-205,218` |
| select 组 + `MATCH,GLOBAL` 规则 | **必须保留** | `net/genconfig.py:183-189,234-235` |
| external-controller + secret Bearer | **必须保留** | §5；网关/net 层全部操作依赖 |
| `mihomo -t -d <run> -f <cfg>` 校验入口与退出码 | **必须保留** | `net/genconfig.py:260-267,289-305` |
| `proxy-providers`（http 类型，interval 86400） | **保留但当前为空** | `net/genconfig.py:207-214`；当前 `{}`；可后议 |
| 内存目标 | 需重估 | 实测运行态 RSS 40812 KB，与草案 A9「空闲 ≤6 MiB」差 ~6.8×；裁剪 gvisor/协议后是否可达需 P3.2 实测 |

### 6.2 P3.3（Rust 实现）必须支持的协议集合初稿

- **必须（证据：§3/§4 实测）**：
  - 出站：`http`（含 TLS + SNI + skip-cert-verify）、`DIRECT`；selector 组（`select`）；`MATCH,GLOBAL` 规则路径。
  - 入站：`mixed`（HTTP + SOCKS5，TCP + UDP 标志）；`mixed-port` + `listeners[]`（mixed, 127.0.0.1, udp）。
  - 配置解析：§2 的 14 个顶层键（含 `dns.enhanced-mode` fake-ip / redir-host 回退、`secret`、`external-controller`、`proxies`、`proxy-groups`、`proxy-providers`、`rules`、`listeners`、`bind-address` 等）。
  - controller REST：`GET /version`、`GET /proxies`、`PUT /proxies/{name}`、`GET /proxies/{name}/delay`、`PUT /configs?force=true`（Bearer secret）；响应字段兼容 §5.3。`GET /proxies/{name}` 与 `GET /connections` 已封装未调用，可作可选。
  - 校验入口：`-t -d <dir> -f <file>` 退出码 0/非 0。
- **待 P3.1 实测/裁定**：`vmess/vless/ss/ssr/trojan/hysteria2/tuic`（linkparser 支持但当前零节点）；`proxy-providers` http 拉取；UDP over HTTP 代理语义；`redir-host` 回退路径是否需在 Rust 首版实现。
- **当前明确不需要**：gvisor/TUN、reality、ws/grpc 传输、plugin/obfs、rule-providers、sniffer（以 §3 字段计数为 0 为据；若 P3.1 发现订阅源含其它协议再扩展）。

---

## 自检

- 节点名/服务器地址/密码/密钥：未写入（仅类型、字段名、计数；地址写作 `<redacted>`）。
- `grep -nE '://[^ ]*' .omo/research/nekomo-config-surface.md` 仅允许 `http://127.0.0.1:9090` 出现（见下）。
- 本次仅写入本文件；未 `git add/commit`；未改配置/服务。
