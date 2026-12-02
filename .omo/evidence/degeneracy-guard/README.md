# 思考/输出退化守卫（含 /home/miao/Music/文本文件.txt 样本形态）

## 样本形态分类（该文件即活样本）
1. 空白洪流（1400+ 空行）→ `blank_run`
2. 极短行刷屏（「继续」×N）→ `short_repeat`
3. 逐字/抗位移循环（元循环句重复）→ `line_repeat` / `shingle_repeat` / `suffix_repeat` / `token_repeat`
4. 思考相空转（无工具调用纯元叙述）→ 网关不可见（只见过已生成文本），属编排纪律层（证据先于结论/子代理续接规则）

## 实现（degenerate.py）
- `_blank_signal`：尾部连续空行 ≥24 或尾部 60 行空行占比 ≥0.6 → cut 到洪流起点前。
- `_short_repeat_signal`：1–6 字符行 ≥12 次且占短行 ≥80% → cut 到第二次出现前。
- `analyze` 新增两信号；流式/非流式路径自动复用（每 ≥400 字分析）。

## 验证
- tests/test_degenerate_blanks.py 4 测（洪流 cut 落计划末尾前 / 短行刷屏 / 正常代码不误报 / <200 字符地板）
- 文件同构样本（61 行计划 + 1400 空行）→ degenerate=True
- 全量 918 passed / 4 skipped
