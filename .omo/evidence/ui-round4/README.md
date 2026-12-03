# 插件反代模型侧载 + 指标三轴对齐

## 插件模型侧载
- `GET /api/ui/overview` 的 models 追加 `_plugin_model_entries()`：插件启用且有 `_STATS["models_cache"]` 时，把上游模型（provider=nekorouter、plugin=nekorouter、free 标记）并入；不写 REG/MODELS、不参与本地路由。
- 缓存为空（网关重启后）→ 后台 `asyncio.create_task(fetch_models)` 补拉，下轮轮询侧载。
- 实测：插件启用时 models 45 → 145（+100 上游，含 big-pickle ctx 131072）；模型页计数「145 / 145」，可搜索到 big-pickle。
- tests/test_plugin_models.py 3 测（侧载/禁用/同 id 跳过）。

## 图表三指标对齐
- 延迟：左轴（ms，0/中值/峰值刻度）+ 实线 + 渐变面积。
- 调用量：右轴（0/峰值刻度）+ 半透明竖条（--prism-violet 18%），逐桶对齐，不再与延迟共用一个纵轴。
- 错误：`url(#hatch)` 45° 斜纹图案 + 90% 不透明度的红色条纹柱（透明度+模式），不再画顶部散点。
- 左上角标注「延迟(ms) · 左轴　调用/桶 · 右轴　▨ 错误」；默认三系列全开。
- 实测：42 个调用柱 + 1 个错误斜纹柱；左轴 0/74157/148313、右轴 0/18；console 0。
