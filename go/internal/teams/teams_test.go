package teams

import (
	"encoding/json"
	"errors"
	"math"
	"path/filepath"
	"testing"

	"neko-olmr/go/internal/registry"
)

func obj(kv ...any) *registry.OrderedObject {
	o := registry.NewOrderedObject()
	for i := 0; i+1 < len(kv); i += 2 {
		o.Set(kv[i].(string), kv[i+1])
	}
	return o
}

func modelCfg(ctx any) *registry.OrderedObject {
	o := registry.NewOrderedObject()
	if ctx != nil {
		o.Set("ctx", ctx)
	}
	return o
}

func fixtureReg(t *testing.T) *registry.Registry {
	t.Helper()
	prov1 := obj(
		"id", "prov1",
		"default_model", "m-small",
		"models", obj(
			"m-small", modelCfg(4096),
			"m-big", modelCfg(32768),
			"m-mid", modelCfg(16384),
			"tieB", modelCfg(8192),
			"tieA", modelCfg(8192),
			"noctx", modelCfg(nil),
		),
	)
	prov2 := obj(
		"id", "prov2",
		"default_model", "shared",
		"models", obj(
			"shared", modelCfg(65536),
		),
	)
	providers := obj("prov1", prov1, "prov2", prov2)
	teamsObj := obj(
		"alpha", obj(
			"members", []any{
				"model:m-small",
				obj("ref", "model:m-big", "weight", 1, "ctx_pref", 50),
				obj("ref", "provider:prov2"),
				123,
				"garbage",
				"model:missing",
				obj("ref", ""),
			},
		),
		"retryteam", obj(
			"max_chain", "x",
			"retry", obj("max_chain", 4),
		),
		"maxzero", obj("max_chain", 0),
		"maxbool", obj("max_chain", true),
		"gppass", obj("kind", "gp", "passthrough", true, "max_chain", 5),
		"provteam", obj("name", "Custom", "id", "other", "passthrough", false),
		"bad", "notateam",
	)
	data := obj("version", 2, "providers", providers, "teams", teamsObj)
	reg, err := registry.New(filepath.Join(t.TempDir(), "registry.json"), data)
	if err != nil {
		t.Fatalf("registry.New: %v", err)
	}
	return reg
}

