# nekomo-go-fork — P3.1 mihomo fork 基线锁定、配置面裁剪与 `nekomo -t` 兼容（rust-go-migration 子计划 P3.1）

- **slug**: `nekomo-go-fork`
- **parent**: `.omo/drafts/rust-go-migration.md`（P3.1；决策 D6/A8/A9、GAP-4/GAP-5、D11、Scope OUT）
- **intent**: clear
- **review_required**: false
- **status**: plan-written
- **approved**: 2026-12-29（用户 m11389「同意」）
- **workspace_root**: `/home/miao/Projects/NekoOLMR`
- **baseline_commit**: `5713a06`（HEAD 以 `git rev-parse --short HEAD` 为准）
- **fork_repo**: `Hope2333/nekomo`（独立仓；2026-12-29 实测尚未创建，见 §2）

---

## 0. 用户需求（逐字，不可改写）

> 「后端分步骤分别迁移到rust和go并进行多平台预留。同时最大程度减少外部依赖，但不允许功能降级。
> 同时建造一个mihomo分支nekomo，分别迁移到rust和go并进行多平台预留，最大程度减少外部依赖，高效轻量但不允许功能降级，且尽可能减少内存占用。
> 超大型任务规划，先制作plan draft。」
>
> 「决策。中后期软件要做成可分发打包的静态软件，不可能要求其他机器都自备带库，且能即开即用。python逐步会退出」

本子计划 P3.1 是 P3（nekomo）第一份：把 mihomo v1.19.33 fork 为独立仓 `Hope2333/nekomo`，锁定基线、按 NekoOLMR 实测配置面裁剪未用特性/构建标签、证明 `nekomo -t` 与 external-controller 入口兼容，并给出多平台构建与内存基线。Rust 实现（P3.3–P3.5）、深度内存优化（P3.2）不在本计划。

## 1. 目标

1. 独立仓 `Hope2333/nekomo` 存在且为 `MetaCubeX/mihomo` tag `v1.19.33` 的 fork：保留 `LICENSE`（GPL-3.0）与上游署名/提交历史；`upstream` remote 指向 MetaCubeX/mihomo；`baseline-1.19.33` 标签钉住上游 commit `3f27ef39f8c96bbfbc8b0b9bb10f5c9ef60149d8`；可复现构建记录（go 版本、构建标签、命令、产物 sha256）落盘。
2. 按 `.omo/research/nekomo-config-surface.md` 的实测配置面裁剪：去掉 `with_gvisor` 构建标签 / gvisor 网络栈、TUN/utun、未用出站协议（vmess/vless/trojan/ss/ssr/hysteria2/tuic/anytls/wireguard）、reality/ws/grpc/plugin/obfs、sniffer/rule-providers/geodata；保留 mixed 入站、http+TLS 出站、DIRECT、select 组、`rules: ["MATCH,GLOBAL"]`、dns fake-ip/redir-host、external-controller+secret、`proxy-providers`（空）、`-t` 校验入口。**每一项裁剪都有配置兼容实测证明**（`docs/TRIM.md` 台账：特性 → 删除 commit → 证据命令）。
3. `nekomo -t -d <run> -f <cfg>` 退出码与 fake-ip 回退路径兼容 `net/genconfig.py:260-305`；`nekomo -d <run> -f <cfg>` 启动与 `GET /version` 就绪轮询兼容 `net/process.py:224,158`；external-controller 端点与响应字段兼容 `net/ctlclient.py:92-106`、`gateway/netctl.py`、`net/nodeguard.py` 消费面（研究 §5.2–§5.3）。
4. NekoOLMR 侧**零代码改动**即可切换：既有环境变量 `NEKO_MIHOMO_BIN`（`net/constants.py:24`、`net/preflight.py:62`、`gateway/netctl.py:133`）指向 nekomo 二进制即生效；未设置时回落 `/usr/bin/mihomo`（回滚路径）。
5. 多平台产物基线：linux/darwin/windows × amd64/arm64 六目标交叉编译成功（`CGO_ENABLED=0`）并出 sha256；内存基线实测并记录：nekomo 空闲 RSS 目标 **≤6 MiB**（草案 A9；对照 2026-12-28 实测 mihomo 40,812 KB，研究 §1.2）；未达标必须落证据并升级，不静默放宽。
6. 文档与证据：nekomo 仓内 `README/NOTICE/TRIM/INSTALL/REPRODUCIBLE/UPSTREAM-SYNC`；NekoOLMR 仓 `.omo/evidence/nekomo-go-fork/` 存 T1–T5 命令输出；NekoOLMR `docs/NET-LAYER.md` 增 nekomo 小节（开关与回滚）。所有文档/证据不得写入节点实际地址、密钥、订阅 URL。

## 2. 现状（代码/实测事实，带出处）

