# Round 4：运行时性能与资源生命周期（gateway + net + ocr + webui）

HEAD 5fc5ab0。只读审计，不改代码。前轮已覆盖：R1 gateway 总体、R2 net/ocr/tools、R3 web 安全面；本轮专攻泄漏/热点/上限/生命周期。

## P0（会炸 / 必泄漏）

1. **net/subscriptions.py:573-574（配合 gateway/netctl.py:416、gateway/gateway.py:2059-2069）——mihomo 回退重启后句柄脱管，孤儿进程必泄漏**
   危害：热刷校验/热载失败的回退路径 `stop_mihomo(旧handle); start_mihomo(...)` 返回的**新 ProcessHandle 被丢弃**，`netlayer._handle` 仍指向已停止的旧句柄。新 mihomo 成孤儿：`stop_mihomo` 因旧句柄 `_stopped=True` early-return（net/process.py:249-251）永不回收它；`ensure_running`（gateway/netctl.py:162-175）判旧句柄 `alive=False` → 重启 → 端口 8317 被孤儿占用 → 网络层**永久降级**直到网关重启+手杀孤儿。每触发一次泄漏 1 个 mihomo 进程 + 1 个 `_MihomoLogWriter` 线程 + 管道 FD。
   触发：任何一次订阅热刷失败（校验失败/热载失败/刷新异常），周期路径 `_subscription_refresher`（默认 `refresh.interval_s`=3600s）或 `/api/net/refresh`。
   建议：`start_mihomo` 返回值沿 `refresh_subscriptions` 结果上抛，`netctl` 写回 `self._handle`（或回退前把新句柄传入刷新函数再置位）。
   证据：`_process.stop_mihomo(process_handle)` / `_process.start_mihomo(path=str(target), mihomo=mihomo_bin)`（返回值未接）；net/process.py:249 `if handle._stopped: return`。

## P1（明显退化）

2. **gateway/gateway.py:1650-1654, 1684-1688 —— `ensure()` 在事件循环内同步 `proc.wait(timeout=15)`**
   危害：本地后端被 reaper 闲置杀掉后首个请求（或视觉档切换）走 ensure：`backend.proc.terminate(); backend.proc.wait(timeout=15)` + 循环 terminate **其它每个**存活本地后端各 `wait(timeout=15)` → 最坏 N+1 个后端 ×15s 整站事件循环停摆（在线后端请求也全堵）。同模式在 ui_action stop（~6481 行）已用 `to_thread` 修过，此处漏修。
   触发：IDLE 回收后再次访问本地模型；视觉/非视觉切换重启。
   建议：两处 wait 包 `await asyncio.to_thread(...)`。

3. **net/subscriptions.py:573-574 —— 回退路径在 async 函数内同步阻塞事件循环**
   危害：`refresh_subscriptions`（async）的同步 IO 全部走了 `to_thread`（注释自证），唯独回退段直接调 `stop_mihomo`（内部 `proc.wait(5)` 最坏两次，net/process.py:259,265）→ 回退时事件循环卡 ~10s，全部在途请求停摆。
   触发：同 P0-1 的失败路径。
   建议：该段包 `asyncio.to_thread`。

4. **gateway/gateway.py:5837-5845 —— `log_policy.auto` 缺省 False，/outputs 默认无限增长**
   危害：`_maybe_auto_prune`（6027-6034）仅在 `log_policy.auto=true` 时跑；registry.json 无 `log_policy` 键 → 缺省 False。生图/编辑输出（4528-4529、4716-4719 每次落盘 `/outputs`）与 metrics/notifications jsonl 永不自动清理，磁盘单调增长。
   触发：长期运行 + 持续出图。
   建议：缺省 `auto=True`（keep_days=LOG_POLICY_DEFAULT）或给 /outputs 加总量上限。

## P2（小 / 存疑）

