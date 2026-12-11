# design-system-revolution - Work Plan

## TL;DR (For humans)

**Who this is for and what changes for them:** 本机三端（桌面/平板/手机）访问 8100/ui 的用户。外观系统从「换颜色」升级为「换骨架」：排版/圆角/密度/字体/导航位置全部可调，导航框架可整体切换，皮肤不再是纯色。

**What you'll get:** ① 外观设置五分区（预设主题/预设颜色主题/主题细节/特殊模式/交互模式）；② 14 个视觉框架（8 重构 + 6 新增）× 三端完整设计；③ 真·可停靠悬浮面板（画布）；④ 参数化矢量皮肤引擎（零位图）；⑤ 专家/新手两种交互模式；⑥ 20 框架大计划文档。

**Why this approach:** 槽位系统让业务 DOM 不动、仅重排列布局——框架级切换的最低门槛；皮肤全程序生成——零位图、<10KB、GPU-only 动效。

**What it will NOT do:** 不改任何后端逻辑/端点；不引任何外部运行时依赖；不删除任何现有功能（专家模式=现状基线）；壳层切换不动业务 DOM。

**Effort:** XL
**Risk:** Medium - 布局槽位系统为核心枢纽，若设计不周会导致后续框架全部错位。
**Decisions to sanity-check:** 方案 A（今日 14 框架，余 6 入文档待续）；新手模式 5 页清单（总览/模型/提供者/钥匙/设置）。

Your next move: 已批准（按推荐）。直接执行。Full execution detail follows below.

---

> TL;DR (machine): XL | Medium | 五分区外观 + 槽位系统 + 14 框架三端 + 可停靠悬浮 + 皮肤引擎 + 交互模式 + 20 框架文档

## Scope
### Affected user and ideal state

**Affected user:** 机主本人，桌面（≥1024）/平板（768–1023）/手机（<768）三端访问 8100/ui。今天：外观只有颜色可调，「设计语言」35 套实为同骨架换肤；平板/手机设计不完整；magazine 壳是灾难；canvas 壳是假悬浮。

| Row | Statement | Reason |
| --- | --- | --- |
| IS-1 | 外观设置五层正交清晰：预设主题（35 套合并）/ 预设颜色主题（8 套）/ 主题细节（排版·圆角·密度·描边·动效·字体）/ 特殊模式 / 交互模式，互相组合不覆盖 | 消除「改样式算什么设计语言」的概念混乱 |
| IS-2 | 「设计语言」= 视觉框架级切换，14 框架各有不可替代理念，三端各有完整设计 | 结构级差异，非换肤 |
| IS-3 | 画布壳 = 真·可停靠悬浮面板：四边停靠/自由拖拽、粗细/大小/折叠可调、持久化 | 替换假悬浮 |
| IS-4 | 皮肤 ≠ 颜色：参数化矢量图案 + 材质 + 动效，与颜色主题正交组合 | 「皮肤不是只有颜色」 |
| IS-5 | 新手模式：5 页收敛 + 大触控 + 安全默认；专家 = 当前全功能零变化 | 面向不同人群 |
| IS-6 | audit 三端全覆盖（1440/834/390 × 3 主题 × 13 页 = 117 项） | 平板手机设计补全的验收基础 |
| GAP-1 | 设置分区混乱：「设计语言」下拉与主题预设并列无层级 | T1 |
| GAP-2 | 排版/圆角/密度硬编码 px，不可调 | T2 |
| GAP-3 | 35 套预设未捆绑细节设定 | T3 |
| GAP-4 | 审计只有 1440/390 两档视口 | T4 |
| GAP-5 | 8 壳平板/手机设计残缺 | T5 |
| GAP-6 | magazine 壳信息层级断裂 | T6 |
| GAP-7 | canvas 壳固定小岛不可调 | T7 |
| GAP-8 | 无槽位抽象，壳层各自硬写 CSS | T8 |
| GAP-9 | 框架只有 8 种 | T9–T14 |
| GAP-10 | 皮肤 = 纯颜色 | T15 |
| GAP-11 | 无人群区分 | T16 |
| GAP-12 | 无 20 框架大计划文档 | T17 |

