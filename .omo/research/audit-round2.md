# 审计 Round 2：gateway.py 之外模块（net/ ocr/ tools/ deploy/ config/ webui/ui/）

仓库 NekoOLMR @ 3ebd223。只读审计，找「真实使用中会咬人的洞」。每条：`文件:行号` + 危害 + 触发 + 修法（一行）+ 证据。
未凑数原则：deploy/ 单元文件（env 路径、NoNewPrivileges 缺失）与 webui 其余 JS 未见真缺陷，不列。

## P0（可利用）

1. **config/net.json:18 + net/subscriptions.py:361,493-497** — url 订阅源是**明文 HTTP**（公网 IP），热刷链路只跑 `mihomo -t` 语法校验就 `PUT /configs` 热载：网络路径上 MITM 可注入恶意代理节点，网关全部出向流量（含请求头里的上游 API key）经 mihomo 可被路由到攻击者节点。
   触发：每 3600s（net.json `refresh.interval_s`）`refresh_subscriptions` 在不可信网络运行。
   修法：url 源强制 https（或 pin 源）＋入库/热载前加指纹或签名校验，不匹配保留旧配置。
   证据：`"url": "http://132.226.169.119/clash.yaml"`（net.json:18）；`resp = httpx.get(url, timeout=timeout, follow_redirects=True)`（subscriptions.py:361）。

## P1（必炸/明显缺陷）

2. **net/store.py:662-666** — `load_state` 的 `sessions` 分支体内误放 usage 重置：state.json 缺 `"sessions"` 键时把**既有 usage 计数清成空并落盘**（usage 自己的补全分支 659-661 已存在，665-666 是复制粘贴残留）。
   触发：任何缺 `sessions` 键的旧 state 文件；`record_history` 每次订阅刷新都 load+save → 计数被静默清零。
   修法：删 665-666 两行。
   证据：
   ```
   662:    if "sessions" not in state:
   665:        state["usage"] = {"models": {}, "bindings": {}}
   ```
3. **net/preflight.py:117-123 vs net/constants.py:23-24（gateway/netctl.py:118）** — mihomo 二进制查找只认 `NEKOROUTER_MIHOMO_BIN`＋旧 nekorouter 目录＋PATH；本仓 constants/netctl 用 `NEKO_MIHOMO_BIN`＋`/usr/bin/mihomo`。操作员设 `NEKO_MIHOMO_BIN` 指向自定义二进制且不在 PATH → 预检与自启误报「未找到 mihomo 二进制」。同根：net/log.py:260 `init_logging` 仍写旧 nekorouter 日志目录；net/process.py:126-144 `wait_ready` 经旧 store 路径读 secret（netctl.py:29-30 已明确绕开它，属地雷级死代码）。
   触发：自定义 mihomo 路径部署；自愈重启回调走 `start_mihomo(mihomo=None)`。
   修法：preflight 查 constants.MIHOMO_BIN/NEKO_MIHOMO_BIN 优先，统一 env 名；wait_ready 删或改注。
   证据：`explicit = os.environ.get(MIHOMO_BIN_ENV) or None`（preflight.py:117，`MIHOMO_BIN_ENV="NEKOROUTER_MIHOMO_BIN"`）；`MIHOMO_BIN = os.environ.get("NEKO_MIHOMO_BIN", "/usr/bin/mihomo")`（constants.py:24）。
4. **net/nodeguard.py:268-280（+207-211）** — `probe_l1/probe_l2` 是 async def 却在事件循环上直接跑同步 urllib 的 `L1Probe/L2Probe`（每节点 5s 超时）；`maintain_pool` 顺序探全部候选 → 最多 5×N 秒事件循环阻塞，期间网关无法处理任何请求。同模块 389 行已用 `to_thread`，说明该模式团队知晓而 probe 漏了。
   触发：周期性 L1/L2 探测接入 async 网关循环（仓库内未见活跃调用方，supervisor 只接 restart_cb → 潜在缺陷）。
   修法：`result = await asyncio.to_thread(L1Probe, self._client, node_name)`。
   证据：`result = L1Probe(self._client, node_name)`（nodeguard.py:271）对 `await asyncio.to_thread(self._client.put_proxy, ...)`（nodeguard.py:389）。

## P2（小改进）

