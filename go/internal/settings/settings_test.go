package settings

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"neko-olmr/go/internal/registry"
)

func TestSpecMatchesGolden(t *testing.T) {
	raw, err := os.ReadFile("testdata/settings_spec.json")
	if err != nil {
		t.Fatalf("read golden: %v", err)
	}
	root, err := registry.DecodeOrderedBytes(raw)
	if err != nil {
		t.Fatalf("decode golden: %v", err)
	}
	items, ok := root.GetSlice("items")
	if !ok {
		t.Fatal("golden missing items")
	}
	if len(items) != 51 {
		t.Fatalf("golden items = %d, want 51", len(items))
	}
	if len(Spec) != len(items) {
		t.Fatalf("Go Spec len = %d, golden = %d", len(Spec), len(items))
	}
	for i, rawItem := range items {
		g, ok := rawItem.(*registry.OrderedObject)
		if !ok {
			t.Fatalf("golden item %d is not an object", i)
		}
		it := Spec[i]
		key, _ := g.GetString("key")
		if it.Key != key {
			t.Fatalf("item %d key = %q, golden = %q", i, it.Key, key)
		}
		if label, _ := g.GetString("label"); it.Label != label {
			t.Fatalf("%s label = %q, golden = %q", key, it.Label, label)
		}
		if group, _ := g.GetString("group"); it.Group != group {
			t.Fatalf("%s group = %q, golden = %q", key, it.Group, group)
		}
		if typ, _ := g.GetString("type"); it.Type != typ {
			t.Fatalf("%s type = %q, golden = %q", key, it.Type, typ)
		}
		if v, ok := g.Get("min"); ok {
			gv, _ := registry.AsFloat(v)
			if !it.HasMin || it.Min != gv {
				t.Fatalf("%s min = %v (has=%v), golden = %v", key, it.Min, it.HasMin, gv)
			}
		} else if it.HasMin {
			t.Fatalf("%s has min %v but golden omits it", key, it.Min)
		}
		if v, ok := g.Get("max"); ok {
			gv, _ := registry.AsFloat(v)
			if !it.HasMax || it.Max != gv {
				t.Fatalf("%s max = %v (has=%v), golden = %v", key, it.Max, it.HasMax, gv)
			}
		} else if it.HasMax {
			t.Fatalf("%s has max %v but golden omits it", key, it.Max)
		}
		if v, ok := g.Get("step"); ok {
			gv, _ := registry.AsFloat(v)
			if !it.HasStep || it.Step != gv {
				t.Fatalf("%s step = %v (has=%v), golden = %v", key, it.Step, it.HasStep, gv)
			}
		} else if it.HasStep {
			t.Fatalf("%s has step %v but golden omits it", key, it.Step)
		}
		if unit, _ := g.GetString("unit"); it.Unit != unit {
			t.Fatalf("%s unit = %q, golden = %q", key, it.Unit, unit)
		}
		if desc, _ := g.GetString("desc"); it.Desc != desc {
			t.Fatalf("%s desc = %q, golden = %q", key, it.Desc, desc)
		}
		gd := g.GetOrNil("default")
		switch {
		case isNumber(gd):
			gf, _ := registry.AsFloat(gd)
			df, ok := registry.AsFloat(it.Default)
			if !ok || df != gf {
				t.Fatalf("%s default = %v, golden = %v", key, it.Default, gd)
			}
		case isinstanceString(gd):
			var gs string
			gs, _ = gd.(string)
			if ds, _ := it.Default.(string); ds != gs {
				t.Fatalf("%s default = %v, golden = %q", key, it.Default, gs)
			}
		case isinstanceBool(gd):
			gb, _ := gd.(bool)
			if db, _ := it.Default.(bool); db != gb {
				t.Fatalf("%s default = %v, golden = %v", key, it.Default, gd)
			}
		default:
			t.Fatalf("%s unknown golden default type %T", key, gd)
		}
		var gOpts []string
		if rawOpts, ok := g.GetSlice("options"); ok {
			for _, o := range rawOpts {
				s, _ := o.(string)
				gOpts = append(gOpts, s)
			}
		}
		if len(gOpts) != len(it.Options) {
			t.Fatalf("%s options = %v, golden = %v", key, it.Options, gOpts)
		}
		for j := range gOpts {
			if gOpts[j] != it.Options[j] {
				t.Fatalf("%s options = %v, golden = %v", key, it.Options, gOpts)
			}
		}
	}

	// Group labels (8, ordered).
	rawLabels, ok := root.GetSlice("group_labels")
	if !ok {
		t.Fatal("golden missing group_labels")
	}
	if len(rawLabels) != 8 || len(GroupLabels) != len(rawLabels) {
		t.Fatalf("group labels: Go %d, golden %d", len(GroupLabels), len(rawLabels))
	}
	labelSet := map[string]bool{}
	for i, rawLabel := range rawLabels {
		pair, ok := rawLabel.([]any)
		if !ok || len(pair) != 2 {
			t.Fatalf("golden group label %d malformed", i)
		}
		id, _ := pair[0].(string)
		label, _ := pair[1].(string)
		if GroupLabels[i].ID != id || GroupLabels[i].Label != label {
			t.Fatalf("group label %d = %+v, golden = [%s %s]", i, GroupLabels[i], id, label)
		}
		labelSet[id] = true
	}
	for _, it := range Spec {
		if !labelSet[it.Group] {
			t.Fatalf("spec group %q has no label", it.Group)
		}
	}

	// Targets (8).
	targetsObj, ok := root.GetObj("targets")
	if !ok {
		t.Fatal("golden missing targets")
	}
	if targetsObj.Len() != len(SettingTargets) {
		t.Fatalf("SettingTargets = %d, golden = %d", len(SettingTargets), targetsObj.Len())
	}
	targetByKey := map[string]SettingTarget{}
	for _, st := range SettingTargets {
		targetByKey[st.Key] = st
	}
	for _, key := range targetsObj.Keys() {
		pair, _ := targetsObj.GetSlice(key)
		if len(pair) != 2 {
			t.Fatalf("golden target %s malformed", key)
		}
		wantName, _ := pair[0].(string)
		wantType, _ := pair[1].(string)
		got, ok := targetByKey[key]
		if !ok {
			t.Fatalf("missing SettingTargets[%s]", key)
		}
		if got.Name != wantName || got.Type != wantType {
			t.Fatalf("target %s = %+v, golden = (%s,%s)", key, got, wantName, wantType)
		}
	}
}

