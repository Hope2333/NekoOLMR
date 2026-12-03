# API 钥匙页（模型页第三个子 tab）

## 交付
- 后端：`GET /api/ui/keys`（provider × 帐号 × 钥匙文件路径 + 存在性 + 模型数，绝不回显 key）；
  `POST /api/ui/keys` op=add-account / remove-account（至少保留一个帐号）/ test（真实上游 /models 探测）。
- 前端：模型页 mtabs 加「钥匙」（桌面/顶栏双份）；`#page-keys` 表格 + 添加帐号 + 行内 测试/删除；
  core.js applyPage/syncModelsTabs/railKey 兼容 keys；providers.js `refreshKeys/wireKeys`。

## 活体验证
- /api/ui/keys 4 条（agnes 主/GH:DLL2333、gemini、sensenova），exists 全 true
- /api/ui/keys op=test agnes 主 → {ok:true,status:200,count:13}
- UI：#page-keys display=block、标题「钥匙」、4 行、mtabs 6（双份×3）、console_errors=0
- 截图 keys-page/{keys-1440.png,keys-390.png}

## registry 修复（同提交）
- 活 registry 曾丢「主力」tag 队 + 模型 group 字段（旧进程停机写盘覆盖）；
  用 4da499c 干净态重建 teams(31) 与 group 字段，保留 accounts 改动。
- `online_groups` 策略壳为迁移设计（migrate_providers.py:74），非缺陷。
