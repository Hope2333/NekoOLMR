package plugins

import (
	"reflect"
	"testing"

	"neko-olmr/go/internal/registry"
)

func fixtureData(plugins *registry.OrderedObject) *registry.OrderedObject {
	data := registry.NewOrderedObject()
	data.Set("plugins", plugins)
	return data
}

func TestMeta(t *testing.T) {
	m := Meta("wsprobe")
	if m == nil || m.Name != "wsprobe" || m.Page != "wsprobe" || m.Level != "local" || m.Version != "1.0.0" {
		t.Fatalf("Meta(wsprobe) = %+v", m)
	}
	if Meta("unknown") != nil {
		t.Error("Meta(unknown) should be nil")
	}
	// copy semantics: mutating returned meta must not change PluginMetas
	m.Description = "changed"
	if Meta("wsprobe").Description == "changed" {
		t.Error("Meta should return a copy")
	}
	// both known ids exist in metadata and ids
	if len(PluginMetas) != 2 || len(PluginIDs) != 2 {
		t.Fatalf("unexpected plugin count: metas=%d ids=%d", len(PluginMetas), len(PluginIDs))
	}
	seen := map[string]bool{}
	for _, id := range PluginIDs {
		seen[id] = true
	}
	if !seen["nekorouter"] || !seen["wsprobe"] {
		t.Errorf("PluginIDs = %v", PluginIDs)
	}
}

func TestDefaultsAndOverrides(t *testing.T) {
	// empty registry: defaults (wsprobe on, nekorouter off)
	empty := registry.NewOrderedObject()
	if !IsEnabled(empty, "wsprobe") {
		t.Error("wsprobe should default enabled")
	}
	if IsEnabled(empty, "nekorouter") {
		t.Error("nekorouter should default disabled")
	}
	if IsEnabled(empty, "unknown") {
		t.Error("unknown plugin should default disabled")
	}

	// explicit enabled flags
	plugins := registry.NewOrderedObject()
	nr := registry.NewOrderedObject()
	nr.Set("enabled", true)
	plugins.Set("nekorouter", nr)
	ws := registry.NewOrderedObject()
	ws.Set("enabled", false)
	plugins.Set("wsprobe", ws)
	data := fixtureData(plugins)

	if !IsEnabled(data, "nekorouter") || IsEnabled(data, "wsprobe") {
		t.Errorf("explicit flags not respected: nr=%v ws=%v", IsEnabled(data, "nekorouter"), IsEnabled(data, "wsprobe"))
	}

	// enabled falsy values: 0 / "" / false
	for _, falsy := range []any{false, 0, "", nil} {
		plugins2 := registry.NewOrderedObject()
		p := registry.NewOrderedObject()
		p.Set("enabled", falsy)
		plugins2.Set("wsprobe", p)
		// explicit key present with falsy value -> false even though default true
		if IsEnabled(fixtureData(plugins2), "wsprobe") {
			t.Errorf("enabled=%#v should be false", falsy)
		}
	}

	// malformed shapes -> defaults
	bad := registry.NewOrderedObject()
	bad.Set("plugins", "not-an-object")
	if !IsEnabled(bad, "wsprobe") || IsEnabled(bad, "nekorouter") {
		t.Error("malformed plugins should fall back to defaults")
	}
	plugins3 := registry.NewOrderedObject()
	plugins3.Set("wsprobe", "not-an-object")
	if !IsEnabled(fixtureData(plugins3), "wsprobe") {
		t.Error("malformed entry should fall back to default")
	}

	// non-map regData
	if !IsEnabled(nil, "wsprobe") || IsEnabled(nil, "nekorouter") {
		t.Error("nil regData should use defaults")
	}
}

func TestMapAndRegistryInput(t *testing.T) {
	// plain map fixture
	mapData := map[string]any{
		"plugins": map[string]any{
			"nekorouter": map[string]any{"enabled": true},
		},
	}
	if !IsEnabled(mapData, "nekorouter") {
		t.Error("map fixture: nekorouter should be enabled")
	}
	if !IsEnabled(mapData, "wsprobe") {
		t.Error("map fixture: wsprobe should default enabled")
	}

	// *registry.Registry fixture
	plugins := registry.NewOrderedObject()
	ws := registry.NewOrderedObject()
	ws.Set("enabled", false)
	plugins.Set("wsprobe", ws)
	reg, err := registry.New("", fixtureData(plugins))
	if err != nil {
		t.Fatalf("registry.New: %v", err)
	}
	if IsEnabled(reg, "wsprobe") {
		t.Error("Registry fixture: wsprobe should be disabled")
	}
}

func TestStateOfCopy(t *testing.T) {
	plugins := registry.NewOrderedObject()
	entry := registry.NewOrderedObject()
	entry.Set("enabled", true)
	entry.Set("note", "x")
	plugins.Set("nekorouter", entry)
	data := fixtureData(plugins)

	state := StateOf(data, "nekorouter")
	if state["enabled"] != true || state["note"] != "x" {
		t.Fatalf("StateOf = %v", state)
	}
	state["enabled"] = false
	if got := StateOf(data, "nekorouter")["enabled"]; got != true {
		t.Errorf("StateOf should return a copy, got %v", got)
	}
	if len(StateOf(data, "missing")) != 0 {
		t.Error("StateOf missing should be empty")
	}
}

func TestEnabledMapAndView(t *testing.T) {
	plugins := registry.NewOrderedObject()
	nr := registry.NewOrderedObject()
	nr.Set("enabled", true)
	plugins.Set("nekorouter", nr)
	data := fixtureData(plugins)

	em := EnabledMap(data)
	want := map[string]bool{"nekorouter": true, "wsprobe": true}
	if !reflect.DeepEqual(em, want) {
		t.Errorf("EnabledMap = %v, want %v", em, want)
	}

	view := View(data)
	if len(view) != len(PluginMetas) {
		t.Fatalf("View len = %d", len(view))
	}
	for i, row := range view {
		if row.ID != PluginMetas[i].ID || row.Name != PluginMetas[i].Name || row.Page != PluginMetas[i].Page || row.Level != PluginMetas[i].Level {
			t.Errorf("View[%d] metadata mismatch: %+v", i, row)
		}
		if !row.Enabled {
			t.Errorf("View[%d] (%s) should be enabled", i, row.ID)
		}
	}
}
