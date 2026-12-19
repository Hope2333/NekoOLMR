# multi-tools-settings-and-proxy-bypass - Work Plan

## TL;DR (For humans)

**Who this is for and what changes for them:** 机主本人（8100/ui 与 MCP 多模态工具使用者）。两件事：① multi-tools 从「固定参数」升级为「按模态可调」——图像理解/视频理解/文生图/图生图/文生视频/图生视频各有独立设置（压制 vs 原图、格式/容器/编码器、码率或压制比二选一滑条等）；② 网络新增**提供者绕行**（不代理/全代理/网络错误时代理），解决网络波动时 Agnes 等在线提供者失效，且逐提供者可设、未来新提供者自动可配。

**What you'll get:** 设置 → 扩展 → 工具（multi-tool/MCP）分组；六个模态各自的设置块（含各自专有项）；网络页提供者绕行规则（全局默认 + 逐提供者覆盖）；网关按绕行规则重试；MCP 工具按新配置处理上传/生成。

**Why this approach:** 现有多模态压缩参数已集中在 `ocr/multi_tools.py::_data_url`，网关代理已集中在 `Backend.proxy`——两处各加一层策略即可，不引新依赖、不改业务端点。

**What it will NOT do:** 不改 MCP 工具签名/返回结构（look/nl_process/ml_process/img_gen/img_edit/ocr_* 接口不变）；不引 ffmpeg 之外的编码器依赖（视频编码优先复用已有路径，无则降级为抽帧+JPEG）；不改在线后端的 base_url/model 语义；不动执行中的 design-system-revolution 计划。

**Effort:** M
**Risk:** Medium —— 代理绕行改变网络调用路径，需保证 `on_error` 只多一次重试、不放大故障。
**Decisions to sanity-check:** D1 配置真源=registry.settings（ocr/config.json 降级为引导默认）；D2 码率/压制比二选一（radio）；D3 proxy_mode 四态 inherit/direct/always/on_error，默认 inherit 零行为变化。

Your next move: 用户已要求「插入拟订新计划（执行中计划不受影响）」。本文件为待执行计划，批准后另开 worker 执行。

---

> TL;DR (machine): M | Medium | 六模态可调设置 + 提供者绕行四态 + 网关重试 + MCP 消费

## Scope

### Affected user and ideal state

**Affected user:** 机主本人。今天：multi-tools 参数写死在 `ocr/config.json`（max_image_side=1568、jpeg_quality=85），没有按模态区分；在线提供者只能「设了 proxy 就永远走代理」或「不设就直连」，网络波动时 Agnes 直接失败。

| Row | Statement | Reason |
| --- | --- | --- |
| IS-1 | 设置→扩展→工具（multi-tool）下六模态分块：图像理解 / 视频理解 / 文生图 / 图生图 / 文生视频 / 图生视频，各设各的，互不影响 | 模态处理链路完全不同，参数不能共用 |
| IS-2 | 图像理解：模式（压制/原图）、格式（JPEG/PNG/WEBP）、容器、编码器；体积控制二选一：码率滑条或压制比滑条（radio 切换） | 用户明确要求 |
| IS-3 | 视频理解：抽帧策略（fps 或帧数）、容器、编码器、码率或压制比二选一 | 同上，视频专有 |
| IS-4 | 生成类：文生图/图生图/文生视频/图生视频各带模型与专有参数（尺寸/n/时长/清晰度等），默认沿用现 registry | 各自专有设定 |
| IS-5 | 网络页：绕行全局默认（不代理/全代理/网络错误时代理）+ 逐提供者覆盖；Agnes 网络波动时 `on_error` 自动补代理重试一次 | 解决失效；未来提供者自动可配 |
| IS-6 | 所有设置热生效、持久化（registry.settings），MCP 进程不重启即读到新值 | 现有多模态工具是常驻进程 |

### Gaps (today → ideal)

| Row | Gap | Closes |
| --- | --- | --- |
| GAP-1 | 设置页无「扩展/工具」分区，multi-tools 参数无 UI | T1 |
| GAP-2 | 六模态参数未建模（现只有全局 max_image_side/jpeg_quality） | T2 |
| GAP-3 | 图像理解无格式/容器/编码器/码率/压制比概念 | T3 |
| GAP-4 | 视频理解无抽帧/编码/码率配置 | T4 |
| GAP-5 | 生成类参数未暴露 | T5 |
| GAP-6 | multi_tools 不消费新配置 | T6 |
| GAP-7 | 网关无绕行策略（proxy 只有「有/无」） | T7 |
| GAP-8 | 网络页无提供者绕行 UI | T8 |

### Decisions

