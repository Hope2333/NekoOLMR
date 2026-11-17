# Task 10 证据：差分回放 golden 工具（M1，不切流）

- 目标：离线产出确定性的 golden 报告，覆盖 5 类故障，不写 Rust/Go、不切流。
- 提交：`feat(tools): 差分回放 golden 工具（M1，不切流）`

## 实现
- `tools/replay_diff.py`：纯函数 `build_golden()` 直接调用真实数据面构造函数——`policy.classify` + `PolicyEngine.actions_for` + `bluegraph.compile_graph(preset_graph("accelerate"))` + `gateway` 的 `_authored_*` / `error_payload` 错误形状构造；5 类固定语料（persistent_429 / server_500 / timeout / mid_stream_cut / slow_first_byte，无随机/无时间戳）；每样本记录 class/attempts/waves/action_trace/terminal/error.type/SSE 帧边界；aux 记录另外两个 error.type。
- `tests/test_replay_diff.py` 3 测：golden 确定性（两次 build 字符串相等）、5 类故障形状（class/attempts=waves=MAX/error=neko.upstream_error 503/半途断流 SSE 不完整）、离线无网络（monkeypatch socket.connect 抛错仍可 build）。
- `docs/REWRITE-STUDY.md` §6 M1 标已完成（M2 未开始，Rust 不实现）。

## 验收
```
pytest tests/test_replay_diff.py → 3 passed
全量 pytest → 769 passed, 4 skipped（基线 766 → 769）
py_compile replay_diff.py → OK
python tools/replay_diff.py --out .omo/evidence/quality-design-uplift/replay-golden.json → 写出
  5 samples: rate_limit / server / timeout / timeout / timeout
  每类 attempts=waves=6（accelerate max=-1 无限立即重试，固定上限内持续重试）
  mid_stream_cut sse.complete=False，其余 True
  aux: neko.local_rate_limit / neko.retry_budget_exhausted
两次运行 stdout cmp → BYTE-IDENTICAL
golden JSON 合法
```
- 离线证明：工具导入 gateway.gateway 不发网络请求（fresh HOME 无写入），test_offline_no_network 强制 socket 触网即失败仍通过。