5. **gateway/gateway.py:8610, 8617-8618, 8668 —— `/api/net/status|nodes` async 端点内同步调 `netlayer.nodes()/groups()`**（urllib 打 127.0.0.1，REQUEST_TIMEOUT=5s）+ `store.load_config` 同步读盘 → mihomo 卡住时事件循环阻塞 ≤10s。建议 `to_thread`。
6. **gateway/gateway.py:8540 —— `subscriptions_view()` 每次调用全量读 refresh-history.jsonl**（gateway/netctl.py:381；每轮热刷追加一行，文件慢增）。建议只读尾部 N 行。
7. **gateway/gateway.py:8586 —— `netlayer.logs()` 每次 `read_text` 整个 mihomo.log**（RotatingFileHandler 5MB×4，net/process.py:50-51）进内存。建议 tail 读。
8. **gateway/gateway.py:3355/3790/3843/4068/4435/4454/4935/4993 —— 所有 /v1 端点 `await request.json()` 无 content-length 上限**；/v1/images/edits 收 1-5 张 base64。本机 127.0.0.1 部署风险低。建议加上限。
9. **gateway/gateway.py:1745 —— spawn readiness 循环（360 轮）每轮新建 `httpx.AsyncClient`**（仅启动期，瞬态）。建议复用池化 client。
10. **gateway/gateway.py:961-995 —— `route()` 每请求 `print(flush=True)` 多条日志进 systemd journal**（无 level 门控）。低，P2。

## 查过没问题（地毯清单）

- gateway.py:2472-2510 HTTP 池：`_HTTP_POOL` 按 (proxy,timeout,stream) 键有界 + `_close_pool` lifespan 关闭。
- gateway.py:2686-2818 hedge inflight set：完成即 `discard`（2738/2804），败局 cancel+clear（2531-2541/2751/2818），有界 cap。
- gateway.py:1754-1774 `_reaper`：terminate + `to_thread(proc.wait)` + kill 兜底，不堵循环。
- gateway.py:999-1002/1588-1589 METRICS ≤ METRICS_MAX(4000) + compact rollup；盘上全量重写（1253-1263）有界。
- gateway.py:1004-1342 SESSION_SEEN TTL1800 + 软500/硬1000；908-947 SESSION_AFFINITY TTL + 硬上限 4096。
- gateway.py:574 T1_HISTORY `deque(maxlen=120)`；1266-1286 `_metrics_flush` 后台单线程写手 + pending 上限 16 + lifespan drain。
- gateway.py:2106-2114/2152 webhook task 持引用 + done_callback discard，退出 cancel+gather。
- gateway.py:5321-5342 `_gpu_snapshot` 2s 缓存 + subprocess timeout 1.5s，经 `to_thread` 调用。
- gateway.py:5359 `_probe_all` 数量=BACKENDS 有界；netctl probe `Semaphore(16)`。
- registry.py:362-419 原子写 + 备份轮转 keep=10；REG 一次 load，无每请求重读。
- notify.py ring=500 溢出重写；telemetry.py 块滚动 + 7d/256MiB 上限。
- net/process.py:219-244 Popen `start_new_session` 进程组 + 日志 writer 线程 daemon、管道 EOF 退出、close join(2.0)；stop_mihomo 幂等。
- netctl.py:120-167 `_start_blocking` 全 `to_thread`，`ensure_running` wait_for(8s)。
- ocr/ocr.py:126 paddle worker `subprocess.run(timeout=...)`；312/334 `ThreadPoolExecutor` workers 有界（缺省 1）with-block 清理；pvl/oxr 走 8090/网关 HTTP，无本地模型懒加载竞态。
- webui：bind.js:545-546 仅 2 个 poller（init 一次）；poller.js 自清 timer + document.hidden 门控 + 退避封顶 60s；bento-grid 监听绑块 DOM（重建即 GC）；rAF 计数动画自终止；未见重复绑定/DOM 累积。
- `.tasks`：本仓不存在该目录（opencode oml 任务账本，超出本轮范围）；net Supervisor.selfheal_loop 在 gateway 代码无实例化（grep 确认）——故 P0-1 无自动恢复，加剧危害。