- **D1 配置真源**：新设置写 `registry.settings`（groups: `mt_img`/`mt_video`/`mt_gen`/`mt_net`）；`ocr/config.json` 保留为引导默认（首次无 registry 值时用）。multi_tools 每次调用读 registry（文件读，毫秒级），缺失回退 config.json → 内置 `_DEFAULTS`。
- **D2 二选一**：`size_mode: "bitrate" | "ratio"`，radio 切换；只生效选中的那个滑条，另一个灰显。
- **D3 proxy_mode 四态**：`inherit`（默认，现行为：cfg.proxy 有则用）/ `direct`（永不代理）/ `always`（强制代理，需 proxy 值否则 400）/ `on_error`（先直连，网络级错误时用代理重试一次）。仅在线后端生效；本地后端忽略。
- **D4 视频压缩降级**：有 ffmpeg 则用（容器/编码器/码率）；无则抽帧 JPEG 序列（复用图像压制参数），UI 标注「无 ffmpeg 时降级」。
- **D5 绕行 UI 位置**：网络页新增「提供者绕行」卡（列表 = registry 在线后端 + 全局默认），提供者编辑器内亦有同字段（两处同源）。

### 安全与健壮性补丁（绑定约束，优先级高于各任务正文）

- **P1 白名单枚举（防注入）**：格式/容器/编码器/绕行模式一律服务端枚举校验（JPEG/PNG/WEBP；mp4/webm/mkv；h264/h265/vp9/av1；inherit/direct/always/on_error）。**不接受任何自由文本**拼进 ffmpeg/HTTP 路径；数值键全部 min/max 夹紧（现有 `_apply_settings` 越界拒绝语义）。
- **P2 重试幂等边界**：`on_error` 只在「请求未达上游」的连接级失败（ConnectError/ConnectTimeout/DNS）重试一次；**ReadTimeout/流中断不重试**（可能已计费/已创建任务）；重试失败归因原直连错误（不吞换代理后的新错误）；新增计数指标 `net_bypass_retries`（provider 维度）供指标页观察。
- **P3 原图模式硬上限**：`img_mode=original` 仍设绝对上限（默认 20 MiB，可配 `img_original_max_mib` 4–64）；超限返回明确错误（不静默降级、不 413 撞网关）。保护上传链路与上游体积限制。
- **P4 registry 读容错**：MCP 每调用读 registry.json 须容错——JSON 解析失败/读到半写文件 → 回退 `ocr/config.json` → 再回退内置 `_DEFAULTS`（三层降级链）；网关写 registry 已是临时文件+rename 原子写，读侧不假设。
- **P5 ffmpeg 探测缓存**：`shutil.which("ffmpeg")` + 版本探测结果进程内缓存一次；不存在时容器/编码器 UI 标注降级（抽帧 JPEG）且服务端同样拒绝显式要求视频转码的值（回退抽帧并注明）。
- **P6 proxy 值复用校验**：绕行设置保存与 `always` 模式启用时复用现有 `_validate_provider` 的 http(s)/socks5 URL 校验；UI 回显 proxy 含凭据时脱敏（`user:***@host`）。
- **P7 大视频资源保护**：抽帧/转码前探测文件大小与时长，超过 `vid_source_max_mib`（默认 256，可配）或时长上限直接拒绝并给明确提示；处理全程带超时（复用 `paddle_timeout_s` 模式新增 `vid_process_timeout_s`），防 MCP 卡死。
- **P8 并发写边界**：绕行模式两处编辑（网络页/提供者编辑器）共用同一保存端点（`set-proxy-mode`），单一写入者语义；UI 端打开时刷新读取，保存前重读防覆盖。

### Must-NOT-Have

- 不加新依赖（ffmpeg 已有则用，没有不装）
- 不改 MCP 工具签名与返回结构
- 不改中文档无关的现有设置项语义
- 不实现视频转码以外的编辑能力（剪辑/字幕等）
- 不动 design-system-revolution 计划的任何文件
- 不引入任何自由文本可拼接进子进程参数/URL 的设置项（P1 全枚举）
- `on_error` 不重试任何可能已到达上游的请求（P2）

## Todos

> Implementation + Test = ONE todo. Never separate.

