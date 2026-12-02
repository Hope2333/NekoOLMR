# 多帐号接入（agnes 第二帐号 GH:DLL2333）

## 动作
- `~/.secrets/agnes-2-api-key`（0600，仓外；key 本体不入库不回显）。
- `gateway/registry.json`：apihub-agnes-ai-com `key_path` 分号双文件 + `accounts:[{主},{GH:DLL2333}]`。
- `gateway/gateway.py`：Backend `_key_pairs()`（accounts 优先，缺省回退 key_path 单帐号「主」）、`account_name()`；3 处限额分桶改 `_account_label(cfg, backend)`（模型级 account 优先 → 后端当前帐号标签 → 空）。
- `webui/ui/pages/providers.js`：`accChip()` 在描述列显示「N 帐号」pill（title 含各帐号名）。

## 验证
- tests/test_accounts.py 5 测（分号轮转/accounts 标签轮转/分桶标签优先级/单 key 不轮转/accounts 内分号展开）。
- 全量 927 passed / 4 skipped。
- 活体：`/api/ui/providers` accounts 2 条；agnes chat 200（第一帐号）；UI 行内「2 帐号」chip ×5；磁盘未被停机钩子回写。

## 教训
直接改 registry.json 后重启，**旧进程停机钩子会把内存旧 REG 写回磁盘覆盖编辑**（stop 写盘 → 新进程加载脏文件）。正确顺序：改盘 → 重启 → 立即复验（本次已复验）。
