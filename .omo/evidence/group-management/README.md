# 提供者组管理 + 多 Key + 别名（用户 m07080 请求）

## 用户逐字
「继续，而且关于添加API不设定添加按group添加的规则？多API Key由于同一或者是执行分号管理的、绑定之类的、组编辑等等？提供者别名和指定系统能否运作，而且展开收起只有点三角形生效，应该是条目左侧三角形到文字覆盖区域都可点击生效，右侧组编辑似乎完全没有动，也不知道怎么克隆现有组或者是管理组蒙版」

## 交付（HEAD 待提交）
### 后端 gateway.py
- `import re`；`_registry_meta_op` 新增 `rename-group`（改名 + 更新组内模型 group 引用）/ `clone-group`（复制 team 定义，`copy_members=true` 时连模型归属一起复制），都校验组名 `[\w\u4e00-\u9fa5-]{1,40}`、重名 409、不存在 404；分发条件同步扩展。
- 多 API Key：`_load_api_keys(path)` 分号/逗号分隔多路径、去重、跳过缺失；`_load_api_key` 兼容返回首个。`Backend` 加 `_api_keys/_key_idx`，`api_key()` 轮转游标、`rotate_key()`、`key_count()`；`headers()` 每次请求取当前 key。
  - 轮转触发：429 `_record_cooldown` 先 rotate（下个请求用新 key）；401/403 三处（非流/流/模态）经 `_rotate_on_auth_fail` / 直接 rotate；全部用 `getattr(..., lambda: False)()` 防御假 Backend。
- 别名：`resolve()` 扫描 `MODELS[*].alias`（str 或 list，精确小写匹配）优先于模糊路径匹配；顺带修掉重复的 `elif low in ALIASES`。`_validate_reserved_fields` 校验 alias 类型。
### 前端
- providers.js `renderApis` 组头：整条左侧 `.grp-toggle`（三角+标题+计数）可点 + `aria-expanded`；命名组加「编辑」「克隆」按钮。
- bind.js：data-grp 事件改 `.grp-toggle[data-grp]`，新增 data-gedit（askText 改名→rename-group）/ data-gclone（askText 新名 + askConfirm 是否含模型→clone-group）；keydown Enter/Space 触发展开；补 import askText。
- app.css：`.grp-toggle`（hover 洗色、focus-visible ring）、`.grp-tri`、`.grp-acts` 右对齐。
- 添加 API 弹窗：online key_path 标签改「key 路径（~ 可用；多个用 ; 分隔自动轮转）」；新增 alias 字段（逗号分隔，提交拆数组）；group 字段确认已支持按组添加（datalist 来自 online_groups）。checkKeyPath 支持分号多路径检查，显示 N/M 可用。

## 验收（客观）
- 测试：test_group_management.py 4 + test_multikey_alias.py 4；全量 **868 passed / 4 skipped**（初始 15 失败=假 Backend 缺 rotate_key，已用 getattr 防御修复）。
- 活体：health=200 models=45；rename 主力→主力-tmp→主力 均 200，teams=31 一致；snapshot aggregate=03aaf589 OK；活体写入的 registry diff 已 git checkout 还原 + 删 bak + 重启。
- CDP（console 0）：7 个 grp-toggle、编辑/克隆按钮各 1；点文字部分 aria-expanded true→false（changed:true）；编辑弹窗标题「编辑在线组 · 重命名」预填「主力」；添加弹窗 key/alias/group 三字段齐 + 分号提示。
- tmp 隔离测试不污染真实 registry（models 45 teams 31 保持）。

## 边界/未做
- 「指定系统」= exposure/preiority/canonical_model_id 仍为预留字段（当前忽略），未在本轮暴露 UI。
- 多 key 轮转是「下次请求用新 key」（失败请求本身不自动重发）；对 429/401 生效，不跨 provider failover。
- 组管理是就地按钮（编辑/克隆/删除），未做独立「组管理蒙版」大面板。
