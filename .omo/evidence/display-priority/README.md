# 显示名优先 + 卡片/表格打磨（对应用户 4 图）

- **总览在线卡**：接口补 `display_name`（模型主显示名）与 `provider_label`（按 base_url host 反查提供者显示名）；卡片标题=模型显示名、副行=提供者显示名（悬停保留 host）。实测：SenseNova 6.8 Flash / SenseNova · Token Plan。
- **提供者页在线组标题**：`online|<host>` 分组标题改用 host→提供者显示名（`hostDisplayName`）。
- **蓝图卡选中态**：去掉与卡片同名重复的 preset chip（「立即重试」不再出现两次）；选中卡 chip 用 `--on-primary-container` 提升对比。
- **新建组输入框**：裸空框改为带内嵌前缀的控件（`新组名 | input`，高 32px），不再像无字按钮。
- 修过 `_provider_label` 首版缩进语法错误导致网关 500（已恢复，health=200）。
