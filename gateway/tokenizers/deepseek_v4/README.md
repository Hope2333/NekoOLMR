# DeepSeek V4 tokenizer

- 来源：DeepSeek 官方下载的 `deepseek_v4_tokenizer.zip`（用户提供，2026-12）。
- 文件：`tokenizer.json`（6.37 MB，`tokenizers` 库可直接加载）、`tokenizer_config.json`（chat_template）、`deepseek_tokenizer.py`（官方示例，依赖 transformers）。
- 用途：`gateway/token_count.py` 在 `tokenizers` 库可用时（生产 venv `~/.venvs/oxr`）为 DeepSeek 家族模型提供精确输入 token 计数（`/v1/messages/count_tokens` 与 `_est_tokens`）；缺失时自动回落字符启发式。
