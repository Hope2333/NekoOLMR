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