- 上游二进制：`/usr/bin/mihomo`，61,418,104 字节（约 58.6 MiB），sha256 `216d50c9675261b0e2ac54180477042936b81c4614ad0a1cf84989829a228ee6`；`mihomo -v` = `Mihomo Meta 1.19.33 linux amd64 with go1.27.3-X:nodwarf5 2026-10-21 20:48:37+00:00`，`Use tags: with_gvisor`（研究 §1.1；2026-12-29 本机复核 sha256 与版本行一致）。
- 运行进程：`/usr/bin/mihomo -d /home/miao/.local/share/neko-olmr/net/run -f /home/miao/.local/share/neko-olmr/net/run/mihomo.yaml`；监听 `127.0.0.1:7890`（mixed-port）、`127.0.0.1:7891`（mixed listener）、`127.0.0.1:9090`（external-controller）；RSS **40,812 KB**（2026-12-28 实测，研究 §1.2；草案 2026-12-27 基线为 9,864 KB，两个数字并存，以当日实测为准）。
- 启动/校验命令：启动 `net/process.py:224` `cmd = [str(binary), "-d", str(run_dir), "-f", str(config_path), *extra_args]`，就绪轮询 `GET /version`（`net/process.py:158`）；校验 `net/genconfig.py:260-267` `mihomo -t -d <run> -f <config>`（30s 超时）；`validate_config`（`net/genconfig.py:269-305`）在 fake-ip 校验失败且输出含子串 `"fake-ip"` 时回退 `redir-host` 重生成复验（`net/genconfig.py:296-306`）。
- 二进制查找与开关：`find_mihomo_binary`（`net/preflight.py:119-140`）优先级 `NEKO_MIHOMO_BIN` → 旧名 `NEKOROUTER_MIHOMO_BIN` → `constants.MIHOMO_BIN`（默认 `/usr/bin/mihomo`，`net/constants.py:24`）→ `data_dir()/bin/mihomo` → `PATH`；`gateway/netctl.py:133` 同样读 `NEKO_MIHOMO_BIN`。
- genconfig 生成 yaml 顶层键 14 个（研究 §2.1/§2.3）：`bind-address, mixed-port, external-controller, secret, geo-auto-update, mode, log-level, ipv6, dns, proxies, proxy-groups, proxy-providers, rules, listeners`；代码 `net/genconfig.py:216-237`（`generate_config` 在 `:152`，渲染 `:239-242`，写盘 `:244-256`）；无 `tun/sniffer/rule-providers/hosts/geodata-mode/profile` 键（研究 §2.1 末行）。
- 运行态 yaml（`~/.local/share/neko-olmr/net/run/mihomo.yaml`，28,456 字节，0600）：`proxies` 161 项；`proxy-groups` 1 项 `type: select`、`proxies` 162 项（`DIRECT` + 161 节点）；`listeners` 1 项 `type: mixed`、`port: 7891`、`udp: true`、`listen/bind-address: 127.0.0.1`；`rules: ["MATCH,GLOBAL"]`；`proxy-providers: {}`；`dns: {enable: true, nameserver: [223.5.5.5, 119.29.29.29], ipv6: false, enhanced-mode: fake-ip}`；`secret` 长度 64（值脱敏）；`geo-auto-update: false`；`mode: rule`；`ipv6: false`（研究 §2.3）。
- 节点协议清单：161/161 `type: http`，字段 `name/type/server/port/tls/skip-cert-verify/sni` 各 161；`tls: true`×161、`skip-cert-verify: true`×161、`sni` 存在×161；vless/vmess/trojan/ss/ssr/hysteria2/tuic/anytls/socks5/wireguard 各 0；ws/grpc/reality/plugin/obfs/flow/alpn 等 0；无 warp、无 proxy-providers 条目（研究 §3.1–§3.4）。对照：`net/linkparser.py:159` `SUPPORTED_SCHEMES = ("vmess","vless","ss","ssr","trojan","hysteria2","tuic")` 仅表示导入侧可解析，当前节点数为 0（研究 §3.5）。
- external-controller 使用面（研究 §5.2）：`GET /version`（`net/process.py:158`、`gateway/netctl.py:169`）、`GET /proxies`（`net/ctlclient.py:92-94`）、`GET /proxies/{name}`（`net/ctlclient.py:96-98`，仓内无调用点）、`PUT /proxies/{name}` body `{"name": <目标节点>}`（`net/ctlclient.py:100-102`；`gateway/netctl.py:244-274`、`net/nodeguard.py:132,389`）、`GET /proxies/{name}/delay?timeout=<ms>&url=<探测URL>`（`net/nodeguard.py:92-101`、`gateway/netctl.py:349-372`）、`GET /connections`（`net/ctlclient.py:104-106`，仓内无调用点）、`PUT /configs?force=true` body `{"path": <临时 yaml>}`（`net/subscriptions.py:465-477`）。鉴权 `Authorization: Bearer <secret>`（`net/ctlclient.py:39-45`），5s 超时（`net/ctlclient.py:25`），base `http://127.0.0.1:9090`（`net/constants.py:21`）。
- controller 响应消费面（研究 §5.3）：`/proxies` 取 `proxies` 映射，消费 `type`（`"Selector"`）、`all`、`now`、`history`/`extra.<group>.history` 末条 `delay`；`/proxies/{name}/delay` 消费 `{"delay": <number>}`；`/version` 只看 2xx；`PUT /configs?force=true` 只看 2xx。
- 工具链：本机 `go version go1.27.3-X:nodwarf5 linux/amd64`（`/usr/bin/go`）；GitHub 访问需代理 `http://127.0.0.1:7890`（直连 `git ls-remote` 20s 超时；走代理可通）。2026-12-29 实测：`git ls-remote --tags https://github.com/MetaCubeX/mihomo` → `v1.19.33` = `3f27ef39f8c96bbfbc8b0b9bb10f5c9ef60149d8`；`git ls-remote https://github.com/Hope2333/nekomo` → `remote: Repository not found.`（仓库尚未创建，需 T1 创建）。
- 迁移台账约束：GAP-4（nekomo 不存在，跑的是上游 `/usr/bin/mihomo`）、GAP-5（继承 mihomo 全量依赖与 gvisor 标签）、D6（Go 轨先做：保留配置面全功能 + 裁剪 + 内存预算）、A8（独立仓 `Hope2333/nekomo`）、A9（nekomo 空闲 Go ≤6 MiB / Rust ≤3 MiB）、D11（静态可分发、CGO_ENABLED=0）、Scope OUT（不以迁移为名新增功能、不引 CGO/遥测）（`.omo/drafts/rust-go-migration.md:43-44,72,74-75,97,102,113-119`）。
- 裁剪/保留建议表：研究 §6.1（保留：DNS fake-ip/redir-host、mixed 入站、select 组+MATCH,GLOBAL、external-controller+secret、`-t` 入口、proxy-providers 保留但空；可去：with_gvisor/gvisor、TUN/utun、未用出站协议、reality/ws/grpc/plugin/obfs、sniffer/rule-providers/geodata）；内存目标差距 40,812 KB vs 6 MiB ≈ 6.8×，需 P3.2 实测裁定（研究 §6.1 末行）。
- 现有门禁：`bash tools/check.sh`（py_compile + pytest + bun + ui-audit，`tools/check.sh:1-40`）；证据目录惯例 `.omo/evidence/<slug>/T<N>-*.txt`（如 `.omo/evidence/conformance-harness/T1-base.txt`）。

