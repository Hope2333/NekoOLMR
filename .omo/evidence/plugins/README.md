# 插件框架 + NekoRouter 可选插件

## 用户要求
「制作和维护 NekoOLMR 的 NekoRouter 可选启用插件及其 WebUI…可作为插件实现启停。不停机维护。」

## 架构
- 路由启动时全部注册，处理器内运行时门禁 `plugins.is_enabled(registry)`；
  `POST /api/ui/plugins` 只写 `registry.plugins.<id>.enabled` → 启停即时生效，无需重启。
- 插件元数据 `gateway/plugins.py`；NekoRouter 实现 `gateway/plugin_nekorouter.py`。
- 前端：导航按钮 `data-plugin` 按启用状态显隐；`#page-nr` 页面 + 设置→扩展→插件 面板。

## 能力
- `GET/POST /api/ui/plugins`：列表 / 启停
- `GET /api/plugins/nekorouter/status|config`、`POST config`、`POST test`
- `/zen/{tail:path}`：OpenCode/Zen 反代（自动注入 canonical 头；免费模型 Bearer public；SSE 透传；HOP 头过滤）
- 上游 base 含 `/v1` 时自动去掉客户端请求里重复的 `v1/` 段

## 活体证据（2026-12-03）
- 默认停用：`/zen/v1/models` → 503 `neko.plugin_disabled`
- 启用后：`/zen/v1/models` → 200，**108 个模型**（2.1s，经 7890 代理）
- `POST /api/plugins/nekorouter/test` → `{ok:true,status:200,ms:2195,count:108}`
- `/zen/v1/chat/completions`（big-pickle）→ 429 `FreeUsageLimitError` 原样透传（上游免费额度用尽，非插件缺陷）
- 停用后立即 503；UI `#nr` 磁贴 4、设置插件卡 1、console_errors=0

## 测试
- `tests/test_plugins.py` 7 passed；全量 913 passed / 4 skipped
