# 413 拦截：内部压缩 + 立即重试（不向下游暴露）

## 数据
近 24h 指标：deepseek-flash（sensenova）出现 4 次 413、4 次 503；其余 131 次 200。

## 行为
1. 上游返回 413 → 网关**不转发**，立即内部压缩：
   - L1：max_tokens 封顶 1024，消息按字符预算保留约 60%（system 恒留、以 user 结尾）
   - L2：max_tokens 512，保留约 30%；仍 413 → 换后端（非 pinned 且链未满）
2. 压缩后重试成功 → 客户端只看到 200（指标记 200；重试计数 `payload_413`）。
3. 穷尽仍 413 → 网关自撰 **503 `neko.upstream_error` / class=payload_too_large**，绝不透传 413。
4. 流式路径在首字节前同样拦截（关闭该次上游连接后压缩重开）。
5. 开关：`GATEWAY_413_LEVELS`（默认 2，范围 0–3；0=关闭压缩重试）。

## 验证
- `tests/test_payload_413.py` 3 测：单元压缩（封顶/保 system/尾 user/不改原对象）、413×2→200（调用 3 次、第 2/3 次 payload 更小）、始终 413→503（class=payload_too_large）。
- 全量 **952 passed / 4 skipped**；重启后 /health=200、sensenova chat=200。
