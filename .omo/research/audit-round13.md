# 质量审计 round13（只读）

- 仓库：`~/Projects/NekoOLMR` @ `20fbf1c`（HEAD，工作区有未提交 gateway/registry.json 改动，未纳入）
- 范围：`gateway/gateway.py`、`gateway/*.py`（跳过 tokenizers 大文件）、`net/*.py`、`webui/ui/**/*.js`、`tools/*.py`
- 跳过项：`gateway/gateway.py` 的 `NEKO_UPSTREAM_TIMEOUT` seam 附近、contracts/capabilities、conformance 相关、`gateway/registry.json` 未提交改动
- 已先读 `audit-round12.md`（@ea9348a）与 round10/11 标题，不重复已报项
- 只找真实缺陷（逻辑/边界/并发/泄漏/错误处理/注入与 SSRF/时区计费/缓存失效/流式边界/POSIX 假设/吞异常）；不确定处标「待验证」
- 方法：全部只读（读代码 + 临时目录/内存复现，未改仓内任何文件、未 commit、未重启服务、未联网）

**统计：P0 = 0，P1 = 2，P2 = 13，P3 = 22**

---

## P1

### P1-1 `gateway/gateway.py:8897-8975` 上游模型同步把模型写进扁平 `models` 而非 provider 子条目，且不建 `BACKENDS` → 请求必 KeyError 500
- 证据：`_merge_upstream_models`（8897-8942）里 `template = next(iter(children.values()), None)` 取到的是 v2 子条目**覆盖差量**（`_diff` 不含 FROZEN 的 `backend/base_url/key_path`），`cfg = deepcopy(template)` 后 `cfg.get("backend")` 为 `None`；`_sync_provider_models`（8945-8975）调 `REG.add_model(name, cfg)`，`gateway/registry.py:491` `if str(cfg.get("backend") or "").lower() != "online": self.data.setdefault("models", {})[name] = cfg` → 插入顶层 `models`。复现（临时副本）：`reg.add_model('new-model-x', cfg)` 后该模型在 `data['models']` 顶层、不在任何 provider 子条目，落盘形态形如 `{"provider":"sensenova","kind":"text","ctx":1048576,"aliases":[...],"display_name":"...","upstream_model":"new-model-x"}`（无 backend/base_url/key_path）。同时 `_merge_upstream_models` 从不向 `BACKENDS`（启动时 458 行构建，仅 8754-8760/10874-10915/10986-10993 更新）写条目，`route()` 1036 行 `if local is not None and not BACKENDS[local].online:` 对同步来的模型抛 `KeyError` → 500。
- 影响：首次 sync 后新模型名义上存在但**不可路由**；重启/任意 save 后 mirror 重建会丢弃该顶层条目，等于同步无效。
- 建议：以 provider 的完整基座（`registry.py` 的 `effective/merge` 或 provider dict 本身）+ 覆盖差量构造 cfg 并保证 `backend="online"`；在 `_sync_provider_models` 后调用 `_rebuild_backends()` 或显式写 `BACKENDS[mid]`；`int(ctx)` 放进 try/except 避免中途 ValueError 半批已改。
- 复现命令：`python3 - <<'EOF'` + `import sys; sys.path.insert(0,'.'); from gateway.registry import load; ...`（把 registry.json 拷到 /tmp 后对某个子条目差量调用 `add_model` 并检查落点）

### P1-2 `webui/ui/command-palette.js:107,187-188` + `webui/ui/core.js:449,457` 命令面板每个命令执行两次
- 证据：`core.js:449` `mountCommandPalette({ commands: _commandList(), onRun: (c) => c.action?.() })`；`core.js:457` `onRun: (c) => { hideBar(); barInput.blur(); c.action?.(); }`。而 `command-palette.js:107` `if (c) { opts.onRun && opts.onRun(c); c.action && c.action(); }`，`command-palette.js:187-188` `opts.onRun && opts.onRun(c); c.action && c.action();` 在调用 `onRun` 后又自己调一次 `c.action()`。两条面板路径都命中；`grep -n "onRun\|c.action" webui/ui/core.js webui/ui/command-palette.js` 可确认。
- 影响：主题切换跳两档、刷新数据发两次请求、任何带副作用命令（切换、清空、保存）执行两遍。
- 建议：二选一——`command-palette.js` 只调 `opts.onRun ? opts.onRun(c) : c.action?.()`，或 `core.js` 的 `onRun` 不调 `c.action`。删一处即可，别两处都保留。

