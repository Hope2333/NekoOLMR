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
| **WebUI** | `webui/` | 8100 `/ui` | 零依赖控制台（vanilla HTML/CSS/JS，无构建链）：总览 / 模型 / 会话 / 指标四页，Prism 设计语言 |
| **部署定义** | `deploy/` | — | systemd user units + opencode provider（拷自 `~/.config`，本仓为源） |
| **权重** | `weights/` | — | 软链到 `~/models` 大权重（44G+，不入库） |

## 路由能力

- **本地**：Bonsai2 2B/4B/9B/27B（`T1` 按余显存自动选档）、OXR、PVL
- **在线**：sensenova / agnes / bailing / openrouter / modelscope / opencode-go
- **亲和**：`X-Session-ID` → 固定后端/档位，均摊并行、提缓存命中与连续性
- **韧性**：上游 429/RPS 立即重试（SSE 不断流）+ 跨后端 failover

## WebUI

浏览器打开 <http://127.0.0.1:8100/ui>（无需登录，仅绑定本机时安全）。

- **零构建**：`webui/{index.html,app.css,app.js}` 三文件 vanilla，gateway 用 `StaticFiles` 挂载 `/ui/assets`，不引入 npm/打包步骤
- **四页**：总览（GPU 显存条 + T1 阶梯实时判定 + 后端探活）· 模型（23 条，按 local/online/vision/running 过滤 + 搜索）· 会话（亲和表，可清空）· 指标（调用延迟平滑面积图 + 后端分布 + 明细表）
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
| OCR 工具链 | `~/models/ocr_tools` | `ocr/` | ✅ 5 工具含 ocr_pvl |
| PVL server | `~/models/pvl` | `pvl/` | ✅ /ocr 验证 |
| OXR serving | `~/models/oxr`(wrapper) | `oxr-serving/` | ✅ 8090 验证 |

- **权重不搬**：`weights/` 用软链指向 `~/models/{bonsai2,oxr,msdl}`（44G+，gitignore 排除）
- **路径零硬编码**：运行时经 `neko_config.py` 发现（env > `~/.config/neko-olmr/` > `/etc/neko-olmr/` > 仓内 `config/`，用户态高于系统级）
- **旧源归档**：`~/models/_neko_migrated_backup_<ts>/`；`~/models/ocr_tools` 为软链（QAT 产物 `qat_out`/`oxr_int8` 待 QAT 完成后迁入仓）

opencode 侧 `provider.neko-olmr` + `mcp.ocr-tools` 已改指本仓（片段见 `deploy/opencode/`），需重开 TUI 生效。
