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
| **部署定义** | `deploy/` | — | systemd user units + opencode provider（拷自 `~/.config`，本仓为源） |
| **权重** | `weights/` | — | 软链到 `~/models` 大权重（44G+，不入库） |

## 路由能力

- **本地**：Bonsai2 2B/4B/9B/27B（`T1` 按余显存自动选档）、OXR、PVL
- **在线**：sensenova / agnes / bailing / openrouter / modelscope / opencode-go
- **亲和**：`X-Session-ID` → 固定后端/档位，均摊并行、提缓存命中与连续性
- **韧性**：上游 429/RPS 立即重试（SSE 不断流）+ 跨后端 failover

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