---

## P2

### P2-1 `gateway/notify.py:176-191` + `gateway/gateway.py:11015-11022` `since` 传无时区 ISO 时间 → TypeError 500
- 证据：`list()` 里 `cutoff = datetime.fromisoformat(since)`（naive）后与 `self._ts(i) > cutoff` 比较，而 `emit()` 写入的 ts 是 `datetime.now(timezone.utc).isoformat()`（aware）。复现（python 3.14.9）：`s.list(since='2026-01-01T00:00:00')` → `TypeError: can't compare offset-naive and offset-aware datetimes`；带 `Z`/`+00:00` 通过。`GET /api/ui/notifications` handler 只 `except NotImplementedError`，故 TypeError 逃逸 500。旧数据若 ts 无 tz（legacy）在与 aware cutoff 比时同样炸。
- 建议：`cutoff = datetime.fromisoformat(since); cutoff = cutoff if cutoff.tzinfo else cutoff.replace(tzinfo=timezone.utc)`；`_ts()` 返回统一下转 UTC aware；bad `since` 返回 400 而非 500。

### P2-2 `gateway/gateway.py:3355-3376, 4288-4314, 4346-4347` 取消/非 HTTPError 异常时租约泄漏（流式还泄漏 `backend.active`）
- 证据：非流式 `_post_json_with_retry`：`lease = bucket.try_acquire(...)`（3351）→ `backend.active += 1`（3355）→ 只有 `except httpx.HTTPError`（3360）和 `finally` 减 active（3375-3377）释放 `_release_lease`；`asyncio.CancelledError`（BaseException，非 Exception）或 `_upstream_post` 抛非 HTTPError 异常时 `_release_lease` 不执行 → `_in_flight` 永不减（并发上限永久占用，之后本地 429 wait_s=0.0）。流式 `_open_stream_with_retry`：`except httpx.HTTPError`（4292）+ `except Exception`（4309）都漏掉 CancelledError，且没有 finally → 租约与 `backend.active` 双重泄漏；4346 `await asyncio.wait_for(response.aread(), STREAM_ERROR_READ_TIMEOUT)` 在释放前也可被取消泄漏。`_run_policy_actions` await（3430/4389）在 `_release_lease` 之前同理。
- 验证命令：`python3 -c "import asyncio; print(issubclass(asyncio.CancelledError, Exception))"` → `False`；write a small async repro calling `_post_json_with_retry` with patched `_upstream_post` raising CancelledError, assert `bucket.in_flight()==0`（预期失败）。
- 建议：用一个 `released=False` 的 try/finally 包住 `acquire→release` 全段（含 policy await），`finally: if lease is not None: _release_lease(...)`；流式把 `backend.active -= 1` 也放进 finally。

### P2-3 `gateway/limits.py:84-132` TPM：单请求 est > tpm 永远放行不了；purge 导致长请求 token 漏记
- 证据：`try_acquire`（96-112）以 `est=est_tokens` 入队，`_tpm_wait`（84-92）只算剩余等待窗口；`est_tokens > self.tpm`（如 prompt 估 200k vs tpm 100k）时每轮都返回 `RateLimited(wait_s=60)`，调用方（gateway.py:3350-3354）原样回自撰 429 → 该请求**永久**429 直到请求变小。`record()`（118-132）遍历 `self._entries` 找 lease；若另一请求的 `try_acquire` 在其 `ts+60` 后调 `_purge(t)` 把条目清掉（慢请求 >60s），`record()` 找不到 → `actual_tokens` 不记入窗口（TPM 漏计）；`_in_flight` 仍然减。
- 建议：空桶且 `est > tpm` 时直接放行（单条宽限）；`_purge` 跳过 `done=False` 的租约，或 `record` 失败时补回 `actual_tokens` 记录。另 `Bucket` 用 `time.time()` 墙钟做窗口/冷却，时钟回拨会影响，建议改 `time.monotonic()`（对外 wait_s 照旧）。

