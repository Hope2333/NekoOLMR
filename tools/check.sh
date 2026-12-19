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
unverified=0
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

# 1) 语法编译：gateway/ ocr/ net/ pvl/ oxr-serving/ tools/ 全部模块
run "py_compile (gateway/ ocr/ net/ pvl/ oxr-serving/ tools/)" \
  "$PY" -m py_compile gateway/gateway.py gateway/*.py ocr/*.py net/*.py pvl/*.py oxr-serving/*.py tools/*.py neko_config.py

# 2) 后端测试
run "pytest tests/" \
  env PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "$PY" -m pytest tests/ -q

# 3) WebUI 单测（bun）
run "bun test tests/ui/" \
  bun test tests/ui/

# 3.5) 离线 webui JS 语法门（不依赖网关；覆盖 webui/ui/**/*.js 与 webui/ui.js）
run "webui JS 语法门 (bun Transpiler)" \
  bun -e 'const t=new Bun.Transpiler({loader:"js"});const fs=require("fs");const g=new Bun.Glob("webui/**/*.js");let n=0;for(const f of g.scanSync(".")){try{t.transformSync(fs.readFileSync(f,"utf8"))}catch(e){console.error("SYNTAX FAIL: "+f+"\n"+e.message);process.exit(1)}n++}console.log("JS OK: "+n+" files")'

# 4) UI 审计：需要网关在线（真实 Chromium 跑全页面）
if curl -s -m 3 -o /dev/null -w '%{http_code}' "$BASE/health" 2>/dev/null | grep -q '^200$'; then
  run "ui-audit ($BASE)" node tools/ui-audit.mjs --base "$BASE"
else
  RESULTS+=("SKIP  ui-audit (网关 $BASE 未运行)")
  unverified=$((unverified + 1))
  echo ""
  echo "== ui-audit"
  echo "SKIP: $BASE/health 不可达，先启动网关再跑（见 docs/DEVELOPING.md）"
fi

# 汇总
echo ""
echo "======== 汇总 ========"
printf '%s\n' "${RESULTS[@]}"
if [ "$fail" -eq 0 ] && [ "$unverified" -gt 0 ]; then
  echo "有 $unverified 项未验证（SKIP 不计失败，但不算全绿）"
  echo "CHECK OK"
elif [ "$fail" -eq 0 ]; then
  echo "CHECK OK"
else
  echo "CHECK FAIL"
fi
exit "$fail"