### Must have
- 全部 18 个 todo + F1–F4 按依赖矩阵完成
- 每 todo 独立提交，可单点 revert
- 证据落 `.omo/evidence/design-revolution/`

### Must NOT have (guardrails, anti-slop, scope boundaries)
- 不引任何 npm/外部运行时依赖；皮肤零位图（全程序生成）
- 不改业务逻辑/后端端点（audit/生成器纯工具，唯一后端改动 = 无）
- 壳层切换不得动业务 DOM 结构（只 CSS + body dataset + 槽位排列）
- reduced-motion 必须强制关动效层
- 不删除任何现有功能（专家模式=现状基线）
- 颜色主题/皮肤/细节/交互模式四层正交，任何组合不得互相覆盖

## Verification strategy
> Zero human intervention - all verification is agent-executed.
- Test decision: tests-after + bun 单测（tests/ui/）+ pytest 全量（955+）+ smoke.sh + ui-audit 117 项
- Evidence: `.omo/evidence/design-revolution/task-<N>-design-system-revolution.<ext>`

## Execution strategy
### Parallel execution waves

| Wave | 任务 | 说明 |
|---|---|---|
| W1 | T1（外观五分区）∥ T4（审计平板视口） | 不同文件 |
| W2 | T2（主题细节引擎）→ T3（35 套合并） | 串行（T3 依赖 T2 的 details 结构） |
| W3 | T5（八壳三端）→ T6（atlas）→ T7（canvas 停靠） | 串行（同 app.css 壳层区） |
| W4 | T8（槽位系统）→ T9–T14（六新框架，两两并行） | T9/T11 一批，T10/T12 一批，T13/T14 一批 |
| W5 | T15（皮肤引擎） | 依赖 T2 |
| W6 | T16（交互模式） | 依赖 T1 |
| W7 | T17（文档）→ T18（终验）+ F1/F2 | 收口 |

### Dependency matrix
| Todo | Depends on | Blocks | Can parallelize with |
| --- | --- | --- | --- |
| 1 | — | 2, 3, 16 | 4 |
| 2 | 1 | 3, 15 | — |
| 3 | 2 | — | — |
| 4 | — | 5, 6, 7, 9–14, 18 | 1 |
| 5 | 4 | 6, 7, 9–14 | — |
| 6 | 5 | — | 7 |
| 7 | 5 | — | 6 |
| 8 | 1 | 9–14 | — |
| 9 | 8, 4 | 17 | 11 |
| 10 | 8, 4 | 17 | 12 |
| 11 | 8, 4 | 17 | 9 |
| 12 | 8, 4 | 17 | 10 |
| 13 | 8, 4 | 17 | 14 |
| 14 | 8, 4 | 17 | 13 |
| 15 | 2 | 17 | 16 |
| 16 | 1 | 17 | 15 |
| 17 | 9–14, 15, 16 | 18 | — |
| 18 / F | 全部 | — | — |

## Todos
> Implementation + Test = ONE todo. Never separate.
<!-- APPEND TASK BATCHES BELOW THIS LINE WITH edit/apply_patch - never rewrite the headers above. -->
- [x] 1. 外观「五分区」重组
  What to do / Must NOT do: index.html 外观 pane 重排为五分区——①预设主题（现 design-sel 35 套移入 + 更名）②预设颜色主题（theme-presets 8 套）③主题细节（新占位区，T2 填充）④特殊模式（纯黑/墨水屏，保留）⑤交互模式（新占位区，T16 填充）。settings.js `showSetPane('appearance')` 渲染逻辑同步。不改后端；所有现有控件保留功能。
  Closes: GAP-1
  Parallelization: Wave 1 | Blocked by: — | Blocks: 2, 3, 16
  References: webui/index.html:893-999（外观 pane 现结构）；webui/ui/pages/settings.js（syncAppearance/wireAppearance）；webui/app.css .set-sec/.set-row
  Acceptance criteria (agent-executable): CDP 五分区依次 shown（每区 h4 文本唯一）；`grep -c 'set-sec'` 外观区 ≥5；`bun tools/ui-audit.mjs` 78 OK；console 0
  QA scenarios (name the exact tool + invocation): happy=外观页五分区标题文本序列正确；failure=切分区不崩（console 0），Evidence `.omo/evidence/design-revolution/task-1-design-system-revolution.png`
  Commit: Y | feat(ui): 外观五分区重组（预设主题/颜色主题/主题细节/特殊模式/交互模式）
  Recommended task executor category: deep-low