### P2-4 `gateway/netctl.py:176-200` `wait_for(to_thread(_start_blocking), 8s)` 超时后线程继续跑 → 双 mihomo/orphan
- 证据：`ensure_running` 在 `try` 中 `asyncio.wait_for(asyncio.to_thread(self._start_blocking), timeout=8.0)`，超时抛 `TimeoutError` → `except` 置 `_available=False`，但线程不会停；`_start_blocking`（135-174）持有 `MIHOMO_RESTART_LOCK` 并在 6s 轮询后可能 `return handle`（被抛弃，`self._handle` 仍为 None）。下一次 `ensure_running` 见 `self._handle is None` → 再起一个 mihomo（端口 7890/9090 冲突，或新进程替换后旧进程成孤儿）；`shutdown()`（202-215）只能停 `self._handle=None`。
- 状态：待验证。验证命令：临时把 `_resolve_binary()` 指向 `sh -c 'sleep 9; exec mihomo ...'` 包装脚本（或 monkeypatch `netctl._start_blocking` 为 sleep(9) 后返回对象），连续调两次 `ensure_running`，检查 mihomo 进程数。
- 建议：超时后不丢弃结果（用 future 缓存并在完成时 adopt/stop），或 `_start_blocking` 内先检查已有 pid/进程，`ensure_running` 超时走 `shutdown()` 清理。

### P2-5 `gateway/netctl.py:276-297` + `gateway/gateway.py:11282-11303` `refresh()` 不热载 mihomo，但 API 回报 `reload: "proxy"`
- 证据：`NetLayer.refresh()` 只 `genconfig.write_config(...)`（写 `mihomo.yaml`）并返回 `{ok,path,nodes,source}`；`reload_config()` 只把 `result['reloaded']=result.get('ok')`。`gateway.py:11282-11303` `net_refresh` 在 async handler 里直接同步调 `netlayer.refresh(source)`（阻塞事件循环；未 to_thread）且无条件 `return {"reload": "proxy", "alive": nodes}`——实际 mihomo 仍跑旧配置（只有 `refresh_subscriptions` 才会 hot reload/restart）。
- 建议：`refresh()` 成功后调用 `reload_config()`（PUT /configs?force=true）并如实返回 `reloaded`；`net_refresh` 用 `asyncio.to_thread` 或让 `refresh` 变 async。

### P2-6 `net/linkparser.py:323,345,599-640` `parse_lines` 只捕 LinkParseError，ValueError 逃逸中止整批
- 证据：`parse_lines`（599-640）捕获 `LinkParseError` 并把错误逐行收集；但 `urlparse` 端口解析会抛原生 `ValueError`：`ss://...@1.2.3.4:99999` → `ValueError: Port out of range 0-65535`；`:notaport` → `ValueError: Port could not be cast to integer value as 'notaport'`（vless 的 `parsed.port` 345 行同理）；vmess `alterId: int(str(data.get("aid") or 0) or 0)`（323 行）对 `aid:"abc"` 抛 `invalid literal for int() with base 10: 'abc'`。复现（python heredoc）：`parse_text` 吃同时含坏行+好行的多行文本直接 raise，好行也丢。SSR 端口校验（444）只判 `port == "0"`，`99999` 通过。消费方：`net/subscriptions.py:362-364 _extract_proxies` → `parse_text(text).proxies`；`_select_source`（425-445）`except Exception: continue` 把整源静默跳过（错误细节丢失，最后只报 "no available subscription source"）。
- 建议：`parse_line` 内把上述 `urlparse`/`int()` 的 ValueError 包成 `InvalidLink`；`parse_lines` 捕 `(LinkParseError, ValueError)` 逐行记错误；SSR 端口做 `1..65535` 校验。

### P2-7 `tools/modelsync.py:216-269` v2 registry 上对顶层 `models` 的 enrich 在网关重载后全部丢失
- 证据：`build_diff`/`apply_diff` 只遍历并修改 `registry["models"]`（镜像）；但网关 `Registry.models()`（`gateway/registry.py:143-146`）会 `_rebuild_mirror()`，而 `_rebuild_mirror`（345-365）只保留顶层非 online 条目 + provider 子条目派生，**顶层 online 镜像条目被丢弃**。复现（临时副本）：把 `d['models']['deepseek-flash']` 设 `ctx=123456, max_output=654321, ctx_source='models.dev'`，`gateway.registry.load` 后 `reg.models()['deepseek-flash']` 回到 `ctx=1048576, max_output=393216`（enrich 无效）。工具契约（docstring 8-17）写的仍是 v2 前模型。
- 建议：enrich 写到 provider 子条目覆盖（或提供 Registry API），或先 re-split 再写；同时补一条“v2 registry --apply 后重载仍生效”的测试。