func isNumber(v any) bool {
	switch v.(type) {
	case int, int64, float64, interface{ Float64() (float64, error) }:
		return true
	}
	return false
}

func isinstanceString(v any) bool { _, ok := v.(string); return ok }
func isinstanceBool(v any) bool   { _, ok := v.(bool); return ok }

func TestCoerceBoundariesAndChineseErrors(t *testing.T) {
	item := func(key string) SpecItem {
		it, ok := Lookup(key)
		if !ok {
			t.Fatalf("missing spec key %s", key)
		}
		return it
	}
	mustErr := func(key string, raw any, want string) {
		t.Helper()
		_, err := Coerce(item(key), raw)
		if err == nil {
			t.Fatalf("%s=%v: expected error %q, got nil", key, raw, want)
		}
		if err.Error() != want {
			t.Fatalf("%s=%v: error = %q, want %q", key, raw, err.Error(), want)
		}
	}
	mustVal := func(key string, raw any, check func(any) bool) {
		t.Helper()
		v, err := Coerce(item(key), raw)
		if err != nil {
			t.Fatalf("%s=%v: unexpected error %v", key, raw, err)
		}
		if !check(v) {
			t.Fatalf("%s=%v: value = %v", key, raw, v)
		}
	}

	// int boundaries for metrics_max.
	mustVal("metrics_max", 200, func(v any) bool { i, ok := v.(int); return ok && i == 200 })
	mustVal("metrics_max", 50000, func(v any) bool { i, ok := v.(int); return ok && i == 50000 })
	mustVal("metrics_max", "500", func(v any) bool { i, ok := v.(int); return ok && i == 500 })
	mustErr("metrics_max", 199, "指标原始行上限 需在 200..50000 之间")
	mustErr("metrics_max", 50001, "指标原始行上限 需在 200..50000 之间")
	mustErr("metrics_max", "abc", "指标原始行上限 需要数字")

	// float boundaries.
	mustVal("metrics_flush_s", "30", func(v any) bool { f, ok := v.(float64); return ok && f == 30.0 })
	mustErr("metrics_flush_s", 4.9, "遥测落盘间隔 需在 5..600 之间")
	mustErr("metrics_flush_s", 600.1, "遥测落盘间隔 需在 5..600 之间")

	// bool parsing.
	for _, raw := range []any{true, "1", "true", "on", "yes", "TRUE"} {
		mustVal("lan_access", raw, func(v any) bool { b, ok := v.(bool); return ok && b })
	}
	for _, raw := range []any{false, "0", "false", "off", "no", "", "OFF"} {
		mustVal("lan_access", raw, func(v any) bool { b, ok := v.(bool); return ok && !b })
	}
	mustErr("lan_access", "maybe", "开放到局域网 需要布尔值")

	// select.
	mustVal("billing_currency", "USD", func(v any) bool { s, ok := v.(string); return ok && s == "USD" })
	mustErr("billing_currency", "XXX", "结算货币 取值需为 USD / CNY / EUR / JPY / HKD / GBP")
	mustErr("img_format", "gif", "图像格式 取值需为 JPEG / PNG / WEBP")

	// model: inherit or image model id.
	ids := []string{"agnes-image-2.5-flash"}
	mustVal("gen_img_model", "inherit", func(v any) bool { s, ok := v.(string); return ok && s == "inherit" })
	v, err := Coerce(item("gen_img_model"), "agnes-image-2.5-flash", ids)
	if err != nil {
		t.Fatalf("model id should be accepted: %v", err)
	}
	if v != "agnes-image-2.5-flash" {
		t.Fatalf("model id coerced to %v", v)
	}
	mustErr("gen_img_model", "nope", "文生图模型 需为 inherit 或 registry 中的图像模型")
	if _, err := Coerce(item("gen_edit_model"), "nope", ids); err == nil || err.Error() != "图生图模型 需为 inherit 或 registry 中的图像模型" {
		t.Fatalf("gen_edit_model unknown error = %v", err)
	}
}

