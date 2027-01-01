// Package plugins ports gateway/plugins.py: optional plugin metadata and
// enabled-state logic. Pure data module, no I/O.
//
// Enabled state lives in registry.json under plugins.<id>.enabled; default is
// off except wsprobe (on). Routes are always registered and gated at runtime
// with IsEnabled, so toggling needs no restart.
package plugins

import (
	"encoding/json"

	"neko-olmr/go/internal/registry"
)

// PluginMeta describes one plugin (id / name / version / description / page / level).
type PluginMeta struct {
	ID          string `json:"id"`
	Name        string `json:"name"`
	Version     string `json:"version"`
	Description string `json:"description"`
	Page        string `json:"page"`
	Level       string `json:"level"`
}

// PluginView is a PluginMeta row plus its current enabled state (matches
// plugins.view() dict key order: metadata fields then enabled).
type PluginView struct {
	PluginMeta
	Enabled bool `json:"enabled"`
}

// PluginMetas mirrors PLUGIN_METAS.
var PluginMetas = []PluginMeta{
	{
		ID:          "nekorouter",
		Name:        "NekoRouter",
		Version:     "1.0.0",
		Description: "高级网络控制 + OpenCode(Zen) 反代（/zen/v1/*）",
		Page:        "nr",
		Level:       "network",
	},
	{
		ID:          "wsprobe",
		Name:        "wsprobe",
		Version:     "1.0.0",
		Description: "本地 LLM 与 GPU（T1 阶梯 / 显存 / 本地后端）",
		Page:        "wsprobe",
		Level:       "local",
	},
}

// PluginIDs mirrors PLUGIN_IDS. Python frozenset has no stable order; Go keeps
// PLUGIN_METAS order (deterministic).
var PluginIDs = []string{"nekorouter", "wsprobe"}

// DefaultEnabled mirrors DEFAULT_ENABLED (wsprobe default on, nekorouter off).
var DefaultEnabled = map[string]bool{"wsprobe": true, "nekorouter": false}

// Meta returns a copy of the plugin metadata for pid, or nil when unknown.
func Meta(pid string) *PluginMeta {
	for _, item := range PluginMetas {
		if item.ID == pid {
			cp := item
			return &cp
		}
	}
	return nil
}

// StateOf mirrors state_of: returns a shallow copy of registry data
// plugins.<pid> object, or an empty map. regData accepts gval values: nil,
// map[string]any, *registry.OrderedObject or *registry.Registry.
func StateOf(regData any, pid string) map[string]any {
	var plugins any
	switch t := regData.(type) {
	case *registry.Registry:
		if t != nil && t.Data != nil {
			plugins, _ = t.Data.Get("plugins")
		}
	case *registry.OrderedObject:
		if t != nil {
			plugins, _ = t.Get("plugins")
		}
	case map[string]any:
		plugins = t["plugins"]
	}
	entry := asObject(plugins)
	if entry == nil {
		return map[string]any{}
	}
	v, ok := entry[pid]
	if !ok {
		return map[string]any{}
	}
	obj := asObject(v)
	if obj == nil {
		return map[string]any{}
	}
	out := make(map[string]any, len(obj))
	for k, val := range obj {
		out[k] = val
	}
	return out
}

// IsEnabled mirrors is_enabled: explicit enabled value if present, otherwise
// DEFAULT_ENABLED (default false).
func IsEnabled(regData any, pid string) bool {
	entry := StateOf(regData, pid)
	if v, ok := entry["enabled"]; ok {
		return pyTruthy(v)
	}
	return DefaultEnabled[pid]
}

// EnabledMap mirrors enabled_map: {pid: enabled} for every known plugin.
func EnabledMap(regData any) map[string]bool {
	out := make(map[string]bool, len(PluginIDs))
	for _, pid := range PluginIDs {
		out[pid] = IsEnabled(regData, pid)
	}
	return out
}

// View mirrors view: management list rows including enabled state, in
// PLUGIN_METAS order.
func View(regData any) []PluginView {
	out := make([]PluginView, 0, len(PluginMetas))
	for _, item := range PluginMetas {
		out = append(out, PluginView{
			PluginMeta: item,
			Enabled:    IsEnabled(regData, item.ID),
		})
	}
	return out
}

// asObject turns a dict-like value into a map[string]any (nil when not an
// object). Only top-level "plugins" and plugin entry need this.
func asObject(v any) map[string]any {
	switch t := v.(type) {
	case map[string]any:
		return t
	case *registry.OrderedObject:
		if t == nil {
			return nil
		}
		out := make(map[string]any, t.Len())
		for _, k := range t.Keys() {
			out[k] = t.GetOrNil(k)
		}
		return out
	}
	return nil
}

// pyTruthy approximates Python bool(value) for JSON scalar types.
func pyTruthy(v any) bool {
	switch t := v.(type) {
	case nil:
		return false
	case bool:
		return t
	case string:
		return t != ""
	case json.Number:
		f, err := t.Float64()
		return err == nil && f != 0
	case int:
		return t != 0
	case int64:
		return t != 0
	case float64:
		return t != 0
	case float32:
		return t != 0
	case []any:
		return len(t) > 0
	case map[string]any:
		return len(t) > 0
	case *registry.OrderedObject:
		return t != nil && t.Len() > 0
	}
	// Python truthiness for unknown non-nil values is true
	return true
}