- [x] 2. 主题细节引擎（排版/圆角/密度/描边/动效/字体）
  What to do / Must NOT do: core.js `THEME_DEFAULT.details={font,scale(12-15px),lh(1.4-1.8),radius(0-20),density(comfort/compact/cozy),stroke,motion}`；`detailVars(cfg)` 输出 `--fs-base/--lh/--r-sm|md|lg|xl/--gap-*`（4/8/12/16/20/24 随密度缩放）/`--ctl-h/--row-h/--stroke-w/--motion-ms`；app.css 将卡片/按钮/表格/输入/磁贴的硬编码圆角间距替换为 token 消费；UI 在「主题细节」区加字体族四选（system-ui/serif/mono/rounded）、字号/行高/圆角滑块、密度三档药丸、描边/动效强度。细节不与颜色主题耦合（正交）。
  Closes: GAP-2
  Parallelization: Wave 2 | Blocked by: 1 | Blocks: 3, 15
  References: webui/ui/core.js:THEME_DEFAULT/_themeVars/applyThemeCfg；webui/app.css 全局 .card/.btn/.stat/.tbl 等 token 消费点；webui/ui/theme-math.js（纯函数层）
  Acceptance criteria (agent-executable): radius=0 后 `getComputedStyle(document.querySelector('.card')).borderRadius`="0px"；密度 compact vs cozy 表格行高差 ≥6px；`bun test tests/ui/theme.test.js` 新增 detailVars 断言全过；audit 0 溢出
  QA scenarios: happy=滑块实时预览 + 「应用」持久化 + 重载保留；failure=极值（radius 20/scale 15/lh 1.8）不破版（audit 过），Evidence task-2-*.png
  Commit: Y | feat(theme): 主题细节引擎（排版/圆角/密度/描边/动效/字体六轴）
  Recommended task executor category: visual-engineering

- [ ] 3. 35 套预设主题捆绑 details
  What to do / Must NOT do: designs.js 每套加 `details` 覆盖（terminal=mono+0 圆角+compact；editorial=serif+大行高+大圆角等），designVars() 合并 details；切预设主题 = 颜色+细节+壳层一起换；用户后续微调细节不回写预设。
  Closes: GAP-3
  Parallelization: Wave 2 | Blocked by: 2 | Blocks: —
  References: webui/ui/designs.js:113-140（DESIGNS/designVars）；theme-math.js
  Acceptance criteria: 切 `top-paper-*` 后 `--font-sans` 含 serif、`--r-lg` ≤4px；切回 rail-prism 恢复默认值；bun 单测（预设捆绑断言）
  QA scenarios: happy=终端预设切出等宽+0 圆角；failure=切 35 套任一套 audit 无溢出，Evidence task-3-*.png
  Commit: Y | feat(designs): 35 套预设主题捆绑细节设定
  Recommended task executor category: deep-low

