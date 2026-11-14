# 非文本模态工具注入 — 实测证据（2026-11-14）

## 单测
`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/test_modality_tools.py -q`
→ 19 passed。全量 `tests/` → 433 passed / 4 skipped。

## 执行器端到端（真实上游）
```json
{"ok": true, "model": "sensenova-u1.5-lite",
 "files": ["/outputs/20261114-202343-532404f3.png"],
 "usage": {"total_tokens": 5945, "images_count": 1, "output_image_type": "HD"}}
```
PIL：2048×2048，mean=(189,168,146)，32×32 unique=894（真实照片级细节）。

## 全链路（在线模型自主调用）
请求：`gemini-2.5-flash`，prompt 要求用 generate_image 画红苹果。
响应 content：`/outputs/20261114-202437-786e1a08.png`；`neko` 无异常标志。
产物：2048×2048，mean=(238,214,215)，unique=291。

## 静态服务与回归
- `GET /outputs/20261114-202343-532404f3.png` → 200，5823173 B
- `GET /health` → 200；`/v1/models` → 45；`/api/ui/registry` → `tool_mode: inject`
- 纯文本在线回归：gemini-2.5-flash → content `"OK"`，无伪 tool_calls
