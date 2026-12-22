# NekoOLMR

**NEKO-Online&Local Model Router** — 本地 + 在线 + 跨域在线统一模型路由与服务栈。

一个根、一套部署定义、git 跟踪。把原本分散在 `~/models/{llm_gateway,ocr_tools,pvl,oxr}` 的服务统一到本仓。

## 架构

| 组件 | 目录 | 端口 | 职责 |
|---|---|---|---|
| **Gateway** | `gateway/` | 8100 | 多方言路由（OpenAI/Anthropic/Ollama/Gemini）；Bonsai2 显卡资源路由（T1）；在线后端 RPS 退避无限重试 + failover；`X-Session-ID` 亲和；SSE mid-stream 恢复 |
| **OCR 工具链** | `ocr/` | MCP stdio | OXR int8 / PaddleOCR-VL / paddle 批量 + CLI + MCP server |
| **PVL server** | `pvl/` | 8094 | PaddleOCR-VL 0.9B 整页文档解析（懒加载 + 闲置卸载） |
| **OXR serving** | `oxr-serving/` | 8000 / 8090 | OXR 1.5B VLM（A+ int8 全参数）OpenAI 兼容 + 文档解析 |
| **WebUI** | `webui/` | 8100 `/ui` | 零依赖控制台（vanilla HTML/CSS/JS，无构建链）：15 页（总览 / 模型 / 会话 / 指标 / 供应商 / 团组 / 设置 等），Prism 设计语言 |
| **部署定义** | `deploy/` | — | systemd user units + opencode provider（拷自 `~/.config`，本仓为源） |
| **权重** | `weights/` | — | 软链到 `~/models` 大权重（44G+，不入库） |

## 路由能力

- **本地**：Bonsai2 2B/4B/9B/27B（`T1` 按余显存自动选档）、OXR、PVL
- **在线**：sensenova / agnes / google 三家
- **亲和**：`X-Session-ID` → 固定后端/档位，均摊并行、提缓存命中与连续性
- **韧性**：上游 429/RPS 立即重试（SSE 不断流）+ 跨后端 failover

## 两套 API 面

网关同时暴露两套端点面（同源后端，作用域不同）：

| 面 | 前缀 | 模型名空间 | 说明 |
|---|---|---|---|
| 整体面 | `/v1/...`、`/v1beta/...` | 45 个成员模型名（本地+在线+T1 档位） | 客户端现状零改动；团队 `passthrough=true` 的 canonical 别名**追加**其中 |
| GP 面 | `/GP/v1/...`（镜像 `/v1` 全部端点） | 仅 `GP/<canonical>` 团队卡 | 前缀改写中间件（`gateway/gp_scope.py`）收窄作用域；`/GP` 无尾路径 307 → `/GP/v1/models` |

`/GP/v1/models` 与整体面 45 集合**交集为空**（只列 `kind=gp` 团队）。

## 提供者 / 团组

registry v2（`docs/REGISTRY-SCHEMA.md`）：在线模型按连接三元组归并为
`providers` 实体，子级只存覆盖项；`teams` 承载 `policy` 组 / `vram-tier`
（T1）/ `gp` 自动编组。行为语义（错误矩阵 8 类 × 动作、限流桶、GP 镜像与
passthrough、迁移回滚步骤）见 `docs/PROVIDERS-TEAMS.md`。WebUI：
「模型」页表格 + 批量编辑（父/子范围）、`#teams` 团组页（双滑条 + 立即重试
+ GP 提议/应用/刷新）、顶栏全局规则面板（错误矩阵/限流/通知，热生效）。

## 网络层

网关（8100）是 mihomo 出站代理的**生命周期属主**：订阅解析 → 配置生成 → 节点池健康 → 进程监管 → 出口核查。完整运维说明见 `docs/NET-LAYER.md`（5 节，本仓权威），此处只列能力清单与端点。

