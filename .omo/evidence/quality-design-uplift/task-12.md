# Task 12 证据：ocr 质量加固

- 目标：测试覆盖 / 超时阻塞 / 硬编码 / 冗余工具裁定。
- 提交：`test+fix(ocr): 测试覆盖/超时可配/去硬编码/预留工具标注`

## 实现
- **(a) 测试**：`tests/test_ocr_layer.py` 6 测，用 sys.modules 桩注入假 requests（neko-test venv 无 requests，纯内存不打网）：env 超时解析、去硬编码（`grep agnes-3.0-flash multi_tools.py`=0 + config fallback_model）、look OXR→gateway 回退、look gateway 超时返结构化、img_gen 超时返 OcrEngineError（monkeypatch 0.2s 快测）、MCP tools/list=11 + 单工具成功/失败形状 + ml_process 预留标注。
- **(b) 超时**：`ocr.py` 新增 `_timeout_env()`，`IMG_TIMEOUT_S` 默认 380→**60**（env `OCR_IMG_TIMEOUT_S` 覆盖）；`ocr_vlm(image,prompt,cfg,timeout=None)` 加 timeout 参数；`multi_tools.LOOK_TIMEOUT_S` 380→60、`LOOK_OXR_TIMEOUT_S=5`，look 的 OXR 调用传 5s 短超时失败即回退 gateway。
- **(c) 硬编码**：`multi_tools.py` 4 处 `agnes-3.0-flash` 字面量全移除（含 2 处 docstring），统一走 `_look_fallback_model(cfg)`（config.look_model → fallback_model）；config.json 新增 `fallback_model` 键。
- **(d) 预留标注**：ml_process MCP schema description 已含「RESERVED ... reserved=true, wired=false」（mcp_server.py:193-196），保留契约；测试断言标注存在。
- **附带真 bug 修复**：`_look_gateway` 与 `nl_process` 的 `except requests.RequestException` 分支引用了未赋值的 `elapsed`（请求失败即 UnboundLocalError）→ 改为 handler 内 `round(time.time()-t0,3)` 现算。

## 验收
```
pytest tests/test_ocr_layer.py → 6 passed
全量 pytest → 775 passed, 4 skipped（基线 769 → 775）
grep -c 'agnes-3.0-flash' ocr/multi_tools.py → 0
py_compile ocr.py/multi_tools.py/mcp_server.py → OK
OXR venv import 烟测 → IMG_TIMEOUT_S=60.0, fallback=agnes-3.0-flash（来自 config）
MCP tools/list 握手 → 11 工具（含 look/ml_process/multi_engines）
```
- img_gen 超时行为：monkeypatch IMG_TIMEOUT_S=0.2 + 假 post 抛 RequestException → 立即抛 `OcrEngineError: ... unreachable`，不挂起（实测 0.10s 全套）。
