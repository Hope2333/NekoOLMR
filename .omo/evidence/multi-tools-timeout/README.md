# multi-tools / OML look 超时修理

## 症状
- `multi-tools_look`、`ocr_paddle` 返回 MCP `-32001 Request timed out`
- `multi_engines` 报 `gateway_chat` unreachable (ReadTimeout 15s)
- OML `look_at` 子会话迟迟不返回

## 根因
1. `look_model` 指向 `agnes-3.0-flash`：实测单次 ~60s+（上游慢）→ 必超客户端 60s。
2. OXR 8090 推理 `torch.OutOfMemoryError`（GPU 7.7G 被 T1 llama-server 占满），而 `multi_engines` 只探 GET /models 仍报 ok → look 先走 OXR 必失败，再叠 agnes 慢。
3. 超时全部硬编码：look_oxr 5s / look gateway 60s / nl 300s；paddle 子进程 900s（一卡就 15 分钟，客户端 60s 早死）。
4. 图片按原尺寸 base64 直传（3200px 截图 → 数 MB），放大器耗时与失败率。

## 修复
- 超时全部配置化（`ocr/config.json`）：`look_oxr_timeout_s=25`、`look_gateway_timeout_s=40`、`nl_timeout_s=120`、`paddle_timeout_s=240`、`probe_timeout_s=8`，`multi_tools._timeout()` 读取并钳制 1–600。
- 图片进模型前按 `max_image_side=1568` 缩放 + JPEG(85)（PIL 可用时），实测 3200×2000 → 12.5KB data URL。
- 探活改 `GET /health` 优先（不再用 15s 的 chat 探活）。
- OXR 失败 **60s 熔断**：首次失败后直接走网关（实测第二次 2.0s，不再白等本地 OOM）。
- 网关兜底模型改 `gemini-2.5-flash`（实测 6.96–8.83s，描述准确）；OML `multimodal-looker` agent 同步改 `neko-olmr/gemini-2.5-flash`。
- MCP 配置加 `timeout: 240000`（`~/.config/opencode/opencode.json`）。
- `requests` 缺失环境（测试 venv）用 httpx 垫片（`ocr/_http.py`）。

## 验证
- `pytest`：955 passed / 5 skipped（新增 4 测：超时钳制、分片文本归一、缩放、熔断）。
- MCP 端到端：`multi-tools_look`（gemini-2.5-flash，1440 截图）→ ok=True / 6.96s，正确读出「设置 / 外观 / 深色」。
- `multi_engines`：gateway_chat reachable=true，look_default_model=gemini-2.5-flash。
