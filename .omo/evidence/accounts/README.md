# sensenova 账号入池（Cat2333）

- 新密钥仅存 `~/.secrets/sensenova-cat2333-api-key`（0600，仓外；未入库、未回显）。
- `token-sensenova-cn` provider 增 accounts：主（原 key）+ Cat2333（新 key）；轮转与限额按账号独立分桶。
- 上游验证：该 key /v1/models → 200（6 个模型，含 glm-5.3；主账号 5 个，差异在 glm-5.3）。
- 网关实测：`/api/ui/keys` 两账号 exists=true；keys?op=test → 200 · count 6；`/v1/chat/completions` sensenova-6.8-flash → 200。
- 安全：registry 仅存 key_path，无密钥本体（git diff 扫描 0 命中）。
