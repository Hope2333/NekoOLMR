# 退化生成保护（隐藏内置全局规则）

## 背景

模型偶尔陷入无限重复（同一段落 / 同一引用列表 / 同一句 Thought 反复输出），
直到撞 `max_tokens` 才停。用户要求：**流式检测 → 阻断 → 清理 → 一次接续**，
作为隐藏的内置全局规则，只暴露 `sensitivity` 供调试。

## 实现

- `gateway/degenerate.py`（纯逻辑，无 I/O）
  - 四类信号取最早 cut：行级重复、60 字符滑窗 shingle、24-token n-gram、归一化长后缀回溯、12 字符短串高频。
  - 阈值 `0.90 - 0.30 * sensitivity`（0 宽松 → 1 严格）。
  - `clean()`：整体重复（cut=0）时保留一个周期，不返回空串。
- `gateway/gateway.py`
  - `_degeneracy_cfg()` 读 `registry.policy_global.degeneracy`（enabled / sensitivity / max_retries，clamp 0..2），默认开启。
  - 非流式 2xx：`_maybe_continue_degenerate()` —— 检测退化 → 清理 → 以 `messages + [assistant(cleaned), user(继续…)]` 续写一次（`max_tokens` 夹到 2048），合并 `cleaned + "\n\n" + 续写`；失败则仅清理。
  - 流式 `_relay_sse`：边转发边累积正文，每增长 ≥400 字检查一次；退化即停止转发上游，清理后做一次非流式续写，以 OpenAI delta 追加，补 `finish_reason=stop` 与 `[DONE]`。
  - 方言兼容：`_response_text/_set_response_text` 覆盖 OpenAI / Anthropic / Gemini / Responses。
- 规则暴露：`/api/ui/policy` `set-global` 接受 `degeneracy.{enabled,sensitivity,max_retries}`（越界 400）；`get-global` 返回 `degeneracy_defaults`。
- UI：规则抽屉新增「退化保护（内置）」敏感度滑条（0–1，step 0.05）。

## 验证

- `tests/test_degenerate.py` 5 项：正常文本不误报 / 重复行 / 数字变化的近似重复 / 短文本不判 / sensitivity 单调。
- `tests/test_degeneracy_guard.py` 5 项：非流式清理+单次接续 / 无 messages 仅清理 / 健康文本不动 / 流式提前停止并补 `[DONE]` / 规则校验 400 与默认值。
- 全量：**890 passed / 4 skipped**。
- 活体：`get-global` 返回 `{'enabled': True, 'sensitivity': 0.75, 'max_retries': 1}`；`set-global` 0.9 → 200（备份生成）；非法 2 → 400；随后 `git checkout` 还原 registry 并重启。
- UI：CDP `slider=0.75 out=0.75 vis=grid`、`console_errors=0`；截图 `rules-1440.png` / `rules-390.png`。

## 边界

- 已流出的重复前缀无法回收（SSE 不可撤回），保护目标是**尽快停止并接续**。
- 续写仅在 payload 含 `messages`（OpenAI / Anthropic 形）时执行；Gemini `contents` 形态只清理不续写。
- Anthropic / Gemini 的流式路径（`_anthropic_stream`、Gemini `stream()`）暂未接入，仅 OpenAI 兼容流覆盖。