- [x] 4. 审计工具平板视口（834×1180）
  What to do / Must NOT do: tools/ui-audit.mjs VIEWPORTS 加 `{w:834,h:1180,mobile:false}`；矩阵变 3 主题×3 视口×13 页=117；重冻基线（--update-baseline）。
  Closes: GAP-4
  Parallelization: Wave 1 | Blocked by: — | Blocks: 5, 6, 7, 9–14, 18
  References: tools/ui-audit.mjs:20-46（ALL_PAGES/THEMES/VIEWPORTS）
  Acceptance criteria: `bun tools/ui-audit.mjs 2>&1 | tail -1` 含 117 检查；报告 JSON 含 834 条目
  QA scenarios: happy=117 项全 OK；failure=发现 834 下真溢出则记录为待修（不阻塞 T4 本身），Evidence task-4-*.txt
  Commit: Y | feat(audit): 平板视口 834×1180（矩阵 117 项）
  Recommended task executor category: quick

- [x] 5. 八壳 × 三端设计补全
  What to do / Must NOT do: 断点 768–1023（平板）/ <768（手机）。rail：平板窄图标 56px、手机底栏（现状已有）复核；top：平板横滚、手机汉堡+抽屉；dock：平板右坞窄 56、手机底栏；float：平板浮岛、手机 FAB+sheet；editorial：单列衬线；terminal：手机精简等宽；canvas 见 T7；magazine 见 T6。每壳三端做结构断言。
  Closes: GAP-5
  Parallelization: Wave 3 | Blocked by: 4 | Blocks: 6, 7, 9–14
  References: webui/app.css:3359-3440（壳层区）+ 末尾移动端断点；webui/index.html shell 结构
  Acceptance criteria: `bun test tests/ui/shell-viewport.test.js`（新文件，8 壳×3 视口=24 组结构断言：nav 宽/位置/top 值）全过；audit 117 项 0 溢出
  QA scenarios: happy=8 壳三端结构断言全绿；failure=audit 平板视口发现的溢出修复后重跑全绿，Evidence task-5-*.txt+png
  Commit: Y | feat(shells): 八壳三端（平板/手机）设计补全
  Recommended task executor category: visual-engineering

- [ ] 6. magazine → atlas 重建
  What to do / Must NOT do: atlas = 两级导航（一级 rail 保留分组页签 + 二级页内目录导航）+ 内容地图卡（当前位置在层级中的位置面包屑）；三端设计；删除旧 magazine 样式（designs.js 杂志壳改 atlas 语义）。不动业务页面内容结构。
  Closes: GAP-6
  Parallelization: Wave 3 | Blocked by: 5 | Blocks: —
  References: webui/app.css `[data-shell=magazine]` 区；webui/ui/designs.js SHELLS；index.html rail nav
  Acceptance criteria: `[data-shell=atlas] .subnav` DOM 存在且有 ≥5 项；三端 audit 无溢出；切 atlas 壳 console 0
  QA scenarios: happy=atlas 两级导航可点切换页面；failure=窄屏子导航折叠可用，Evidence task-6-*.png
  Commit: Y | feat(shell): magazine 重建为 atlas（两级导航+内容地图）
  Recommended task executor category: visual-engineering

- [ ] 7. canvas 真·可停靠悬浮面板
  What to do / Must NOT do: `cfg.canvas={dock:top/right/bottom/left/float,size,thick,collapsed}`；停靠四边（nav 吸附为工具条，厚度=thick px）、自由悬浮（可拖、圆角浮岛、size px）、折叠为把手（42px）；拖拽/停靠持久化 localStorage；手机自动退化 FAB。仅改 canvas 壳的 CSS+JS，不动其他壳。
  Closes: GAP-7
  Parallelization: Wave 3 | Blocked by: 5 | Blocks: —
  References: webui/app.css `[data-shell=canvas]` 区；webui/ui/core.js applyThemeCfg
  Acceptance criteria: 四边停靠后 nav 实测宽/高变化（如 top 停靠 h=thick 值）；拖拽后位置写盘重载保留；折叠态宽 42；audit 三端过
  QA scenarios: happy=停靠↔悬浮↔折叠三态切换+持久化；failure=拖出视口自动夹回，Evidence task-7-*.png
  Commit: Y | feat(shell): canvas 可停靠悬浮面板（四边/拖拽/粗细/大小/折叠）
  Recommended task executor category: visual-engineering

