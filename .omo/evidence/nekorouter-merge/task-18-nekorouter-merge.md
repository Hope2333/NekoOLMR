# task-18：NekoRouter `translate.py` 按需判定——实证 N/A，不迁

日期：2026-11-14
判定：**N/A（不迁 `translate.py`）**
一句话理由：3 类跨方言探针里唯一真实缺口是 **tool_use/function_call 字段翻译**，而上游 `translate.py` 是「OpenAI-completions↔responses、仅文本」的翻译层，`_check_supported` 对 `tools`/多模态**显式 raise**——迁进来既修不了 tool_use 缺口，还会引入一个禁止 tools 的冗余模块。缺口属于「本仓已有翻译器（`anthropic_to_openai` / `gemini_to_openai`）不覆盖 tools」，不是「缺一个方言翻译模块」。

## 0. 上游 `translate.py` 实际形态（~/Projects/nekorouter/src/nekorouter/gateway/translate.py，112 行）

- 仅三个函数：`translate_chat_to_responses` / `translate_responses_to_chat` / `translate_sse_chunk`，全部**单向 OpenAI completions ↔ responses、仅文本**。
- 红线（docstring 原文）：「仅文本 role/content；tools/function_call/logprobs/n>1/response_format/多模态 content 数组 → `TranslationUnsupported`（网关 501）」。
- `_check_supported()`：`body.get("tools")` → raise；`function_call` → raise；多模态 content 数组 → raise。
- 本仓 `/v1/responses`（gateway.py:1197）已用**自己写的** `responses_input_to_messages` 覆盖 responses 入站，且**支持** `input_image`；不依赖 translate.py。

结论：`translate.py` 与本任务要验证的 Anthropic↔OpenAI↔Gemini tool/多模态翻译**不重叠**。8317 四方言网关本身也在计划 Must-NOT-Have 范围。

## 1. 探针方法

`tools/probe_translate_gap.py`：用 fastapi `TestClient` 直接打真实 app 端点，猴补 `_post_json_with_retry` / `route` / `ensure` 喂一个假 OpenAI 上游（带 tools 时回 `finish_reason:tool_calls`，否则回纯文本），抓「网关发给上游的 payload」+「网关回客户端的 HTTP 响应」。跑法：`NEKO_NET_DISABLED=1 ~/.venvs/neko-test/bin/python tools/probe_translate_gap.py`。

## 2. 用例 (a) Anthropic `tool_use` ↔ OpenAI `tool_calls`（`/v1/messages`）——**真实缺口**

请求体（Anthropic 入站，含 tools + 历史 tool_use + tool_result）：
```json
{"model":"fake-model","max_tokens":64,
 "tools":[{"name":"get_weather","description":"w","input_schema":{"type":"object","properties":{"city":{"type":"string"}}}}],
 "messages":[
  {"role":"user","content":"weather?"},
  {"role":"assistant","content":[{"type":"tool_use","id":"call_1","name":"get_weather","input":{"city":"SF"}}]},
  {"role":"user","content":[{"type":"tool_result","tool_use_id":"call_1","content":"18C sunny"}]}]}
```

网关发给上游的 payload（**失败点**）：
```json
{"messages":[
  {"role":"user","content":"weather?"},
  {"role":"user","content":[{"type":"text","text":"18C sunny"}]}],
 "max_tokens":64,"model":"fake-model"}
```
- assistant 的 `tool_use` 块被 `anthropic_to_openai` **整块丢弃**（该函数只处理 text/image/tool_result）；
- `tools` 参数**未转发**给上游；
- `tool_result` 被降级成纯 text，`tool_use_id` 关联丢失。

HTTP 响应（status 200，**失败点**）：
```json
{"id":"msg_e84c1dfa...","type":"message","role":"assistant","model":"fake",
 "content":[{"type":"text","text":"hi"}],
 "stop_reason":"end_turn","stop_sequence":null,
 "usage":{"input_tokens":1,"output_tokens":1}}
```
- 假上游明明回了 `finish_reason:"tool_calls"` + `tool_calls[]`，但 `/v1/messages` 出站**只拼 text 块**（`choice["message"].get("content")`），`ANTHROPIC_STOP` 映射里虽有 `tool_calls→tool_use` 却因 content 恒取文本而永远走不到；客户端永远看不到 `tool_use` 块。