func TestNormalizeAndListTeams(t *testing.T) {
	reg := fixtureReg(t)

	alpha := GetTeam(reg, "alpha")
	if alpha == nil {
		t.Fatal("alpha missing")
	}
	if got, _ := alpha.GetString("kind"); got != "policy" {
		t.Errorf("alpha kind = %q", got)
	}
	if got, _ := alpha.GetString("id"); got != "alpha" {
		t.Errorf("alpha id = %q", got)
	}
	if got, _ := alpha.GetString("name"); got != "alpha" {
		t.Errorf("alpha name = %q", got)
	}
	if got, _ := alpha.GetBool("passthrough"); !got {
		t.Errorf("alpha passthrough = false")
	}
	if got, _ := alpha.GetInt("max_chain"); got != 2 {
		t.Errorf("alpha max_chain = %d", got)
	}
	members, ok := alpha.GetSlice("members")
	if !ok || len(members) != 7 {
		t.Fatalf("alpha members not preserved: %v", members)
	}
	if s, ok := members[0].(string); !ok || s != "model:m-small" {
		t.Errorf("members must not be expanded: %#v", members[0])
	}
	// returned view is a clone: mutation must not leak into registry
	alpha.Set("name", "hacked")
	again := GetTeam(reg, "alpha")
	if got, _ := again.GetString("name"); got != "alpha" {
		t.Errorf("registry mutated through GetTeam view: %q", got)
	}

	retry := GetTeam(reg, "retryteam")
	if got, _ := retry.GetInt("max_chain"); got != 4 {
		t.Errorf("retryteam max_chain = %d, want 4", got)
	}
	if max := GetTeam(reg, "maxzero"); mustInt(t, max, "max_chain") != 2 {
		t.Errorf("maxzero max_chain = %d", mustInt(t, max, "max_chain"))
	}
	if max := GetTeam(reg, "maxbool"); mustInt(t, max, "max_chain") != 2 {
		t.Errorf("maxbool max_chain = %d", mustInt(t, max, "max_chain"))
	}

	gp := GetTeam(reg, "gppass")
	if got, _ := gp.GetString("kind"); got != "gp" {
		t.Errorf("gppass kind = %q", got)
	}
	if got, _ := gp.GetBool("passthrough"); !got {
		t.Errorf("gppass passthrough = false")
	}
	if got, _ := gp.GetInt("max_chain"); got != 5 {
		t.Errorf("gppass max_chain = %d", got)
	}

	prov := GetTeam(reg, "provteam")
	if got, _ := prov.GetString("name"); got != "Custom" {
		t.Errorf("provteam name = %q", got)
	}
	if got, _ := prov.GetString("id"); got != "other" {
		t.Errorf("provteam id = %q", got)
	}
	if got, _ := prov.GetBool("passthrough"); got {
		t.Errorf("provteam passthrough should stay false")
	}

	if GetTeam(reg, "bad") != nil {
		t.Error("non-object team must yield nil")
	}
	if GetTeam(reg, "missing") != nil {
		t.Error("missing team must yield nil")
	}

	// default passthrough for a kind=gp team with no passthrough key
	data := reg.Data
	teamsObj, _ := data.GetObj("teams")
	teamsObj.Set("gpdefault", obj("kind", "gp"))
	gpdef := GetTeam(reg, "gpdefault")
	if got, _ := gpdef.GetBool("passthrough"); got {
		t.Error("gp team default passthrough must be false")
	}

	all := ListTeams(reg)
	keys := all.Keys()
	wantOrder := []string{"alpha", "retryteam", "maxzero", "maxbool", "gppass", "provteam", "gpdefault"}
	if len(keys) != len(wantOrder) {
		t.Fatalf("list keys = %v, want %v", keys, wantOrder)
	}
	for i, k := range wantOrder {
		if keys[i] != k {
			t.Errorf("order[%d] = %q, want %q", i, keys[i], k)
		}
	}

	pts := PassthroughTeams(reg)
	ptKeys := pts.Keys()
	wantPT := []string{"alpha", "retryteam", "maxzero", "maxbool", "gppass"}
	if len(ptKeys) != len(wantPT) {
		t.Fatalf("passthrough teams = %v, want %v", ptKeys, wantPT)
	}
	for i := range wantPT {
		if ptKeys[i] != wantPT[i] {
			t.Errorf("passthrough[%d] = %q, want %q", i, ptKeys[i], wantPT[i])
		}
	}
}

func mustInt(t *testing.T, o *registry.OrderedObject, key string) int {
	t.Helper()
	if o == nil {
		t.Fatalf("nil object for key %s", key)
	}
	v, ok := o.GetInt(key)
	if !ok {
		t.Fatalf("key %s not int", key)
	}
	return v
}