- [ ] 8. 布局槽位系统
  What to do / Must NOT do: core.js `applyShell(shell)`：nav/toolbar/content/aside/overlay 五槽位，data-shell 语义标记 + 槽位排列函数（grid-template/position 由 JS 注入 inline style 或 CSS attr 选择器统一驱动）；业务 DOM 不动；每壳注册槽位拓扑表；`tests/ui/slots.test.js` 断言每壳拓扑。这是框架级切换的枢纽，后续框架全部基于它。
  Closes: GAP-8
  Parallelization: Wave 4 | Blocked by: 1 | Blocks: 9–14
  References: webui/app.css 壳层区；webui/ui/core.js；webui/ui/designs.js
  Acceptance criteria: bun 槽位断言全过；切换任一框架 console 0；audit 抽查过
  QA scenarios: happy=14 框架拓扑断言；failure=非法 shell 名回退 rail，Evidence task-8-*.txt
  Commit: Y | feat(core): 布局槽位系统（五槽拓扑，业务 DOM 不动）
  Recommended task executor category: deep-high

- [ ] 9. 新框架 terminal-dense（等宽高密度键盘优先）
  What to do / Must NOT do: designs.js 注册 + 槽位拓扑（top 导航等宽 + content 全宽高密度）；⌘K 命令面板提示；mono 字体强制、行密 compact、圆角 0。
  Closes: GAP-9（部分）
  Parallelization: Wave 4 | Blocked by: 8, 4 | Blocks: 17
  References: designs.js；app.css 壳层区；槽位系统
  Acceptance criteria: 三端结构断言过；该壳 audit 117 过；与皮肤/细节组合正常；console 0
  QA scenarios: happy=切换生效+三端；failure=与颜色主题组合无覆盖，Evidence task-9-*.png
  Commit: Y | feat(framework): terminal-dense 等宽高密度框架
  Recommended task executor category: visual-engineering

- [ ] 10. 新框架 palette（命令面板优先）
  What to do / Must NOT do: chrome 极简（无侧栏，页面只留标题+内容）；⌘K 打开命令面板直达一切页面/操作（搜索导航+动作）；键盘优先。
  Closes: GAP-9（部分）
  Parallelization: Wave 4 | Blocked by: 8, 4 | Blocks: 17
  References: 同上
  Acceptance criteria: ⌘K 面板可搜索切换 13 页；三端断言；audit 过
  QA scenarios: happy=⌘K 搜索「模型」回车直达；failure=Esc 关闭不残留，Evidence task-10-*.png
  Commit: Y | feat(framework): palette 命令面板优先框架
  Recommended task executor category: visual-engineering

- [ ] 11. 新框架 bento（便当格拖拽磁贴）
  What to do / Must NOT do: 首页磁贴可拖拽重排（HTML5 DnD 或 pointer 事件），grid 布局，顺序持久化；其他页保持标准布局。
  Closes: GAP-9（部分）
  Parallelization: Wave 4 | Blocked by: 8, 4 | Blocks: 17
  References: webui/ui/pages/overview.js（磁贴渲染）；state.tiles.order
  Acceptance criteria: 拖拽后顺序写盘重载保留；三端断言；audit 过
  QA scenarios: happy=拖两块磁贴交换位置；failure=reduced-motion 下无拖拽动画但功能可用，Evidence task-11-*.png
  Commit: Y | feat(framework): bento 便当格拖拽磁贴框架
  Recommended task executor category: visual-engineering

