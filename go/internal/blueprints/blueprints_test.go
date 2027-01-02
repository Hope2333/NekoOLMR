package blueprints

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"neko-olmr/go/internal/bluegraph"
	"neko-olmr/go/internal/registry"
)

func loadReg(t *testing.T, raw string) *registry.Registry {
	t.Helper()
	path := filepath.Join(t.TempDir(), "registry.json")
	if err := os.WriteFile(path, []byte(raw), 0o644); err != nil {
		t.Fatalf("write registry: %v", err)
	}
	reg, err := registry.Load(path)
	if err != nil {
		t.Fatalf("load registry: %v", err)
	}
	return reg
}

func bodyFromJSON(t *testing.T, s string) *registry.OrderedObject {
	t.Helper()
	o, err := registry.DecodeOrderedBytes([]byte(s))
	if err != nil {
		t.Fatalf("decode %s: %v", s, err)
	}
	return o
}

func TestPresetOf(t *testing.T) {
	cases := []struct {
		json string
		want string
	}{
		{`{}`, ""},
		{`{"max":-1}`, "instant"},
		{`{"max":0}`, "off"},
		{`{"max":3}`, "backoff"},
		{`{"max":-1,"hedge":{"n":2,"delay_ms":300}}`, "hedged"},
		{`{"max":-1,"hedge":{"n":4,"delay_ms":320,"adaptive":true}}`, "accelerate"},
	}
	for _, c := range cases {
		raw, err := registry.DecodeOrderedBytes([]byte(c.json))
		if err != nil {
			t.Fatal(err)
		}
		if got := PresetOf(raw); got != c.want {
			t.Errorf("PresetOf(%s)=%q want %q", c.json, got, c.want)
		}
	}
	if got := PresetOf(nil); got != "" {
		t.Errorf("PresetOf(nil)=%q", got)
	}
}

func TestPresetsAndBuiltins(t *testing.T) {
	ps := Presets()
	if len(ps) != 5 {
		t.Fatalf("presets len=%d want 5", len(ps))
	}
	want := []string{"instant", "hedged", "accelerate", "backoff", "off"}
	for i, p := range ps {
		if p.Key != want[i] {
			t.Errorf("preset[%d]=%s want %s", i, p.Key, want[i])
		}
	}
	ids := BuiltinIDs()
	wantIDs := []string{"instant", "accelerate", "hedged", "backoff", "cost-saver", "strict"}
	if strings.Join(ids, ",") != strings.Join(wantIDs, ",") {
		t.Fatalf("builtin ids=%v want %v", ids, wantIDs)
	}
	for _, id := range ids {
		spec := BuiltinSpec(id)
		if spec == nil {
			t.Fatalf("BuiltinSpec(%s) nil", id)
		}
		if _, ok := spec.GetString("label"); !ok {
			t.Errorf("%s missing label", id)
		}
	}
	if BuiltinSpec("nope") != nil {
		t.Error("unknown builtin should be nil")
	}
	owners := PresetOwner()
	if len(owners) != 2 || owners["instant"] != "instant" || owners["backoff"] != "backoff" {
		t.Errorf("PresetOwner=%v want instant+backoff only", owners)
	}
}

func TestSlug(t *testing.T) {
	cases := map[string]string{
		"My BP!!":               "my-bp",
		"  hello   world  ":     "hello-world",
		"!!!":                   "blueprint",
		"":                      "blueprint",
		"a-b-c":                 "a-b-c",
		strings.Repeat("x", 60): strings.Repeat("x", 48),
	}
	for in, want := range cases {
		if got := Slug(in); got != want {
			t.Errorf("Slug(%q)=%q want %q", in, got, want)
		}
	}
}

