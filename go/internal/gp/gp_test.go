package gp

import (
	"context"
	"math"
	"net/http"
	"net/http/httptest"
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

func cfg(kv ...any) *registry.OrderedObject { return obj(kv...) }

func TestNormalizeNameAndCanonicalOf(t *testing.T) {
	cases := []struct{ in, want string }{
		{"vendor/model", "model"},
		{"Vendor/Model_Name-Preview-IT", "model-name"},
		{"Foo-FLASH-BETA", "foo"},
		{"x-flash", "x"},
		{"x-flash-lite", "x"},
		{"x-2.5-pro-alpha", "x-2.5-pro"},
		{"x-2.5-pro-beta", "x-2.5-pro"},
		{"m-pro", "m-pro"},
		{"m-pro-flash", "m-pro"},
		{"omni_model", "omni-model"},
		{"  spaced-name  ", "spaced-name"},
		{"", ""},
		{"a/b/c-latest", "c"},
		{"flash", "flash"},
		{"q-flash-flash", "q"},
	}
	for _, tc := range cases {
		if got := NormalizeName(tc.in); got != tc.want {
			t.Errorf("NormalizeName(%q) = %q, want %q", tc.in, got, tc.want)
		}
	}

	// canonical_model_id non-empty string wins (trimmed)
	if got := CanonicalOf("ignored/name", cfg("canonical_model_id", "  my/canon  ")); got != "my/canon" {
		t.Errorf("canonical override = %q", got)
	}
	// empty / whitespace / non-string -> normalize
	for _, bad := range []any{"", "   ", nil, 42} {
		if got := CanonicalOf("vendor/name-flash", cfg("canonical_model_id", bad)); got != "name" {
			t.Errorf("bad canonical %v -> %q", bad, got)
		}
	}
	if got := CanonicalOf("vendor/name-flash", nil); got != "name" {
		t.Errorf("nil cfg -> %q", got)
	}
}

func proposeFixture(t *testing.T) *registry.Registry {
	t.Helper()
	p1 := obj(
		"id", "p1",
		"models", obj(
			"vendor/shared-flash", cfg("canonical_model_id", "shared", "ctx", 4096),
			"shared-lite", cfg("canonical_model_id", "shared"),
			"x-flash", cfg("ctx", 8192),
			"x-flash-lite", cfg(),
			"m-pro-alpha", cfg(),
			"m-pro-beta", cfg(),
			"alpha-flash", cfg(),
			"gemini-preview-it", cfg(),
			"manualgrp-flash", cfg(),
			"userpolicy-flash", cfg(),
		),
	)
	p2 := obj(
		"id", "p2",
		"models", obj(
			"alpha-lite", cfg(),
			"vendor/shared-flash", cfg("canonical_model_id", "shared"),
		),
	)
	p3 := obj(
		"id", "p3",
		"models", obj(
			"beta_2_MODEL", cfg(),
		),
	)
	pempty := obj("id", "pempty")
	providers := obj("p1", p1, "p2", p2, "p3", p3, "pempty", pempty)
	teamsObj := obj(
		"manualgrp", obj("kind", "gp", "manual", true, "members", []any{obj("ref", "model:old")}),
		"userpolicy", obj("kind", "policy", "members", []any{obj("ref", "model:keep")}),
		"nosek", obj("members", []any{}),
		"weird", "not-an-object",
		"shared", obj(
			"kind", "gp",
			"passthrough", false,
			"members", []any{obj("ref", "model:stale")},
		),
		"x", obj(
			"kind", "gp",
			"passthrough", false,
			"members", []any{obj("ref", "model:x-flash"), obj("ref", "model:x-flash-lite")},
		),
	)
	data := obj("version", 2, "providers", providers, "teams", teamsObj)
	reg, err := registry.New(filepath.Join(t.TempDir(), "registry.json"), data)
	if err != nil {
		t.Fatalf("registry.New: %v", err)
	}
	return reg
}

func TestPropose(t *testing.T) {
	reg := proposeFixture(t)
	groups := Propose(reg)
	want := map[string][]string{
		"shared":       {"shared-lite", "vendor/shared-flash"},
		"x":            {"x-flash", "x-flash-lite"},
		"m-pro":        {"m-pro-alpha", "m-pro-beta"},
		"alpha":        {"alpha-flash", "alpha-lite"},
		"gemini":       {"gemini-preview-it"},
		"beta-2-model": {"beta_2_MODEL"},
		"manualgrp":    {"manualgrp-flash"},
		"userpolicy":   {"userpolicy-flash"},
	}
	if len(groups) != len(want) {
		t.Fatalf("groups = %v, want keys %v", groups, want)
	}
	for k, names := range want {
		got := groups[k]
		if len(got) != len(names) {
			t.Errorf("group %s = %v, want %v", k, got, names)
			continue
		}
		for i := range names {
			if got[i] != names[i] {
				t.Errorf("group %s = %v, want %v", k, got, names)
			}
		}
	}
	ordered := ProposeOrdered(reg)
	wantKeys := []string{"alpha", "beta-2-model", "gemini", "m-pro", "manualgrp", "shared", "userpolicy", "x"}
	if keys := ordered.Keys(); len(keys) != len(wantKeys) {
		t.Fatalf("ordered keys = %v", keys)
	} else {
		for i, k := range wantKeys {
			if keys[i] != k {
				t.Errorf("ordered key[%d] = %q, want %q", i, keys[i], k)
			}
		}
	}
	// dedup across providers: same model name under p1 & p2 appears once
	if got := groups["shared"]; len(got) != 2 || got[0] != "shared-lite" || got[1] != "vendor/shared-flash" {
		t.Errorf("shared group = %v", got)
	}

	// empty / nil registry -> empty map
	if g := Propose(nil); len(g) != 0 {
		t.Errorf("nil propose = %v", g)
	}
	// plain OrderedObject containing providers works too
	raw := obj("providers", obj("p", obj("models", obj("a-flash", cfg(), "a-lite", cfg()))))
	rawGroups := Propose(raw)
	if len(rawGroups["a"]) != 2 || rawGroups["a"][0] != "a-flash" || rawGroups["a"][1] != "a-lite" {
		t.Errorf("raw propose = %v", rawGroups)
	}
}

func teamMemberRefs(t *testing.T, reg *registry.Registry, id string) []string {
	t.Helper()
	teamsObj, ok := reg.Data.GetObj("teams")
	if !ok {
		t.Fatalf("teams container missing")
	}
	v, ok := teamsObj.Get(id)
	if !ok {
		t.Fatalf("team %s missing", id)
	}
	team, ok := v.(*registry.OrderedObject)
	if !ok {
		t.Fatalf("team %s is not object: %T", id, v)
	}
	return memberRefs(team)
}

func TestProtectionAndApplyIdempotent(t *testing.T) {
	reg := proposeFixture(t)

	// IsProtected semantics
	for id, want := range map[string]bool{
		"manualgrp":  true,
		"userpolicy": true,
		"nosek":      true, // missing kind != "gp" -> protected
		"weird":      false,
		"shared":     false,
		"missing":    false,
	} {
		if got := IsProtected(reg, id); got != want {
			t.Errorf("IsProtected(%s) = %v, want %v", id, got, want)
		}
	}

	applied := ApplyTeams(reg, nil)
	wantApplied := []string{"alpha", "beta-2-model", "gemini", "m-pro", "shared"}
	// "manualgrp" group names are ["manualgrp-flash","manualgrp-model"], from p1/p3.
	if len(applied) != len(wantApplied) {
		t.Fatalf("applied = %v, want %v", applied, wantApplied)
	}
	for i := range wantApplied {
		if applied[i] != wantApplied[i] {
			t.Errorf("applied[%d] = %q, want %q", i, applied[i], wantApplied[i])
		}
	}

	// written teams have exact structure
	teamsObj, _ := reg.Data.GetObj("teams")
	sharedV, _ := teamsObj.Get("shared")
	shared := sharedV.(*registry.OrderedObject)
	if kind, _ := shared.GetString("kind"); kind != "gp" {
		t.Errorf("shared kind = %q", kind)
	}
	if pt, _ := shared.GetBool("passthrough"); pt {
		t.Errorf("shared passthrough = true")
	}
	if refs := teamMemberRefs(t, reg, "shared"); len(refs) != 2 || refs[0] != "model:shared-lite" || refs[1] != "model:vendor/shared-flash" {
		t.Errorf("shared refs = %v", refs)
	}
	if refs := teamMemberRefs(t, reg, "x"); len(refs) != 2 || refs[0] != "model:x-flash" || refs[1] != "model:x-flash-lite" {
		t.Errorf("x refs = %v", refs)
	}

	// protected teams untouched
	if refs := teamMemberRefs(t, reg, "manualgrp"); len(refs) != 1 || refs[0] != "model:old" {
		t.Errorf("manualgrp overwritten: %v", refs)
	}
	if refs := teamMemberRefs(t, reg, "userpolicy"); len(refs) != 1 || refs[0] != "model:keep" {
		t.Errorf("userpolicy overwritten: %v", refs)
	}
	if v, _ := teamsObj.Get("userpolicy"); v.(*registry.OrderedObject).GetOrNil("kind") != "policy" {
		t.Errorf("userpolicy kind changed")
	}

	// idempotent second apply
	if again := ApplyTeams(reg, nil); len(again) != 0 {
		t.Errorf("second apply = %v, want empty", again)
	}

	// explicit proposed map: names sorted? uses provided order verbatim in team
	prov := map[string][]string{"custom": {"m1", "m2"}}
	if got := ApplyTeams(reg, prov); len(got) != 1 || got[0] != "custom" {
		t.Fatalf("explicit apply = %v", got)
	}
	if refs := teamMemberRefs(t, reg, "custom"); len(refs) != 2 || refs[0] != "model:m1" || refs[1] != "model:m2" {
		t.Errorf("custom refs = %v", refs)
	}
	if again := ApplyTeams(reg, prov); len(again) != 0 {
		t.Errorf("explicit reapply = %v", again)
	}

	// MarkManual: existing -> true; missing -> false without creating group
	if !MarkManual(reg, "custom") {
		t.Error("MarkManual(custom) = false")
	}
	if v, _ := teamsObj.Get("custom"); !IsProtected(reg, "custom") || v.(*registry.OrderedObject).GetOrNil("manual") != true {
		t.Error("custom not marked manual/protected")
	}
	if MarkManual(reg, "nonexistent") {
		t.Error("MarkManual(missing) = true")
	}
	if _, ok := teamsObj.Get("nonexistent"); ok {
		t.Error("MarkManual created a team")
	}
	if v, _ := teamsObj.Get("weird"); func() bool {
		_, ok := v.(*registry.OrderedObject)
		return ok
	}() {
		// untouched non-object entry remains a string
		if v != "not-an-object" {
			t.Errorf("weird changed: %v", v)
		}
	}
}

func TestRefresh(t *testing.T) {
	reg := proposeFixture(t)

	// first refresh: new groups added, stale gp group updated, protected skipped
	res := Refresh(reg)
	wantAdded := []string{"alpha", "beta-2-model", "gemini", "m-pro"}
	wantSkipped := []string{"manualgrp", "userpolicy"}
	if len(res.Added) != len(wantAdded) {
		t.Fatalf("refresh added = %v, want %v", res.Added, wantAdded)
	}
	for i := range wantAdded {
		if res.Added[i] != wantAdded[i] {
			t.Errorf("added[%d] = %q, want %q", i, res.Added[i], wantAdded[i])
		}
	}
	if len(res.Updated) != 1 || res.Updated[0] != "shared" {
		t.Errorf("refresh updated = %v, want [shared]", res.Updated)
	}
	if len(res.SkippedManual) != len(wantSkipped) {
		t.Fatalf("skipped = %v, want %v", res.SkippedManual, wantSkipped)
	}
	for i := range wantSkipped {
		if res.SkippedManual[i] != wantSkipped[i] {
			t.Errorf("skipped[%d] = %q, want %q", i, res.SkippedManual[i], wantSkipped[i])
		}
	}

	// unchanged gp groups silently skipped on second refresh
	res2 := Refresh(reg)
	if len(res2.Added) != 0 || len(res2.Updated) != 0 {
		t.Errorf("second refresh = %+v, want no changes", res2)
	}
	if len(res2.SkippedManual) != 2 {
		t.Errorf("second refresh skipped = %v", res2.SkippedManual)
	}

	// mutate shared team members -> updated
	teamsObj, _ := reg.Data.GetObj("teams")
	sharedV, _ := teamsObj.Get("shared")
	shared := sharedV.(*registry.OrderedObject)
	shared.Set("members", []any{obj("ref", "model:stale")})
	res3 := Refresh(reg)
	if len(res3.Updated) != 1 || res3.Updated[0] != "shared" || len(res3.Added) != 0 {
		t.Errorf("refresh update = %+v", res3)
	}
	if refs := teamMemberRefs(t, reg, "shared"); len(refs) != 2 || refs[0] != "model:shared-lite" {
		t.Errorf("shared not restored: %v", refs)
	}

	// non-object existing entry is overwritten and reported added
	teamsObj.Set("x", "junk")
	res4 := Refresh(reg)
	// x already had correct members previously, but now non-object so replaced + added
	foundX := false
	for _, id := range res4.Added {
		if id == "x" {
			foundX = true
		}
	}
	if !foundX {
		t.Errorf("non-object existing should be added: %+v", res4)
	}
	if refs := teamMemberRefs(t, reg, "x"); len(refs) != 2 || refs[0] != "model:x-flash" {
		t.Errorf("x not overwritten: %v", refs)
	}
}

func scopeFixture(t *testing.T) *registry.Registry {
	t.Helper()
	models := obj(
		"m-small", cfg("ctx", 4096),
		"m-big", cfg("ctx", 32768),
		"v-model", cfg("mmproj", "vision.gguf"),
		"kindmodel", cfg("kind", "vision"),
	)
	provider := obj("id", "p1", "models", models)
	teamsObj := obj(
		"gpteam", obj("kind", "gp", "members", []any{
			obj("ref", "model:m-small", "weight", 2),
			obj("ref", "model:m-big", "weight", 1),
		}),
		"gpempty", obj("kind", "gp", "members", []any{"model:missing"}),
		"gpnomem", obj("kind", "gp", "members", []any{}),
		"gpvision", obj("kind", "gp", "passthrough", true, "members", []any{"model:v-model"}),
		"gpkindvision", obj("kind", "gp", "members", []any{"model:kindmodel"}),
		"gpplain", obj("kind", "gp", "passthrough", false, "members", []any{"model:m-small"}),
		"policyteam", obj("kind", "policy", "passthrough", true, "members", []any{"model:m-small"}),
		"badteam", "not-object",
	)
	data := obj("version", 2, "providers", obj("p1", provider), "teams", teamsObj)
	reg, err := registry.New(filepath.Join(t.TempDir(), "registry.json"), data)
	if err != nil {
		t.Fatalf("registry.New: %v", err)
	}
	return reg
}

func TestTranslateAndCanonicalNames(t *testing.T) {
	reg := scopeFixture(t)

	// nil -> pass-through
	if m, e := Translate(reg, nil, 0, nil); m != "" || e != "" {
		t.Errorf("nil model -> (%q,%q)", m, e)
	}
	// GP/<canonical> resolves member (m-small weight 2 beats m-big weight 1)
	if m, e := Translate(reg, "GP/gpteam", 0, nil); m != "m-small" || e != "" {
		t.Errorf("GP/gpteam -> (%q,%q)", m, e)
	}
	// surrounding whitespace trimmed
	if m, e := Translate(reg, "  GP/gpteam  ", 0, nil); m != "m-small" || e != "" {
		t.Errorf("whitespace GP/gpteam -> (%q,%q)", m, e)
	}
	// bare gp team id also selects
	if m, e := Translate(reg, "gpteam", 0, nil); m != "m-small" || e != "" {
		t.Errorf("bare gpteam -> (%q,%q)", m, e)
	}
	// bare non-gp name / unknown passes through
	for _, name := range []any{"policyteam", "unknown-model", ""} {
		if m, e := Translate(reg, name, 0, nil); m != "" || e != "" {
			t.Errorf("bare %v -> (%q,%q), want pass-through", name, m, e)
		}
	}
	// GP/<non-gp team> -> not found
	if _, e := Translate(reg, "GP/policyteam", 0, nil); e != "GP 模型不存在: GP/policyteam" {
		t.Errorf("GP/policyteam err = %q", e)
	}
	if _, e := Translate(reg, "GP/missing", 0, nil); e != "GP 模型不存在: GP/missing" {
		t.Errorf("GP/missing err = %q", e)
	}
	if _, e := Translate(reg, "GP/", 0, nil); e != "GP 模型不存在: GP/" {
		t.Errorf("GP/ err = %q", e)
	}
	if _, e := Translate(reg, "GP/  ", 0, nil); e != "GP 模型不存在: GP/  " {
		// canon empty branch echoes the original (untrimmed) model string
		t.Errorf("GP/ spaces err = %q", e)
	}

	// ctx_hint filters m-small -> m-big
	if m, e := Translate(reg, "gpteam", 5000, nil); m != "m-big" || e != "" {
		t.Errorf("ctx_hint select -> (%q,%q)", m, e)
	}
	// health cooldown on m-small -> m-big (deadline far in future)
	if m, e := Translate(reg, "gpteam", 0, map[string]float64{"m-small": math.MaxFloat64}); m != "m-big" || e != "" {
		t.Errorf("health select -> (%q,%q)", m, e)
	}
	// both cooling -> error with reason
	if _, e := Translate(reg, "gpteam", 0, map[string]float64{"m-small": math.MaxFloat64, "m-big": math.MaxFloat64}); e != "GP 模型 gpteam 无可用成员（all_cooling）" {
		t.Errorf("all cooling err = %q", e)
	}
	// no resolved member -> error with reason
	if _, e := Translate(reg, "GP/gpempty", 0, nil); e != "GP 模型 gpempty 无可用成员（all_filtered）" {
		t.Errorf("gpempty err = %q", e)
	}
	if _, e := Translate(reg, "GP/gpnomem", 0, nil); e != "GP 模型 gpnomem 无可用成员（no_members）" {
		t.Errorf("gpnomem err = %q", e)
	}

	names := CanonicalNames(reg)
	want := []string{"gpempty", "gpkindvision", "gpplain", "gpteam", "gpvision", "gpnomem"}
	// sorted ascending: gpempty, gpkindvision, gpnomem, gpplain, gpteam, gpvision
	want = []string{"gpempty", "gpkindvision", "gpnomem", "gpplain", "gpteam", "gpvision"}
	if len(names) != len(want) {
		t.Fatalf("canonical names = %v, want %v", names, want)
	}
	for i := range want {
		if names[i] != want[i] {
			t.Errorf("canonical[%d] = %q, want %q", i, names[i], want[i])
		}
	}
}

func TestMemberNamesAndModelCards(t *testing.T) {
	team := obj("members", []any{
		"model:a",
		obj("ref", "provider:p2"),
		obj("ref", "model:a"), // duplicate
		obj("ref", ""),        // empty skipped
		42,                    // non-string skipped
		obj("ref", "model:x:y"),
	})
	names := MemberNames(team)
	want := []string{"a", "p2", "x:y"}
	if len(names) != len(want) {
		t.Fatalf("MemberNames = %v, want %v", names, want)
	}
	for i := range want {
		if names[i] != want[i] {
			t.Errorf("names[%d] = %q, want %q", i, names[i], want[i])
		}
	}

	reg := scopeFixture(t)
	models := map[string]any{
		"m-small":   obj("ctx", 4096),
		"m-big":     obj("ctx", 32768),
		"v-model":   obj("mmproj", "vision.gguf"),
		"kindmodel": obj("kind", "vision"),
	}
	cards := ModelCards(reg, models, DefaultModelOwner)
	// sorted gp canonical ids: gpempty, gpkindvision, gpnomem, gpplain, gpteam, gpvision
	wantIDs := []string{
		"GP/gpempty", "GP/gpkindvision", "GP/gpnomem", "GP/gpplain", "GP/gpteam", "GP/gpvision",
	}
	if len(cards) != len(wantIDs) {
		t.Fatalf("cards = %d, want %d", len(cards), len(wantIDs))
	}
	for i, id := range wantIDs {
		if got, _ := cards[i].GetString("id"); got != id {
			t.Errorf("card[%d] id = %q, want %q", i, got, id)
		}
	}
	byID := map[string]*registry.OrderedObject{}
	for _, c := range cards {
		id, _ := c.GetString("id")
		byID[id] = c
	}
	checkCommon := func(card *registry.OrderedObject, wantCtx int, wantVision bool, wantMembers int) {
		t.Helper()
		if s, _ := card.GetString("object"); s != "model" {
			t.Errorf("object = %q", s)
		}
		if c, _ := card.GetInt("created"); c != 0 {
			t.Errorf("created = %d", c)
		}
		if o, _ := card.GetString("owned_by"); o != DefaultModelOwner {
			t.Errorf("owned_by = %q", o)
		}
		if c, _ := card.GetInt("context_length"); c != wantCtx {
			t.Errorf("context_length = %d, want %d", c, wantCtx)
		}
		caps, _ := card.Get("capabilities")
		cs, ok := caps.([]string)
		if !ok {
			t.Fatalf("capabilities type %T", caps)
		}
		wantCaps := []string{"completion", "chat"}
		if wantVision {
			wantCaps = append(wantCaps, "vision")
		}
		if len(cs) != len(wantCaps) {
			t.Errorf("capabilities = %v, want %v", cs, wantCaps)
		}
		metaV, _ := card.Get("meta")
		meta, ok := metaV.(*registry.OrderedObject)
		if !ok {
			t.Fatalf("meta type %T", metaV)
		}
		if k, _ := meta.GetString("kind"); k != "gp" {
			t.Errorf("meta.kind = %q", k)
		}
		if m, _ := meta.GetInt("members"); m != wantMembers {
			t.Errorf("meta.members = %d, want %d", m, wantMembers)
		}
	}
	checkCommon(byID["GP/gpteam"], 32768, false, 2)
	checkCommon(byID["GP/gpvision"], 32768, true, 1)
	checkCommon(byID["GP/gpkindvision"], 32768, true, 1)
	checkCommon(byID["GP/gpplain"], 4096, false, 1)
	checkCommon(byID["GP/gpnomem"], 32768, false, 0)
	checkCommon(byID["GP/gpempty"], 32768, false, 1)

	// custom owned_by propagates; nil models still yields cards with fallback ctx
	custom := ModelCards(reg, nil, "someone")
	if len(custom) != len(wantIDs) {
		t.Fatalf("custom cards len = %d", len(custom))
	}
	if o, _ := custom[0].GetString("owned_by"); o != "someone" {
		t.Errorf("custom owned_by = %q", o)
	}
	if c, _ := custom[0].GetInt("context_length"); c != 32768 {
		t.Errorf("nil models context_length = %d", c)
	}

	// passthrough teams: only gp + truthy passthrough, ascending
	pts := PassthroughTeams(reg)
	if len(pts) != 1 || pts[0].ID != "gpvision" {
		t.Fatalf("passthrough teams = %+v", pts)
	}
	alias := PassthroughAliasCards(reg, models, DefaultModelOwner)
	if len(alias) != 1 {
		t.Fatalf("alias cards len = %d", len(alias))
	}
	if id, _ := alias[0].GetString("id"); id != "GP/gpvision" {
		t.Errorf("alias id = %q", id)
	}
	// default passthrough false: registry without passthrough -> empty alias list
	plainReg, err := registry.New(filepath.Join(t.TempDir(), "plain.json"), obj(
		"version", 2,
		"providers", obj("p", obj("id", "p", "models", obj("m", cfg("ctx", 100)))),
		"teams", obj("g", obj("kind", "gp", "members", []any{"model:m"})),
	))
	if err != nil {
		t.Fatal(err)
	}
	if got := PassthroughAliasCards(plainReg, models, DefaultModelOwner); len(got) != 0 {
		t.Errorf("default passthrough alias cards = %v, want empty", got)
	}
}

func TestScopePathAndMiddleware(t *testing.T) {
	cases := []struct {
		path     string
		rewrite  string
		scoped   bool
		redirect bool
	}{
		{"/GP", "/GP", false, true},
		{"/GP/v1/models", "/v1/models", true, false},
		{"/GP/", "/", true, false},
		{"/v1/models", "/v1/models", false, false},
		{"/GPX/v1", "/GPX/v1", false, false},
		{"/gp/v1", "/gp/v1", false, false},
	}
	for _, tc := range cases {
		rw, scoped, redirect := ScopePath(tc.path)
		if rw != tc.rewrite || scoped != tc.scoped || redirect != tc.redirect {
			t.Errorf("ScopePath(%q) = (%q,%v,%v), want (%q,%v,%v)", tc.path, rw, scoped, redirect, tc.rewrite, tc.scoped, tc.redirect)
		}
	}

	next := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		scoped := "false"
		if IsGP(r.Context()) {
			scoped = "true"
		}
		_, _ = w.Write([]byte(scoped + " " + r.URL.Path))
	})
	app := Install(next)
	if again := Install(app); again != app {
		t.Errorf("Install not idempotent")
	}

	// scoped request: context flag true, path rewritten before handler
	rec := httptest.NewRecorder()
	req := httptest.NewRequest(http.MethodGet, "/GP/v1/models", nil)
	app.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK || rec.Body.String() != "true /v1/models" {
		t.Errorf("scoped response = %d %q", rec.Code, rec.Body.String())
	}
	if req.URL.Path != "/GP/v1/models" {
		t.Errorf("original request mutated: %s", req.URL.Path)
	}

	// unscoped request passes through untouched
	rec = httptest.NewRecorder()
	app.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/v1/models", nil))
	if rec.Code != http.StatusOK || rec.Body.String() != "false /v1/models" {
		t.Errorf("unscoped response = %d %q", rec.Code, rec.Body.String())
	}

	// bare /GP -> 307 redirect to /GP/v1/models with empty body
	rec = httptest.NewRecorder()
	app.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/GP", nil))
	if rec.Code != http.StatusTemporaryRedirect {
		t.Errorf("redirect status = %d, want 307", rec.Code)
	}
	if loc := rec.Header().Get("Location"); loc != "/GP/v1/models" {
		t.Errorf("Location = %q", loc)
	}
	if cl := rec.Header().Get("Content-Length"); cl != "0" {
		t.Errorf("Content-Length = %q, want 0", cl)
	}
	if rec.Body.Len() != 0 {
		t.Errorf("redirect body len = %d, want 0", rec.Body.Len())
	}

	// non-/GP/ prefix passes through with false scope
	rec = httptest.NewRecorder()
	app.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/GPX/x", nil))
	if rec.Body.String() != "false /GPX/x" {
		t.Errorf("GPX response = %q", rec.Body.String())
	}

	// context helpers
	if IsGP(context.Background()) {
		t.Error("background context must not be GP scoped")
	}
	if !IsGP(WithGP(context.Background())) {
		t.Error("WithGP context must be GP scoped")
	}
	if IsGP(nil) {
		t.Error("nil context must not be GP scoped")
	}
	// nil handler safety
	if Install(nil) != nil {
		t.Error("Install(nil) should be nil")
	}
}
