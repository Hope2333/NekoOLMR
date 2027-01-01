#!/usr/bin/env bash
# T5 双跑对比：Python net/genconfig.py 与 Go omlr-netctl 的 genconfig 输出逐字节一致。
#
# 步骤：
#   1. tools/export_net_goldens.py --check   （golden fixtures 未漂移）
#   2. cd go && go test ./... -count=1       （Go 侧全部 golden 断言）
#   3. 3 组实时输入：Python generate_config()+render_yaml()  vs  Go CLI `genconfig`（stdin JSON），cmp 逐字节
#   4. CLI flag 模式（--config/--state/--ports/--enhanced-mode）与 stdin 模式输出一致
#
# 用法：bash tools/compare_net_goldens.sh
# 环境：python3 需装 PyYAML 6；go 工具链可用。不会触碰真实 HOME（用临时目录）。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "== [1/4] export_net_goldens.py --check"
python3 tools/export_net_goldens.py --check
echo "export check: OK"

echo "== [2/4] go test ./... -count=1"
(cd go && go test ./... -count=1)
echo "go test: OK"

echo "== [3/4] build omlr-netctl + generate live inputs"
(cd go && go build -o "$TMP/olmr-netctl" ./cmd/olmr-netctl)

FAKE_HOME="$TMP/home"
mkdir -p "$FAKE_HOME"

# 生成 3 组输入（input-*.json 给 Go CLI，expected-*.yaml 来自 Python 实现）。
# 配置模板/节点/订阅的构造与 tests/test_net_genconfig.py::_sample_config 保持一致。
HOME="$FAKE_HOME" PYTHONPATH="$ROOT/net" python3 - "$TMP" <<'PY'
import json
import sys
from pathlib import Path

from net import genconfig, store

out = Path(sys.argv[1])
store.load_config(create=True)
store.load_state()

def write_case(name, config, state, *, ports=None, enhanced_mode="fake-ip"):
    expected = genconfig.render_yaml(
        genconfig.generate_config(config, state, ports=ports, enhanced_mode=enhanced_mode)
    )
    (out / f"expected-{name}.yaml").write_text(expected, encoding="utf-8")
    payload = {"config": config, "state": state}
    if ports is not None:
        payload["ports"] = ports
    if enhanced_mode != "fake-ip":
        payload["enhanced_mode"] = enhanced_mode
    (out / f"input-{name}.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

def sample_config():
    config = store.load_config()
    config["bindings"] = {"muse": {"node": "node-a"}, "work": {"node": "pool:auto"}}
    config["nodes"] = [
        {"name": "node-a", "type": "ss", "server": "example.com", "port": 443,
         "cipher": "aes-128-gcm", "password": "test-secret"},
        {"name": "node-b", "type": "vmess", "server": "vm.example.com", "port": 8443,
         "uuid": "test-uuid", "alterId": 0, "cipher": "auto"},
    ]
    config["subscriptions"] = ["https://example.com/sub1", "https://example.com/sub2"]
    return config

state = store.load_state()

# 1) 默认模板（bindings 仅 muse 且未指派；无节点无订阅）
write_case("template-default", store.load_config(), state)
# 2) 双节点 + 双绑定 + 两订阅（缺省端口 7891+index）
write_case("sample-multi", sample_config(), state)
# 3) 端口覆盖 + redir-host
write_case("ports-redir-host", sample_config(), state,
           ports={"muse": 7999, "work": 8000}, enhanced_mode="redir-host")
PY

echo "== [4/4] compare Python vs Go"
fail=0
for name in template-default sample-multi ports-redir-host; do
  "$TMP/olmr-netctl" genconfig < "$TMP/input-$name.json" > "$TMP/got-$name.yaml"
  if cmp -s "$TMP/expected-$name.yaml" "$TMP/got-$name.yaml"; then
    echo "  ok  $name (stdin mode, byte-identical)"
  else
    echo "  FAIL $name (stdin mode):"
    diff -u "$TMP/expected-$name.yaml" "$TMP/got-$name.yaml" | head -40 || true
    fail=1
  fi
done

# CLI flag 模式与 stdin 模式输出一致（用 sample-multi 的 config/state）
python3 - "$TMP" <<'PY'
import json
import sys
from pathlib import Path
out = Path(sys.argv[1])
payload = json.loads((out / "input-sample-multi.json").read_text(encoding="utf-8"))
(out / "flag-config.yaml").write_text(json.dumps(payload["config"], ensure_ascii=False), encoding="utf-8")
(out / "flag-state.json").write_text(json.dumps(payload["state"], ensure_ascii=False), encoding="utf-8")
PY
"$TMP/olmr-netctl" genconfig --config "$TMP/flag-config.yaml" --state "$TMP/flag-state.json" \
  > "$TMP/got-flag.yaml"
if cmp -s "$TMP/expected-sample-multi.yaml" "$TMP/got-flag.yaml"; then
  echo "  ok  sample-multi (flag mode --config/--state, byte-identical)"
else
  echo "  FAIL sample-multi (flag mode):"
  diff -u "$TMP/expected-sample-multi.yaml" "$TMP/got-flag.yaml" | head -40 || true
  fail=1
fi

# flag 模式 --ports/--enhanced-mode
"$TMP/olmr-netctl" genconfig --config "$TMP/flag-config.yaml" --state "$TMP/flag-state.json" \
  --ports muse=7999,work=8000 --enhanced-mode redir-host > "$TMP/got-flag-ports.yaml"
if cmp -s "$TMP/expected-ports-redir-host.yaml" "$TMP/got-flag-ports.yaml"; then
  echo "  ok  ports-redir-host (flag mode --ports/--enhanced-mode, byte-identical)"
else
  echo "  FAIL ports-redir-host (flag mode):"
  diff -u "$TMP/expected-ports-redir-host.yaml" "$TMP/got-flag-ports.yaml" | head -40 || true
  fail=1
fi

if [ "$fail" -ne 0 ]; then
  echo "compare_net_goldens: FAILED" >&2
  exit 1
fi
echo "compare_net_goldens: ALL OK"
