# 开发指南（NekoOLMR）

> 权威门禁入口：`bash tools/check.sh`。提交前必跑，全绿才提交。

## 环境

| 用途 | 位置 |
|---|---|
| 测试/开发 Python | `~/.venvs/neko-test/bin/python`（py3.14 + fastapi/httpx/pyyaml/aiohttp/pytest） |
| 网关生产 Python | `~/.venvs/oxr/bin/python`（systemd 单元 `ExecStart`，见 `deploy/systemd/llm-gateway.service`） |
| WebUI 单测 | `bun`（`/usr/bin/bun`），零构建链 |
| UI 审计 | `node` + 真实 Chromium headless（`/usr/bin/chromium`，可用 `CHROME_BIN` 覆盖） |

安装依赖：`~/.venvs/neko-test/bin/python -m pip install -r requirements.txt`

## 门禁（CI 等价命令）

**CI 等价命令 = `bash tools/check.sh`** —— 本地唯一全门禁。
GitHub Actions 门禁（`.github/workflows/ci.yml`，push/PR 触发）只跑离线两步：
`pytest tests/ -q`（`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`）+ `bun test tests/ui/`
（ubuntu-latest + Python 3.12 + bun latest，无秘密，`concurrency` 组取消在途重复 run）。
`ui-audit`（需网关 8100 在线）不进 CI，仍由 `check.sh` 覆盖。

| 步骤 | 命令 | 基线 |
|---|---|---|
| 语法 | `python -m py_compile gateway/*.py ocr/*.py net/*.py pvl/*.py oxr-serving/*.py tools/*.py neko_config.py` | 全过 |
| 后端测试 | `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest tests/ -q` | 1079 passed / 5 skipped |
| UI 单测 | `bun test tests/ui/` | 186 tests（14 文件） |
| UI 审计 | `node tools/ui-audit.mjs`（网关 8100 在线时） | AUDIT 213 项全绿（15 路由 + 7 设置面板 + 结构卫生） |

网关未运行时 `check.sh` 跳过审计并显式提示 SKIP；审计可单独：
`node tools/ui-audit.mjs --base http://127.0.0.1:8100`。
冒烟端点另见 `scripts/smoke.sh`（`--with-ui` 追加审计）。

## 目录地图

| 目录 | 职责 |
|---|---|
| `gateway/` | 多方言路由（OpenAI/Anthropic/Ollama/Gemini）、registry、限流/failover、netctl 生命周期 |
| `net/` | mihomo 网络层：订阅解析、配置生成、节点健康、进程监管、出口核查（见 `docs/NET-LAYER.md`） |
| `ocr/` | OCR 工具链：OXR int8 / PaddleOCR-VL / paddle 批量 + CLI（`ocr/ocr.py`；multi-tools lane 走 `ocr/mt_cli.py`）+ MCP server |
| `webui/` | vanilla HTML/CSS/JS 控制台（`/ui`），无构建链 |
| `tools/` | 运维与门禁脚本（`check.sh`、`ui-audit.mjs`、`modelsync.py` 等） |
| `tests/` | pytest 全量用例；`tests/ui/` 为 bun 前端单测 |
| `deploy/` | systemd user units（网关/OXR/PVL/mihomo）+ opencode provider 源 |
| `config/` | 运行时配置源（provider/key 等，密钥不入库） |
| `scripts/` | 冒烟等一次性运维脚本 |

## 契约资产再生成

契约资产（`contracts/`）由两个工具离线生成，提交前必须与源码一致：

| 命令 | 产物 |
|---|---|
| `python3 tools/route_inventory.py` | `contracts/routes.json`（机读路由清单：`count`/`meta`/`routes[]`） |
| `python3 tools/export_contract.py --out contracts/fixtures` | `contracts/fixtures/*.json` + `contracts/fixtures/manifest.json`（每个文件 sha256 + `schema_count`/`route_count`） |
| `python3 tools/export_contract.py --check` | 退出码 0 = 与仓内目录逐字节一致；漂移 exit 1 |
| `python3 tools/conformance.py --impl python` | 沙盒全量 22 条一致性探针（16 只读 + 6 故障/SSE）；退出码 0/1/2，`--json-out` 落报告 |
| `python3 tools/conformance.py --base http://127.0.0.1:8100` | 对活体跑 16 条只读探针（自动跳过 `sandbox_only`，可 `--only id1,id2`） |

一致性校验（提交前跑，任一漂移即 exit 1）：

- `python3 tools/route_inventory.py --check`（路由清点与源码重新清点比对）
- `python3 tools/export_contract.py --check`（fixtures + manifest 与临时重生成逐字节比对）
- 导出器内置轻量 schema 校验器，按 `contracts/schemas/README.md` 映射对每个 fixture 校验，失败 exit 1
- conformance 套件（`contracts/conformance/README.md`、`docs/CONTRACT.md` §7）：`--impl python` 22/22；回归 `tests/test_conformance.py` 随全量 pytest 跑

**何时必须重生成**：增删路由、改响应形状/字段、改 schema 契约。
规则：**改路由须同 commit 重生成 `contracts/routes.json` 并更新 `docs/CONTRACT.md`**；改响应形状/字段须同 commit 重生成全部 fixture + `manifest.json`。

门禁：`bash tools/check.sh` 的 pytest 步骤仍会跑契约测试
（`tests/test_route_inventory.py`、`tests/test_contract_schemas.py`、`tests/test_contract_export.py`），
任何契约漂移会使全量 pytest 失败。消费方：P0.2 子计划 `conformance-harness`（以 fixtures 为 golden 基准）。

## 提交规范

`git log` 风格：`type(scope): 中文摘要`，一次提交一件事。

- `feat` 新能力 · `fix` 缺陷修复 · `docs` 文档 · `chore` 构建/依赖/杂务 · `refactor` 重构 · `test` 测试
- scope 用目录或模块名：`fix(net): 修订阅源明文 MITM`、`feat(cost): 费用估值接入指标页`
- 摘要说清「改了什么 + 为什么」，不复述 diff。

## 重启网关与服务检查

```bash
# 已安装 systemd user unit（deploy/systemd/llm-gateway.service）：
systemctl --user restart llm-gateway
# 未安装时：按单元 ExecStart 手动起（工作目录 gateway/，GATEWAY_PORT=8100）

# 服务检查
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8100/health   # 200
curl -s http://127.0.0.1:8100/v1/models | head -c 200                    # 模型列表
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8100/ui        # 200
bash scripts/smoke.sh                                                    # 端点冒烟
```

改 `gateway/`/`net/` 后必须重启网关；`webui/` 为静态文件，刷新浏览器即可。
