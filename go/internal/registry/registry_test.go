package registry

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestLoadKeyOrderAndLiterals(t *testing.T) {
	raw := []byte(`{"z": 1, "a": 180.0, "m": {"x": "中文", "y": [1, 2]}, "flag": true}`)
	obj, err := DecodeOrderedBytes(raw)
	if err != nil {
		t.Fatalf("DecodeOrderedBytes: %v", err)
	}
	keys := obj.Keys()
	want := []string{"z", "a", "m", "flag"}
	if len(keys) != len(want) {
		t.Fatalf("keys = %v, want %v", keys, want)
	}
	for i := range want {
		if keys[i] != want[i] {
			t.Fatalf("keys = %v, want %v", keys, want)
		}
	}
	out, err := MarshalOrdered(obj)
	if err != nil {
		t.Fatalf("MarshalOrdered: %v", err)
	}
	wantText := "{\n  \"z\": 1,\n  \"a\": 180.0,\n  \"m\": {\n    \"x\": \"中文\",\n    \"y\": [\n      1,\n      2\n    ]\n  },\n  \"flag\": true\n}\n"
	if string(out) != wantText {
		t.Fatalf("encoded bytes mismatch:\n got: %q\nwant: %q", out, wantText)
	}
}

func TestLoadErrors(t *testing.T) {
	dir := t.TempDir()
	if _, err := Load(filepath.Join(dir, "missing.json")); err == nil || !strings.HasPrefix(err.Error(), "registry 不可读 ") {
		t.Fatalf("missing file error = %v", err)
	}
	corrupt := filepath.Join(dir, "corrupt.json")
	if err := os.WriteFile(corrupt, []byte("{not json"), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := Load(corrupt); err == nil || !strings.HasPrefix(err.Error(), "registry JSON 损坏 ") {
		t.Fatalf("corrupt error = %v", err)
	}
	notObj := filepath.Join(dir, "array.json")
	if err := os.WriteFile(notObj, []byte("[1,2,3]"), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := Load(notObj); err == nil || !strings.HasPrefix(err.Error(), "registry 顶层必须是对象 ") {
		t.Fatalf("top-level error = %v", err)
	}
}

func TestLoadGoldenInput(t *testing.T) {
	reg, err := Load("testdata/registry.input.json")
	if err != nil {
		t.Fatalf("Load golden input: %v", err)
	}
	if !reg.HasProviders() {
		t.Fatal("golden input must be v2 (has providers)")
	}
	if reg.Version != 2 {
		t.Fatalf("version = %d, want 2", reg.Version)
	}
	keys := reg.Data.Keys()
	if len(keys) == 0 || keys[0] != "default" {
		t.Fatalf("first key = %v, want default", keys)
	}
	idle, ok := reg.Data.GetFloat("idle_seconds")
	if !ok || idle != 180.0 {
		t.Fatalf("idle_seconds = %v (%v), want 180.0", reg.Data.GetOrNil("idle_seconds"), ok)
	}
}

func TestV1NeverCreatesProvidersKeyOnSave(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "registry.json")
	initial := "{\n  \"default\": \"m1\",\n  \"models\": {\n    \"m1\": {\n      \"backend\": \"llama\"\n    }\n  }\n}\n"
	if err := os.WriteFile(path, []byte(initial), 0o644); err != nil {
		t.Fatal(err)
	}
	reg, err := Load(path)
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if reg.HasProviders() {
		t.Fatal("v1 document must not report HasProviders")
	}
	if reg.Version != 0 {
		t.Fatalf("missing version should default 0, got %d", reg.Version)
	}
	if _, err := reg.Save(); err != nil {
		t.Fatalf("Save: %v", err)
	}
	reloaded, err := Load(path)
	if err != nil {
		t.Fatalf("reload: %v", err)
	}
	if _, exists := reloaded.Data.Get("providers"); exists {
		t.Fatal("v1 save must never create providers key")
	}
	if reloaded.Version != 1 {
		t.Fatalf("version after first save = %d, want 1", reloaded.Version)
	}
	if _, err := reloaded.Save(); err != nil {
		t.Fatalf("second Save: %v", err)
	}
	again, err := Load(path)
	if err != nil {
		t.Fatal(err)
	}
	if again.Version != 2 {
		t.Fatalf("version after second save = %d, want 2", again.Version)
	}
}

func TestDerivedMirrorInvariant(t *testing.T) {
	reg, err := Load("testdata/registry.input.json")
	if err != nil {
		t.Fatal(err)
	}
	derived := reg.DerivedModels()
	providers, _ := reg.Data.GetObj("providers")
	// Every enabled provider child must appear in the mirror as base+override.
	for _, pid := range providers.Keys() {
		p, _ := providers.GetObj(pid)
		if !providerEnabled(p) {
			continue
		}
		base := baseFields(p)
		children, _ := p.GetObj("models")
		for _, child := range children.Keys() {
			got, ok := derived.GetObj(child)
			if !ok {
				t.Fatalf("mirror missing provider child %s", child)
			}
			ov := valueToObj(children.GetOrNil(child))
			want := base.Clone()
			for _, k := range ov.Keys() {
				want.Set(k, CloneValue(ov.GetOrNil(k)))
			}
			if !ValueEqual(got, want) {
				t.Fatalf("mirror mismatch for %s", child)
			}
		}
	}
	// Rebuilding must be idempotent (encode mirror before/after resplit).
	before, _ := MarshalOrdered(derived)
	reg.derivedValid = false
	reg.rebuildMirror()
	after, _ := MarshalOrdered(reg.Models().Clone())
	if string(before) != string(after) {
		t.Fatal("mirror rebuild changed derived models")
	}
}

func TestResolveModelLayerMerge(t *testing.T) {
	raw := `{
  "default": "m1",
  "policy_global": {"temperature": 0.1, "retry": {"max": 2}},
  "providers": {
    "p1": {
      "id": "p1",
      "backend": "online",
      "base_url": "https://example.com/v1",
      "key_path": "k.txt",
      "retry": {"max": 3, "base": 1},
      "models": {
        "m1": {"retry": {"max": 5}, "note": "hi"}
      }
    }
  },
  "models": {}
}`
	reg, err := DecodeOrderedBytes([]byte(raw))
	if err != nil {
		t.Fatal(err)
	}
	r, err := New("mem.json", reg)
	if err != nil {
		t.Fatal(err)
	}
	resolved, err := r.ResolveModel("m1")
	if err != nil {
		t.Fatalf("ResolveModel: %v", err)
	}
	if v, _ := resolved.GetFloat("temperature"); v != 0.1 {
		t.Fatalf("temperature = %v, want 0.1", v)
	}
	if v, _ := resolved.GetString("base_url"); v != "https://example.com/v1" {
		t.Fatalf("base_url = %q", v)
	}
	retry, _ := resolved.GetObj("retry")
	if v, _ := retry.GetInt("max"); v != 5 {
		t.Fatalf("retry.max = %v, want 5 (override wins)", v)
	}
	if v, _ := retry.GetInt("base"); v != 1 {
		t.Fatalf("retry.base = %v, want 1 (deep merge keeps base)", v)
	}
	if _, err := r.ResolveModel("unknown"); err == nil {
		t.Fatal("expected missing model error")
	}
}

func TestFrozenOverrideRejectedAtLoadAndResolve(t *testing.T) {
	raw := `{
  "providers": {
    "p1": {
      "id": "p1",
      "backend": "online",
      "base_url": "https://example.com/v1",
      "models": {
        "bad": {"base_url": "https://evil.example", "note": "x"}
      }
    }
  },
  "models": {}
}`
	obj, err := DecodeOrderedBytes([]byte(raw))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := New("mem.json", obj); err == nil {
		t.Fatal("New must reject frozen override")
	} else {
		var fe *FrozenError
		if !errors.As(err, &fe) {
			t.Fatalf("error type = %T (%v), want *FrozenError", err, err)
		}
		if !strings.Contains(err.Error(), "模型 bad 覆盖了不可继承字段: base_url（仅 provider/全局层可设置）") {
			t.Fatalf("unexpected error text: %v", err)
		}
	}
	// Construct in-memory doc bypassing validation, then check ResolveModel too.
	r := &Registry{Path: "mem.json", Data: obj}
	if _, err := r.ResolveModel("bad"); err == nil {
		t.Fatal("ResolveModel must reject frozen override")
	}
}

func TestProvidersViewV1SynthesizedAndSlug(t *testing.T) {
	raw := `{
  "models": {
    "m1": {"backend": "online", "base_url": "https://api.example.com/v1", "key_path": "a.txt", "model": "x", "retry": {"max": 2}},
    "m2": {"backend": "online", "base_url": "https://api.example.com/v1", "key_path": "a.txt", "model": "y", "retry": {"max": 2}, "model_prefix": ["p-"]},
    "m3": {"backend": "online", "base_url": "https://other.example.com/v1", "key_path": "b.txt", "model": "z"},
    "m4": {"backend": "online", "base_url": "", "model": "localish"},
    "loc": {"backend": "llama", "model": "q"}
  }
}`
	obj, err := DecodeOrderedBytes([]byte(raw))
	if err != nil {
		t.Fatal(err)
	}
	r := &Registry{Path: "mem.json", Data: obj}
	view := r.ProvidersView()
	if view.Len() != 3 {
		t.Fatalf("view len = %d, want 3 (keys %v)", view.Len(), view.Keys())
	}
	p, ok := view.GetObj("api-example-com")
	if !ok {
		t.Fatalf("missing slug provider api-example-com, keys=%v", view.Keys())
	}
	if v, _ := p.GetString("backend"); v != "online" {
		t.Fatalf("synthesized backend = %q", v)
	}
	if _, exists := p.Get("model_prefix"); exists {
		t.Fatal("model_prefix must NOT be lifted")
	}
	if _, ok := p.GetObj("retry"); !ok {
		t.Fatal("retry should be lifted when identical across models")
	}
	children, _ := p.GetObj("models")
	if children.Len() != 2 {
		t.Fatalf("children len = %d, want 2", children.Len())
	}
	c2, _ := children.GetObj("m2")
	if _, exists := c2.Get("model_prefix"); !exists {
		t.Fatal("model_prefix must stay in child diff")
	}
	if _, exists := c2.Get("retry"); exists {
		t.Fatal("retry equal to base should be omitted from diff")
	}
	if _, ok := view.GetObj("local"); !ok {
		t.Fatalf("empty base_url should slug to local, keys=%v", view.Keys())
	}
	if _, exists := view.Get("loc"); exists {
		t.Fatal("non-online model must not create provider")
	}
}

func TestLiftCandidatesConstants(t *testing.T) {
	want := []string{"backend", "base_url", "key_path", "proxy", "retry", "limits", "notify", "accounts"}
	if len(LiftCandidates) != len(want) {
		t.Fatalf("LiftCandidates = %v", LiftCandidates)
	}
	for i := range want {
		if LiftCandidates[i] != want[i] {
			t.Fatalf("LiftCandidates[%d] = %q, want %q", i, LiftCandidates[i], want[i])
		}
	}
	for _, f := range LiftCandidates {
		if f == "model_prefix" {
			t.Fatal("model_prefix must not be a lift candidate")
		}
	}
	frozen := map[string]bool{}
	for _, f := range FrozenFields {
		frozen[f] = true
	}
	for _, f := range []string{"base_url", "key_path", "proxy", "dialect"} {
		if !frozen[f] {
			t.Fatalf("FrozenFields missing %s", f)
		}
	}
	if CurrentSchemaVersion != 1 {
		t.Fatalf("CurrentSchemaVersion = %d", CurrentSchemaVersion)
	}
	if strings.Join(ModalityToolModes, "|") != "inject|passthrough|none" {
		t.Fatalf("ModalityToolModes = %v", ModalityToolModes)
	}
}
