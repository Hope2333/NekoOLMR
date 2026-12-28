package genconfig

import (
	"fmt"
	"sort"
	"strconv"
	"strings"

	"gopkg.in/yaml.v3"
)

// OrderedMap is an insertion-ordered string-keyed mapping. Python dicts keep
// insertion order and genconfig output depends on it (bindings, proxy fields,
// proxy-providers); Go maps do not, so the config surface uses this type.
type OrderedMap struct {
	keys []string
	vals map[string]any
}

// NewOrderedMap creates an empty ordered mapping.
func NewOrderedMap() *OrderedMap {
	return &OrderedMap{vals: make(map[string]any)}
}

// Set inserts or updates key, preserving the first insertion position.
func (m *OrderedMap) Set(key string, value any) {
	if m.vals == nil {
		m.vals = make(map[string]any)
	}
	if _, exists := m.vals[key]; !exists {
		m.keys = append(m.keys, key)
	}
	m.vals[key] = value
}

// Get returns the value for key.
func (m *OrderedMap) Get(key string) (any, bool) {
	if m == nil {
		return nil, false
	}
	value, ok := m.vals[key]
	return value, ok
}

// Has reports whether key exists.
func (m *OrderedMap) Has(key string) bool {
	_, ok := m.Get(key)
	return ok
}

// Keys returns the keys in insertion order.
func (m *OrderedMap) Keys() []string {
	out := make([]string, len(m.keys))
	copy(out, m.keys)
	return out
}

// Len returns the number of entries.
func (m *OrderedMap) Len() int { return len(m.keys) }

// asOrdered converts value into an *OrderedMap. Plain Go maps are accepted
// with sorted keys so the output remains deterministic.
func asOrdered(value any) (*OrderedMap, bool) {
	switch m := value.(type) {
	case *OrderedMap:
		return m, true
	case map[string]any:
		out := NewOrderedMap()
		keys := make([]string, 0, len(m))
		for k := range m {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		for _, k := range keys {
			out.Set(k, m[k])
		}
		return out, true
	case map[any]any:
		out := NewOrderedMap()
		for k, v := range m {
			ks, ok := k.(string)
			if !ok {
				return nil, false
			}
			out.Set(ks, v)
		}
		sortKeysInPlace(out) // deterministic fallback
		return out, true
	}
	return nil, false
}

func sortKeysInPlace(m *OrderedMap) {
	keys := append([]string(nil), m.keys...)
	sort.Strings(keys)
	m.keys = keys
}

func asList(value any) ([]any, bool) {
	if value == nil {
		return nil, false
	}
	if list, ok := value.([]any); ok {
		return list, true
	}
	return nil, false
}

func asInt(value any) (int, bool) {
	switch v := value.(type) {
	case int:
		return v, true
	case int64:
		return int(v), true
	case int32:
		return int(v), true
	}
	return 0, false
}

func pyString(value any) string {
	switch v := value.(type) {
	case string:
		return v
	case int:
		return strconv.Itoa(v)
	case int64:
		return strconv.FormatInt(v, 10)
	case bool:
		if v {
			return "True"
		}
		return "False"
	case nil:
		return "None"
	default:
		return fmt.Sprint(v)
	}
}

// ParseOrderedYAML decodes YAML (or JSON, which is a YAML subset) into an
// *OrderedMap while preserving key order. It is used by the CLI and tests to
// load input configurations without losing Python dict insertion order.
func ParseOrderedYAML(data []byte) (*OrderedMap, error) {
	var doc yaml.Node
	if err := yaml.Unmarshal(data, &doc); err != nil {
		return nil, &GenConfigError{Message: fmt.Sprintf("无法解析输入：%v", err)}
	}
	if len(doc.Content) == 0 {
		return NewOrderedMap(), nil
	}
	root := doc.Content[0]
	if root.Kind != yaml.MappingNode {
		return nil, &GenConfigError{Message: "输入根必须是映射"}
	}
	return yamlNodeToOrdered(root), nil
}

func yamlNodeToOrdered(node *yaml.Node) *OrderedMap {
	out := NewOrderedMap()
	for i := 0; i+1 < len(node.Content); i += 2 {
		key := node.Content[i]
		out.Set(key.Value, yamlNodeToValue(node.Content[i+1]))
	}
	return out
}

func yamlNodeToValue(node *yaml.Node) any {
	switch node.Kind {
	case yaml.MappingNode:
		return yamlNodeToOrdered(node)
	case yaml.SequenceNode:
		out := make([]any, 0, len(node.Content))
		for _, item := range node.Content {
			out = append(out, yamlNodeToValue(item))
		}
		return out
	case yaml.ScalarNode:
		switch node.Tag {
		case "!!int":
			if iv, err := strconv.ParseInt(strings.ReplaceAll(node.Value, "_", ""), 10, 64); err == nil {
				return iv
			}
		case "!!float":
			if fv, err := strconv.ParseFloat(node.Value, 64); err == nil {
				return fv
			}
		case "!!bool":
			return strings.EqualFold(node.Value, "true")
		case "!!null":
			return nil
		}
		return node.Value
	}
	return nil
}