## 3. 非目标（Must-NOT-Have）

- 不实现 Rust 版 nekomo（P3.3–P3.5）；不做 P3.2 的深度依赖瘦身/并发压测/吞吐基准（本计划只做空闲 RSS 与基线记录）。
- 不改 NekoOLMR 代码、`net/` 契约、配置或服务：唯一允许的 NekoOLMR 改动是 `docs/NET-LAYER.md` 增 nekomo 小节（开关与回滚）与 `.omo/evidence/nekomo-go-fork/` 证据文件；**不得** `git add`/改写 `gateway/registry.json`。
- 不替换生产 `/usr/bin/mihomo`、不重启生产 mihomo/网关/systemd unit、不改 `~/.local/share/neko-olmr/net/` 下任何文件（所有运行态实验在临时目录+临时端口）。
- 不引入 CGO、不新增第三方 Go 依赖（只允许删减 mihomo 既有依赖）；不做发布包/包管理器分发。
- 不拉取/改动用户订阅源；不把节点名、服务器地址、密码、`secret`、订阅 URL 写进任何文档/证据/提交信息（实验用脱敏副本或合成配置）。
- 不实现被裁特性的替代（TUN/gvisor/其它出站协议），不做 sniffer/rule-providers/geodata 的兼容垫片；不扩展 external-controller API 到研究 §5.2 未列端点。
- 不在一致性套件/现有 pytest 之外新增依赖；不修改 `contracts/`、`tests/` 既有契约。

## 4. Todos

### Wave 1 — fork/仓库初始化与基线锁定