func TestSelectMemberScoringAndTieBreak(t *testing.T) {
	reg := fixtureReg(t)
	team := GetTeam(reg, "alpha")
	sel, reason := SelectMember(team, reg, 0, nil, nil, nil)
	if reason != "" || sel == nil {
		t.Fatalf("select alpha = %v reason=%q", sel, reason)
	}
	if sel.Model != "m-big" || sel.Provider != "prov1" || sel.Ctx != 32768 || math.Abs(sel.Score-2.0) > 1e-9 || sel.Ref != "model:m-big" {
		t.Fatalf("alpha best = %+v, want m-big score 2", sel)
	}
	if sel.Score <= 0 || math.IsNaN(sel.Score) {
		t.Errorf("bad score %v", sel.Score)
	}

	// ctx_hint filters m-small; m-big still wins
	sel2, _ := SelectMember(team, reg, 10000, nil, nil, nil)
	if sel2 == nil || sel2.Model != "m-big" {
		t.Fatalf("hint select = %+v", sel2)
	}

	// tie on score picks lexicographically smaller ref, regardless of order
	tieTeam := obj("members", []any{
		obj("ref", "model:tieB", "weight", 1),
		obj("ref", "model:tieA", "weight", 1),
	})
	tieSel, reason := SelectMember(tieTeam, reg, 0, nil, nil, nil)
	if reason != "" || tieSel == nil || tieSel.Ref != "model:tieA" {
		t.Fatalf("tie select = %+v reason=%q", tieSel, reason)
	}

	// ctx <= 8192 has no boost
	smallPref := obj("members", []any{obj("ref", "model:m-small", "weight", 1, "ctx_pref", 100)})
	smallSel, _ := SelectMember(smallPref, reg, 0, nil, nil, nil)
	if smallSel == nil || math.Abs(smallSel.Score-1.0) > 1e-12 {
		t.Fatalf("ctx<=8192 should not boost: %+v", smallSel)
	}

	// ctx missing (0) -> score 0 but still selectable
	noctx := obj("members", []any{"model:noctx"})
	nsel, reason := SelectMember(noctx, reg, 0, nil, nil, nil)
	if reason != "" || nsel == nil || nsel.Score != 0 || nsel.Ctx != 0 {
		t.Fatalf("noctx select = %+v reason=%q", nsel, reason)
	}

	// min_ctx gates member; all filtered when nothing qualifies
	onlySmall := obj("members", []any{obj("ref", "model:m-small", "min_ctx", 5000)})
	_, reason = SelectMember(onlySmall, reg, 0, nil, nil, nil)
	if reason != AllFiltered {
		t.Errorf("min_ctx reason = %q, want all_filtered", reason)
	}

	// provider default_model resolution: only provider member
	provTeam := obj("members", []any{"provider:prov2"})
	psel, reason := SelectMember(provTeam, reg, 0, nil, nil, nil)
	if reason != "" || psel == nil || psel.Model != "shared" || psel.Provider != "prov2" || psel.Ctx != 65536 || psel.Score != 1.0 {
		t.Fatalf("provider select = %+v reason=%q", psel, reason)
	}

	// unresolved provider (no default_model / model not in provider models)
	if _, reason := SelectMember(obj("members", []any{"provider:prov1"}), reg, 0, nil, nil, nil); reason != "" {
		// prov1 has default_model m-small which exists, so should succeed
		t.Errorf("provider:prov1 should resolve: reason=%q", reason)
	}
	badProvData := obj(
		"version", 2,
		"providers", obj("p", obj("models", obj("x", modelCfg(100)))),
		"teams", obj("t", obj("members", []any{"provider:p"})),
	)
	badReg, err := registry.New(filepath.Join(t.TempDir(), "r.json"), badProvData)
	if err != nil {
		t.Fatal(err)
	}
	if _, reason := SelectMember(GetTeam(badReg, "t"), badReg, 0, nil, nil, nil); reason != AllFiltered {
		t.Errorf("provider missing default_model reason = %q", reason)
	}

	// no members -> no_members
	if _, reason := SelectMember(obj("members", []any{}), reg, 0, nil, nil, nil); reason != NoMembers {
		t.Errorf("empty members reason = %q", reason)
	}
	if _, reason := SelectMember(nil, reg, 0, nil, nil, nil); reason != NoMembers {
		t.Errorf("nil team reason = %q", reason)
	}
	if _, reason := SelectMember(obj("members", []any{"bad", 42, "model:nope"}), reg, 0, nil, nil, nil); reason != AllFiltered {
		t.Errorf("unresolverable members reason = %q", reason)
	}
}

type fakeLimits map[string]float64

func (f fakeLimits) PendingCooldownS(provider string) float64 { return f[provider] }

