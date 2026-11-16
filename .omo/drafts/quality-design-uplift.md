---
slug: quality-design-uplift
status: awaiting-approval
intent: clear
review_required: false
approach: "Wave1 正确性 → Wave2 地基 → Wave3 拆 app.js → Wave4 缓存+通知 → Wave5 契约 M0/M1 → Wave6 ocr 线（owner 追加「碰 ocr」）→ F1–F5 终验"
head_at_draft: 2941a93
created: 2026-11-17
---

# Quality & Design Uplift — 草稿（resume point）

## 0. 用户目标（逐字）
> 「进行一波大的质量与设计提升计划」

上下文承接 m04548「修复里面的缺陷、完成提出了但是未实现的部分、修复不太合理的部分设计、挖掘和深度提升其前后端质量和深度提升其前端设计语言、元素和动效等。提高排版与设计感。推理和输出预算不限，内部预算满当当，所以竭力提升质量。」

## 1. 受影响用户 + 理想态
- **OLMR 操作者（你）**：看仪表盘判断 429 消化/缓存生效/provider 健康 → 理想态：一眼可读、无 FOUC、三主题一致、空态/骨架/aria 齐备。
- **下游 agent 会话**：消费 /v1 与 /GP API → 理想态：错误形状稳定、无双重编码、空 choices 不 500、延迟可预测。
- **未来维护者**：改一处全生效、代码可按页拆分 → 理想态：测试缝收敛到 state/seams 模块，无巨型单文件。

## 2. 勘探证据（两份只读 explore，2026-11-17）

### 前端（webui/：index 604 / css 2484 / app.js 3761 / ui.js 37）
- A 设计一致性：app.css:575-577 `.status-dot` box-shadow 三环违 DESIGN-LANGUAGE（全文件仅此实样）；ui.js:35-37 `skeleton()` 产 `.skel` 但 CSS 定义 `.skeleton`（app.css:1234-1248）且 helper 未被用（app.js:3752 手写）；app.css:2324 端口 hover r:7 vs 文档 r:8；index.html:2 硬编码 `data-theme="dark"` 导致亮色/纯黑用户 FOUC。
- B 排版/IA：仅 stats 有加载骨架（app.js:3751），models/registry/teams/blueprints 无；index.html:508 `#bp-status` 无 role=status，toast(app.js:63-80) 无 aria-live。
- C 质量：app.js 3761 行/142 函数与 ui.js（37 行）严重失衡；轮询无 visibilitychange 门控（app.js:3757/3758 4s/6s）；探活 toast 模板重复两份（1683/3572）；62 处 innerHTML 全部 esc()（无 XSS）；addEventListener 96 处。
- D 蓝图：核心交互完备（拖/平移/缩放/连线/删除 2593-2692 + auto layout + inspector + validate）；缺口：画布空态无引导、校验结果埋折叠 details(index:510)、无撤销/复制节点。

### 后端（gateway/：gateway.py 6133 行/53 端点，214 顶层函数；monkeypatch.gw 166 次/25 文件/37 属性）
- A 结构：gateway.py 6133 行未拆；最长 `_open_stream_with_retry`(2115,169行)/`_post_json_with_retry`(1752,133)/`_exec_modality_tool`(3153,128)；`_registry_save` 18 处重复写样板；方言错误形状流式仍手搓（gemini 3627/3639、ollama 3459+）；16 处模块级可变状态散落（SESSION_AFFINITY/TEAM_HEALTH/METRICS/RETRY_STATS/SESSION_SEEN/MODEL_HEALTH/_CFG_CACHE/_HTTP_POOL/GPU_CACHE/ONLINE_PROBE…）。
- B 正确性：gateway.py:3459 上游错误体双重 JSON 编码（decode→re-dumps 成字符串）；:4405-4408 `_registry_save` 无锁改共享 REG.path + registry.py:352 save 全量同步阻塞 I/O；:3673 `_gpu_snapshot()` 同步 subprocess.run 跑在事件循环（每 overview 请求阻塞≤1.5s）；:2364 等 9 处 `choices[0]` 空数组即 IndexError→500；53 处 except Exception 多处静默吞。
- C 测试缝：166 处 monkeypatch 覆盖 37 属性（12 常量/数据 + 15 函数 seam + 4 处 patch gw.asyncio）→ 拆 routes 前必须先建 gateway/state.py + gateway/seams.py 让测试统一 patch。
- D 性能：/api/ui/teams 对每 online 成员逐个 await _probe_online（N+1，gateway.py:5685-5705），ONLINE_PROBE 无 TTL；json.loads(json.dumps(x)) 深拷贝 3 处（5375/5399/5501）。

## 3. 差距 → 计划要闭合的项（初稿，待 owner 拍板分组）
- W-A 正确性与一致性（无争议）：修双重编码、choices[0] 判空、_gpu_snapshot 异步化、去掉 .status-dot box-shadow、skeleton 类名统一、FOUC 同步主题、aria-live/role=status、端口 r 对齐。
- W-B 体验深化（无争议）：加载骨架铺全页、蓝图空态+校验常显、探活 toast 去重、轮询 visibility 门控。
- W-C 结构重构（owner 决策）：建 gateway/state.py+seams.py → 拆 routes/*.py；按页拆 app.js（需显式 import/export）；_registry_save 事务化。
- W-D 进阶能力（owner 决策/可选）：缓存经济学（省钱估算）、通知中心事件入库、成本闸 cost_per_day、会话粘性档位、OpenAPI scope 区分。

## 4. 需 owner 拍板的 forks（探索无法裁决）
- Q1：W-C 结构重构本轮做还是只建 state.py/seams.py 地基？（拆 6133 行 gateway.py + 166 测试缝，风险高、收益是长期可维护性）
- Q2：app.js 拆模块本轮做吗？（3761 行，需改 script type=module 的 import/export）
- Q3：W-D 进阶能力做哪几项？（缓存经济学/通知入库/成本闸/会话粘性——都是 IDEAS-SYNTHESIS 里 P1/P2）
- Q4：Go/Rust 数据面重写（REWRITE-STUDY）——本轮只冻结契约与做差分工具（M0/M1），还是完全不碰？

## 5. 审批门
- 下一步动作：等用户对 Q1–Q4 的回答 → 定稿 W 分组 → 写 .omo/plans/quality-design-uplift.md（任务行 `- [ ] N.` + executor category + 验收 + QA + commit）→ 停，不实现。