5. **net/ipcheck.py:140** — 缓存键 `(primary_url, fallback_url or "")` 不含 ttl，且无 in-flight 合并：TTL 过期后并发调用各建 httpx session 各打免费 geoip（ipapi.co 免费 1000 次/天）→ 惊群耗配额。修法：键含 ttl ＋ `dict[key, Task]` 单飞。证据：`key = (primary_url, fallback_url or "")`（ipcheck.py:140）。
6. **net/genconfig.py:296-297** — fake-ip 回退判定为字符串匹配 `"fake-ip" in combined`（`mihomo -t` stdout+stderr）：-t 因无关原因失败且输出恰含 "fake-ip"（回显配置片段）→ 静默改写 redir-host 并报 `fallback=True`，掩盖真错误。修法：按具体不支持报错串判定，否则 `ok=False`。（存疑：依赖 -t 真实输出形态）
7. **net/process.py:97-99** — `_MihomoLogWriter.close()` 先 `handler.close()` 再 `thread.join(2.0)`：线程仍在读管道 emit 时，close 后的写静默丢行（`except: pass`），停止瞬间 mihomo 最后几行日志丢失。修法：队列先排空再关 handler。（存疑）
8. **ocr/mcp_server.py:229-233** — `ocr_pvl` 工具 schema 声明 `max_new_tokens`（「generation cap, default 1024」，mcp_server.py:85-86）但 dispatch 只传 files/prompt → **参数静默丢弃**，用户设了也无效。修法：`ocr.ocr_pvl` 加该参数透传 pvl 服务，或删 schema 项。证据：`return ocr.ocr_pvl(files, prompt=args.get("prompt") or "Please convert to markdown.")`（mcp_server.py:233，无 max_new_tokens）。
9. **ocr/mcp_server.py:320-322** — 通知判定 `A or B and C` 优先级使「method 属 tools/call 等但缺 `id`」的请求按 notification 返回 None → 客户端请求被静默吞掉不响应。修法：显式加括号并记录缺 id 情况。（存疑/边界：JSON-RPC 规范缺 id 即通知，但实际客户端常漏）
10. **webui/ui/pages/providers.js:603-605** — ktest/kdel 按钮 dataset 用 `provider|account` 拼接、点击时 `split("|")` 还原：帐号名含 `|`（askText 用户可输入）时只取前两段 → 测试/删除打错 provider/帐号。修法：encodeURIComponent 各半段或 JSON dataset。证据：`const [pid, acc] = (btn.dataset.ktest || btn.dataset.kdel || "").split("|")`（providers.js:603）。
11. **tools/modelsync.py:271-275** — `write_json` 非原子 `open("w")+dump` 写 registry.json（同仓 net/store.py `_atomic_write` 有 tmp+replace 范式）：写中断（磁盘满/Ctrl-C）留下半个 JSON，网关启动加载即炸；有时间戳 .bak 可救但需人工。修法：复用原子写。证据：`with open(path, "w", encoding="utf-8") as fh: json.dump(data, fh, ...)`（modelsync.py:273-274）。
12. **tools/ui-audit.mjs:83-99** — `launch()` 15s 启动超时时 Promise reject 但**已 spawn 的 chromium 不 kill**（孤儿进程 + `/tmp/ui-audit-prof-*` 目录累积）；`main().catch` exit(2) 路径同样不清理。修法：超时/异常分支 `proc.kill()` + 删 user-data-dir。证据：`const t = setTimeout(() => rej(new Error("chromium 启动超时")), 15000);`（ui-audit.mjs:91，rej 后无 proc.kill）。

## 已查未见真缺陷（不列项）
- net/linkparser.py（7 协议解析、去重、SIP003 转义边界无害）；net/supervisor.py（退避封顶、systemd 让位哨兵为声明设计）；net/ctlclient.py；net/subscriptions.py merge_nodes 三步去重/manual 保护池；net/log.py 脱敏规则（过度脱敏为 docstring 声明的已批准代价）；ocr/paddle_worker.py（引擎单建、逐文件隔离）；ocr/_http.py shim；webui/ui.js/poller.js（退避+隐藏门控）/core.js（seq 防陈旧）；deploy/*.service（env 缺失用 `-` 前缀降级，pvl.env 缺省变量在 unit 内）；config/oxr-config.yaml（全本地回环）。