func TestCoolingAndCtxRange(t *testing.T) {
	reg := fixtureReg(t)
	alpha := GetTeam(reg, "alpha")
	now := 50.0

	// health cooldown on m-big and m-small skips both; provider shared (score 1) remains
	health := map[string]float64{"m-big": 100.0, "m-small": 100.0}
	sel, reason := SelectMember(alpha, reg, 0, health, nil, &now)
	if reason != "" || sel == nil || sel.Model != "shared" || sel.Provider != "prov2" {
		t.Fatalf("cooling select = %+v reason=%q", sel, reason)
	}
	// cooling only m-big leaves m-small (score 1, lexicographic smaller ref) over provider
	sel, reason = SelectMember(alpha, reg, 0, map[string]float64{"m-big": 100.0}, nil, &now)
	if reason != "" || sel == nil || sel.Model != "m-small" {
		t.Fatalf("cooling m-big only select = %+v reason=%q", sel, reason)
	}

	// expired deadline is not cooling
	expired := map[string]float64{"m-big": 40.0}
	sel, reason = SelectMember(alpha, reg, 0, expired, nil, &now)
	if reason != "" || sel == nil || sel.Model != "m-big" {
		t.Fatalf("expired select = %+v reason=%q", sel, reason)
	}

	// all cooling
	bigOnly := obj("members", []any{"model:m-big"})
	if _, reason := SelectMember(bigOnly, reg, 0, map[string]float64{"m-big": 100.0}, nil, &now); reason != AllCooling {
		t.Errorf("all cooling reason = %q, want all_cooling", reason)
	}

	// ctx filter failure is ALL_FILTERED, not ALL_COOLING
	if _, reason := SelectMember(bigOnly, reg, 50000, map[string]float64{"m-big": 100.0}, nil, &now); reason != AllFiltered {
		t.Errorf("filtered reason = %q, want all_filtered", reason)
	}

	// provider limits cooldown
	provTeam := obj("members", []any{"provider:prov2"})
	if _, reason := SelectMember(provTeam, reg, 0, nil, fakeLimits{"prov2": 30}, &now); reason != AllCooling {
		t.Errorf("limits cooling reason = %q, want all_cooling", reason)
	}
	if _, reason := SelectMember(provTeam, reg, 0, nil, fakeLimits{"prov2": 0}, &now); reason != "" {
		t.Errorf("limits zero cooldown should not filter: %q", reason)
	}

	// ctx_range parsing
	if lo, hi := CtxRangeOf(obj("ctx_range", []any{20000, 10000})); lo != 10000 || hi != 20000 {
		t.Errorf("reversed range = (%d,%d)", lo, hi)
	}
	if lo, hi := CtxRangeOf(obj("ctx_range", []any{1, 2, 3})); lo != 0 || hi != 0 {
		t.Errorf("bad len range = (%d,%d)", lo, hi)
	}
	if lo, hi := CtxRangeOf(obj("ctx_range", "x")); lo != 0 || hi != 0 {
		t.Errorf("bad type range = (%d,%d)", lo, hi)
	}

	// lower bound = hard
	rangeTeam := obj(
		"ctx_range", []any{10000, 0},
		"members", []any{"model:m-small", "model:m-big"},
	)
	sel, reason = SelectMember(rangeTeam, reg, 0, nil, nil, &now)
	if reason != "" || sel == nil || sel.Model != "m-big" {
		t.Fatalf("range lower select = %+v reason=%q", sel, reason)
	}

	// lower bound empties team -> fallback ignoring range (pick best score)
	rangeEmpty := obj(
		"ctx_range", []any{50000, 0},
		"members", []any{
			obj("ref", "model:m-small", "weight", 1),
			obj("ref", "model:m-big", "weight", 1, "ctx_pref", 50),
		},
	)
	sel, reason = SelectMember(rangeEmpty, reg, 0, nil, nil, &now)
	if reason != "" || sel == nil || sel.Model != "m-big" {
		t.Fatalf("range fallback select = %+v reason=%q", sel, reason)
	}

	// upper bound = soft: keeps in-range if any
	rangeHi := obj(
		"ctx_range", []any{0, 8000},
		"members", []any{
			obj("ref", "model:m-small", "weight", 1),
			obj("ref", "model:m-big", "weight", 1, "ctx_pref", 50),
		},
	)
	sel, reason = SelectMember(rangeHi, reg, 0, nil, nil, &now)
	if reason != "" || sel == nil || sel.Model != "m-small" {
		t.Fatalf("range upper select = %+v reason=%q", sel, reason)
	}

	// upper bound with no in-range members -> ignore upper bound
	rangeHiEmpty := obj(
		"ctx_range", []any{0, 2000},
		"members", []any{
			obj("ref", "model:m-small", "weight", 1),
			obj("ref", "model:m-big", "weight", 1, "ctx_pref", 50),
		},
	)
	sel, reason = SelectMember(rangeHiEmpty, reg, 0, nil, nil, &now)
	if reason != "" || sel == nil || sel.Model != "m-big" {
		t.Fatalf("range upper fallback select = %+v reason=%q", sel, reason)
	}
}

