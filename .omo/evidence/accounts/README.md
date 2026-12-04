# sensenova 账号入池（Cat2333）

- 新密钥仅存 `~/.secrets/sensenova-cat2333-api-key`（0600，仓外；未入库、未回显）。
- `token-sensenova-cn` provider 增 accounts：主（原 key）+ Cat2333（新 key）；轮转与限额按账号独立分桶。
- 上游验证：该 key /v1/models → 200（6 个模型，含 glm-5.3；主账号 5 个，差异在 glm-5.3）。
- 网关实测：`/api/ui/keys` 两账号 exists=true；keys?op=test → 200 · count 6；`/v1/chat/completions` sensenova-6.8-flash → 200。
- 安全：registry 仅存 key_path，无密钥本体（git diff 扫描 0 命中）。

## 入池即能用 + 自动同步
- 账号池只决定「用哪把 key」，该 provider 已注册模型全部立即可用；实测 `glm-5.3` → 200、`sensenova-6.8-flash` → 200。
- 新增 `_merge_upstream_models` / `_sync_provider_models`：add-account 后自动拉上游 `/models`，把未注册的**文本输出**模型并入 provider（克隆同 provider 模板、ctx 取上游 context_length、默认 131072），幂等；另开 `op=sync-models` 手动同步。
- 实测 sync-models → `{ok:true, added:[]}`（6 个上游模型中 u1.6-lite 为图像输出被跳过，其余已注册）。
- tests/test_keys_sync.py 2 测；全量 947 passed。