**能力清单**（`net/` 模块，全部迁自 NekoRouter 私有仓并换型）：

- 订阅解析（`linkparser`，7 协议）+ 快照/热刷（`subscriptions`，定时 `refresh.interval_s=3600`）
- 配置生成（`genconfig`，listener 基址 7891+，socks-port 弃用）+ 二进制预检（`preflight`）
- 节点两级探测（`nodeguard`，`pool:auto` 解析）+ 健康预算（`health.budget_ttl_s=3600`）
- 进程监管（`process`）+ 自愈指数退避（`supervisor`，3/6/12/30s，`net_restarts` 计数）
- EC 客户端（`ctlclient`）+ 出口 IP 检测与脱敏（`ipcheck`，`privacy.full_ip=false`）
- 状态/日志（`store`/`log`，脱敏轮转）+ 集中常量（`constants`）

**运维端点**（`/api/net/*`，全部委托 `gateway/netctl.py` 单例，不写 registry）：

| 端点 | 方法 | 语义 |
|---|---|---|
| `/api/net/status` | GET | 总览：可用性/进程/端口/EC/节点计数/出口；降级态 200 + `available:false`（可观测） |
| `/api/net/nodes` | GET | 节点列表（name/type/alive/delay_ms/selected/group）；降级态 200 + `{available:false,nodes:[]}` |
| `/api/net/switch` | POST | 切换节点（可指定 group）；降级态 503 + 中文提示 |
| `/api/net/refresh` | POST | 热刷订阅并重载；降级态 503 + 中文提示 |
| `/api/net/ip` | POST | 出口 IP 检测；降级态 503 + 中文提示 |
| `/api/net/groups` | GET | 代理组（Selector/URLTest/…）与当前选中项（WebUI 用） |
| `/api/net/bindings` | GET | binding 列表：名称/出口节点/监听端口（WebUI 用） |
| `/api/net/bindings` | POST | 设置 binding 出口节点（`node` 空串 = DIRECT；WebUI 用） |
| `/api/net/logs` | GET | mihomo 日志尾部（`?tail=` 1..2000；WebUI 用） |
| `/api/net/probe` | POST | 并发探测节点延迟（`nodes`/`timeout_ms`；WebUI 用） |
| `/api/net/subscriptions` | GET | 订阅源 + 最近刷新历史（WebUI 用） |
| `/api/net/subscriptions/refresh` | POST | 按源热刷订阅并热载（`source` 可选；WebUI 用） |
| `/api/net/action` | POST | start / stop / restart 网络层（WebUI 用） |
| `/api/net/contract-drift` | GET | 只读：registry 声明模型 vs 上游 `/models` 实际（missing/extra），恒 200，绝不改 registry |

**端口表**：

| 端口 | 用途 | 状态 |
|---|---|---|
| 7890 | mihomo mixed（HTTP+SOCKS），网关/在线后端 `proxy` 指向 | 在用 |
| 7891 | legacy `socks-port` | 已弃用（`config/net.json` `socks_port:null`） |
| 7891+ | 每 binding 独立 listener（NekoRouter 设计基址 `LISTENER_BASE_PORT`） | 按 `bindings` 启用 |
| 9090 | mihomo 外部控制器（EC，仅 127.0.0.1） | 在用 |

**接管与回滚**：见 `docs/NET-LAYER.md`「接管」「回滚」两节。当前生产位 `NEKO_NET_DISABLED=1` 降级运行（网络层 no-op，`/api/net/*` GET 200+`available:false`、POST 503，`/v1/*` 不受影响）；生产 cutover **未执行**，由 F3 后统一做。网络层**不新增服务**——`deploy/systemd/nekorouter-mihomo.service` 已降级为 fallback（哨兵存在时 systemd 跳过），非第 5 个常驻服务。

## 非文本模态（图像 / 视频）