func decodeRegT(t *testing.T, raw string) *registry.Registry {
	t.Helper()
	obj, err := registry.DecodeOrderedBytes([]byte(raw))
	if err != nil {
		t.Fatalf("decode registry: %v", err)
	}
	r, err := registry.New("mem.json", obj)
	if err != nil {
		t.Fatalf("New registry: %v", err)
	}
	return r
}

func TestImageModelIDs(t *testing.T) {
	reg := decodeRegT(t, `{
  "default": "m1",
  "image_models": {"a": {"backend": "online"}, "b": {"backend": "online"}},
  "models": {
    "m1": {"backend": "llama"},
    "c": {"backend": "online", "kind": "Image"},
    "d": {"backend": "llama", "kind": "text"}
  }
}`)
	ids := ImageModelIDs(reg)
	want := []string{"a", "b", "c"}
	if len(ids) != len(want) {
		t.Fatalf("ImageModelIDs = %v, want %v", ids, want)
	}
	for i := range want {
		if ids[i] != want[i] {
			t.Fatalf("ImageModelIDs = %v, want %v", ids, want)
		}
	}
}

func tempRegFile(t *testing.T, content string) (*registry.Registry, string) {
	t.Helper()
	dir := t.TempDir()
	path := filepath.Join(dir, "registry.json")
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
	reg, err := registry.Load(path)
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	return reg, path
}

