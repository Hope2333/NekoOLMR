# Evidence index — go-registry-api (P2.3)

Repo: `/home/miao/Projects/NekoOLMR` · plan: `.omo/plans/go-registry-api.md` · baseline `cc04d11` · HEAD `44e45bb` (2027-01-03)

## Implementation evidence (T1–T5)

| File | Size | Content |
|---|---|---|
| `T1.txt` | 5231B | registry/settings port, goldens export (12 `exit=` lines) |
| `T2.txt` | 4745B | ctrlapi port, bridge, conformance (7 `exit=` lines) |
| `T2-health.json` | 559B | health probe payload |
| `T2-conformance-full.json` | 13545B | full conformance run |
| `T3.txt` | 3605B | teams/gp/policy/plugins/proxymode/degenerate + registry extras (10 `exit=` lines) |
| `T4.txt` | 3487B | bluegraph/configapi/blueprints/catalog/about + 9 routes (10 `exit=` lines) |
| `T5.txt` | 7613B | webui embed+disk, build/CI scripts (16 `exit=` lines) |
| `T5-health.json` | 559B | health probe payload |

## Final verification wave (F1–F3)

| File | Size | VERDICT | Summary |
|---|---|---|---|
| `F1.txt` | 7809B | FAIL (literal) | Plan-compliance & scope audit. Literal acceptance commands non-empty for 4 reasons: multi-plan batch commits (T1/T2/T4 carry sibling-plan files; P2.3-attributable files 100% in allowed paths), pre-existing other-session `M gateway/registry.json` + untracked `.omo/*`, P2.3 commits not in `git log -7`. **P2.3-attributable scope: PASS** — 0 forbidden-path touches, 0 P2.3 commit touching `gateway/registry.json`, 45 `/api/ui/*` + `TestRouteTableMatchesContracts` green, checkboxes 5 done / 3 open, T1–T5 evidence present. |
| `F2.txt` | 8726B | FAIL (clean HEAD) | Full gate ×2. Clean `git archive HEAD` copy: 6/9 gates exit=0; **D registry goldens (2 DRIFT), G export_contract (5 fixture drifts), I pytest (1 failed, 52 passed)** exit=1 in both passes. Working-tree-equivalent copy (HEAD + repo working `gateway/registry.json`): **9/9 gates exit=0 in both passes, outputs identical** (only random tmp names differ); go test 33 ok ×2; pytest 53 passed ×2. 8199 port free, no `olmr-gateway` left. FINDING-1: goldens/fixtures bound to uncommitted working `gateway/registry.json` (0c6c3cd6…) not HEAD (ed2efc89…) → not reproducible on clean checkout. FINDING-2: system python3 lacks uvicorn (use `~/.venvs/neko-test/bin/python`). |
| `F3.txt` | 10972B | FAIL (literal) | Boundary/degradation/security audit. Core PASS: zero new deps (`go.mod`/`go.sum` byte-identical to baseline; `go list -m all` = 3 lines vs literal "2" → FINDING-1), 6-target CGO_ENABLED=0 builds + `go version -m` no cgo, no `~/.secrets` writes (Stat only), no systemd/service calls in P2.3 packages, 13 degradation unit tests PASS, live smoke on temp registry (instance B read-only: 16 bridge routes + 4 actions 503, POST 409, `/ui` missing 503, `providers.health=null`, registry sha unchanged), single-writer lock proven, rollback: literal `git revert T1–T5` conflicts (FINDING-2, shared commits) but alternative baseline-restore rollback verified (`go test ./...` exit=0, 12 ok). |

### FINDINGS (no source/test/plan/contract modified)
1. **F2 / F1**: committed `go/internal/registry/testdata/registry.{input,saved.expected}.json` and `contracts/fixtures/{manifest,ui_models,ui_overview,ui_providers,v1_models}.json` match the **uncommitted working-tree** `gateway/registry.json` (sha256 `0c6c3cd6…`), not HEAD's (`ed2efc89…`) → clean-HEAD F2 fails D/G/I. Fix (main agent): commit the registry change or regenerate goldens/fixtures against HEAD.
2. **F3**: literal `go list -m all only 2 lines` is actually 3 (transitive `gopkg.in/check.v1`, also in baseline).
3. **F3**: literal `git revert <T1–T5>` conflicts on sibling-plan files (`contracts/conformance/README.md`, `rust/README.md`, `rust/crates/olmr-gateway/src/lib.rs`, `rust/scripts/check.sh`); use baseline-restore rollback instead.
4. **F2 env**: system python3 has no `uvicorn`; run `export_contract.py --check` and pytest with `~/.venvs/neko-test/bin/python`.

### Caveats
- F1/F3 literal verdicts fail only on shared-commit history / pre-existing dirty tree / plan wording, not on P2.3 scope or behavior.
- F3(c) `lan_access=false` non-loopback 403 covered by unit test `TestHostCheck` (no live non-loopback bind).
- Plan checkboxes F1–F3 left unchecked (main agent's job; this task did not modify the plan).
