# 会话 / 指标 / 分析 合并为子标签 + 分析维度

用户 m07898 ③。

- 移除 rail「指标」独立项；会话页上方新增 `#sess-tabs`（会话/指标/分析），复用模型页滑动药丸
  （`.mtab` + `.mtab-hl`，positionMtabInd 已泛化到 `.mtabs` 选择器）。
- rail 高亮：metrics/analysis 归到 sessions（railKey 映射）。
- 新增「分析」页：维度药丸（模型/来源/后端/账号/状态/时间）+ 窗口（15m/1h/6h/24h）+ 汇总磁贴 + 明细表。
- 后端 `GET /api/ui/analysis?dim=&window=`：从 METRICS 实时聚合 n/errors/avg/p95/tokens，
  来源取 backend.cfg.provider|source，账号取 backend.account_name()，时间按 15m/1h 分桶。
- 测试 tests/test_analysis_api.py 2 项（模型分组+窗口排除+错误计数；状态/时间维度）。

实测：#sessions 子标签可见且会话高亮、药丸宽 56、top=79；分析页 4 磁贴 + 5 行；
活体 analysis total=330 errors=11（agnes-3.0-flash 284）；console 0。全量 934 passed。