- [ ] 1. 创建 `Hope2333/nekomo` fork 自 mihomo v1.19.33 + 基线标签 + 署名/许可证 + 可复现构建记录
  - What to do:
    - 前置：GitHub 需经代理（`HTTPS_PROXY=http://127.0.0.1:7890`）；`Hope2333/nekomo` 当前不存在（`git ls-remote` 返回 `Repository not found`）——用 `gh repo create Hope2333/nekomo --public` 或 GitHub 网页建空仓（**公开仓**：GPL-3.0 衍生必须提供源码），随后 `git clone --filter=blob:none --no-checkout https://github.com/Hope2333/nekomo` 或直接 `git clone https://github.com/MetaCubeX/mihomo` 加 remote。
    - 从上游 tag `v1.19.33`（commit `3f27ef39f8c96bbfbc8b0b9bb10f5c9ef60149d8`）拉源码到 `~/Projects/nekomo`；`origin` → `https://github.com/Hope2333/nekomo.git`，`upstream` → `https://github.com/MetaCubeX/mihomo.git`；推 `main` 与附注标签 `baseline-1.19.33`（指向上游 commit，记录上游 tag 与 commit）。
    - 保留 `LICENSE`（GPL-3.0）与全部上游历史；新增 `NOTICE`（fork 自 MetaCubeX/mihomo v1.19.33、上游 commit、修改范围声明：衍生作品整体仍 GPL-3.0、源码即本仓）；README 顶部加 fork 说明；`docs/UPSTREAM-SYNC.md` 写同步策略：上游新 tag → 在 `upstream/main` 上 rebase 裁剪提交（裁剪按特性拆成独立 commit，便于冲突定位与回退）；裁剪提交禁止 squash。
    - 可复现构建：`scripts/build.sh`（固定 `CGO_ENABLED=0`、`-trimpath`、`-ldflags "-s -w"`、显式 `GOOS/GOARCH`、记录 `go env GOVERSION` 与 tags）；`docs/REPRODUCIBLE.md` 记录本机 `go1.27.3-X:nodwarf5`、基线构建命令、构建两次产物 sha256 一致性、`-v` 输出；对照记录上游发布二进制 sha256 `216d50c9675261b0e2ac54180477042936b81c4614ad0a1cf84989829a228ee6`（仅作对照，不要求同 hash）。
    - 证据写 NekoOLMR `.omo/evidence/nekomo-go-fork/T1-repo.txt`（remote、tag→commit、LICENSE 存在、构建命令与 sha256；**不打印任何配置内容**）。
  - Acceptance: `git -C ~/Projects/nekomo remote -v | grep -c upstream` ≥1；`git -C ~/Projects/nekomo rev-parse 'baseline-1.19.33^{commit}'` 输出 `3f27ef39f8c96bbfbc8b0b9bb10f5c9ef60149d8`；`git -C ~/Projects/nekomo ls-files LICENSE NOTICE docs/UPSTREAM-SYNC.md docs/REPRODUCIBLE.md scripts/build.sh | wc -l` = 5；`bash ~/Projects/nekomo/scripts/build.sh linux amd64 /tmp/nekomo-baseline && /tmp/nekomo-baseline -v | head -1` 含 `1.19.33`；重复构建两次 `sha256sum` 一致；`git -C ~/Projects/nekomo log --oneline | grep -c 'baseline'` ≥1。
  - QA: 上述命令 + `git -C ~/Projects/nekomo ls-files LICENSE | xargs -I{} head -1 ~/Projects/nekomo/{}` 为 GPL 许可头；确认未在 nekomo 仓外写入；证据文件存在且无 `secret`/节点地址（`grep -cE 'server:|password|secret' .omo/evidence/nekomo-go-fork/T1-repo.txt` = 0）。
  - Commit: `chore: fork mihomo v1.19.33 as nekomo baseline (origin/upstream remotes, NOTICE, reproducible build)`（nekomo 仓）
  - Recommended task executor category: deep-low

### Wave 2 — 裁剪与构建标签（每项裁剪须有兼容证明）