- [x] 1. 设置页「扩展」pane + 工具（multi-tool）骨架
  What to do / Must NOT do: index.html 侧栏加 `data-set="ext"`「扩展」项 + `data-setpane="ext"` 区块；settings.js `showSetPane` 支持渲染 ext pane（静态骨架 + 子标签「工具（multi-tool）| 网络绕行」其中网络绕行复用网络页卡也可，二者取一并在 T8 定）；不写业务逻辑。
  Closes: GAP-1
  Parallelization: Wave 1 | Blocked by: — | Blocks: 2,3,4,5
  References: webui/index.html 736-747；webui/ui/pages/settings.js:12-56
  Acceptance criteria: 设置页出现「扩展」，点击显示工具子区；其他 pane 不受影响；审计 117 项过。
  QA scenarios: happy=切到扩展 pane 渲染骨架；failure=切回其他 pane 无残留，Evidence task-1-*.png
  Commit: Y | feat(settings): 新增「扩展」分区骨架（工具/multi-tool）
  Recommended task executor category: deep-low

- [x] 2. 六模态设置 schema（后端 spec + 读 API）
  What to do / Must NOT do: gateway.py `_SETTINGS_SPEC` 追加 groups `mt_img`/`mt_video`/`mt_gen`，键见 D1/D2（如 img_mode, img_format, img_container, img_encoder, img_size_mode, img_bitrate_kbps, img_ratio_pct, vid_fps, vid_frames, vid_container, vid_encoder, vid_size_mode, …, gen_img_size/n, gen_edit_model, gen_vid_duration/fps/resolution）；`_telemetry` 无关；`_apply_settings` 对 mt_* 键热应用（写入 registry 后通知无需重启）。不得改现有键。
  Closes: GAP-2
  Parallelization: Wave 1 | Blocked by: 1 | Blocks: 3,4,5,6
  References: gateway/gateway.py:7670-7690（_SETTINGS_SPEC）；`_settings_values`/`_apply_settings`
  Acceptance criteria: `GET /api/ui/settings` 返回新键；POST 越界被拒；registry 持久化；pytest 旧用例全过。
  QA scenarios: happy=读/写/持久化；failure=越界 400，Evidence task-2.txt
  Commit: Y | feat(settings): 六模态 multi-tool 设置 schema
  Recommended task executor category: deep-low

- [x] 3. 图像理解设置 UI（压制/原图、格式/容器/编码器、码率 vs 压制比）
  What to do / Must NOT do: settings.js ext pane 渲染「图像理解」块：模式 seg（压制/原图）、格式 select（JPEG/PNG/WEBP）、容器 select（随格式联动或注释）、编码器 select（PIL/自动）、体积控制 radio（码率|压制比）+ 两个 range 滑条（未选中灰显）+ 实时数值标签；保存走 `_settings_save`。不改后端。
  Closes: GAP-3
  Parallelization: Wave 2 | Blocked by: 2 | Blocks: 6
  References: settings.js 现有 set-form 渲染；app.css .seg/.set-row
  Acceptance criteria: 选原图时体积控件灰显；切 radio 只启用对应滑条；保存后刷新不丢；audit 过。
  QA scenarios: happy=全控件交互+持久化；failure=原图+码率组合被正确禁用，Evidence task-3-*.png
  Commit: Y | feat(settings): 图像理解模态设置
  Recommended task executor category: visual-engineering

- [x] 4. 视频理解 + 生成类设置 UI
  What to do / Must NOT do: 同 pane 渲染「视频理解」（抽帧 fps/帧数、容器、编码器、码率|压制比）与「生成类」四块（文生图/图生图/文生视频/图生视频：模型 select 来自 `/api/ui/registry` image/video 模型、尺寸/n/时长/清晰度等专有项）；ffmpeg 不存在时容器/编码器标注降级。不改后端。
  Closes: GAP-4, GAP-5
  Parallelization: Wave 2 | Blocked by: 2 | Blocks: 6
  Acceptance criteria: 四生成块各自字段独立；模型下拉有值；audit 过。
  QA scenarios: happy=每块独立保存；failure=无 ffmpeg 提示降级，Evidence task-4-*.png
  Commit: Y | feat(settings): 视频理解与生成类模态设置
  Recommended task executor category: visual-engineering

- [x] 5. multi_tools 消费新配置
  What to do / Must NOT do: `ocr/multi_tools.py` 新增 `_settings()`（读 registry.json settings，回退 ocr/config.json）；`_data_url` 按 img_* 实现：mode=original 直传、format/container/encoder 选择、size_mode=bitrate 目标体积反推质量或 ratio 直接缩放（二选一语义严格）；视频理解抽帧按 vid_*；`img_gen/img_edit` 将 gen_* 默认参数并入 payload（用户显式参数优先）。不改工具签名。
  Closes: GAP-6
  Parallelization: Wave 3 | Blocked by: 2,3,4 | Blocks: 6
  Acceptance criteria: 单测覆盖 mode/format/ratio/bitrate 四路径与生成参数透传；MCP look 端到端仍通。
  QA scenarios: happy=四种压制组合输出体积/格式正确；failure=registry 缺失回退 config.json，Evidence task-5.txt
  Commit: Y | feat(mcp): multi-tools 按模态配置处理上传/生成
  Recommended task executor category: deep-low

