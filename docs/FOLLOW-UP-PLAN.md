# 后续计划单（NEXT-STEPS）

> 生成于 2026-11-13。覆盖 NekoOLMR 网关（8100）当前已完成后的待办。
> 已落地：在线模型路由（12 在线 + Gemini 17 + 本地）、非文本模态两层（直通 + function-calling 注入）、T1 路由 bug 修复、WebUI 排序/折叠/fmtCtx/Prism v2。

---

## P0 — 非文本模态工具化（第二层 function-calling 注入）✅ 已完成 2026-11-14

> 交付：registry `tool_mode`（inject/passthrough/none）+ 4 个注入工具（generate_image / edit_image / generate_video / video_status）+ ≤4 轮工具循环 + `/outputs` 落盘静态服务 + 在线后端限定 + 400 fail-open + WebUI 开关 + 19 项测试（`tests/test_modality_tools.py`）。
> 实测：在线模型（gemini-2.5-flash）自主调用 generate_image → 落盘 2048×2048 PNG → `/outputs/*` 200 → 模型回复文件路径。
> 代码面：`gateway/gateway.py`（`_modality_tool_specs` / `_with_modality_tools` / `_exec_modality_tool` / `_modality_tool_loop` / `set-tool-mode`）。

第一层（`/v1/images/*`、`/v1/videos` 直通端点）已通。第二层 = 把图像/视频能力作为**工具**挂到 chat 上，让模型自己决定调用。

### 用户已拍板的决策
- **A1 + A2 都做，控制台开关切换，默认 A2**（A1=透传上游 tools；A2=网关注入自研工具 schema）
- **B 全模型注入**（本地 + 在线都能挂工具）
- **C 按工具参数返回类型、默认保存到磁盘**（图像/视频结果默认落盘 + 返回路径）

### 实现步骤
1. **工具 schema 定义**（`gateway/gateway.py`，新增 `MODALITY_TOOLS`）
   - `generate_image`：参数 `model`(sensenova-u1.5-lite / agnes-image-*), `prompt`, `size`（sensenova WxH / agnes 1K-4K）, `response_format`
   - `edit_image`：参数 `model`, `images[]`, `prompt`
   - `generate_video`：参数 `model`(agnes-video-*), `prompt`, `mode`, `seconds`, `size` → 返回 `video_id`
   - `video_status`：参数 `video_id`, `model` → 轮询结果
   - 各 schema 复用第一层端点的处理逻辑（抽成 `async def _handle_image_gen(body)` 等，端点 + 工具调用共用）
2. **注入开关**（WebUI 控制台 / `ui_action` 或全局配置）
   - `tool_mode`: `none` | `passthrough`（A1，透传 body.tools）| `inject`（A2，注入 MODALITY_TOOLS）
   - 默认 `inject`；存 `config/net.json` 同级或 `~/.config/neko-olmr/tools.json`
3. **工具调用循环**（`openai_chat`，gateway.py:818 附近）
   - `inject` 模式：`body["tools"] = MODALITY_TOOLS`；解析响应 `tool_calls` → 逐个执行对应端点 handler → 结果落盘（`C`）→ 追加 `role=tool` message → 再请求模型；循环直到无 tool_calls（设最大轮次 4）
   - 落盘：图像 base64/url → `~/projects/NekoOLMR/outputs/images/`；视频 url 记 `outputs/videos/`
4. **QA**：本地 4b 注入工具能否正确调用 `generate_image`；在线 gemini-2.5-flash 注入 `video_status` 轮询

### 涉及文件
`gateway/gateway.py`（MODALITY_TOOLS + 循环 + ui_action tool_mode）· `webui/ui/pages/models.js`（控制台开关）· `webui/index.html`

---

## ✅ P1 — NekoRouter 网络层迁入（net/ + /api/net + WebUI 网络页）【已完成】

前置事实（已过期，保留作历史）：`~/Projects/nekorouter` 已克隆（私有仓 Hope2333/nekorouter）。net/ 已于 2026-11 迁入（提交链 c63e684→da470f3，`netctl/` 全套在 HEAD，`/api/net/*` 端点已上线）。本机 `nekorouter-mihomo.service`（mihomo）+ FlClash 7890 已就绪。

