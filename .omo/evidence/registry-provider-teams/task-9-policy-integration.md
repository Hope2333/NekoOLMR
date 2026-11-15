# task-9 策略与限流接入全部上游调用点（429 永不透传）

## 范围
- 同步 _post_json_with_retry / 流式 _open_stream_with_retry / 模态 _modal_policy_call 三调用点 + /v1/chat/completions 端点级
- 不变量 #6：429/5xx/timeout 穷尽后网关自撰 503（error.type=neko.upstream_error，Retry-After）；本地桶超限自撰 429（neko.local_rate_limit）
- 401/403 原样 + auth_fail 通知；400 走策略引擎（默认 bad_request=[strip_and_retry]：剥离 tools 重试一次）
- seam：_upstream_post(absolute=) / _upstream_open_stream；NOTIFY_STORE 共享 t8 单例

## 测试（tests/test_policy_integration.py，10 场景 A-K）
10 passed, 1 warning in 0.20s

## 全量回归
495 passed, 4 skipped, 1 warning in 19.38s

## import 无副作用（fresh HOME）
import OK; limits state 未创建: True; notifications 未落盘: True

## 生产冒烟（restart 后）
health=200 / v1_models=45 / agnes-3.0-flash ping=200 / api/net/status=200

## 变更面
 1 file changed, 429 insertions(+), 90 deletions(-)