网关把图像与视频端点包成 OpenAI function 工具，注入**非流式** `/v1/chat/completions`，让纯文本模型也能"画图/出片"。控制开关在 registry 顶层 `tool_mode`（`inject` 默认 / `passthrough` / `none`），WebUI「后端模型」页右上角可切换。

**直通端点**（原有，客户端可直接调）：

| 端点 | 方法 | 说明 |
|---|---|---|
| `/v1/images/generations` | POST | 文生图（sensenova `size` 常量；agnes `size` 层级 + `ratio`） |
| `/v1/images/edits` | POST | 图生图（agnes 走 `extra_body.image`） |
| `/v1/videos` | POST | 创建异步视频任务，返回 `video_id` |
| `/v1/videos/{video_id}` | GET | 轮询任务状态（`status=completed` 时含 `url`） |
| `/outputs/*` | GET | 模态工具落盘产物（`GATEWAY_OUTPUT_DIR`，默认 `<repo>/outputs`） |

**注入工具**：`generate_image` / `edit_image` / `generate_video` / `video_status`。

规则：
- 仅 **在线后端** 注入（本地 llama-server 未必支持 `tools`，`backend=llama|router` 跳过）。
- 仅当上游返回的 `tool_calls` **全部**属于上述四个工具时才由网关执行；混入调用方自定义工具则原样返回，不劫持。
- 最多 4 轮；超限在响应里标 `neko.tool_rounds_exhausted`。
- 上游对注入返回 400 时自动剥离注入工具重试一次（fail-open），不影响原请求。
- 流式请求不注入（客户端可能不预期 `tool_calls`），保持纯透传。

## WebUI

浏览器打开 <http://127.0.0.1:8100/ui>（无需登录，仅绑定本机时安全）。

- **零构建**：`webui/{index.html,app.css,app.js}` 三文件 vanilla，gateway 用 `StaticFiles` 挂载 `/ui/assets`，不引入 npm/打包步骤
- **15 页**：总览（GPU 显存条 + T1 阶梯实时判定 + 后端探活）· 模型（约 45 条，按 local/online/vision/running 过滤 + 搜索）· 会话（亲和表，可清空）· 指标（调用延迟平滑面积图 + 后端分布 + 明细表）· 供应商 / 团组 / 设置 等（`webui/ui/pages/` 15 页模块，`components.js` 为共享辅助非页）
- **交互**：`1/2/3/4` 切页、`T` 循环主题（dark → light → AMOLED）、`/` 聚焦搜索；`data-theme` 与 `?theme=` 均支持
- **操作**：start/stop 本地后端、pin 默认档位、清空会话/黑名单/指标——全部走 `POST /api/ui/action`
- **设计语言**：`docs/DESIGN-LANGUAGE.md`（Prism：暗色优先、M3 色调阶梯、squircle、200ms `cubic-bezier(.2,0,0,1)`、无阴影靠色调分层）

UI 后端 API（全部只读 GET + 单个 POST 动作入口）：

| 端点 | 说明 |
|---|---|
| `GET /ui` | 控制台页面（按 mtime 注入资源版本号，避免陈旧缓存） |
| `GET /api/ui/overview` | 服务信息、模型表、GPU 快照、T1 决策、后端探活 |
| `GET /api/ui/metrics?window=<秒>` | 调用指标（默认 3600s，环形缓冲 5000 条） |
| `POST /api/ui/action` | `{action: start\|stop\|pin-default\|clear-sessions\|clear-blacklist\|clear-metrics}` |

## 部署

```bash
# systemd user units 从 deploy/systemd/ 安装到 ~/.config/systemd/user/
# opencode provider 从 deploy/opencode/ 合入 ~/.config/opencode/opencode.json
```

## Git 约定

- **跟踪**：源码、`registry.json`/`config.json`（定义系统行为）、`deploy/` 部署定义、文档
- **排除**：模型权重（`*.gguf/*.safetensors/*.pt`）、建造中（`__pycache__/build/dist`）、打包、venv、机密 key