- [x] 6. 网关提供者绕行（proxy_mode 四态 + on_error 重试）
  What to do / Must NOT do: Backend 增 `proxy_mode`（registry 后端 cfg，默认 inherit）；集中一个 `_client_for(backend, timeout)`/`_with_proxy_fallback(backend, fn)`，把 8 处 `httpx.AsyncClient(proxy=backend.proxy)` 调用点收敛（2038/2043/2325/2337/4176/5285/8467 等）；on_error 网络异常重试一次带代理（连接/超时/DNS 类，不重试 4xx/5xx）；direct 忽略 cfg.proxy；always 无 proxy 返回配置错误。不得改变重试/整流既有语义。
  Closes: GAP-7
  Parallelization: Wave 4 | Blocked by: 2（spec 含 mt_net 全局默认） | Blocks: 8
  Acceptance criteria: 四态单测（httpx MockTransport）；Agnes on_error 模拟网络错→第二次走代理成功；旧测试全过。
  QA scenarios: happy=direct/always/inherit 行为；failure=on_error 只重试一次且 4xx 不重试，Evidence task-6.txt
  Commit: Y | feat(gateway): 提供者绕行四态（direct/always/on_error/inherit）
  Recommended task executor category: deep-high

- [x] 7. 网络页「提供者绕行」UI + 提供者编辑器字段
  What to do / Must NOT do: `webui/ui/pages/net.js` 新增绕行卡：全局默认 seg + 在线后端列表（提供者显示名、当前模式、编辑 select）；`providers.js` 在线后端编辑器加 proxy_mode 字段；保存走 registry 写接口（复用 providers 保存或新增 `set-proxy-mode`）。不改网关路由名。
  Closes: GAP-8
  Parallelization: Wave 5 | Blocked by: 6 | Blocks: F
  Acceptance criteria: 改模式保存后 `GET /api/ui/registry` 反映；Agnes 行显示 on_error；audit 过。
  QA scenarios: happy=两处同源一致；failure=非法模式被拒，Evidence task-7-*.png
  Commit: Y | feat(net): 提供者绕行规则 UI
  Recommended task executor category: visual-engineering

- [x] 8. 文档与设置说明
  What to do / Must NOT do: README 增「扩展设置」与「提供者绕行」两节；`docs/` 更新端点/键说明；不吹不写未实现项。
  Closes: —
  Parallelization: Wave 5 | Blocked by: 3,4,7 | Blocks: F
  Acceptance criteria: 文档与代码键名一致（grep 对拍）。
  Commit: Y | docs: multi-tool 模态设置与绕行说明
  Recommended task executor category: writing

## Final verification wave

- [ ] F1. 后端门禁：pytest 全量（含新增 proxy_mode/mc 单测）0 failed；`py_compile` 全绿；**P1–P8 补丁逐项入测**（注入枚举拒绝 / ReadTimeout 不重试 / 原图超限明确报错 / 三层降级链 / always 缺 proxy 400 / 大视频拒绝）。
- [ ] F2. 实机绕行验证：把 Agnes 后端临时设 on_error + 错误代理值，发起一次生成 → 日志显示直连→代理重试→成功/或清晰失败；恢复配置。Evidence task-F2.txt
- [ ] F3. UI 矩阵：设置→扩展 六模态块、网络页绕行卡在 1440/834/390 三视口无溢出、console 0；audit 117 OK。Evidence task-F3-*.png
- [ ] F4. 回归：旧设置项/旧端点/旧 MCP 工具行为 diff=0（look 端到端、pytest、bun test）。

## 依赖矩阵

| Todo | Depends | Blocks |
| --- | --- | --- |
| 1 | — | 2 |
| 2 | 1 | 3,4,5,6 |
| 3 | 2 | 5 |
| 4 | 2 | 5 |
| 5 | 2,3,4 | 6 |
| 6 | 2 | 7 |
| 7 | 6 | F |
| 8 | 3,4,7 | F |

## 回滚

- 每 todo 独立提交；回滚单点为 `git revert <sha>`。
- 设置键新增不删除存量键：回滚后 registry 残留 mt_* 键无害（读取端忽略）。
- 绕行回滚：proxy_mode 全置 inherit 即恢复旧行为（cfg.proxy 有则用）。

## 开放问题（执行前需确认，不影响本计划起草）

- Q1 视频理解是否需要「语音转写」模态？（未列入；如需要另开）
- Q2 生成类是否要保存「上次使用参数」为默认？（本计划默认不保存，仅持久化设置值）
