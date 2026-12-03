# 会话子导航镜像 / 通知筛选右置 / 分析去图标 / 调查页

## 变更
- 子标签镜像公共化：`MTAB_GROUPS`（models / sess 两组）+ `.mtab[data-stab]` 全局 is-on；新增 `#sess-tabs-top` 顶栏镜像；滚动 12px 后合并到标题栏（stuck 时组内条 opacity 0、镜像 is-visible）。
- 图标+文字对齐：`.mtab` / `.seg>button` 改 inline-flex + gap 6px（实测 icon 右边到文字左边 6px、垂直中心差 0px）。
- 弹性事件通知：`#ntf-filters` 移入 `.section-title`，`margin-left:auto` 靠右（实测右缘与标题右缘差 0px）。
- 分析页「模型」维度去掉误加的 SVG（6 个维度按钮 svg 数均为 0）。
- 新增子标签「调查」`#page-investigate`：数据源（聚合/原始）、桶宽、快捷区间、A/B 对比、折线 + 汇总表；rollup 空自动回落 raw。
- 实测：调查页 6 点 raw、A 行 1,645 次/25 错/1.5%/37.3s/127.8s；B 无数据显示「无数据」。
- 矩阵：11 页 × 1440 无横向溢出、无骨架残留；390 调查页 sw==cw==500、无控件越界；console 0。