- [ ] 2. 裁剪未用特性/构建标签（去 `with_gvisor`/TUN/未用出站协议/传输/插件/sniffer/rule-providers/geodata）+ `docs/TRIM.md` 台账
  - What to do:
    - 先按研究 §6.1 列「保留清单」并作为回归基线：mixed 入站（`mixed-port` + `listeners` mixed/udp）、`http` 出站（`tls`/`sni`/`skip-cert-verify`）、`DIRECT`、`select` 组、`rules: ["MATCH,GLOBAL"]`、dns `fake-ip` 与 `redir-host`、`external-controller`+`secret`、`geo-auto-update`/`log-level`/`ipv6`/`bind-address`/`mode` 顶层键解析、`proxy-providers`（http 类型、空 `{}`）、`-t` 校验入口。
    - 裁剪项（逐项独立 commit，每项在 `docs/TRIM.md` 记：特性 → 改动文件 → 删除 commit → 验证命令）：① 默认构建不再带 `with_gvisor` 标签，移除 gvisor 网络栈（`component/netstack`/`with_gvisor` 相关）；② TUN/utun 入站与相关监听；③ 出站协议 `vmess/vless/trojan/ss/ssr/hysteria2/tuic/anytls/wireguard/socks5` 及其适配器（保留 `http` 与内置 `DIRECT`）；④ 传输/插件 `reality/ws/grpc/plugin/obfs`；⑤ `sniffer`、`rule-providers`、geodata 规则集（配置未写、`geo-auto-update: false`）。**若某项删除会破坏保留清单的解析或运行，停止该项并在 TRIM.md 记「保留原因 + 证据」，不得强行删。**
    - 兼容证明（脱敏/合成，不打印配置）：(a) 用 `~/.local/share/neko-olmr/net/run/mihomo.yaml` 的**临时副本**（0600，仅用于 `-t`，不输出内容）跑 `nekomo -t -d <tmpdir> -f <copy>`，退出码与 `/usr/bin/mihomo -t -d <tmpdir> -f <copy>` 一致（0）；(b) 合成配置：1 个本地 mock HTTP 代理节点（`type: http`，127.0.0.1 临时端口）+ 1 个 select 组 + 1 个 mixed listener + `external-controller` 临时端口 + 随机 `secret`，启动 `nekomo`，经 mixed 端口走 HTTP 代理到本地 mock 成功、`GET /version` 200；(c) 再跑一次 `-t` 校验合成配置 exit 0。
    - 不得改动 NekoOLMR 任何文件；所有临时文件放 `mktemp -d`，结束时清理。
  - Acceptance: `~/Projects/nekomo/dist/nekomo`（或脚本产物）`-v` 输出不含 `with_gvisor`（`... -v | grep -c with_gvisor` = 0）；`nekomo -t -d <tmp> -f <脱敏副本>` exit 0 且与 `/usr/bin/mihomo -t` 退出码相同；合成配置启动后 `curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer <secret>" http://127.0.0.1:<ctl>/version` = 200，经 mixed 端口访问本地 mock 返回 200；产物字节数 < 基线 61,418,104（记录到 TRIM.md/证据）；`docs/TRIM.md` 每行裁剪项都有验证命令列；`git -C ~/Projects/nekomo log --oneline | wc -l` > 基线+1（裁剪为独立 commit）。
  - QA: 上述命令 + 用**合成配置**跑 `nekomo -t` 改坏一个键（如 `listeners[0].type: bogus`）→ 退出码非 0（自检有效）；`/usr/bin/mihomo -t` 对同一脱敏副本仍 exit 0；`ss -ltn` 无临时端口残留；`grep -cE 'server:|password|secret' .omo/evidence/nekomo-go-fork/T2-*.txt` = 0。
  - Commit: `feat(trim): drop gvisor/TUN/unused outbounds/transports/sniffer/rule-providers with config-compat proof`（nekomo 仓；按特性拆多 commit）
  - Recommended task executor category: deep-high

### Wave 3 — 兼容与验收（`-t` 入口 + controller 端点 + NekoOLMR 开关）

