package registry

import (
	"errors"
	"strings"
	"testing"
)

func decodeReg(t *testing.T, raw string) *Registry {
	t.Helper()
	obj, err := DecodeOrderedBytes([]byte(raw))
	if err != nil {
		t.Fatalf("decode: %v", err)
	}
	r, err := New("mem.json", obj)
	if err != nil {
		t.Fatalf("New: %v", err)
	}
	return r
}

func TestAddOnlineModelLiftsBaseToAdhocProvider(t *testing.T) {
	r := decodeReg(t, `{
  "default": "old",
  "providers": {},
  "models": {"old": {"backend": "llama", "model": "q"}}
}`)
	cfg, _ := DecodeOrderedBytes([]byte(`{
  "backend": "online",
  "base_url": "https://api.example.com/v1",
  "key_path": "k.txt",
  "retry": {"max": 2},
  "model": "mx",
  "note": "hi"
}`))
	if err := r.AddModel("new", cfg); err != nil {
		t.Fatalf("AddModel: %v", err)
	}
	providers, _ := r.Data.GetObj("providers")
	pid := "adhoc-1"
	p, ok := providers.GetObj(pid)
	if !ok {
		t.Fatalf("adhoc provider %s missing, keys=%v", pid, providers.Keys())
	}
	if v, _ := p.GetString("base_url"); v != "https://api.example.com/v1" {
		t.Fatalf("provider base_url = %q", v)
	}
	if v, _ := p.GetString("key_path"); v != "k.txt" {
		t.Fatalf("provider key_path = %q", v)
	}
	children, _ := p.GetObj("models")
	child, ok := children.GetObj("new")
	if !ok {
		t.Fatalf("child new missing under provider, children=%v", children.Keys())
	}
	if _, exists := child.Get("base_url"); exists {
		t.Fatal("base_url must be lifted out of child diff")
	}
	if _, exists := child.Get("model"); !exists {
		t.Fatal("model field stays in child diff")
	}
	if _, exists := child.Get("note"); !exists {
		t.Fatal("note stays in child diff")
	}
	resolved, err := r.ResolveModel("new")
	if err != nil {
		t.Fatalf("ResolveModel: %v", err)
	}
	if v, _ := resolved.GetString("base_url"); v != "https://api.example.com/v1" {
		t.Fatalf("resolved base_url = %q", v)
	}
	if v, _ := resolved.GetString("note"); v != "hi" {
		t.Fatalf("resolved note = %q", v)
	}
	ov := r.Overrides("new")
	if !containsStr(ov, "model") || !containsStr(ov, "note") {
		t.Fatalf("overrides = %v, want model+note", ov)
	}
	if containsStr(ov, "base_url") {
		t.Fatal("base_url must not be reported as override")
	}
	// Duplicate add conflicts with the model name.
	if err := r.AddModel("new", cfg); err == nil {
		t.Fatal("duplicate AddModel must conflict")
	} else if _, ok := err.(*ConflictError); !ok {
		t.Fatalf("duplicate add error type = %T", err)
	}
	// Update of a local model replaces its cfg in place.
	upd, _ := DecodeOrderedBytes([]byte(`{"backend": "llama", "model": "local2"}`))
	if err := r.UpdateModel("old", upd); err != nil {
		t.Fatalf("UpdateModel: %v", err)
	}
	if got, err := r.ResolveModel("old"); err != nil {
		t.Fatalf("ResolveModel old: %v", err)
	} else if v, _ := got.GetString("model"); v != "local2" {
		t.Fatalf("updated old model = %q, want local2", v)
	}
	if err := r.RemoveModel("new"); err != nil {
		t.Fatalf("RemoveModel: %v", err)
	}
	if err := r.RemoveModel("new"); err == nil {
		t.Fatal("second RemoveModel must return missing error")
	} else if _, ok := err.(*MissingError); !ok {
		t.Fatalf("remove missing error type = %T", err)
	}
}

func containsStr(list []string, want string) bool {
	for _, s := range list {
		if s == want {
			return true
		}
	}
	return false
}

