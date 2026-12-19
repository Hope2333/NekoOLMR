# Round 3：Web 安全面只读审计（XSS / 路径 / SSRF / 鉴权 / 回显 / 执行面）

范围：gateway/gateway.py（8968 行）、gateway/*.py、net/、ocr/、webui/。基线 a6c43ab。只读，未改代码。
方法：路由全枚举→端点逐一取证→WebUI innerHTML 面全量 grep+抽读。分级 P0=可直接利用 / P1=需特定前提 / P2=低危或存疑。

## P0（可直接利用）

1. **SSRF+密钥外发：POST /api/ui/keys op=test / sync-models**（gateway/gateway.py:7048-7061,7078；_sync 6955-7078）
   provider base_url 由本端点 body 直写 registry（_validate_online_cfg:6721-6743 只验 http(s) scheme，无 IP 黑名单）。
   test→`GET {base_url}/models` 携带 `Bearer ~/.secrets 受害者 key`（7051）；sync→同上+把上游 /models 的模型 id **写回 registry**（持久化）。
   触发：能访问 8100 的任意本地/LAN 进程+一条 POST。可达 169.254.169.254（对比 _probe_online:5481 被 _url_allowed 拦住，此路径**无**该闸）、127.0.0.1 内网；错误 `str(e)[:120]` 回显→端口/可达性 oracle。
   修法：keys 两 op 前加 `_url_allowed` + 内网段拒绝（10/8,172.16/12,192.168/16,127/8,169.254/16,::1）；sync 合并的模型名做白名单字符集过滤。

## P1（需特定前提）

2. **nekorouter 可读 SSRF + 客户端 key 泄出**（gateway.py:8849-8893；plugin_nekorouter.py:65-96,151-194,239）
   POST /api/plugins/nekorouter/config 仅 sanitize（http(s) scheme+长度）→ 可指 upstream_base 到元数据/内网；POST /api/plugins/nekorouter/test `fetch_models` 回显 `resp.text[:300]`/`exc[:300]`（可读 oracle，盲变可读写）。
   /zen/{tail}（8896-8968）relay 入站 Authorization（8926）：free_only=false 时本地客户端（opencode 等）的 Bearer key 会被原样发给攻击者 upstream_base。
   前提：nekorouter 插件默认关（plugins.py DEFAULT_ENABLED）。修法：upstream_base 同 1 的 IP 黑名单；relay 不转发 Authorization 或 free_only 强制。
3. **CSRF：全站无 CORS/CSRF 防护**（gateway.py 全文件 grep 零命中 CORSMiddleware/CSRF；写端点如 registry:6879 / providers:8243 / rules:7901 / teams:8230 / plugins:8796 / logs-prune:6003）
   `request.json()` 不查 content-type → 跨源 simple POST（text/plain + JSON 串）免 preflight 直达写端点。浏览器同源策略挡不住 mutation（响应不可读但生效）。
   前提：受害者浏览器可达网关口+落地恶意页。修法：写端点要求自定义头（如 X-Necko-Token）触发 preflight，或 cookie+SameSite/CSRF token。
4. **/v1/* 入站零鉴权**（gateway.py:3294-3338 chat/completions；4372 images/generations 等）
   无入站 Authorization 校验（grep 仅见出站 key 7051/8915）→ 任何可达方无 key 打满本地 GPU/免费档额度、读 /v1/models 枚举模型。非信息泄漏，资源滥用。修法：可选 gateway token（env NEKO_GW_TOKEN，留空=保持现状）+ /v1 写面限流。
5. **webhook 盲 SSRF 内网面**（notify.py:174-200 urlopen 无 scheme/主机校验；调用闸 gateway.py:2017-2018 `_url_allowed`）
   _url_allowed:2141-2148 只拦 `_CLOUD_METADATA_HOSTS`，docstring 明示「本地代理/内网中转放行」→ 攻击者经 POST /api/ui/providers（无鉴权）写 `notify.webhook=http://127.0.0.1:xxxx/` 可盲打内网（不回读内容）。修法：webhook 默认 https-only + 内网段拒绝（或至少 127.0.0.1/169.254 拒绝）。

## P2 / 存疑

6. /outputs 静态服务 symlink 逸出（gateway.py:5595-5599；starlette/staticfiles.py:161-185）
   URL `..` 已被 abspath+commonpath 围栏；但 `follow_symlink=True`（默认）→ outputs 目录内 symlink 指向外部文件可被 /outputs/<name> 读。前提：能向 MODALITY_OUTPUT_DIR 写 symlink（本地写=同信任域）。存疑：网关自身只落普通文件，未发现种 symlink 的入口。修法：mount 处 `follow_symlink=False` 一行。
7. Host 白名单含 "testserver"（gateway.py:5504）：伪造 Host 头即可绕白名单（pytest 默认残留）；默认已放行 127.0.0.1 故增益有限。生产启动剥离 testserver 条目。
8. 敏感回显低危：GET /api/ui/registry:6451-6467 回整份 REG.data（key_path 路径/webhook/note/base_url，key 本体不在 registry）；/api/ui/check-key:6641-6668 回 key 文件 bytes/mode（大小+权限位）。低危信息面。
9. 订阅源内网 https 面（net/subscriptions.py `_fetch_url_source`）：默认 https-only；`insecure:true` 放行 http；`follow_redirects=True` 只验最终 URL scheme，不拦内网 https（如 https://169.254.169.254:8443/）。存疑：URL 源=config/net.json（本地信任面），POST refresh:8466 body 只传 source id（按 id 过滤，未知 404）→ 无 body-URL 入口；触发需改 config。
10. POST /api/ui/action:6382-6448 start/stop 可 terminate 本地后端进程（无鉴权 DoS，本地信任域内）。
11. WebUI `pill(text, cls)` cls 参数未转义（ui.js:16-18）：全调用处为字面量，未利用；属防御缺口记录项。

## XSS 面（渲染层）——已覆盖（证明查过）

- 基础设施：esc() 定义 webui/ui.js:10-13（&<>"' 五实体）；共享组件 statTile/emptyRow/capsuleNote/pill-text（ui.js:16-42）内部全 esc。
- 逐页核实（数据源均可被无鉴权 registry 写控制→攻击链成立前提，渲染层全部拦截）：
  - pages/providers.js：chips/regRow desc/多帐号 chip（:90 labels 已 esc，**非**注入点）/image 模型/nr 模型/regFieldHtml 全 esc（70-360）。
  - pages/overview.js：renderProbes/renderOnline（dispName/host/provider_label）/renderRecent/ladder tier.name+note/KPI 墙（:399 title esc）/spark tooltip label=浏览器生成时间（236）全 esc。
  - pages/nr.js:10-19,57-59,68-72,83-89 全 esc（pluginCard/tiles/up.proxy 在 foot 内）。
  - pages/sessions.js:46-58 通知行 severity/kind/provider/model/message 全 esc。
  - pages/teams.js teamCard（:47-50）、pages/net.js 节点/组行（:43-100）、pages/wsprobe.js:30、pages/analysis.js anaRows（:19 r.key esc）、pages/investigate.js rows()（数值+常量 label）、pages/rules.js、pages/metrics.js renderLogs（只渲常量+数值统计，不渲日志行）、pages/components.js、bind.js 全 esc。
- 结论：未发现渲染层 XSS。真实残余风险在**数据源**（#1/#2 把攻击者可控文本写进 registry），已被 esc 挡住；若未来新页面忘 esc 即成链。

## 静态/路径遍历——已覆盖

- /ui/assets/{asset:path}（gateway.py:5583-5593）：realpath 围栏（root 内 + isfile）→ `../` 被挡。
- /ui/{frag:path}（5601-5604）：深链 RedirectResponse→/ui#frag，无文件访问。
- /api/ui 老路由无参数化文件路径拼接（全部 query/body 驱动；check-key 白名单 ~/.secrets:6653-6655；opencode-catalog:6671 本地 catalog 无 URL）。
- /outputs URL 遍历被 Starlette 围栏（#6 只余 symlink 项）。

## 插件/工具执行面——已覆盖

- gateway/plugins.py：纯元数据+PLUGIN_IDS 白名单（nekorouter/wsprobe），零命令执行；启停=registry 标志位。
- ocr/ocr.py:122-126 PaddleOCR worker：`cmd=[py,worker,args...,files...]` list argv 经 subprocess.run（无 shell=True）→ 文件名不可注入 shell；py/worker 路径来自 ocr config（信任面）。multi-tools MCP 的 dir/文件参数=本地工具语义（调用方即本机）。
- netctl.py（484 行）：零命令执行；probe 节点名经 `if n in proxies` 过滤（:333）；switch/set_binding 只写 mihomo config.yaml（数据）；action 白名单 start/stop/restart。
- /api/ui/rules POST:7901（纯写 retry/limits/blueprint，不 fetch）；teams POST op=probe:8230 走 BACKENDS 模型（registry 派生，同 #1 链）。

## 建议优先级
P0 #1（keys test/sync SSRF+key 外发）→ P1 #2-5 → P2 顺手项。最小改动：一个 `_ssrf_blocked(url)`（内网段+元数据+回环拒绝）插进 keys:7048/7078、nekorouter config:8849、webhook:2017 三处 + outputs `follow_symlink=False`。