- [ ] 3. `nekomo -t`/启动/就绪/controller 兼容实测 + `NEKO_MIHOMO_BIN` 替换开关与回滚演练（隔离沙盒）
  - What to do:
    - 校验入口：`net/genconfig.py:269-305` 的调用形态 `nekomo -t -d <run> -f <cfg>`；fake-ip 回退分支依赖输出含子串 `"fake-ip"`（`net/genconfig.py:297`）——用合成配置构造 fake-ip 被拒场景验证 `validate_config(mihomo=<nekomo>)` 行为与 `mihomo` 一致（若 nekomo 始终支持 fake-ip，验证 `ok=True` 且无回退）；30s 超时内完成（记录耗时）。
    - 启动入口：`nekomo -d <run_dir> -f <config>`（`net/process.py:224`）；就绪 `GET /version` 2xx（`net/process.py:158`）；在 `HOME=<mktemp -d>` 隔离下用合成配置启动，端口全部临时（避免撞 7890/7891/9090）。
    - controller 兼容：用 `net/ctlclient.py` `MihomoClient`（Bearer secret，5s 超时）对临时 nekomo 实例逐一实测研究 §5.2 端点：`GET /version` 2xx；`GET /proxies` 返回 `proxies` 映射且 select 组有 `type:"Selector"`、`all`、`now`；`PUT /proxies/<binding>` body `{"name": "<节点名>"}` 2xx 且随后 `GET /proxies` 的 `now` 为目标；`GET /proxies/<binding>/delay?timeout=2000&url=<本地 mock URL>` 返回 `{"delay": <number>}`；`PUT /configs?force=true` body `{"path": <临时 yaml>}` 2xx；`GET /proxies/{name}`、`GET /connections` 返回 2xx（可选端点，验证不 404）。另测 `net/nodeguard.py` 的 L1 探测与切换函数（注入 base_url=临时实例，不碰生产）。
    - NekoOLMR 开关：`NEKO_MIHOMO_BIN=<nekomo 路径>` 下调用 `net.preflight.find_mihomo_binary()` 命中 nekomo；`net.genconfig.validate_config(mihomo=None)` 在 env 设置时用 nekomo；未设置时回落 `/usr/bin/mihomo`（回滚路径）。记录：**NekoOLMR 零代码改动**（仅 env）。
    - 边界：不重启/不改生产 mihomo 与网关；不写 `~/.local/share/neko-olmr/net/`；合成配置的 `secret` 随机生成且不落证据。
  - Acceptance: `~/.venvs/neko-test/bin/python - <<'PY'`（或 `tests/` 外临时脚本）断言：`NEKO_MIHOMO_BIN=<nekomo>` 时 `find_mihomo_binary()` 返回 nekomo 路径、`validate_config` 对合成配置 `ok is True`、未设 env 时 `find_mihomo_binary()` 返回 `/usr/bin/mihomo`；`curl` 对临时实例的 7 个端点逐一 2xx/字段断言通过（脚本退出 0）；`/usr/bin/mihomo` sha256 仍为 `216d50c9675261b0e2ac54180477042936b81c4614ad0a1cf84989829a228ee6`；`pgrep -af 'mihomo'` 生产进程 PID 与命令行未变；`bash tools/check.sh` CHECK OK；`git -C ~/Projects/NekoOLMR status --porcelain` 无生产配置/registry 改动。
  - QA: 上述命令 + 反向自检：把 `PUT /proxies/<binding>` body 改为不存在的节点名 → 非 2xx（不静默成功）；`GET /proxies` 字段缺 `now` 时断言失败；结束时 `ss -ltn` 无临时端口残留、无遗留 nekomo 进程（`pgrep -af nekomo` 仅生产 mihomo）。
  - Commit: `test(compat): nekomo -t / controller endpoint parity and NEKO_MIHOMO_BIN switch evidence`（NekoOLMR 仓仅 `.omo/evidence/nekomo-go-fork/T3-*.txt` 与 `docs/NET-LAYER.md` 小节；nekomo 仓如需补脚本另 commit）
  - Recommended task executor category: deep-low

### Wave 4 — 多平台产物与内存基线

- [ ] 4. 六目标交叉编译产物 + 空闲 RSS 基线（目标 ≤6 MiB）+ 安装/回滚说明
  - What to do:
    - 交叉编译：`scripts/build.sh` 支持 `GOOS/GOARCH` 循环 linux/darwin/windows × amd64/arm64，统一 `CGO_ENABLED=0 -trimpath -ldflags "-s -w"`；产物命名 `nekomo_<os>_<arch>[.exe]` 落 `dist/`，生成 `dist/SHA256SUMS`；`docs/REPRODUCIBLE.md` 记录每目标 `go version`/命令/产物大小/sha256。
    - 运行验证（仅本机可执行目标）：linux amd64 产物对脱敏配置 `-t` exit 0、合成配置启动 + controller 冒烟；darwin/windows 仅验证交叉编译成功与 `file` 格式（不运行），在文档标注「未运行验证」。
    - 内存基线：按 NekoOLMR 形态的合成配置（161 个 `type: http` 节点 + 1 select 组 + 1 mixed listener + 1 mixed-port + controller）启动 nekomo，静置 10s 后采样 `ps -o rss= -p <pid>` 取 5 次最大值/中位数，记录到 `docs/REPRODUCIBLE.md` 与证据；对照：`/usr/bin/mihomo` 同配置同机采样 + 研究 §1.2 的 40,812 KB。**验收线：空闲 RSS ≤6,144 KB**（A9）；若未达线：落实测值 + 差距分析（剩余依赖/运行时开销）+ 明确升级（交用户/P3.2 裁定），**不修改目标线**。
    - 安装/回滚：`docs/INSTALL.md` 写各平台产物放置、`NEKO_MIHOMO_BIN=<path>` 启用、`unset NEKO_MIHOMO_BIN`（或设回 `/usr/bin/mihomo`）回滚、systemd/服务模板不动；明确 P3.1 不替换 `/usr/bin/mihomo`。
    - 证据 `.omo/evidence/nekomo-go-fork/T4-*.txt`。
  - Acceptance: `ls ~/Projects/nekomo/dist/nekomo_* | wc -l` = 6；`cd ~/Projects/nekomo/dist && sha256sum -c SHA256SUMS` 全 OK；`file dist/nekomo_linux_amd64 dist/nekomo_windows_amd64.exe dist/nekomo_darwin_arm64` 分别含 ELF / PE32+ / Mach-O；`dist/nekomo_linux_amd64 -t -d <tmp> -f <脱敏副本>` exit 0；内存采样脚本输出 `idle_rss_kb=<n>` 且 `<n> <= 6144`（或证据含未达标报告与升级记录）；`docs/INSTALL.md` grep 命中 `NEKO_MIHOMO_BIN` 与「回滚」；`bash ~/Projects/nekomo/scripts/build.sh all` 重跑两次 `SHA256SUMS` 一致（可复现）。
  - QA: 上述命令 + `go version -m dist/nekomo_linux_amd64 | grep -c 'CGO_ENABLED=0'` 或 `ldd dist/nekomo_linux_amd64` 无动态库（静态链接自检）；合成配置 `-t` 改坏键退出非 0；采样期间无生产端口占用。
  - Commit: `feat(dist): six-target cross-compile baseline, idle RSS measurement, install/rollback docs`（nekomo 仓）
  - Recommended task executor category: deep-low