func TestValidateSpec(t *testing.T) {
	if _, err := ValidateSpec(nil); err != "spec 必须是对象" {
		t.Errorf("nil spec err=%q", err)
	}
	if _, err := ValidateSpec("x"); err != "spec 必须是对象" {
		t.Errorf("str spec err=%q", err)
	}
	spec, err := ValidateSpec(bodyFromJSON(t, `{}`))
	if err != "" {
		t.Fatalf("empty spec err=%q", err)
	}
	if r, _ := spec.GetObj("retry"); r == nil || r.Len() != 0 {
		t.Errorf("empty spec retry=%v", r)
	}
	if l, _ := spec.GetObj("limits"); l == nil || l.Len() != 0 {
		t.Errorf("empty spec limits=%v", l)
	}
	if _, has := spec.Get("notify"); has {
		t.Error("empty spec should not include notify")
	}
	if _, err := ValidateSpec(bodyFromJSON(t, `{"retry":{"max":-2}}`)); err != "retry: retry.max 必须 >= -1（-1 表示不限）" {
		t.Errorf("bad retry.max err=%q", err)
	}
	if _, err := ValidateSpec(bodyFromJSON(t, `{"retry":{"hedge":{"n":1}}}`)); !strings.Contains(err, "retry.hedge.n 必须在 2..4") {
		t.Errorf("bad hedge.n err=%q", err)
	}
	if _, err := ValidateSpec(bodyFromJSON(t, `{"retry":{"on":{"nope":[{"kind":"retry"}]}}}`)); !strings.Contains(err, "未知错误类") {
		t.Errorf("bad on class err=%q", err)
	}
	if _, err := ValidateSpec(bodyFromJSON(t, `{"retry":{"on":{"server":[{"kind":"bogus"}]}}}`)); !strings.Contains(err, "未知动作") {
		t.Errorf("bad action err=%q", err)
	}
	if _, err := ValidateSpec(bodyFromJSON(t, `{"limits":{"rpm":-1}}`)); err != "limits: limits.rpm 必须 >= 0" {
		t.Errorf("bad limits err=%q", err)
	}
	if _, err := ValidateSpec(bodyFromJSON(t, `{"limits":"x"}`)); err != "limits: limits 必须是对象" {
		t.Errorf("limits non-obj err=%q", err)
	}
	if _, err := ValidateSpec(bodyFromJSON(t, `{"ctx_range":[1]}`)); err != "ctx_range 须为 [lo, hi]" {
		t.Errorf("ctx_range len err=%q", err)
	}
	if _, err := ValidateSpec(bodyFromJSON(t, `{"ctx_range":[5,1]}`)); err != "ctx_range 须非负且 hi >= lo（或 hi=0）" {
		t.Errorf("ctx_range order err=%q", err)
	}
	if _, err := ValidateSpec(bodyFromJSON(t, `{"ctx_range":["a",2]}`)); err != "ctx_range 元素必须是整数" {
		t.Errorf("ctx_range type err=%q", err)
	}
	spec, err = ValidateSpec(bodyFromJSON(t, `{"ctx_range":[0,32768],"notify":{"events":["error",""],"webhook":" http://e "}}`))
	if err != "" {
		t.Fatalf("valid spec err=%q", err)
	}
	if rng, _ := spec.GetSlice("ctx_range"); len(rng) != 2 {
		t.Errorf("ctx_range=%v", rng)
	}
	raw := registry.NewOrderedObject()
	raw.Set("graph", bluegraph.PresetGraph("instant"))
	spec, err = ValidateSpec(raw)
	if err != "" {
		t.Fatalf("graph spec err=%q", err)
	}
	if r, _ := spec.GetObj("retry"); r == nil || r.Len() == 0 {
		t.Errorf("graph compiled retry empty: %v", r)
	}
}

func TestSaveDeleteAndViews(t *testing.T) {
	reg := loadReg(t, `{"version":1,"default":"m1","providers":{"prov":{"backend":"online","models":{"m1":{},"m2":{}}}},"models":{}}`)

	res, persist := Save(reg, bodyFromJSON(t, `{"op":"save","name":"Slow","hint":" h ","spec":{"retry":{"max":2},"limits":{"rpm":30},"notify":{"events":["x"],"webhook":" http://e "},"ctx_range":[1,100]}}`))
	if !res.OK || res.Status != 200 || !persist {
		t.Fatalf("save res=%+v", res)
	}
	if pid, _ := res.Payload.GetString("id"); pid != "slow" {
		t.Errorf("save id=%q", pid)
	}
	view, _ := res.Payload.GetObj("blueprint")
	if view == nil {
		t.Fatal("save payload missing blueprint view")
	}
	if _, has := view.Get("applied_to"); has {
		t.Error("save blueprint view must not include applied_to")
	}
	if lbl, _ := view.GetString("label"); lbl != "Slow" {
		t.Errorf("view label=%q", lbl)
	}
	if hint, _ := view.GetString("hint"); hint != "h" {
		t.Errorf("view hint=%q", hint)
	}
	if preset, _ := view.GetString("preset"); preset != "backoff" {
		t.Errorf("view preset=%q", preset)
	}
	if _, ok := Store(reg).GetObj("slow"); !ok {
		t.Error("store missing slow")
	}

	for _, c := range []struct {
		op   string
		body string
		code int
		msg  string
	}{
		{"save", `{"op":"save","name":"backoff","spec":{}}`, 400, "是内置蓝图"},
		{"save", `{"op":"save","name":"","spec":{}}`, 400, "蓝图需要名称"},
		{"save", `{"op":"save","name":"x","spec":"bad"}`, 400, "spec 必须是对象"},
		{"delete", `{"op":"delete","id":"instant"}`, 400, "内置蓝图不可删除"},
		{"delete", `{"op":"delete","id":"nope"}`, 404, "蓝图 nope 不存在"},
	} {
		var r ApplyResult
		if c.op == "save" {
			r, _ = Save(reg, bodyFromJSON(t, c.body))
		} else {
			r, _ = Delete(reg, bodyFromJSON(t, c.body))
		}
		if r.OK || r.Status != c.code || !strings.Contains(r.Error, c.msg) {
			t.Errorf("%s %s => %+v want %d %q", c.op, c.body, r, c.code, c.msg)
		}
	}

	if all := All(reg); len(all) != 7 {
		t.Errorf("All len=%d want 7 (6 builtin + 1 user)", len(all))
	}
	pv := PresetsView(reg)
	if bps, _ := pv.GetSlice("blueprints"); len(bps) != 7 {
		t.Errorf("presets view blueprints=%d", len(bps))
	}
	if pres, _ := pv.GetObj("presets"); pres == nil || pres.Len() != 5 {
		t.Errorf("presets view presets=%v", pres)
	}
	if graphs, _ := pv.GetObj("preset_graphs"); graphs == nil || graphs.Len() != 5 {
		t.Errorf("preset_graphs=%v", graphs)
	}

	rdel, _ := Delete(reg, bodyFromJSON(t, `{"op":"delete","id":"slow"}`))
	if !rdel.OK || rdel.Status != 200 {
		t.Fatalf("delete slow res=%+v", rdel)
	}
	if _, ok := Store(reg).GetObj("slow"); ok {
		t.Error("slow still in store after delete")
	}
}