const baseRegDoc = `{
  "default": "m",
  "idle_seconds": 180.0,
  "models": {"m": {"backend": "llama"}},
  "image_models": {"a": {"backend": "online"}},
  "settings": {}
}
`

func changesObj(t *testing.T, pairs ...any) *registry.OrderedObject {
	t.Helper()
	if len(pairs)%2 != 0 {
		t.Fatal("changesObj needs key/value pairs")
	}
	obj := registry.NewOrderedObject()
	for i := 0; i < len(pairs); i += 2 {
		k, _ := pairs[i].(string)
		obj.Set(k, pairs[i+1])
	}
	return obj
}

func TestApplyHotApplyAndPersist(t *testing.T) {
	reg, path := tempRegFile(t, baseRegDoc)
	var idleCalls []float64
	var lanCalls []bool
	targetCalls := map[string]any{}
	telemetryCalls := 0
	hooks := Hooks{
		IdleSeconds: func(v float64) { idleCalls = append(idleCalls, v) },
		LanAccess:   func(b bool) { lanCalls = append(lanCalls, b) },
		Target:      func(k string, v any) { targetCalls[k] = v },
		Telemetry:   func() { telemetryCalls++ },
	}
	ch := changesObj(t,
		"idle_seconds", 120,
		"metrics_max", 500,
		"lan_access", true,
		"img_mode", "original",
		"billing_currency", "CNY",
		"gen_img_model", "a",
		"raw_max_mib", 128,
		"metrics_flush_s", 45,
	)
	applied, err := Apply(reg, ch, true, hooks)
	if err != nil {
		t.Fatalf("Apply: %v", err)
	}
	if applied.Len() != 8 {
		t.Fatalf("applied len = %d, want 8", applied.Len())
	}
	// idle_seconds -> top-level registry.idle_seconds, NOT into registry.settings.
	idle, ok := reg.Data.GetFloat("idle_seconds")
	if !ok || idle != 120.0 {
		t.Fatalf("top-level idle_seconds = %v (%v), want 120.0", reg.Data.GetOrNil("idle_seconds"), ok)
	}
	if len(idleCalls) != 1 || idleCalls[0] != 120.0 {
		t.Fatalf("IdleSeconds hook calls = %v", idleCalls)
	}
	if len(lanCalls) != 1 || !lanCalls[0] {
		t.Fatalf("LanAccess hook calls = %v", lanCalls)
	}
	settingsObj, ok := reg.Data.GetObj("settings")
	if !ok {
		t.Fatal("persist must create registry.settings")
	}
	if _, exists := settingsObj.Get("idle_seconds"); exists {
		t.Fatal("idle_seconds must never be persisted into registry.settings")
	}
	if v, ok := settingsObj.GetInt("metrics_max"); !ok || v != 500 {
		t.Fatalf("settings.metrics_max = %v, want int 500", settingsObj.GetOrNil("metrics_max"))
	}
	if v, _ := settingsObj.GetBool("lan_access"); !v {
		t.Fatal("settings.lan_access should be true")
	}
	if v, _ := settingsObj.GetString("img_mode"); v != "original" {
		t.Fatalf("settings.img_mode = %q", v)
	}
	if v, _ := settingsObj.GetString("billing_currency"); v != "CNY" {
		t.Fatalf("settings.billing_currency = %q", v)
	}
	if v, _ := settingsObj.GetString("gen_img_model"); v != "a" {
		t.Fatalf("settings.gen_img_model = %q", v)
	}
	if v, ok := settingsObj.GetInt("raw_max_mib"); !ok || v != 128 {
		t.Fatalf("settings.raw_max_mib = %v, want int 128", settingsObj.GetOrNil("raw_max_mib"))
	}
	if v, ok := settingsObj.GetFloat("metrics_flush_s"); !ok || v != 45.0 {
		t.Fatalf("settings.metrics_flush_s = %v, want 45", settingsObj.GetOrNil("metrics_flush_s"))
	}
	// Persisted to disk and version bumped 0 -> 1.
	reloaded, err := registry.Load(path)
	if err != nil {
		t.Fatal(err)
	}
	if reloaded.Version != 1 {
		t.Fatalf("persisted version = %d, want 1", reloaded.Version)
	}
	if v, ok := reloaded.Data.GetFloat("idle_seconds"); !ok || v != 120.0 {
		t.Fatalf("reloaded idle_seconds = %v", reloaded.Data.GetOrNil("idle_seconds"))
	}
	// Targets: metrics_max (and metrics_flush_s) are in SettingTargets; raw_max_mib is telemetry → Telemetry hook.
	for _, key := range []string{"metrics_max", "metrics_flush_s"} {
		if _, ok := targetCalls[key]; !ok {
			t.Fatalf("Target hook not called for %s (calls=%v)", key, targetCalls)
		}
	}
	if _, ok := targetCalls["raw_max_mib"]; ok {
		t.Fatal("telemetry key raw_max_mib must not call Target hook")
	}
	if telemetryCalls != 1 {
		t.Fatalf("Telemetry hook calls = %d, want 1", telemetryCalls)
	}
	// Values() reflects the persisted state.
	vals := Values(reg)
	if v, ok := vals["idle_seconds"].(float64); !ok || v != 120.0 {
		t.Fatalf("Values idle_seconds = %v", vals["idle_seconds"])
	}
	if v, ok := vals["metrics_max"].(int); !ok || v != 500 {
		t.Fatalf("Values metrics_max = %v (%T)", vals["metrics_max"], vals["metrics_max"])
	}
	if v, ok := vals["lan_access"].(bool); !ok || !v {
		t.Fatalf("Values lan_access = %v", vals["lan_access"])
	}
	if v, ok := vals["img_mode"].(string); !ok || v != "original" {
		t.Fatalf("Values img_mode = %v", vals["img_mode"])
	}
}

