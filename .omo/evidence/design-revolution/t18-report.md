# T18 整体验收记录（2026-12-12）

矩阵：14 壳 × 3 视口（1440×900 / 834×1180 / 500×900）= 42 组，全部
`ovf=false`、`dataset.shell` 匹配、console 0 错误 → **FAIL 0**

壳清单：rail top dock float editorial terminal atlas canvas terminal-dense palette bento hud broadsheet focus

F1 门禁：pytest 960 passed / 5 skipped；bun 156 tests / 1884 断言 / 0 fail；ui-audit AUDIT OK（117）
F2 交互实测：canvas 四边停靠（56px）/浮岛 268×220/折叠 42×42/手机 FAB；TOC 两级导航；⌘K 命令面板；
   皮肤 `.skin-layer` backgroundImage=data:image/svg+xml；audience=novice 导航可见 5 / expert 9
F3 视觉：matrix/*.png 42 张
F4 零回归：后端 960 全绿，前端 156 全绿，无新增依赖