详见 `.gitignore`。

## 迁移状态（2026-11-13）

全部 4 服务已从 `~/models/*` 合入本仓并验证：

| 服务 | 旧位置 | 新位置 | 状态 |
|---|---|---|---|
| Gateway | `~/models/llm_gateway` | `gateway/` | ✅ active, T1 路由验证 |
| OCR 工具链 | `~/models/ocr_tools` | `ocr/` | ✅ 17 工具（OCR×5 + 图像生成/编辑×2 + Multi-Tools：look / look_video / nl_process / ml_process / multi_engines / vid_gen / vid_status / media_models / settings_get / settings_set；逻辑见 `ocr/multi_tools.py`，命令行见 `ocr/mt_cli.py`） |
| PVL server | `~/models/pvl` | `pvl/` | ✅ /ocr 验证 |
| OXR serving | `~/models/oxr`(wrapper) | `oxr-serving/` | ✅ 8090 验证 |

- **权重不搬**：`weights/` 用软链指向 `~/models/{bonsai2,oxr,msdl}`（44G+，gitignore 排除）
- **路径零硬编码**：运行时经 `neko_config.py` 发现（env > `~/.config/neko-olmr/` > `/etc/neko-olmr/` > 仓内 `config/`，用户态高于系统级）
- **旧源归档**：`~/models/_neko_migrated_backup_<ts>/`；`~/models/ocr_tools` 为软链（QAT 产物 `qat_out`/`oxr_int8` 待 QAT 完成后迁入仓）

opencode 侧 `provider.neko-olmr` + `mcp.ocr-tools` 已改指本仓（片段见 `deploy/opencode/`），需重开 TUI 生效。

## 能力溯源

| 能力 | 来源 | 说明 |
|---|---|---|
| `net/linkparser` 7 协议解析 | NekoRouter 私有仓 `Hope2333/nekorouter` | 迁入（`729e7f0`） |
| `net/store` 地基 + `net/log` 脱敏轮转 | NekoRouter | 迁入（`729e7f0`；store 为 orchestrator 补入地基依赖） |
| `net/ctlclient` EC 客户端 + `net/constants` 集中常量 | NekoRouter | 迁入（`c6e5454`） |
| `net/genconfig` 配置生成 + 二进制预检 + 监听端口安全断言 | NekoRouter | 迁入（`8a8792d`，含原测试） |
| `net/process` mihomo 进程生命周期 | NekoRouter | 迁入（`274815f`，本仓状态目录） |
| `net/ipcheck` 出口 IP 检测与脱敏 | NekoRouter | 迁入（`1547c11`，aiohttp→httpx 1:1 换型） |
| `net/nodeguard` 节点守护 + `pool:auto` 解析 | NekoRouter | 迁入（`a584d55`） |
| `net/supervisor` 自愈与指数退避 | NekoRouter | 迁入（`da470f3`） |
| `net/subscriptions` 订阅快照/热刷 + 定时刷新 | NekoRouter | 迁入（`48fea1b`） |
| `gateway/netctl.py` 编排层（NetLayer 单例） | **本仓新建** | 装配 net.* 为网关单一入口；路径收敛到本仓 `STATE_DIR`；`NEKO_NET_DISABLED` 降级 |
| `/api/net/*` 运维端点 | **本仓新建** | 委托 netctl；GET 降级 200+`available:false`、POST 降级 503 中文提示 |
| `config/net.json` | **本仓新建** | 订阅源/端口/探测/健康/刷新/隐私配置 |
| `docs/NET-LAYER.md` | **本仓新建** | 网络层权威运维说明（5 节） |
| `deploy/systemd/nekorouter-mihomo.service` 降级哨兵 | **本仓新建** | `ConditionPathExists=!~/.local/share/neko-olmr/net/.gateway-owned` |
| `tools/modelsync.py` enrich registry | **本仓新建** | 以 opencode 模型库 enrich registry（幂等/不删） |
| `registry` schema 预留（accounts/exposure/priority/canonical_model_id） | **本仓新建** | 路由零触碰 |