### Wave 5 — 文档与证据收尾

- [ ] 5. nekomo 仓文档定稿 + NekoOLMR `docs/NET-LAYER.md` nekomo 小节 + 证据归档与脱敏自检
  - What to do:
    - nekomo 仓：`README.md`（fork 说明、构建、`-t`、运行、平台矩阵、已知限制）、`NOTICE`、`docs/TRIM.md`（裁剪台账）、`docs/INSTALL.md`（安装/开关/回滚）、`docs/REPRODUCIBLE.md`（构建与内存基线）、`docs/UPSTREAM-SYNC.md`（上游同步策略）。
    - NekoOLMR 仓：`docs/NET-LAYER.md` 增「nekomo（P3.1）」小节——仓库地址、基线 tag/commit、`NEKO_MIHOMO_BIN` 开关、回滚、当前状态（默认仍 `/usr/bin/mihomo`）；`.omo/evidence/nekomo-go-fork/` 汇总 T1–T4 输出 + `T5-selfcheck.txt`。
    - 脱敏自检：扫描 nekomo 仓 docs/README/NOTICE 与 NekoOLMR 证据目录，禁止出现节点名/服务器地址/密码/`secret` 值/订阅 URL（仅允许 `127.0.0.1` 与 `<redacted>`/`<binding>` 占位）；确认无生产配置被改。
  - Acceptance: `ls ~/Projects/nekomo/{README.md,NOTICE,docs/TRIM.md,docs/INSTALL.md,docs/REPRODUCIBLE.md,docs/UPSTREAM-SYNC.md} | wc -l` = 6；`grep -c 'nekomo' ~/Projects/NekoOLMR/docs/NET-LAYER.md` ≥1；`ls ~/Projects/NekoOLMR/.omo/evidence/nekomo-go-fork/ | wc -l` ≥5；`grep -rnE 'secret: [0-9a-f]{64}|password|server: ' ~/Projects/nekomo/{README.md,NOTICE,docs} ~/Projects/NekoOLMR/.omo/evidence/nekomo-go-fork/ | wc -l` = 0；`bash tools/check.sh` CHECK OK。
  - QA: 上述命令 + `git -C ~/Projects/nekomo status --porcelain` 仅预期文件；`git -C ~/Projects/NekoOLMR status --porcelain` 仅 `docs/NET-LAYER.md`、`.omo/evidence/nekomo-go-fork/`、`.omo/plans/nekomo-go-fork.md`（不含 `gateway/registry.json`、`net/`、配置）。
  - Commit: `docs(nekomo): fork docs, trim ledger, install/rollback, reproducible/memory baseline`（nekomo 仓）；NekoOLMR 仓 `docs(net): nekomo P3.1 section + evidence`
  - Recommended task executor category: quick

## 5. Final verification wave

- [ ] F1. Plan compliance：5 个 todo 全 `[x]`；每个 todo 有 commit（nekomo 仓和/或 NekoOLMR 仓）+ `.omo/evidence/nekomo-go-fork/` 证据文件；`git -C ~/Projects/NekoOLMR log --stat` 显示 NekoOLMR 改动只落在 `.omo/plans/nekomo-go-fork.md`、`.omo/evidence/nekomo-go-fork/`、`docs/NET-LAYER.md`（**不含 `net/`、`gateway/`、`contracts/`、`tests/`、`gateway/registry.json`**）；`git -C ~/Projects/nekomo log --oneline` 含 fork 基线 commit、按特性拆分的裁剪 commit、dist 与 docs commit。
- [ ] F2. 可复现全绿：`bash ~/Projects/nekomo/scripts/build.sh all` 产出 6 目标且 `sha256sum -c dist/SHA256SUMS` OK；`dist/nekomo_linux_amd64 -t -d <tmp> -f <脱敏副本>` 与 `/usr/bin/mihomo -t` 同退出码（0）；合成配置启动 + `GET /version`/`GET /proxies`/`PUT /proxies/{name}`/`GET /proxies/{name}/delay`/`PUT /configs?force=true` 全部通过；`NEKO_MIHOMO_BIN` 切换与未设置回落实测通过；`bash tools/check.sh` CHECK OK；结束后无临时端口/进程残留。
- [ ] F3. 安全/边界：`/usr/bin/mihomo` sha256 仍为 `216d50c9675261b0e2ac54180477042936b81c4614ad0a1cf84989829a228ee6`、生产 mihomo 进程 PID/命令行未变、`~/.local/share/neko-olmr/net/` 无改动；nekomo 仓为公开仓、`LICENSE`（GPL-3.0）与上游历史保留、`NOTICE` 存在；无 CGO、无新增第三方依赖（`git -C ~/Projects/nekomo diff baseline-1.19.33..main --stat -- go.mod go.sum` 仅允许删减行）；文档/证据无节点地址/密码/secret/订阅 URL（脱敏 grep = 0）；空闲 RSS 实测已记录（≤6,144 KB 或附未达标报告与升级记录，目标线未被改写）。

