# 网络模块深度实现（net-deep）

## 范围
- 后端：探测 / 代理组 / 订阅源与热刷 / 出口绑定 / 日志 / 生命周期动作
- 前端：#page-net 新增 代理组、订阅源、出口绑定、mihomo 日志、探活全部、网络层动作
- cutover：网关接管 mihomo（哨兵 + unit ConditionPathExists）

## 活体证据（2026-12-03）
- `/api/net/status`：available=true、running=true、pid=1443326、mixed=7890、ec=9090、8ms
- `/api/net/nodes`：169 行（161 订阅节点 + 8 内建）
- `/api/net/groups`：GLOBAL(Selector, 164 项)、muse(Selector, 162 项)
- `/api/net/subscriptions`：flclash + nekorouter 两源
- `/api/net/bindings`：1 条（muse，端口 7891）
- 订阅刷新：`ok, total=161, reload=hot`
- TCP 探活：161 → 33 活
- 切换 `bucharest-blade7-rack452` → 出口 `193.176.84.22`（Romania，ms=1490）
- `/api/net/logs`：mihomo 日志尾部可用
- UI：nodes 169 / groups 2 / subs 2 / binds 1；console_errors=0

## 测试
- `tests/test_net_deep.py` 8 passed
- 全量：907 passed / 4 skipped

## cutover 说明
- `~/.config/systemd/user/nekorouter-mihomo.service`（ConditionPathExists=!%h/.local/share/neko-olmr/net/.gateway-owned）
- 哨兵 `~/.local/share/neko-olmr/net/.gateway-owned`
- `~/.config/neko-olmr/gateway.env` 中 `NEKO_NET_DISABLED` 已注释（备份 `.bak-cutover-*`）