func TestSelectForKind(t *testing.T) {
	reg := fixtureReg(t)

	// non-vram kind delegates to SelectMember
	alpha := GetTeam(reg, "alpha")
	sel, reason := SelectForKind(alpha, reg, 0, nil, nil, nil, nil)
	if reason != "" || sel == nil || sel.Model != "m-big" {
		t.Fatalf("policy kind select = %+v reason=%q", sel, reason)
	}

	vramTeam := obj("kind", "vram-tier", "members", []any{"model:m-small"})
	var gotHint int
	selector := func(hint int) string {
		gotHint = hint
		return "m-big"
	}
	sel, reason = SelectForKind(vramTeam, reg, 1234, nil, nil, nil, selector)
	if reason != "" || sel == nil {
		t.Fatalf("vram select = %+v reason=%q", sel, reason)
	}
	if gotHint != 1234 {
		t.Errorf("selector hint = %d, want 1234", gotHint)
	}
	if sel.Ref != "model:m-big" || sel.Model != "m-big" || sel.Provider != "prov1" || sel.Score != 0 || sel.Ctx != 32768 {
		t.Fatalf("vram selected = %+v", sel)
	}

	// nil selector / empty tier / unknown tier model -> no_members
	if _, reason := SelectForKind(vramTeam, reg, 0, nil, nil, nil, nil); reason != NoMembers {
		t.Errorf("nil selector reason = %q", reason)
	}
	if _, reason := SelectForKind(vramTeam, reg, 0, nil, nil, nil, func(int) string { return "" }); reason != NoMembers {
		t.Errorf("empty tier reason = %q", reason)
	}
	if _, reason := SelectForKind(vramTeam, reg, 0, nil, nil, nil, func(int) string { return "nope" }); reason != NoMembers {
		t.Errorf("unknown tier reason = %q", reason)
	}
}

