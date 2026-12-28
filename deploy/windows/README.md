# Windows 部署模板（任务计划程序 / Task Scheduler）

本目录为 **Windows 前台/任务计划程序部署模板**，与 `deploy/systemd/`（Linux systemd 权威模板）、
`deploy/launchd/`（macOS launchd 模板）并列。**模板只落文件，不安装、不启用**；运行时行为不受影响。

## 文件

- `olmr-gateway.xml`：Windows 任务计划程序（Task Scheduler）导入模板。
  - 触发器：用户登录时启动。
  - 动作：运行 `gateway/gateway.py`（`<Exec><Command>...</Command><Arguments>...</Arguments>`）。
  - 设置：无限运行时长（`PT0S`）、失败重启 3 次、忽略重复实例。

## 使用前必须替换的占位符

| 占位符 | 说明 |
| --- | --- |
| `USER` | 实际 Windows 用户名（`UserId` 与路径中） |
| `C:\Users\USER\Projects\NekoOLMR\.venv\Scripts\python.exe` | 实际 Python 解释器路径（如 `~/.venvs/oxr/Scripts/python.exe`） |
| `C:\Users\USER\Projects\NekoOLMR\gateway\gateway.py` | 仓库实际路径 |

网关环境变量（`GATEWAY_PORT=8100`、`GATEWAY_NAME=NekoOLMR` 等）可在 XML 的任务动作前用
批处理包装设置，或在系统环境变量中配置；本模板不注入密钥。

## 导入方式（人工执行，仓库不自动安装）

1. 复制模板到目标机并替换占位符（建议另存为 `olmr-gateway.local.xml`，勿提交本地路径）。
2. 打开「任务计划程序」→「导入任务」选择 XML；或管理员 PowerShell 使用 `Register-ScheduledTask`。
3. 手动启动任务验证网关监听 `127.0.0.1:8100`，确认 `/health` 返回 200。

## 降级说明

Windows 为非 systemd 平台：`gateway/capabilities.py` 的 `service_manager` 探测 `schtasks`，
无 systemd 时保持前台启动或使用本模板。进程/信号差异由平台分支吸收：

- `net/process.py`：Windows 用 `CREATE_NEW_PROCESS_GROUP` 启动 mihomo，停止时以
  `terminate()`/`kill()` 代替 POSIX `killpg`。
- `gateway/gateway.py`：Windows 后端 spawn 不带 `preexec_fn`（`_die_with_parent` 在非 Linux
  为 no-op 降级「父死子不随退」），日志落在 `%TEMP%\llama-backend-<name>.log`。

## 已知限制（best-effort）

- 未在 CI 的 `platform-capabilities` job 中对 Windows 做强制门禁（best-effort）。
- 父进程崩溃时 llama-server 子进程可能残留，由网关 reaper 或人工任务结束兜底。