func TestApplyValidationErrorsLeaveRegistryUntouched(t *testing.T) {
	reg, path := tempRegFile(t, baseRegDoc)
	before, _ := os.ReadFile(path)

	cases := []struct {
		name    string
		changes *registry.OrderedObject
		want    string
	}{
		{"empty", registry.NewOrderedObject(), "changes 不能为空"},
		{"nil", nil, "changes 不能为空"},
		{"unknown", changesObj(t, "foo", 1, "bar", 2), "未知设置项: foo, bar"},
		{"range", changesObj(t, "metrics_max", 199), "指标原始行上限 需在 200..50000 之间"},
		{"bool", changesObj(t, "lan_access", "maybe"), "开放到局域网 需要布尔值"},
		{"select", changesObj(t, "billing_currency", "XXX"), "结算货币 取值需为 USD / CNY / EUR / JPY / HKD / GBP"},
		{"model", changesObj(t, "gen_img_model", "ghost"), "文生图模型 需为 inherit 或 registry 中的图像模型"},
		{"number", changesObj(t, "metrics_flush_s", "abc"), "遥测落盘间隔 需要数字"},
	}
	for _, tc := range cases {
		_, err := Apply(reg, tc.changes, true)
		if err == nil {
			t.Fatalf("%s: expected error %q, got nil", tc.name, tc.want)
		}
		if err.Error() != tc.want {
			t.Fatalf("%s: error = %q, want %q", tc.name, err.Error(), tc.want)
		}
		var verr *registry.ValueError
		if !errors.As(err, &verr) {
			t.Fatalf("%s: error type = %T, want *registry.ValueError", tc.name, err)
		}
		if settingsObj, ok := reg.Data.GetObj("settings"); ok && settingsObj.Len() != 0 {
			t.Fatalf("%s: settings modified on failed Apply: %v", tc.name, settingsObj.Keys())
		}
		if v, ok := reg.Data.GetFloat("idle_seconds"); !ok || v != 180.0 {
			t.Fatalf("%s: idle_seconds modified on failed Apply", tc.name)
		}
	}
	after, _ := os.ReadFile(path)
	if string(before) != string(after) {
		t.Fatal("failed Apply must not touch the registry file")
	}

	// Read-only guard.
	reg.SetReadOnly(true)
	_, err := Apply(reg, changesObj(t, "metrics_max", 500), true)
	if err == nil || !strings.Contains(err.Error(), "registry 只读") {
		t.Fatalf("read-only persist error = %v", err)
	}
}

