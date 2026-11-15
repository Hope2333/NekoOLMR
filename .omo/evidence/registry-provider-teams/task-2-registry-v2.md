# t2 证据 — registry v2 加载器（`refactor(gateway): registry v2 提供者实体与派生镜像`）

## 交付物
- `gateway/registry.py`（新增，纯逻辑，不 import fastapi/httpx）：
  - `Registry`：dict 语义顶层访问（`[]`/`.get`/`.setdefault`/`in`，`__setitem__` 失效派生缓存）
  - `models()` v1=活 dict / v2=派生；`resolved(name)` 深拷贝；`derived_models()`
  - `providers_view()` v1 按 `(base_url,key_path,proxy)` 三元组即时合成 host-slug provider（只读不落盘）
  - `_resplit_v2()` 镜像 online → providers re-split（旧写路径直接改 `REG["models"]` 也不丢）+ `_rebuild_mirror()`
  - `save()` 备份 `.bak-<ts>` + 原子写（`.tmp`→replace）；`load()` 缺失/损坏 → 带上下文 ValueError
- `gateway/gateway.py` 接线：`REG = _regmod.load(REG_PATH)`（双模式导入仿 netctl）；
  `MODELS = REG["models"]` 60+ 读点零改动；4 处 `json.dump(REG)` → `REG.save()`；
  `ui_registry` 返回 `REG.data`
- `tests/test_registry_v2.py`：13 测

## 设计决策
1. **`model_prefix` 不自动提升**（LIFT_CANDIDATES 故意排除）：它有 pin 语义
   （gateway.py:309 pick_online_backend 前缀命中 / :3715 _resolve_upstream_model），
   现状 google-aistudio 1/18 有值；自动上移会把 17 个「未钉死」模型变成「钉死」→
   改变 404 学习/failover 行为，违反零回归。provider 可显式携带 model_prefix 作默认字段。
2. **None 值键规整**：v2 派生/镜像省略 `None` 值键（`cfg.get("proxy")` 与缺键对路由等价，
   已 grep 证实 15 处全 .get/判空写法）。
3. **v1 只读兼容**：无 providers 键时 save() 原样写回、绝不创建 providers 键
   （生产现态 = v1，t2 前后行为逐字节不变）。

## 验证（真实输出）
- `tests/test_registry_v2.py`：**13 passed**（派生相等/活 dict/只读兼容幂等/备份/
  损坏报错/三元组分组 5+5+18/re-split 往返/原地改/增删子/空 provider 剪除）
- 全量 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ~/.venvs/neko-test/bin/python -m pytest tests/ -q`：
  **508 passed / 4 skipped / 0 failed**（495+13）
- fresh-HOME import 无副作用：`HOME=/tmp/rv2-import-test` 下 `import gateway.gateway` OK，
  limits/notifications 状态目录未创建（registry.py 纯读盘）
- 生产冒烟（restart llm-gateway.service 后）：
  `/health`=200 · `/v1/models`=**45** · `/ui`=200 · `agnes-3.0-flash` ping=200（真实响应体）
- `git diff --stat`：gateway/gateway.py +15/−8 · 新增 gateway/registry.py +263 ·
  新增 tests/test_registry_v2.py +200
