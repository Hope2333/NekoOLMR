# NekoRouter 插件默认只提供免费档位

- 配置新增 `free_only`（默认 true）：`plugin_nekorouter.DEFAULTS` + `cfg_of` + `sanitize_config`。
- `/zen/v1/*`：付费模型请求直接 403 `neko.paid_model_denied`（不走上游）；实测 `claude-sonnet-9` → 403。
- `/zen/v1/models`：免费档位模式下只透出 `*-free`/`big-pickle`（实测 10 个、0 个非免费；并剔除 content-length 防 Body 校验错）。
- WebUI 模型页：插件模型侧载同样只含免费档位（overview 45→55：+10），标记 `plugin`。
- 模型行展示：提供者列「插件」蓝色 pill；状态列「插件 · 在线」蓝色 pill；不显示 加载/卸载/默认/属性/恢复 动作（非 registry 模型不可编辑）。
- 插件禁用/注销：`_plugin_model_entries()` 直接返回 []（单测覆盖），前端轮询/刷新后消失。
- 测试：tests/test_plugin_models.py 6 测（侧载/禁用/同 id 跳过/默认 free-only/关 free_only/付费 403）；全量 945 passed。

## 提供者命名
- 插件侧载模型的提供者列：`NekoRouter · OpenCode Free`（蓝色 pill，title「由 NekoRouter 插件侧载」）；状态列仍为「插件 · 在线」。
- 后端 `_plugin_model_entries` 增 `provider_label` / `plugin_name`（free_only 时来源写 OpenCode Free，关闭时 OpenCode Zen）。
- 添加 API 弹窗快选文案同步 `NekoRouter · OpenCode Free（插件）`。