判定：**确有字段翻译失败**（tool_use 出站丢弃 + tools 不透传 + 响应无 tool_use 块）。**但**此缺口的修复点是本仓 `anthropic_to_openai` / `/v1/messages` 响应组装，**不是迁 `translate.py`**（后者禁 tools）。故本 todo 不迁，缺口如实记录。

## 3. 用例 (b) OpenAI `image_url` ↔ Anthropic `image/source`——**已工作，非缺口**

(b1) `/v1/chat/completions` 带 image_url（OpenAI 入站，透传上游）：status 200，请求 image_url 原样透传，回正常 chat 响应。无翻译需求（同方言直通）。

(b2) `/v1/messages` 带 Anthropic `image/source` base64 入站：
请求：
```json
{"model":"fake-model","max_tokens":32,"messages":[{"role":"user","content":[
 {"type":"text","text":"what"},
 {"type":"image","source":{"type":"base64","media_type":"image/png","data":"QUJD"}}]}]}
```
网关发给上游的 payload（**翻译正确**）：
```json
{"messages":[{"role":"user","content":[
 {"type":"text","text":"what"},
 {"type":"image_url","image_url":{"url":"data:image/png;base64,QUJD"}}]}],
 "max_tokens":32,"model":"fake-model"}
```
HTTP 响应 status 200，正常。判定：`image/source`→`image_url` **已由 `anthropic_to_openai` 正确翻译**，非缺口。

## 4. 用例 (c) Gemini `parts` ↔ OpenAI（`/v1beta`）——**端点存在，非「端点缺失」**

任务简报假设「本仓无 Gemini 入站端点」——**与事实不符**：`/v1beta/models/{model_path:path}`（gateway.py:1777）+ `/v1beta/models`（:1765）**已存在**，由本仓自带的 `gemini_to_openai` / `openai_to_gemini` 服务。

请求体：
```json
{"contents":[{"role":"user","parts":[
 {"text":"hi"},
 {"inlineData":{"mimeType":"image/png","data":"QUJD"}}]}],
 "generationConfig":{"maxOutputTokens":16}}
```
网关发给上游的 payload（text+inlineData→image_url，**翻译正确**）：
```json
{"messages":[{"role":"user","content":[
 {"type":"text","text":"hi"},
 {"type":"image_url","image_url":{"url":"data:image/png;base64,QUJD"}}]}],
 "max_tokens":16,"model":"fake-model"}
```
HTTP 响应 status 200：
```json
{"candidates":[{"content":{"parts":[{"text":"hi"}],"role":"model"},
 "finishReason":"STOP","index":0}],
 "usageMetadata":{"promptTokenCount":1,"candidatesTokenCount":1,"totalTokenCount":2},
 "modelVersion":"fake"}
```
判定：Gemini text+inlineData 翻译**已工作**。`parts` 里的 `functionCall` 同样不被 `gemini_to_openai` 覆盖（同类 tool 缺口，归入 (a) 的结论，非 (c) 独立失败，且同样不是 translate.py 能修的）。

## 5. 总判定

| 用例 | 端点 | 实际结果 | 是否「字段翻译缺失」 | translate.py 能否修 |
|---|---|---|---|---|
| (a) tool_use↔tool_calls | /v1/messages | **失败**（tool_use 丢弃 / tools 不透传 / 响应无 tool_use） | 是 | **否**（禁 tools） |
| (b) image_url↔image/source | /v1/chat + /v1/messages | 已工作 | 否 | — |
| (c) Gemini parts | /v1beta（存在） | text+inlineData 已工作 | 否（tool 同 (a)） | **否** |

按计划验收「仅在确有失败时迁 translate.py，且失败须属字段翻译缺失、translate.py 能修」：(a) 虽失败但非 translate.py 职责；(b)(c) 非失败。→ **N/A，不迁**。tool_use 缺口留作独立后续项（修本仓 `anthropic_to_openai`/响应组装），不在本 todo 范围。

## 6. 全量套件

`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q`
结果见下方「pytest 全量输出」节——基线 402 passed / 4 skipped，本 todo 仅新增证据文件与探针脚本，未改 gateway.py，套件应保持 ≥402 passed / 0 failed。
