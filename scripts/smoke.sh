#!/usr/bin/env bash
# NekoOLMR 冒烟：关键 HTTP 端点 + （可选）UI 审计。
#
#   scripts/smoke.sh                     # 仅后端端点（秒级）
#   scripts/smoke.sh --with-ui           # 追加 node tools/ui-audit.mjs（分钟级）
#   scripts/smoke.sh --base http://127.0.0.1:8100
#
# 退出码：0 全绿；1 有失败项。
set -uo pipefail

BASE="http://127.0.0.1:8100"
WITH_UI=0
while [ $# -gt 0 ]; do
  case "$1" in
    --with-ui) WITH_UI=1; shift ;;
    --base) BASE="${2%/}"; shift 2 ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done

fail=0
check() { # name expected url [extra curl args...]
  local name="$1" want="$2" url="$3"; shift 3
  local code
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "$@" "$url" 2>/dev/null || echo "000")
  if [ "$code" = "$want" ]; then
    printf '  ok   %-28s %s\n' "$name" "$code"
  else
    printf '  FAIL %-28s %s (want %s)  %s\n' "$name" "$code" "$want" "$url"
    fail=1
  fi
}

echo "== 后端端点 ($BASE)"
check "health"            200 "$BASE/health"
check "ui"                200 "$BASE/ui"
check "overview"          200 "$BASE/api/ui/overview"
check "models(v1)"        200 "$BASE/v1/models"
check "providers"         200 "$BASE/api/ui/providers"
check "net status"        200 "$BASE/api/net/status"
check "settings"          200 "$BASE/api/ui/settings"
check "plugins"           200 "$BASE/api/ui/plugins"

# 冒烟一次本地补全（不依赖在线后端）
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 120 -X POST "$BASE/v1/chat/completions" \
  -H 'content-type: application/json' \
  -d '{"model":"sensenova-6.8-flash","messages":[{"role":"user","content":"ok"}],"max_tokens":4}' 2>/dev/null || echo "000")
if [ "$code" = "200" ]; then printf '  ok   %-28s %s\n' "chat completion" "$code"; else printf '  FAIL %-28s %s\n' "chat completion" "$code"; fail=1; fi

if [ "$WITH_UI" = "1" ]; then
  echo "== UI 审计"
  if node tools/ui-audit.mjs --base "$BASE" 2>&1 | tail -2; then :; else fail=1; fi
fi

[ "$fail" = "0" ] && echo "SMOKE OK" || echo "SMOKE FAILED"
exit "$fail"