### P2-8 `tools/sync_model_costs.py:66-99` v2 下仅当子条目已有 `cost` 才更新 provider；顶层镜像改动会丢；整文件非原子写
- 证据：主循环写 `registry["models"][mid]["cost"]=new`，再对每个 provider 子条目 `if isinstance(pm, dict) and pm.get("cost"): pm["cost"]=dict(new)`（84-87）。v2 子条目是覆盖差量：没有 `cost` 覆盖的模型不会更新 → 网关重载 `_rebuild_mirror` 后变化丢失；顶层镜像的改动本身同样会被重建丢掉（同 P2-7 机制）。写盘 97-99 `open(args.registry,'w')` 直接写非原子（崩溃截断 registry.json），且无备份（不同于 modelsync 的 `.bak` 约定）。
- 建议：优先通过 Registry 对象更新并 `save()`（原子+备份），或对子条目无条件写 cost 覆盖并按子条目的 diff 语义合并；至少改 `_atomic_write`。

### P2-9 `gateway/plugin_nekorouter.py:249-254` + `webui/ui/pages/nr.js:119,146-152` 打开再保存会重置用户 `timeout_s` 为 300
- 证据：插件 `stats_view()` 的 `upstream` 只输出 `{url, mode, stats}`，缺 `timeout_s`；`nr.js:119` 模板硬编码 `timeout_s: 300`；`saveNrConfig`（146-152）收集所有 `[data-nrk]` 字段并整包 POST。真实值在 `gateway.py:11490`（`/api/plugins/nekorouter/config` 返回 `timeout_s`），但表单没接上 → 用户一旦保存，`timeout_s` 被覆盖成 300。
- 建议：`stats_view` 补 `timeout_s` 并在 `nr.js` 渲染/提交真实值；保存时只 POST 明确字段。

### P2-10 `webui/ui/pages/models.js:761,1080` `refreshModelHealth` 从未被调用 → 模型健康面板永远空
- 证据：`refreshModelHealth` 定义于 761、导出在 1080；全仓 `grep -rn "refreshModelHealth" webui/ui` 只有这两处（无任何调用点）。`#model-health`/`#model-unhide` 相关状态永不填充。
- 建议：在 `renderModels`/初始化/轮询中调用；或若功能已废弃则删掉死代码与相关 DOM。

### P2-11 `webui/ui/pages/metrics.js:665,949,962` loadHistory/loadUsage 无请求序号保护，陈旧响应覆盖新选区间
- 证据：`loadHistory`（665）与 `loadUsage`（949/962 起）没有类似 `core.js:1225,1288` 的 `_overviewSeq/_metricsSeq` 守卫；快速切换时间区间时，先发后到的慢响应会覆盖新结果。
- 建议：照 `_metricsSeq` 模式加单调序号，await 后序号不等则丢弃。

### P2-12 `webui/ui/calendar-picker.js:207,210` 每次 mount 在 `document` 上挂 keydown/pointerdown，无 dispose
- 证据：`document.addEventListener('keydown'/'pointerdown', ...)` 在挂载函数里注册，metrics.js:633,1044 每次重渲染都 mount → 监听器累积、旧闭包持有旧状态。
- 建议：返回 `destroy()` 并在卸载/重渲染前调用，或事件委托到 root 上（root 移除即失效）。

### P2-13 `gateway/costing.py:488,493,495` `aggregate()` 对 rollup 伪行未加权计数，calls/priced_calls 口径不一致
- 证据：`_rollup_model_rows`（gateway.py:7420-7525）产出带 `_weight`（原始调用次数）的伪行；`aggregate()` 中 `by_currency[cur]['calls'] += w`（469）、`priced_calls += w`（471）用权重，但 `by_time_tier[tier]['calls'] += 1`（488）、`bucket['priced_calls'] += 1`（493）、`total['priced_calls'] += 1`（495）写死 +1。消费方 `metrics.js:312/322` 展示，导致 rollup 窗口下按 tier 的 calls 与总 priced_calls 明显小于真实值。
- 建议：488/493/495 都用 `w = row.get("_weight", 1)` 加权；补一个伪行聚合的单元测试。

---

## P3

