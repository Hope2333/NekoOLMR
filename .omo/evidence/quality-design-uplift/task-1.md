# Task 1 网关正确性加固 — 证据

## 改动（gateway/gateway.py）
1. **双重编码**（ollama 流式错误，原 :3459）：新增 `_upstream_error_message(raw)` 从上游错误体提取可读 message（兼容 OpenAI/anthropic/gemini/纯文本），流式错误改为 `error_payload("ollama", msg, status)` → 客户端收到 `{"error": "boom"}` 而非 `{"error": "{\"error\":{...}}"}`，与非流式形状一致。三个 error.type 不变量未动。
2. **空 choices**（9 处直接下标）：新增 `_safe_choice(result)`，空/畸形 choices 返回 `{}`；9 处 `result/chunk["choices"][0]` 全部改走 helper，`choice["message"]` 改 `(choice.get("message") or {}).get(...)`。上游 200+空 choices 不再 IndexError→500，方言转换返回空文本。
3. **同步阻塞**：`ui_overview` 的 `_gpu_snapshot()` → `await asyncio.to_thread(_gpu_snapshot)`，nvidia-smi（1.5s timeout）不再阻塞事件循环。
4. **写竞态**：模块级 `_REGISTRY_WRITE_LOCK = threading.RLock()`，`_registry_save` 内 `with _REGISTRY_WRITE_LOCK` 包住 path 改写 + REG.save()，并发 UI 写串行化。

## QA（真实命令输出）
- `pytest tests/test_correctness_hardening.py -q` → **10 passed**（happy: 正常 choice/错误提取；failure: 空 choices/畸形体/纯文本/空体；并发: 20 线程 registry.json 始终合法 JSON）
- `pytest tests/ -q` → **749 passed, 4 skipped**（基线 740 + 新增 9→10，零回归）
- `py_compile gateway/gateway.py` → OK
