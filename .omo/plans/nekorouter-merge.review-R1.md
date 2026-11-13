# Momus high-accuracy review — R1 — launch_1794536281

## required_echo
- workspace_root: /home/miao/Projects/NekoOLMR
- runtime_home: /home/miao
- target: /home/miao/Projects/NekoOLMR/.omo/plans/nekorouter-merge.md
- artifact_identity: 9790e851c4a22c879580b25b723bb01995fa13ee56b5cf1e038f31dabe1d4c41
- round_identity: R1
- launch_identity: launch_1794536281

## receipt
- session_or_process_identity: host=LNVNB161216 user=miao shell_pid=596268 ppid=3251756 start="Fri 11月 13 10:26:50 2026" ts=2026-11-13T10:26:51+08:00
- Chain verified: opened /home/miao/Projects/NekoOLMR → .omo → plans → nekorouter-merge.md; stat type=regular size=42792; sha256=9790e851c4a22c879580b25b723bb01995fa13ee56b5cf1e038f31dabe1d4c41 == artifact_identity. No drift. Not INCONCLUSIVE.

## verdict
BLOCK

## Blocker findings

### B1 — Todo 9 endpoint contract is self-contradictory (and contradicts Todo 8 QA)
Category: explicit_requirement_or_accepted_decision, reproducible_broken_flow, ideal_state_row (IS-3).
Evidence:
- Todo 9 "What to do": "全部 `available=false` 时返回 **503** 且 body 含可操作中文提示."
- Todo 9 "Acceptance": "`available=false` 时 5 个端点均 503."
- Todo 9 "QA scenarios: failure": "停掉 mihomo 后 `curl ... localhost:8100/api/net/status` → 期望 **200** 且 `available:false`（状态可查），而 `POST /api/net/switch` → 503."
- Todo 8 "QA scenarios: failure": "断言 `/api/net/status` 返回 `available:false` 且 `/v1/models` 仍 200."

The plan requires both "all 5 endpoints return 503 when available=false" and "`GET /api/net/status` returns 200 with `available:false`". A single status endpoint cannot be both 200 and 503 in the same unavailable state. The executor must arbitrarily pick one. This also breaks IS-3's user story (UI must display alive counts even when the layer is down; a 503 status endpoint leaves the page unable to render real counts), and forces a judgment call — violating decision-completeness. Fix scope (smallest edit): state the intended split, e.g. "GET /api/net/status & /api/net/nodes return 200 with `available:false`; the three write endpoints (switch/refresh/ip) return 503 when unavailable", and make the instruction/acceptance/QA agree.

### B2 — IS-7 zero-regression proof does not actually prove the hard requirement (IS-7 / Todos 1 & 20)
Category: explicit_requirement_or_accepted_decision, ideal_state_row_unmapped_or_unreachable_for_the_affected_user.
Evidence:
- IS-7: "现有 18 端点、24 模型、T1、404 黑名单、session 亲和、四页零回归" — stated hard requirement; "Closes: IS-7（证明）" in Todo 20.
- Todo 1 baseline records exactly 12 paths: `/`, `/health`, `/v1/models`, `/v1beta/models`, `/api/ps`, `/api/tags`, `/api/show`, `/api/ui/overview`, `/api/ui/metrics`, `/ui`, `/ui/assets/app.css`, `/ui/assets/app.js`. It "不得调用任何 POST 动作端点" — so the remaining endpoints (`/api/ui/action`, `/api/chat`, `/api/generate`, `/v1/chat/completions`, `/v1/messages`, `/v1beta/models/{model}`) are never captured.
- Todo 20 compares only `baseline.json` (those 12) plus `/v1/models` count ≥ 24 and `t1.decision.tier`. Nowhere does any todo or QA test the **404 黑名单** behavior or **session 亲和** behavior, both of which IS-7 explicitly demands zero regression on.

Thus the "zero-regression proof" proves at most 12/18 endpoints and omits two named IS-7 sub-requirements. An executor following the plan cannot deliver "18 端点、404 黑名单、session 亲和 零回归" as stated. Also Todo 1 acceptance says "12 条记录 status 全为 200" while the next clause concedes `/api/show` & `/api/ps` may be 405/400 — an internal contradiction. Fix: add a 404-blacklist probe (request a blacklisted model → 404) and a session-affinity probe to baseline + compare, or explicitly descope those two from IS-7 and say so; make the "18 endpoints" count actually captured or correct the number.

### B3 — IS-5 (per-backend independent egress node) is not delivered in-plan; Success-criteria row maps it to schema-only + a future plan
Category: ideal_state_row_unmapped_or_unreachable_for_the_affected_user.
Evidence:
- IS-5: "默认全局 mixed-port，可按后端指定独立出口节点"; GAP-6: "只有全局 `proxy`，无法按后端选节点 | IS-5".
- Success criteria row IS-5 → Delivering todo(s): "15（schema）+ 后续 plan"; Proving QA: "加 `accounts` 后路由不变".
- Todo 15 "What to do": fields "不参与路由决策（路由仍按现有 `backend`/`model_prefix`/`resolve`）", "不得实现…编组", "Closes: GAP-6（schema 部分）".

No todo in this plan implements "可按后端指定独立出口节点". Todo 15's own "add accounts, routing unchanged" QA proves an unrelated schema property, not per-backend egress. The plan's own completion rule says "The plan is complete only when every IS row has a delivering todo and a proving QA scenario" — IS-5's only in-plan delivery is schema reservation plus an out-of-plan "后续 plan", which is exactly the unmapped/unreachable case. Per the accepted-scope note, schema reservation is in scope; the actual per-backend egress capability is not. Fix: either add a delivering todo that implements per-backend `proxy`/node selection (if it is truly in-scope), or amend IS-5 to mark it deferred like C9–C13 and make the Success row honest.