1. `gateway/gateway.py:4796-4901` `_anthropic_stream`：`message_start` 恒发 `usage.input_tokens: 0`（4814-4821），`message_delta` 只带 `output_tokens`（4877-4881）→ 流式 Anthropic 客户端读到的输入 token 恒 0；非流式 4789-4792 正常转发。建议从上游 usage chunk 取 `prompt_tokens` 写入 delta usage。
2. `gateway/gateway.py:4762` `anthropic_messages` 先 `await route(...)` 再在 `_open_stream_with_retry`/`_post_json_with_retry` 内部二次 route：① route 抛 RuntimeError 未捕获 → 500；② 首次 route 的 `backend_name` 与真正发送的后端可能不同（RR/failover），却被当作 model 名写入 message_start（4818）与非流式（4785）。4854-4858：tool 块先以 name='unknown' 开块、后到的 name 只更新 slot（客户端已收 unknown）；4842 `int(call.get('index') or 0)` 对非数字 index 抛 ValueError 断流；4827 列表型 `delta.content` 被当文本发射。
3. `gateway/notify.py:59-85` SSRF：`url_public_allowed` 只做字面 IP 判定（文档注明不解析 DNS），但 `_post` 用 `urllib.request.urlopen` 默认跟随 30x → 公网 URL 302 到 `127.0.0.1:9090` 可绕过门禁触达 mihomo 控制口。建议自定义 redirect handler 禁跟随或逐跳复验。
4. `gateway/notify.py:148-169` `_persist` 非原子 `open(path,'w')`：中途崩溃截断 `notifications.jsonl`，`_load` 只容忍坏行（最后半行被丢），丢失告警历史。建议临时文件 + `os.replace`。
5. `gateway/costing.py:133-142` `_parse_hhmm` 接受 `hour==24`（`0 <= hour <= 24`）：`24:30`→1470 分永远匹配不上（时钟分钟 max 1439），成为死窗口；建议 `hour < 24`。
6. `gateway/costing.py:162-218` `_time_tier` 跨午夜 + `days` 过滤用**跨午夜后**时间戳的 `local.weekday()`：`days=[0]`(周一) 的 `22:00-06:00` 不覆盖周二 00:00-06:00；`start==end` 恒不命中。待验证（可写小脚本喂周一 23:00 与周二 01:00 两个 ts）。建议用窗口起始日（或对 00:00-06:00 段回看前一天）判定 days。
7. `gateway/costing.py:221-261` `lookup_cost`：时间档 `prices` 覆盖后再 `multiplier != 1.0` 会把覆盖键也乘一遍（双重折扣）；`_select_prices`（103-130）命中第一档即 break，结果依赖档位顺序。`_output_cost`（264-270）在 reasoning_tokens > output_tokens 时 `plain=max(0, …)` 少算。
8. `gateway/gateway.py:7504` 多模型桶 `cost_priced = 1 if priced_n >= w else 0` 用桶级计数与单模型 w 比 → 过度标价；7515 `_rate = native / bucket_usd` 跨币种混算；7680 `_cache_rate(model)` 直接读 `MODELS[model]['cost']['cache_read']` 未走币种换算/时间档/别名（与 costing.lookup_cost 口径不一致）→ 影响 `saved_tokens`（7782）。
9. `gateway/gateway.py:9068-9070,9081-9083` `ui_keys_op` 增/删账号路径 `_registry_save()` 未包 try，OSError 逃逸 500（update-account 有保护）；`remove-account` 在 `len(accs) <= 1` 时拒绝（清理缺失账号场景下误伤），建议统一错误处理。
10. `gateway/registry.py:398-415` `save()` 异常回滚只恢复 `version`，`_resplit_v2` 已就地改写的 providers/models 不回滚（注释声称 full rollback）；`remove_model` 对 disabled provider 的子模型在 `data['models']` 镜像里找不到 → RegistryMissing；`_derive_from_providers` 内死循环逻辑。`gateway.py:8244-8266` `_registry_save` 的锁只覆盖 save 本身，`add_model` 等变更在锁外。
11. 净层杂项：`gateway/netctl.py:397-413` 订阅视图默认 `interval_s=3600` 与 `net/subscriptions.py` `refresh_interval_seconds` 默认 1800 不一致；`gateway/netctl.py:455-471` `bindings()` 用 `LISTENER_BASE_PORT + idx` 忽略 `ports` 覆盖；`gateway.py:11261-11279` `net_switch` 返回请求的 group 而非结果 group，且 `await request.json()` 无保护；`net/process.py:165-180` `ProcessHandle.restart()` 的 stop+start 未持 `MIHOMO_RESTART_LOCK`；`net/process.py:285-308` `stop_mihomo` 先置 `_stopped=True` 再信号，`killpg` 仅 POSIX；`net/process.py:96` 日志 writer `except Exception: pass` 吞全部；`net/subscriptions.py:594` `alive = total if error is None else 0` 名不副实（total 是节点总数）；`net/subscriptions.py:432-436` 注入 `fetch_url` 调用未带 `insecure` 与默认路径不一致；`net/ipcheck.py:188` inflight key 用 `id(cache_store)`（id 复用理论碰撞）。
12. `gateway/bluegraph.py:163-181` `_has_cycle` 递归 DFS（深图 RecursionError 未捕获 500，编译端点可被打挂）；`compile_graph` 243-255 `walk` 递归；`next_of[src] = dst` 多出边静默覆盖。`gateway/gp.py:100-109` `_teams()` 在读路径上原地改 `registry.data['teams']`（is_protected 检查形同虚设）。`gateway/gp_scope.py:160-195` 中间件只改 `session[path]` 不改 `raw_path`；ws 未处理。`gateway/degenerate.py:196-197` `len(text or '')` 对非 str 真值抛 TypeError；`_short_repeat_signal` 189 `text.find(line)` 可能提前截断（待验证）。`gateway/telemetry.py:143` `if start > until: continue` 应为 break（无害性能）。
13. `webui/ui/chart-data.js:453-454` `usageDailyColumns(billing)` 内 `const { fxAmount } = { fxAmount: (usd) => usageNum(usd) * (usageNum(billing?.rate) || 1) }` 遮蔽模块级 `fxAmount`（30-39 用 `fxRate` + `billing.rates`）→ CSV 导出忽略 rates 映射、且回退 rate 逻辑与页面不一致。
14. `webui/ui/pages/net.js:377-379` logs 分支 `const res = await netFetch("/api/net/logs?tail=200")` 在 try/catch 之外，失败变 unhandled rejection；`webui/ui/bind.js:306-308` `#tool-mode` change 里 `await regMeta` 无 try/catch；`webui/ui/core.js:1054` 动态 `import(...).then(m=>m.refreshKeys())` 无 `.catch`；`webui/ui/pages/blueprints.js:469-482` `bpPreviewNow` 无序号保护（旧 validate 覆写新结果）；`webui/ui/bind.js:672-675` hashchange 直接用整个 `location.hash.replace('#','')` 未 `split('&')[0]`（`#providers&new` 无法定位）；`webui/ui/pages/metrics.js:45,65,596` `localStorage.setItem` 无 try/catch（隐私模式抛错中断渲染）。
15. `tools/build_model_costs.py:145-146` 直接 `open(output,'w')` 非原子；`tools/replay_diff.py:156` `p.write_text` 非原子；`tools/snapshot_registry.py:61` `write_text` 非原子 + 110 `agg.startswith(target)` 在 `--expect-aggregate ""` 时空前缀恒通过；`tools/baseline.py:120-136` 响应体 JSON 为 list 时 `overview.get` AttributeError 崩（只捕了 json 解析错误）；`tools/modelsync.py:35,351` `EVIDENCE_DIFF` 为相对 cwd 路径，从仓库根以外运行写偏。
16. `gateway/gateway.py:3437,4396` `_release_lease` 在 `_run_policy_actions` 之后，退避 sleep 期间租约仍占 in_flight（占并发槽），长 backoff 会放大本地 429；建议在进入 policy 退避前释放。

---

## 范围外/未纳入说明
- `gateway/gateway.py` 的 `NEKO_UPSTREAM_TIMEOUT` seam 附近未审；contracts/capabilities、conformance（`tools/conformance.py`、`tools/export_contract.py`、`tools/check_contract.py`）按指示跳过。
- `tools/probe_translate_gap.py`、`tools/route_inventory.py` 未发现缺陷（只读扫描）；`tools/gen_tokens.py` 未发现逻辑缺陷。
- 未改任何代码/测试/配置；未 commit；未重启服务；未访问外网。
