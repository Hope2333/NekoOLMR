#!/usr/bin/env bash
# NekoOLMR 一键门禁：语法检查 + 后端测试 + UI 单测 + UI 审计（网关在线时）。
#
#   bash tools/check.sh
#
# 退出码：0 全绿；1 任一步骤失败。
set -uo pipefail

cd "$(dirname "$0")/.." || exit 1
PY="${NEKO_TEST_PYTHON:-$HOME/.venvs/neko-test/bin/python}"
BASE="${NEKO_BASE:-http://127.0.0.1:8100}"
fail=0
declare -a RESULTS=()

run() { # run <name> <cmd...>
  local name="$1"; shift
  echo ""
  echo "== $name"
  if "$@"; then
    RESULTS+=("PASS  $name")
  else
    RESULTS+=("FAIL  $name")
    fail=1
  fi
}

# 1) 语法编译：gateway/ ocr/ net/ 全部模块
run "py_compile (gateway/ ocr/ net/)" \
  "$PY" -m py_compile gateway/gateway.py gateway/*.py ocr/*.py net/*.py neko_config.py

# 2) 后端测试
run "pytest tests/" \
  env PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "$PY" -m pytest tests/ -q

# 3) WebUI 单测（bun）
run "bun test tests/ui/" \
  bun test tests/ui/

# 4) UI 审计：需要网关在线（真实 Chromium 跑全页面）
if curl -s -m 3 -o /dev/null -w '%{http_code}' "$BASE/health" 2>/dev/null | grep -q '^200$'; then
  run "ui-audit ($BASE)" node tools/ui-audit.mjs --base "$BASE"
else
  RESULTS+=("SKIP  ui-audit (网关 $BASE 未运行)")
  echo ""
  echo "== ui-audit"
  echo "SKIP: $BASE/health 不可达，先启动网关再跑（见 docs/DEVELOPING.md）"
fi

# 汇总
echo ""
echo "======== 汇总 ========"
printf '%s\n' "${RESULTS[@]}"
if [ "$fail" -eq 0 ]; then
  echo "CHECK OK"
else
  echo "CHECK FAIL"
fi
exit "$fail"