### 目标
把出站网络治理并入 8100 一个网关：节点池 + 换节点 + 出口 IP + 订阅状态，WebUI 可视化。

### 步骤
1. **迁模块**：`nekorouter/net/{genconfig,nodeguard,ctlclient}.py` → `NekoOLMR/net/`（aiohttp 依赖，NekoOLMR 用 httpx，需适配或保留 aiohttp）
2. **mihomo 控制端点**（`/api/net/ctl`）
   - `GET /api/net/nodes`：节点池 + 存活
   - `POST /api/net/switch`：切 select 组当前节点（ctlclient → mihomo 9090）
   - `GET /api/net/ip`：出口 IP 核查（ipcheck）
3. **mihomo 配置生成**（复用 genconfig）：从 FlClash profile → mihomo 配置，只留可达节点
4. **WebUI 网络页**（`webui/index.html` 新页 + `webui/ui/pages/net.js` 渲染）
   - 节点总数/存活、当前节点、出口 IP、延迟、一键换节点
5. **registry 端口发现**：在线后端 `proxy` 改为读 `config/net.json` 统一发现（现为 `127.0.0.1:7890`）

### 涉及文件
`net/{genconfig,nodeguard,ctlclient}.py`（新）· `gateway/gateway.py`（/api/net/*）· `webui/index.html` + `webui/ui/pages/net.js`

---

## P2 — NekoRouter 高级网络能力（订阅/自愈）
- 订阅刷新（`linkparser` 订阅解析 + 热刷）
- 节点守护（nodeguard 周期探活 + 自动切健康节点）
- 网关自愈（supervisor：mihomo 挂了自动重启）

## P3 — 验证与杂项
- **视频余额**：agnes 余额 $0.0996 < 720P 12s 最低 $0.125 → 充值或换 4s 档才能实测视频生成
- **`ocr/mcp_server.py` 工作树改动**：非本次会话产物，需确认是否保留/回退
- **T1 VRAM→ctx**：当前无 VRAM 计算 ctx 的逻辑（仅 VRAM 选档）；若后续需要"按显存估算可用 ctx"，在 `_tier_decision`（gateway.py:170）补
- **模型 ctx 真值**：sensenova-6.9-flash（原 6.8，已于 2026-12-28 下线）上游报 262144 但用户确认 1M；其他在线模型 ctx 仍需逐一与 opencode.json 真值核对

---

## 优先级
1. ~~**P0**（非文本模态工具化）~~ — ✅ 2026-11-14 完成
2. ~~**P1**（网络层迁入）~~ — ✅ 2026-11-14 完成（25/25，生产仍 `NEKO_NET_DISABLED=1` 降级位）
3. ~~P2~~ supervisor/热刷/modelsync — ✅ 完成
4. ~~**P3**~~ drift/usage — ✅ 完成；余项：视频余额、`ocr/mcp_server.py` 归属、cutover

## 待排期：外观系统扩展（用户 2026-12-07 指示「后续将允许上线」）

| 项 | 说明 | 约束 |
| --- | --- | --- |
| 主题背景（图像/纹理） | 外观面板增加背景层设置（纯色 → 图像/纹理/渐变），含模糊/遮罩/亮度，保证正文对比度 ≥4.5 | 实验特性，默认关闭；与 `bindBg`/纯黑/墨水屏互斥规则需明确 |
| 全元素繁杂装扮（实验） | 允许更自由的组件装饰（描边/纹理/动效），带「实验」标记与一键复位 | 不得破坏 `--primary-fill/--on-primary-fill` 可读性守卫；reduced-motion 下禁用动效 |
| 新手模式（C 端 UI 分支） | 面向普通用户的简化界面：隐藏高级项（token/插件/网络细节）、放大字号与点击区、引导式空态 | 与现有 13 页共享组件；通过 `ui-mode=novice` 切换，不影响专家模式数据 |