func TestApplyPersistedRestoresAndIgnoresInvalid(t *testing.T) {
	reg := decodeRegT(t, `{
  "default": "m",
  "idle_seconds": 180.0,
  "models": {"m": {"backend": "llama"}},
  "settings": {
    "idle_seconds": 999,
    "metrics_max": 777,
    "img_mode": "original"
  }
}`)
	var idleCalled bool
	hooks := Hooks{IdleSeconds: func(float64) { idleCalled = true }}
	ApplyPersisted(reg, hooks)
	if idleCalled {
		t.Fatal("ApplyPersisted must ignore idle_seconds copy in settings")
	}
	vals := Values(reg)
	if v, ok := vals["idle_seconds"].(float64); !ok || v != 180.0 {
		t.Fatalf("idle_seconds = %v, want top-level 180.0", vals["idle_seconds"])
	}
	if v, ok := vals["metrics_max"].(int); !ok || v != 777 {
		t.Fatalf("metrics_max = %v, want 777", vals["metrics_max"])
	}
	if v, ok := vals["img_mode"].(string); !ok || v != "original" {
		t.Fatalf("img_mode = %v, want original", vals["img_mode"])
	}

	// All-invalid persisted values: ApplyPersisted logs and skips them.
	bad := decodeRegT(t, `{
  "default": "m",
  "models": {"m": {"backend": "llama"}},
  "settings": {"metrics_max": 5, "metrics_flush_s": 60}
}`)
	ApplyPersisted(bad)
	bvals := Values(bad)
	if v, ok := bvals["metrics_max"].(int); !ok || v != 4000 {
		t.Fatalf("invalid persisted metrics_max should fall back to default 4000, got %v", bvals["metrics_max"])
	}
	if v, ok := bvals["metrics_flush_s"].(float64); !ok || v != 30.0 {
		t.Fatalf("invalid batch metrics_flush_s should fall back to default 30, got %v", bvals["metrics_flush_s"])
	}
}

func TestValuesDefaultsCoverAllSpecKeys(t *testing.T) {
	reg := decodeRegT(t, `{"default": "m", "models": {"m": {"backend": "llama"}}}`)
	vals := Values(reg)
	if len(vals) != len(Spec) {
		t.Fatalf("Values len = %d, spec = %d", len(vals), len(Spec))
	}
	for _, it := range Spec {
		if _, ok := vals[it.Key]; !ok {
			t.Fatalf("Values missing %s", it.Key)
		}
	}
	if v, ok := vals["idle_seconds"].(float64); !ok || v != 300.0 {
		t.Fatalf("default idle_seconds = %v, want 300.0", vals["idle_seconds"])
	}
	if v, ok := vals["metrics_max"].(int); !ok || v != 4000 {
		t.Fatalf("default metrics_max = %v", vals["metrics_max"])
	}
	if v, ok := vals["billing_currency"].(string); !ok || v != "USD" {
		t.Fatalf("default billing_currency = %v", vals["billing_currency"])
	}
	// Out-of-spec persisted keys are ignored by Values (only spec keys exposed).
	reg2 := decodeRegT(t, `{"settings": {"idle_seconds": 55, "not_a_key": 1}, "models": {}}`)
	v2 := Values(reg2)
	if v, ok := v2["idle_seconds"].(float64); !ok || v != 300.0 {
		t.Fatalf("idle_seconds copy in settings must be ignored (want default 300.0), got %v", v2["idle_seconds"])
	}
	if _, exists := v2["not_a_key"]; exists {
		t.Fatal("Values must expose only spec keys")
	}
}