func TestValidateTeamCfg(t *testing.T) {
	retry := obj("max_chain", 3)
	limits := obj("requests_per_min", 60)
	raw := obj(
		"ctx_min", 0,
		"ctx_pref", 25,
		"ctx_range", []any{100, 0},
		"passthrough", true,
		"retry", retry,
		"limits", limits,
		"weight", 1.5,
		"notes", " hi ",
	)
	out, err := ValidateTeamCfg(raw)
	if err != nil {
		t.Fatalf("valid cfg rejected: %v", err)
	}
	if out["ctx_min"] != 0 || out["ctx_pref"] != 25 || out["passthrough"] != true || out["weight"] != 1.5 {
		t.Errorf("normalized = %#v", out)
	}
	rng, ok := out["ctx_range"].([]any)
	if !ok || len(rng) != 2 || rng[0] != 100 || rng[1] != 0 {
		t.Errorf("ctx_range = %#v", out["ctx_range"])
	}
	if out["notes"] != " hi " {
		t.Errorf("notes = %#v", out["notes"])
	}
	rt, ok := out["retry"].(*registry.OrderedObject)
	if !ok || rt.GetOrNil("max_chain") == nil {
		t.Errorf("retry = %#v", out["retry"])
	}
	// clone independence
	rt.Set("max_chain", 99)
	if v, _ := retry.Get("max_chain"); v != 3 {
		t.Errorf("retry clone mutated source: %v", v)
	}

	// numeric coercions
	out, err = ValidateTeamCfg(obj("ctx_min", 1.5, "weight", 2))
	if err != nil {
		t.Fatalf("coercion cfg: %v", err)
	}
	if out["ctx_min"] != 1 || out["weight"] != 2.0 {
		t.Errorf("coercion out = %#v", out)
	}
	// json.Number from decoded JSON
	out, err = ValidateTeamCfg(obj("ctx_pref", json.Number("30"), "ctx_range", []any{json.Number("10"), json.Number("20")}))
	if err != nil {
		t.Fatalf("json.Number cfg: %v", err)
	}
	if out["ctx_pref"] != 30 {
		t.Errorf("json ctx_pref = %#v", out["ctx_pref"])
	}
	// notes conversions
	noteCases := []struct {
		in   any
		want string
	}{
		{nil, "None"}, {true, "True"}, {false, "False"}, {7, "7"}, {1.5, "1.5"}, {2.0, "2.0"}, {json.Number("12"), "12"},
	}
	for _, tc := range noteCases {
		o, err := ValidateTeamCfg(obj("notes", tc.in))
		if err != nil {
			t.Fatalf("notes %v err: %v", tc.in, err)
		}
		if o["notes"] != tc.want {
			t.Errorf("notes %v = %q, want %q", tc.in, o["notes"], tc.want)
		}
	}

	// error paths
	errCases := []struct {
		name string
		in   any
		want string
	}{
		{"nil", nil, "cfg 须为对象"},
		{"string", "x", "cfg 须为对象"},
		{"empty", obj(), "cfg 无可写字段"},
		{"unknown", obj("mode", "x"), "字段 mode 不可编辑（白名单：ctx_min, ctx_pref, ctx_range, limits, notes, passthrough, retry, weight）"},
		{"ctx_min neg", obj("ctx_min", -1), "ctx_min 须为非负整数"},
		{"ctx_min str", obj("ctx_min", "3"), "ctx_min 须为非负整数"},
		{"ctx_min bool", obj("ctx_min", true), "ctx_min 须为非负整数"},
		{"ctx_min nan", obj("ctx_min", math.NaN()), "ctx_min 须为有限数值"},
		{"ctx_min inf", obj("ctx_min", math.Inf(1)), "ctx_min 须为有限数值"},
		{"ctx_pref neg", obj("ctx_pref", -2), "ctx_pref 须为非负整数"},
		{"range len", obj("ctx_range", []any{1}), "ctx_range 须为 [lo, hi] 两元素数组（hi=0 表示无上界）"},
		{"range str", obj("ctx_range", "x"), "ctx_range 须为 [lo, hi] 两元素数组（hi=0 表示无上界）"},
		{"range hi<lo", obj("ctx_range", []int{10, 5}), "ctx_range 上界须不小于下界（或为 0 表示无上界）"},
		{"range neg", obj("ctx_range", []any{-1, 0}), "ctx_range 元素须为非负整数"},
		{"range str elem", obj("ctx_range", []any{"a", 0}), "ctx_range 元素须为非负整数"},
		{"range nan", obj("ctx_range", []any{math.NaN(), 0}), "ctx_range 元素须为有限数值"},
		{"passthrough", obj("passthrough", "true"), "passthrough 须为布尔"},
		{"weight zero", obj("weight", 0), "weight 须为正数"},
		{"weight neg", obj("weight", -1), "weight 须为正数"},
		{"weight str", obj("weight", "2"), "weight 须为正数"},
		{"weight bool", obj("weight", true), "weight 须为正数"},
		{"weight nan", obj("weight", math.NaN()), "weight 须为有限数值"},
		{"weight inf", obj("weight", math.Inf(1)), "weight 须为有限数值"},
		{"retry type", obj("retry", "x"), "retry 须为对象"},
		{"limits type", obj("limits", []any{}), "limits 须为对象"},
	}
	for _, tc := range errCases {
		_, err := ValidateTeamCfg(tc.in)
		if err == nil {
			t.Errorf("%s: expected error %q, got nil", tc.name, tc.want)
			continue
		}
		var ve *registry.ValueError
		if !errors.As(err, &ve) {
			t.Errorf("%s: err type %T, want *registry.ValueError", tc.name, err)
		}
		if err.Error() != tc.want {
			t.Errorf("%s: err = %q, want %q", tc.name, err.Error(), tc.want)
		}
	}

	// map input is also accepted
	mout, err := ValidateTeamCfg(map[string]any{"weight": 3, "ctx_min": 5})
	if err != nil || mout["weight"] != 3.0 || mout["ctx_min"] != 5 {
		t.Fatalf("map cfg = %#v err=%v", mout, err)
	}
}

func TestHealthHelpers(t *testing.T) {
	health := map[string]float64{"a": 105.0, "b": 40.0, "c": 110.25}
	view := CoolingView(health, 50.0)
	if len(view) != 2 {
		t.Fatalf("cooling view = %#v", view)
	}
	if view["a"] != 55.0 {
		t.Errorf("a remaining = %v, want 55", view["a"])
	}
	// 60.25 rounded to 1 decimal, round-half-to-even -> 60.2
	if view["c"] != 60.2 {
		t.Errorf("c remaining = %v, want 60.2", view["c"])
	}
	if _, ok := view["b"]; ok {
		t.Errorf("expired model in cooling view")
	}

	RecordProbe(health, "m", false, 10.0)
	if health["m"] != 310.0 {
		t.Errorf("failed probe deadline = %v, want 310", health["m"])
	}
	RecordProbe(health, "m", true, 20.0)
	if _, ok := health["m"]; ok {
		t.Errorf("successful probe must clear cooldown")
	}
	RecordProbe(health, "absent", true, 20.0)
	if _, ok := health["absent"]; ok {
		t.Errorf("clear absent must not add entry")
	}
}