### B4 — Dependency matrix contradicts the per-todo "Blocked by" fields and omits Todo 7 from the wave tally (decision-completeness broken)
Category: explicit_requirement_or_accepted_decision, reproducible_broken_flow.
Evidence (matrix row vs. the todo's own line):
- Row `| 9 | 3 | 7,10 | 2,4,5,6 |` vs Todo 9 "Blocked by: 8 | Blocks: 11,16,17". Matrix says 9 depends on 3 and can parallelize with 2,4,5,6; but 9 imports/creates endpoints on `gateway/netctl.py` (created by Todo 8, "References: gateway/netctl.py"), so 9 cannot start before 8. Executing 9 per matrix → `ImportError` on `gateway/netctl.py`. Also row `| 8 | 7 | 11,16,17 | 9,10 |` lists 9 as parallelizable with 8 — inconsistent with 9 being blocked by 8.
- Row `| 15 | — |` vs Todo 15 "Blocked by: 4,13".
- Row `| 13 | 4 |` vs Todo 13 "Blocked by: 2,4" (matrix drops 2).
- Row `| 7 | 2,3,4,5,6 | 8,11 |` vs Todo 7 "Blocked by: 2,3,5,6 | Blocks: 8" (matrix adds 4; Todo 7 blocks only 8, matrix says 8,11).
- Wave summary: "Wave 2 (3 todos): orchestration + endpoints + config/unit" (8,9,10), but Todo 7 is labeled "Wave 2". Waves sum to 19 todos, omitting Todo 7 from the count; "20 todos across 6 waves" vs. 7 waves (Wave 0–6).

The scheduler and the task-level dependency statements disagree on ≥5 rows and wave totals; an executor must reconcile by judgment, and following the matrix directly breaks Todo 9. Fix: align the matrix to the todo-level "Blocked by"/"Blocks" lines and renumber wave membership.

### B5 — Todo 11 / IS-3 proving evidence is not decision-complete (undecided navigation method)
Category: ideal_state_row_unmapped_or_unreachable_for_the_affected_user.
Evidence:
- IS-3 → Delivering 6,7,9,11; Proving QA: "网络页显示 `alive/total`、延迟、预算、出口 IP" via `.omo/evidence/.../task-11-nekorouter-merge.png`.
- Todo 11 "Acceptance": "…按 `5`（用 `--virtual-time-budget` + JS 注入不可行，改为直接请求 `?page=net` **若实现支持**）或改用 `/ui#net`". No todo declares that it implements `?page=net` query routing or `#net` hash routing; the acceptance leaves the capture URL to be chosen at execution time ("若实现支持"). 

The evidence file the Success table points to for IS-3 cannot be deterministically produced from the written acceptance. Fix: pick one route the plan actually implements (e.g. define `?page=net` in Todo 11 and screenshot it) and remove the "若实现支持" hedge.

## NON-BLOCKING notes
- NON-BLOCKING: Todo 14 "Blocked by: 4,13（可放宽为独立）" and Todo 15 "Blocked by: 4,13" are over-specified/illogical (modelsync & registry-schema work has no real dependency on genconfig/supervisor); the "可放宽为独立" escape hatch is itself a judgment call. Align matrix + drop the hedge.
- NON-BLOCKING: Todo 19 "Acceptance: `git diff --stat` 仅这两个文件" cannot hold for `~/.config/opencode/AGENTS.md` (outside the repo); adjust to diff the in-repo AGENTS/README only or state the two files are diffed separately.
- NON-BLOCKING: IS-2's proving QA "删掉仓外脚本后仍可启动与刷新" cites `task-12-nekorouter-merge.jsonl` (refresh-history) but no todo actually deletes the out-of-repo scripts; IS-2 proof is only indirect.
- NON-BLOCKING: TL;DR (machine) "20 todos across 6 waves" vs. actual Wave 0–6 = 7 waves; cosmetic.
- NON-BLOCKING: IS-1 "8317 无监听" proof has no dedicated probe (no `ss -ltnp | grep 8317` step in any todo; F1 only greps the diff for "8317"). Add an explicit no-listener check or descope.
- NON-BLOCKING: Todo 12 (subscriptions hot-refresh) and Todo 13 (supervisor) transitively need Todo 5 (`process.py`) and Todo 7 (`nodeguard.py`) but their "Blocked by" lines omit them; wave ordering currently masks this, so it's not breaking as written.

## Overall assessment
The plan is well-structured (clear scope, Must-have / Must-NOT-have guardrails, per-todo QA, evidence paths, a final F1–F5 wave), and the porting strategy is sound. But it is **not decision-complete** and the **verification wave does not fully prove the ideal-state rows**. Three independent blockers prevent executor execution with zero judgment calls: (1) Todo 9's endpoint contract is internally contradictory (status endpoint 200 vs. 503 when the layer is down, and it contradicts Todo 8's QA), (2) the IS-7 zero-regression proof only covers 12 of 18 endpoints and never tests 404-blacklist or session-affinity behavior that IS-7 explicitly requires, and (3) IS-5's per-backend egress-node capability is not delivered in-plan (mapped only to a schema reservation + a "后续 plan", with an unrelated QA). Additionally the dependency matrix conflicts with the per-todo dependency lines on at least five rows and drops Todo 7 from the wave tally, which makes the scheduler itself a source of judgment and directly breaks Todo 9 if followed. These are all fixable by smallest edits (no scope expansion), so the verdict is BLOCK with five blocker-eligible findings, not a hard no.