## 6. 依赖矩阵

| Todo | Depends on | Blocks |
|---|---|---|
| 1 | —（外部前置：GitHub 代理 + `Hope2333/nekomo` 空仓创建） | 2, 3, 4, 5 |
| 2 | 1 | 3, 4, 5 |
| 3 | 1, 2 | 4, 5 |
| 4 | 1, 2 | 5 |
| 5 | 1, 2, 3, 4 | F1–F3 |
| F1–F3 | 5 | — |

## 7. 风险与回滚

- **风险**：GitHub 不可达 / `Hope2333/nekomo` 不存在（2026-12-29 实测 `Repository not found`）。缓解：T1 显式走 `HTTPS_PROXY=http://127.0.0.1:7890`；建仓是 T1 第一步（`gh repo create` 或网页），建仓失败则 T1 阻塞并回报，不伪造基线。
- **风险**：go 工具链版本不一致（本机 `go1.27.3-X:nodwarf5`；上游 `go.mod` 可能要求其它版本）。缓解：以 `go.mod` 的 toolchain 为准，在 `docs/REPRODUCIBLE.md` 记录实际使用版本与下载来源；若需下载工具链，先经代理并记录。
- **风险**：裁剪「删过头」导致配置面降级（违反「不允许功能降级」）。缓解：研究 §6.1 保留清单为硬回归；每项裁剪独立 commit + `-t`/运行双证；任何破坏保留清单的删除一律撤销并写入 `docs/TRIM.md` 保留原因；nekomo 仓保留 `baseline-1.19.33` 标签可随时 diff/回退；生产侧开关是环境变量，随时 `unset NEKO_MIHOMO_BIN` 回 `/usr/bin/mihomo`。
- **风险**：fake-ip 回退路径断裂——`net/genconfig.py:297` 以输出子串 `"fake-ip"` 判定回退，若 nekomo 报错文案不含该子串则不触发回退。缓解：T3 专门验证该分支（合成配置构造 fake-ip 被拒场景）；必要时在 nekomo 侧保留 mihomo 同文案的错误输出（只改文案不改语义）。
- **风险**：内存目标 6 MiB 不可达（2026-12-28 实测 40,812 KB，差 ≈6.8×，研究 §1.2/§6.1 末行）。缓解：T4 只测不承诺；未达线则落实测+差距分析并升级到 P3.2/用户，**不静默放宽目标线**；P3.2 再决定深度裁剪（依赖/编译参数/并发内存）。
- **风险**：未来订阅出现 `net/linkparser.py:159` 的 7 种协议（当前 161 节点 100% `http`+TLS，研究 §3）。缓解：本计划裁剪边界按当前实测配置面记录在 `docs/TRIM.md`「边界与恢复」节；若订阅面变化，经 `upstream` remote 同步恢复对应协议模块（上游同步策略见 `docs/UPSTREAM-SYNC.md`），Rust 边界由 P3.3 另行裁定。
- **风险**：darwin/windows 产物只交叉编译未运行验证。缓解：文档明确标注「未运行验证」；运行时验证归 P3.2/P4.2 CI；六目标产物齐全且 sha256 可复现是 P3.1 验收线。
- **风险**：证据/文档泄漏节点地址或 `secret`。缓解：只用脱敏副本（不打印内容）与合成配置（随机 secret、本地 127.0.0.1 节点）；每步 QA 与 F3 做脱敏 grep；证据只存退出码、计数、字段名、sha256。
- **回滚**：生产侧零改动——`NEKO_MIHOMO_BIN` 未设置时仍走 `/usr/bin/mihomo`（`net/constants.py:24`）；NekoOLMR 仅新增 `docs/NET-LAYER.md` 小节与证据，单笔 `git revert`；nekomo 仓保留 `baseline-1.19.33` 标签与完整上游历史，任一裁剪 commit 可独立 revert；不触碰 `gateway/registry.json`、`net/`、`contracts/`、`tests/` 与 `~/.local/share/neko-olmr/net/`。