func TestApplyProviderAndTeam(t *testing.T) {
	reg := loadReg(t, `{"version":1,"default":"m1","providers":{"prov":{"backend":"online","retry":{"max":5},"models":{"m1":{"retry":{"max":1}},"m2":{}}}},"models":{"m1":{"retry":{"max":1}}},"teams":{"teamA":{},"teamB":{"ctx_range":[1,10]}}}`)

	res, persist := ApplyProvider(reg, bodyFromJSON(t, `{"op":"apply-provider","blueprint":"instant","name":"prov"}`))
	if !res.OK || !persist || res.Status != 200 {
		t.Fatalf("apply-provider res=%+v", res)
	}
	if at, _ := res.Payload.GetString("applied_to"); at != "provider:prov" {
		t.Errorf("applied_to=%q", at)
	}
	provs, _ := reg.Data.GetObj("providers")
	prov, _ := provs.GetObj("prov")
	rt, _ := prov.GetObj("retry")
	if v := fmt.Sprintf("%v", rt.GetOrNil("max")); v != "-1" {
		t.Errorf("provider retry.max=%v want -1", v)
	}
	if bp, _ := prov.GetString("blueprint"); bp != "instant" {
		t.Errorf("provider blueprint=%q", bp)
	}
	models, _ := prov.GetObj("models")
	m1, _ := models.GetObj("m1")
	if _, has := m1.Get("retry"); has {
		t.Error("provider child m1 retry should be cleared")
	}
	mirror, _ := reg.Models().GetObj("m1")
	if _, has := mirror.Get("retry"); has {
		t.Error("mirror child m1 retry should be cleared")
	}

	res, persist = ApplyTeam(reg, bodyFromJSON(t, `{"op":"apply-team","blueprint":"cost-saver","name":"teamA"}`))
	if !res.OK || !persist || res.Status != 200 {
		t.Fatalf("apply-team res=%+v", res)
	}
	teams, _ := reg.Data.GetObj("teams")
	teamA, _ := teams.GetObj("teamA")
	lim, _ := teamA.GetObj("limits")
	if v := fmt.Sprintf("%v", lim.GetOrNil("rpm")); v != "60" {
		t.Errorf("team limits.rpm=%v want 60", v)
	}
	if bp, _ := teamA.GetString("blueprint"); bp != "cost-saver" {
		t.Errorf("team blueprint=%q", bp)
	}
	if _, has := teamA.Get("ctx_range"); has {
		t.Error("cost-saver ctx_range [0,0] should not set team ctx_range")
	}

	for _, c := range []struct {
		fn   func(*registry.Registry, *registry.OrderedObject) (ApplyResult, bool)
		body string
		code int
		msg  string
	}{
		{ApplyProvider, `{"blueprint":"nope","name":"prov"}`, 404, "蓝图 nope 不存在"},
		{ApplyProvider, `{"blueprint":"instant","name":"nope"}`, 404, "提供者 nope 不存在"},
		{ApplyTeam, `{"blueprint":"nope","name":"teamA"}`, 404, "蓝图 nope 不存在"},
		{ApplyTeam, `{"blueprint":"instant","name":"nope"}`, 404, "团组 nope 不存在"},
	} {
		r, _ := c.fn(reg, bodyFromJSON(t, c.body))
		if r.OK || r.Status != c.code || !strings.Contains(r.Error, c.msg) {
			t.Errorf("%s => %+v want %d %q", c.body, r, c.code, c.msg)
		}
	}
}