**迁移裁决**：aiohttp→httpx 1:1 换型（`1547c11`）；socks-port 弃用（`config/net.json` `socks_port:null`，listener 独占 7891+，见 t4 双 ValueError 实测）。

## 开发工具（UI/质量）

```bash
node tools/ui-audit.mjs                 # 130 项 UI 审计（真实 Chromium；随页面数变）
node tools/ui-visual-diff.mjs           # 视觉回归（对比 .omo/evidence/ui-audit）
python3 tools/gen_tokens.py --check     # token 表是否最新
scripts/smoke.sh --with-ui              # 端点冒烟 + UI 审计
bun test tests/ui/                      # 主题纯函数单测
```

**CI 状态**：`.github/workflows/ci.yml` 在 push/PR 时离线跑 `pytest tests/ -q` + `bun test tests/ui/`
（无秘密；`ui-audit` 需本地网关在线，不进 CI，由 `bash tools/check.sh` 覆盖，见 `docs/DEVELOPING.md`）。

结构索引：`docs/UI-ASSETS.md`；设计规范：`docs/DESIGN-LANGUAGE.md`；token 表：`docs/TOKENS.md`。

## 多模态工具（look）与超时

配置在 `ocr/config.json`：`look_backend`（`oxr` 本地优先）、`look_model`/`fallback_model`（默认 `gemini-2.5-flash`）、`look_oxr_timeout_s`/`look_gateway_timeout_s`/`nl_timeout_s`/`paddle_timeout_s`、`max_image_side`（长图缩到该边长再传）。
本地 OXR OOM（GPU 被 T1 占满）会自动回退网关并熔断 60s；探活走 `GET /health`。

### CLI（multi-tools）

`ocr/mt_cli.py` 只覆盖 multi-tools lane（OCR 批量仍走 `python ocr/ocr.py`）：stdout 只输出 JSON，错误进 stderr 并返回 1，用法错误返回 2。

```bash
python ocr/mt_cli.py engines
python ocr/mt_cli.py look a.png --prompt "描述这张图" --backend gateway
python ocr/mt_cli.py look-video demo.mp4 --frames 8 --out-dir /tmp/frames
python ocr/mt_cli.py img-gen "赛博朋克城市夜景" --n 1 --size 1024x1024 --out-dir /tmp/out
python ocr/mt_cli.py img-edit a.png --prompt "改成水彩" --out /tmp/out/edit.png
python ocr/mt_cli.py vid-gen "海边日落" --duration 5 --ratio 16:9
python ocr/mt_cli.py vid-status <video_id> --wait-s 120 --poll-interval 3
python ocr/mt_cli.py settings-get
python ocr/mt_cli.py settings-set vid_process_timeout_s=300 mt_video_mode=auto
```

`vid-status` 支持 `--wait-s`（最多轮询等待秒数，0=只查一次）与 `--poll-interval`（间隔秒，最小 0.2）；MCP `vid_status` 对应参数 `wait_s`（0–600）与 `poll_interval`（0.2–30）。超时未到终态也正常返回最后一次 payload 并带 `timed_out: true`，返回体另含 `polls`/`wait_s`/`elapsed_s`。

## 扩展设置（multi-tool 六模态）

**实现状态**：本计划 T1–T7 均已实现并入库（六模态 schema / UI / `multi_tools` 消费 / 绕行四态 / 绕行 UI）；本节（及下文「提供者绕行」）为 T8 文档自身。键名与取值以代码为准，本文与代码对拍（`grep -rn "mt_img\|proxy_mode\|net_bypass_retries" README.md docs/`）。