func TestProviderCRUDAndGroups(t *testing.T) {
	r := decodeReg(t, `{
  "default": "m1",
  "providers": {
    "p1": {"id": "p1", "backend": "online", "base_url": "u1", "models": {"m1": {"model": "x"}}}
  },
  "models": {}
}`)
	p2, _ := DecodeOrderedBytes([]byte(`{"base_url": "https://two.example/v1", "key_path": "k"}`))
	if err := r.AddProvider("p2", p2); err != nil {
		t.Fatalf("AddProvider: %v", err)
	}
	if err := r.AddProvider("p2", p2); err == nil {
		t.Fatal("duplicate AddProvider must conflict")
	} else if _, ok := err.(*ConflictError); !ok {
		t.Fatalf("duplicate provider error type = %T", err)
	}
	providers, _ := r.Data.GetObj("providers")
	got2, _ := providers.GetObj("p2")
	if v, _ := got2.GetString("backend"); v != "online" {
		t.Fatalf("p2 default backend = %q", v)
	}
	if err := r.UpdateProvider("nope", p2); err == nil {
		t.Fatal("UpdateProvider missing must error")
	} else if _, ok := err.(*MissingError); !ok {
		t.Fatalf("update missing type = %T", err)
	}

	// Groups.
	if _, err := r.AddProviderGroup("  "); err == nil || !strings.Contains(err.Error(), "name 必填") {
		t.Fatalf("empty group name error = %v", err)
	}
	g, err := r.AddProviderGroup("主力")
	if err != nil {
		t.Fatalf("AddProviderGroup: %v", err)
	}
	gid, _ := g.GetString("id")
	if gid == "" {
		t.Fatal("group id empty")
	}
	groups := r.ProviderGroups()
	if len(groups) != 1 || groups[0].ID != gid || groups[0].Name != "主力" {
		t.Fatalf("groups = %+v", groups)
	}
	if _, err := r.SetProviderGroup("p2", "g-missing"); err == nil || !strings.Contains(err.Error(), "provider_group 'g-missing' 不存在于 provider_groups") {
		t.Fatalf("bad group error = %v", err)
	}
	if got, err := r.SetProviderGroup("p2", gid); err != nil || got != gid {
		t.Fatalf("SetProviderGroup = %q, %v", got, err)
	}
	if err := r.SetProviderEnabled("p2", false); err != nil {
		t.Fatalf("SetProviderEnabled: %v", err)
	}
	if v, _ := got2.GetBool("enabled"); v {
		t.Fatal("p2 enabled should be false")
	}
	if err := r.SetProviderDisplayName("p2", "Two"); err != nil {
		t.Fatalf("SetProviderDisplayName: %v", err)
	}
	if v, _ := got2.GetString("provider_display_name"); v != "Two" {
		t.Fatalf("provider_display_name = %q", v)
	}
	if _, err := r.RenameProviderGroup(gid, "  "); err == nil {
		t.Fatal("rename to empty must error")
	}
	if _, err := r.RenameProviderGroup(gid, "主"); err != nil {
		t.Fatalf("RenameProviderGroup: %v", err)
	}
	// Removing p1 (has default m1) must be blocked.
	if err := r.RemoveProvider("p1", true); err == nil || !strings.Contains(err.Error(), "默认模型 m1 属于该 provider") {
		t.Fatalf("remove default-child provider error = %v", err)
	}
	// p2 has no children -> removable.
	if err := r.RemoveProvider("p2", false); err != nil {
		t.Fatalf("RemoveProvider p2: %v", err)
	}
	// Re-add p2, attach group, then RemoveProviderGroup clears reference.
	if err := r.AddProvider("p2", p2); err != nil {
		t.Fatal(err)
	}
	if _, err := r.SetProviderGroup("p2", gid); err != nil {
		t.Fatal(err)
	}
	if err := r.RemoveProviderGroup(gid); err != nil {
		t.Fatalf("RemoveProviderGroup: %v", err)
	}
	providers, _ = r.Data.GetObj("providers")
	got2, _ = providers.GetObj("p2")
	if v, _ := got2.GetString("provider_group"); v != "" {
		t.Fatalf("RemoveProviderGroup must clear provider_group refs, got %q", v)
	}
}

func TestUpdateProviderFrozenChildRejected(t *testing.T) {
	r := decodeReg(t, `{
  "providers": {
    "p1": {"id": "p1", "backend": "online", "base_url": "u1", "models": {"m1": {}}}
  },
  "models": {}
}`)
	bad, _ := DecodeOrderedBytes([]byte(`{"base_url": "u1", "models": {"m1": {"base_url": "evil"}}}`))
	err := r.UpdateProvider("p1", bad)
	if err == nil {
		t.Fatal("UpdateProvider with frozen child override must fail")
	}
	var fe *FrozenError
	if !errors.As(err, &fe) {
		t.Fatalf("error type = %T (%v), want *FrozenError", err, err)
	}
}

func TestV1UpgradeOnAddProvider(t *testing.T) {
	obj, err := DecodeOrderedBytes([]byte(`{
  "models": {"a": {"backend": "online", "base_url": "https://a.example/v1", "model": "x"}}
}`))
	if err != nil {
		t.Fatal(err)
	}
	r := &Registry{Path: "mem.json", Data: obj}
	if err := r.AddProvider("extra", NewOrderedObject()); err != nil {
		t.Fatalf("AddProvider on v1: %v", err)
	}
	if !r.HasProviders() {
		t.Fatal("AddProvider must upgrade v1 to v2")
	}
	providers, _ := r.Data.GetObj("providers")
	if p, ok := providers.GetObj("a-example"); !ok || p == nil {
		t.Fatalf("synthesized provider a-example missing, keys=%v", providers.Keys())
	}
}