- [ ] 12. 新框架 hud（监控台）
  What to do / Must NOT do: 遥测优先：总览大数字+迷你图+状态灯墙满屏仪表盘；页面即仪表盘（model 页等保持可用但从 hud 首屏直达遥测）。
  Closes: GAP-9（部分）
  Parallelization: Wave 4 | Blocked by: 8, 4 | Blocks: 17
  References: overview.js sparkBuckets/tiles；metrics.js
  Acceptance criteria: hud 首屏磁贴 ≥6 且大字号；三端断言；audit 过
  QA scenarios: happy=数据实时刷新；failure=无数据时空态，Evidence task-12-*.png
  Commit: Y | feat(framework): hud 监控台框架
  Recommended task executor category: visual-engineering

- [ ] 13. 新框架 broadsheet（报版多栏）
  What to do / Must NOT do: 多栏报纸式：桌面 3 栏/平板 2 栏/手机 1 栏（CSS columns 或 grid）；标题层级+分栏规则（栏间距、分隔线）。
  Closes: GAP-9（部分）
  Parallelization: Wave 4 | Blocked by: 8, 4 | Blocks: 17
  References: app.css 壳层区
  Acceptance criteria: 三端栏数断言（3/2/1）；audit 过
  QA scenarios: happy=三端栏数正确；failure=长卡片不跨栏断裂（break-inside），Evidence task-13-*.png
  Commit: Y | feat(framework): broadsheet 报版多栏框架
  Recommended task executor category: visual-engineering

- [ ] 14. 新框架 focus（专注单内容）
  What to do / Must NOT do: 一次一事：隐藏其余导航（仅留面包屑+快捷键切换），单内容居中窄栏（720px）；页面间 Cmd+数字 或面包屑切换。
  Closes: GAP-9（部分）
  Parallelization: Wave 4 | Blocked by: 8, 4 | Blocks: 17
  References: app.css 壳层区
  Acceptance criteria: nav 隐藏断言+内容宽 720±8；三端；audit 过
  QA scenarios: happy=面包屑切换页面；failure=快捷键冲突检查，Evidence task-14-*.png
  Commit: Y | feat(framework): focus 专注框架
  Recommended task executor category: visual-engineering

- [ ] 15. 皮肤引擎 v1（矢量图案+材质+动效）
  What to do / Must NOT do: `webui/ui/skins.js`：参数化 SVG 生成器（hex/grid/wave/dots/contour/circuit 图案）→ data URI；材质层（噪点/纸纹，CSS 合成 feTurbulence 或渐变叠加）；动效层（漂移/呼吸/扫描，transform/opacity only，`--skin-speed` 控制，reduced-motion 强制 none）；`data-skin` + `--skin-pattern/--skin-opacity/--skin-speed`；「主题细节」区加图案选择+强度滑块；皮肤与颜色主题正交（叠加不覆盖）。示范皮肤 4–6 套。
  Closes: GAP-10
  Parallelization: Wave 5 | Blocked by: 2 | Blocks: 17
  References: app.css；core.js applyThemeCfg；settings.js
  Acceptance criteria: 切皮肤后 `.card` computed `background-image` 含 `data:image/svg+xml`；reduced-motion 下 animationName="none"；audit 0 溢出；bun 单测（生成器输出非空/<10KB）
  QA scenarios: happy=6 图案切换+强度滑块；failure=皮肤×颜色主题×细节三重组合不互相覆盖，Evidence task-15-*.png
  Commit: Y | feat(skins): 参数化矢量皮肤引擎（图案/材质/动效，零位图）
  Recommended task executor category: visual-engineering

- [ ] 16. 交互模式（专家/新手）
  What to do / Must NOT do: `body[data-audience]`；新手=导航收敛 5 页（总览/模型/提供者/钥匙/设置，其余 hidden）+ 批量/危险操作隐藏（.bulk-bar/.danger）+ 触控目标 ≥44px + 安全默认；专家=现状零变化；设置「交互模式」药丸；持久化。路由守卫：新手直接输 URL 访问隐藏页 → 重定向总览+toast。
  Closes: GAP-11
  Parallelization: Wave 6 | Blocked by: 1 | Blocks: 17
  References: index.html rail nav；core.js applyPage/railKey；bind.js boot
  Acceptance criteria: 新手模式 `document.body.dataset.audience="novice"`、rail 按钮=5、`.bulk-bar` hidden；专家模式与现状 diff=0；audit 两模式过
  QA scenarios: happy=两模式切换持久化；failure=新手 URL 直捣隐藏页被重定向，Evidence task-16-*.png
  Commit: Y | feat(audience): 交互模式（专家/新手）
  Recommended task executor category: deep-low