**入口**：设置 → 扩展 → 工具（multi-tool）——六个模态卡片：**图像理解 / 视频理解 / 文生图 / 图生图 / 文生视频 / 图生视频**。渲染 `webui/ui/pages/settings.js:105` `renderExtPane`，控件 key 一律取自 `GET /api/ui/settings` 的真实 items（不自造）。

**配置真源**：键 spec 真源 `gateway/gateway.py:8266` `_SETTINGS_SPEC`，组标签 `:8310` `_SETTINGS_GROUP_LABELS`（`mt_img`/`mt_video`/`mt_gen`/`mt_net`）。**热生效**：mt_* 键在 `_apply_settings`（`:8393`）中被 `continue` 跳过全局变量（`:8412`），只落 `registry.settings`，由网关/MCP **运行时读取**——改完即生效，MCP 常驻进程不重启。端点 `GET/POST /api/ui/settings`（`:8438`/`:8457`，返回 `hot: true`），越界按 min/max 夹紧、非法枚举 400。

### 图像理解（组 `mt_img`）

| 键 | 取值范围 | 默认 |
|---|---|---|
| `img_mode` | `compressed` / `original` | `compressed` |
| `img_format` | `JPEG` / `PNG` / `WEBP` | `WEBP`（省流量） |
| `img_container` | `auto` / `jpeg` / `png` / `webp` | `auto` |
| `img_encoder` | `auto` / `ffmpeg` / `pil` | `auto`（ffmpeg 高压 webp/jpeg，缺 ffmpeg 回落 PIL） |
| `img_size_mode` | `bitrate` / `ratio`（二选一） | `ratio` |
| `img_bitrate_kbps` | 16–8192 | 512 |
| `img_ratio_pct` | 10–100 | 70 |
| `img_original_max_mib` | 4–64 | 20 |
| `img_max_side` | 256–4096 | 1568 |

### 视频理解（组 `mt_video`）

| 键 | 取值范围 | 默认 |
|---|---|---|
| `vid_frame_mode` | `fps` / `frames` | `fps` |
| `vid_fps` | 1–60 | 4 |
| `vid_frames` | 1–256 | 24 |
| `vid_container` | `mp4` / `webm` / `mkv` | `mp4` |
| `vid_encoder` | `h264` / `h265` / `vp9` / `av1` | `h264` |
| `vid_size_mode` | `bitrate` / `ratio`（二选一） | `ratio` |
| `vid_bitrate_kbps` | 128–20000 | 2048 |
| `vid_ratio_pct` | 10–100 | 70 |
| `vid_source_max_mib` | 16–4096 | 256 |
| `vid_process_timeout_s` | 10–3600 | 300 |

### 生成类（组 `mt_gen`，四模态）

| 模态 | 键 | 取值范围 | 默认 |
|---|---|---|---|
| 文生图 | `gen_img_model` | `inherit` 或 registry `image_models` id | `inherit` |
| | `gen_img_size` | `512x512` / `768x768` / `1024x1024` / `1024x1536` / `1536x1024` / `2048x2048` | `1024x1024` |
| | `gen_img_n` | 1–4 | 1 |
| 图生图 | `gen_edit_model` | `inherit` 或 registry `image_models` id | `inherit` |
| 文生视频 | `gen_vid_duration` | 1–30 秒 | 4 |
| | `gen_vid_fps` | 8–60 | 24 |
| | `gen_vid_resolution` | `480p` / `720p` / `1080p` | `720p` |
| 图生视频 | —（暂无独立设置键） | 走网关 image edit 端点，模型见「图生图」 | — |

图生图的尺寸/数量沿用文生图设置（`gen_img_size` / `gen_img_n`），不另设键（`settings.js:158`）。生成参数并入 payload 的优先级：**显式参数 > `gen_*` 设置 > 网关默认**（`ocr/multi_tools.py` `img_gen`/`img_edit`）。

### 行为约束