- [ ] 17. 文档三件套
  What to do / Must NOT do: `docs/VISUAL-FRAMEWORKS.md`（20 框架清单：14 已交付+6 待续 stream/gallery/split/wizard/console/kiosk（radial 让位），每框架一句不可替代理念+参照+状态+验收口径）；DESIGN-LANGUAGE.md 加框架/皮肤/交互模式章；UI-ASSETS.md 分层更新（+skins.js）；`tools/gen_tokens.py --check` 过；~/Projects/neko-ui-design SPEC 同步。
  Closes: GAP-12
  Parallelization: Wave 7 | Blocked by: 9–14, 15, 16 | Blocks: 18
  References: docs/ 目录现有文档
  Acceptance criteria: 文档存在且清单=20；TOKENS check exit 0
  QA scenarios: happy=清单与代码 designs.js 一一对应，Evidence task-17-*.md
  Commit: Y | docs: 20 框架大计划 + 皮肤/交互模式文档
  Recommended task executor category: writing

- [ ] 18. 终验收口
  What to do / Must NOT do: 全量 pytest（≥955）/ bun（含新增）/ scripts/smoke.sh / audit 117 项 0 违例 / 证据 README+截图；推送远端（密钥扫描 0）。
  Closes: 全部 GAP 的最终证明
  Parallelization: Wave 7 | Blocked by: 全部 | Blocks: F
  References: —
  Acceptance criteria: 四门禁全绿 + push 成功
  QA scenarios: happy=一键全绿；failure=任一门禁红则回修不勾选，Evidence task-18-*.txt
  Commit: Y | chore: design-system-revolution 收口证据
  Recommended task executor category: unspecified-high

## Final verification wave
> Runs in parallel after ALL todos. ALL must APPROVE. Surface results and wait for the user's explicit okay before declaring complete.
- [ ] F1. Plan compliance audit
  - 18/18 勾选 + 证据在盘 + 无 scope creep（Must NOT have 逐条核）+ git log 与 todo 对齐
- [ ] F2. Code quality review
  - pytest 0 fail；bun 0 fail；audit 117/117；smoke OK；零 console 错误；gen_tokens --check
- [ ] F3. Real manual QA（CDP 实操）
  - 五分区 UI 逐区操作；14 框架切换三端截图抽验；canvas 停靠/拖拽/折叠实操；皮肤×颜色×细节三重组合；新手模式 5 页+重定向；每项 console 0
- [ ] F4. Ideal-state fidelity
  - IS-1..IS-6 逐行对拍（成功标准表）；缺口 → 新增 todo 不许记笔记了事

## Commit strategy
- 每 todo 一个 feat/fix 提交，消息格式 `feat(<scope>): <summary>`；证据文件随对应提交入库
- 中途发现前序 bug → fix 提交 + 对应 todo 勾选不改

## Success criteria
| IS | Delivering todo(s) | Proving QA scenario | Evidence |
| --- | --- | --- | --- |
| IS-1 | 1, 2, 3 | 五分区+细节六轴+预设捆绑 | task-1/2/3 |
| IS-2 | 8, 9–14, 5 | 槽位拓扑+14 框架三端断言 | task-5/8..14 |
| IS-3 | 7 | canvas 停靠/拖拽/折叠 | task-7 |
| IS-4 | 15 | 皮肤 data URI+组合正交 | task-15 |
| IS-5 | 16 | 新手 5 页+重定向 | task-16 |
| IS-6 | 4 | audit 117 项 | task-4 |