- **码率 vs 压制比二选一**：`img_size_mode` / `vid_size_mode` 切换，未选中滑条灰显禁用（`extImgDisables`/`extVideoDisables`，`settings.js:38`/`:44`）；只生效选中项。
- **原图硬上限**：`img_mode=original` 不缩放不转码、原字节直传；体积控制全部禁用；超过 `img_original_max_mib`（默认 20 MiB）返回明确错误——**不静默降级、不撞 413**（`multi_tools.py:336-342`）。
- **无 ffmpeg 降级**：`_ffmpeg_tools()` 进程内缓存一次探测（`multi_tools.py:648`）；无 ffmpeg 时视频抽帧返回 `degraded: true` + 明确 note，**不做静默降级**，调用方改走图像路径。
- **registry 三层降级链**（每键独立）：`registry.settings` → `ocr/config.json`（含旧键别名，如 `img_ratio_pct ← image_jpeg_quality`）→ 内置 `_SPEC_DEFAULTS`（`multi_tools.py:61-124`）。registry JSON 解析失败/读到半写文件 → 直接落到下一层。
- **枚举白名单**：格式/容器/编码器/绕行模式全枚举校验（无自由文本拼进 ffmpeg/HTTP 路径）；数值键全部 min/max 夹紧。
- **大视频保护**：抽帧前探体积，超过 `vid_source_max_mib` 明确拒绝；处理全程带 `vid_process_timeout_s` 超时，防 MCP 卡死（`multi_tools.py:703-708`）。

## 提供者绕行（proxy_mode）

四态语义真源 `gateway/proxy_mode.py` `MODES`：

| 态 | 语义 |
|---|---|
| `inherit` | 沿用代理（现行为：`cfg.proxy` 有则用）；**默认，零行为变化** |
| `direct` | 永不代理（忽略 `cfg.proxy`，用于内网/同机服务） |
| `always` | 强制代理；未配置 proxy 值 → 保存 400（复用 `_validate_provider` 的 http(s)/socks5 URL 校验） |
| `on_error` | 先直连；连接级失败时用代理重试一次 |

**`on_error` 边界**：仅「请求未达上游」的连接级失败可重试——`_CONNECT_ERROR_TYPES = (httpx.ConnectError, httpx.ConnectTimeout)` + DNS 解析类；**ReadTimeout / 流中断 / 4xx / 5xx 一律不重试**（请求可能已到达上游/已计费/已创建任务）。重试失败归因原直连错误，不吞掉换代理后的新错误。每次重试记入 `net_bypass_retries`（provider 维度），可在 `/api/ui/metrics` 观察（`gateway.py:6484`）。

**生效优先级**：provider `cfg.proxy_mode`（非 `inherit`）优先 → 否则回落全局 `settings.net_proxy_mode`（`_global_proxy_mode()`，`gateway.py:2550`，热读 registry，缺省 `inherit`）。**本地后端忽略绕行**（`plan_for` 对 `online=False` 恒返回 `inherit`）。

**UI 两处同源**：

- 网络页「提供者绕行」卡：全局默认 seg + 在线提供者列表（`webui/ui/pages/net.js:145`）
- 提供者编辑器：provider 级字段，不进模型 cfg（`webui/ui/pages/providers.js:12`）
- 共用 `webui/ui/proxy-mode.js` 纯函数模块（`PROXY_MODES` / `normalizeProxyMode` / `effectiveProxyMode` / `proxyModeHint`）
- **保存端点唯一**：`POST /api/ui/providers`（`op: "update"`，`name`=provider id，cfg 整体回写 + `proxy_mode`）。两处编辑同一 provider 共用该端点，单一写入者语义；UI 保存前重读 registry 防覆盖。

**proxy 值脱敏**：`maskProxyValue`（`webui/ui/proxy-mode.js:45`）把 `user:pass@host` 回显为 `user:***@host`（保留协议与端口），网络页表格与回显均走它。
