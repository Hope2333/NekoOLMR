// Package registry ports the gateway registry model (gateway/registry.py):
// order-preserving JSON documents, v1/v2 derivation, backup/version save
// semantics and the single-writer file lock.
package registry

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"strconv"
	"strings"
)

// ErrNotObject is returned when a registry document's top-level JSON value is
// not an object.
var ErrNotObject = errors.New("registry 顶层必须是对象")

// OrderedObject is a JSON object that preserves key insertion order, matching
// Python dict semantics (json.loads / json.dumps in gateway/registry.py).
type OrderedObject struct {
	keys []string
	vals map[string]any
}

// NewOrderedObject returns an empty ordered object.
func NewOrderedObject() *OrderedObject {
	return &OrderedObject{vals: map[string]any{}}
}

// Keys returns a copy of the key list in insertion order.
func (o *OrderedObject) Keys() []string {
	if o == nil {
		return nil
	}
	out := make([]string, len(o.keys))
	copy(out, o.keys)
	return out
}

// Len returns the number of keys.
func (o *OrderedObject) Len() int {
	if o == nil {
		return 0
	}
	return len(o.keys)
}

// Get returns the value for key (nil, false when absent).
func (o *OrderedObject) Get(key string) (any, bool) {
	if o == nil || o.vals == nil {
		return nil, false
	}
	v, ok := o.vals[key]
	return v, ok
}

// GetOrNil returns the value for key or nil when absent.
func (o *OrderedObject) GetOrNil(key string) any {
	v, _ := o.Get(key)
	return v
}

// Set stores key; new keys are appended to the order, existing keys keep
// their position. A nil value is stored (JSON null).
func (o *OrderedObject) Set(key string, val any) {
	if o.vals == nil {
		o.vals = map[string]any{}
	}
	if _, exists := o.vals[key]; !exists {
		o.keys = append(o.keys, key)
	}
	o.vals[key] = val
}

// Delete removes key, returning whether it was present.
func (o *OrderedObject) Delete(key string) bool {
	if o == nil || o.vals == nil {
		return false
	}
	if _, exists := o.vals[key]; !exists {
		return false
	}
	delete(o.vals, key)
	for i, k := range o.keys {
		if k == key {
			o.keys = append(o.keys[:i], o.keys[i+1:]...)
			break
		}
	}
	return true
}

// Clear empties the object in place (keeping the pointer identity, like
// Python dict.clear()).
func (o *OrderedObject) Clear() {
	if o == nil {
		return
	}
	o.keys = nil
	o.vals = map[string]any{}
}

// Clone returns a deep copy.
func (o *OrderedObject) Clone() *OrderedObject {
	if o == nil {
		return nil
	}
	out := NewOrderedObject()
	for _, k := range o.keys {
		out.Set(k, CloneValue(o.vals[k]))
	}
	return out
}

// CloneValue deep-copies a decoded JSON value.
func CloneValue(v any) any {
	switch t := v.(type) {
	case *OrderedObject:
		return t.Clone()
	case []any:
		out := make([]any, len(t))
		for i := range t {
			out[i] = CloneValue(t[i])
		}
		return out
	default:
		return v
	}
}

// GetObj returns the value as *OrderedObject.
func (o *OrderedObject) GetObj(key string) (*OrderedObject, bool) {
	v, ok := o.Get(key)
	if !ok || v == nil {
		return nil, false
	}
	obj, ok := v.(*OrderedObject)
	return obj, ok
}

// GetSlice returns the value as []any.
func (o *OrderedObject) GetSlice(key string) ([]any, bool) {
	v, ok := o.Get(key)
	if !ok || v == nil {
		return nil, false
	}
	s, ok := v.([]any)
	return s, ok
}

// GetString returns the value as string.
func (o *OrderedObject) GetString(key string) (string, bool) {
	v, ok := o.Get(key)
	if !ok || v == nil {
		return "", false
	}
	s, ok := v.(string)
	return s, ok
}

// GetBool returns the value as bool.
func (o *OrderedObject) GetBool(key string) (bool, bool) {
	v, ok := o.Get(key)
	if !ok || v == nil {
		return false, false
	}
	b, ok := v.(bool)
	return b, ok
}

// AsFloat converts a JSON number-ish value to float64.
func AsFloat(v any) (float64, bool) {
	switch t := v.(type) {
	case json.Number:
		f, err := t.Float64()
		if err != nil {
			return 0, false
		}
		return f, true
	case float64:
		return t, true
	case float32:
		return float64(t), true
	case int:
		return float64(t), true
	case int64:
		return float64(t), true
	case int32:
		return float64(t), true
	}
	return 0, false
}

// GetFloat returns the value as float64.
func (o *OrderedObject) GetFloat(key string) (float64, bool) {
	v, ok := o.Get(key)
	if !ok {
		return 0, false
	}
	return AsFloat(v)
}

// GetInt returns the value as int (truncating floats like Python int()).
func (o *OrderedObject) GetInt(key string) (int, bool) {
	v, ok := o.Get(key)
	if !ok {
		return 0, false
	}
	return AsInt(v)
}

// AsInt converts a JSON number-ish value to int (truncating floats).
func AsInt(v any) (int, bool) {
	switch t := v.(type) {
	case json.Number:
		if i, err := strconv.ParseInt(string(t), 10, 64); err == nil {
			return int(i), true
		}
		f, err := t.Float64()
		if err != nil {
			return 0, false
		}
		return int(f), true
	case float64:
		return int(t), true
	case int:
		return t, true
	case int64:
		return int(t), true
	}
	return 0, false
}

// parseValue reads one JSON value from dec, turning objects into
// OrderedObject and arrays into []any. Numbers stay json.Number.
func parseValue(dec *json.Decoder) (any, error) {
	tok, err := dec.Token()
	if err != nil {
		return nil, err
	}
	return parseFromToken(dec, tok)
}

func parseFromToken(dec *json.Decoder, tok json.Token) (any, error) {
	delim, isDelim := tok.(json.Delim)
	if !isDelim {
		return tok, nil
	}
	switch delim {
	case '{':
		obj := NewOrderedObject()
		for dec.More() {
			keyTok, err := dec.Token()
			if err != nil {
				return nil, err
			}
			key, ok := keyTok.(string)
			if !ok {
				return nil, fmt.Errorf("invalid object key %v", keyTok)
			}
			val, err := parseValue(dec)
			if err != nil {
				return nil, err
			}
			obj.Set(key, val)
		}
		if _, err := dec.Token(); err != nil { // consume '}'
			return nil, err
		}
		return obj, nil
	case '[':
		arr := []any{}
		for dec.More() {
			val, err := parseValue(dec)
			if err != nil {
				return nil, err
			}
			arr = append(arr, val)
		}
		if _, err := dec.Token(); err != nil { // consume ']'
			return nil, err
		}
		return arr, nil
	}
	return nil, fmt.Errorf("unexpected delimiter %q", delim)
}

// DecodeOrdered parses a JSON document into an OrderedObject.
func DecodeOrdered(r io.Reader) (*OrderedObject, error) {
	dec := json.NewDecoder(r)
	dec.UseNumber()
	val, err := parseValue(dec)
	if err != nil {
		return nil, err
	}
	if _, err := dec.Token(); err != io.EOF {
		if err == nil {
			return nil, fmt.Errorf("trailing data after JSON document")
		}
		return nil, err
	}
	obj, ok := val.(*OrderedObject)
	if !ok {
		return nil, ErrNotObject
	}
	return obj, nil
}

// DecodeOrderedBytes parses a JSON byte slice into an OrderedObject.
func DecodeOrderedBytes(b []byte) (*OrderedObject, error) {
	return DecodeOrdered(bytes.NewReader(b))
}

// encodeJSONString encodes a string like Python json.dumps(s, ensure_ascii=False):
// no HTML escaping, non-ASCII kept verbatim.
func encodeJSONString(s string) string {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	// Encode never fails for a string.
	_ = enc.Encode(s)
	out := buf.String()
	return strings.TrimSuffix(out, "\n")
}

// formatFloat renders a float64 like Python json.dumps.
func formatFloat(f float64) string {
	a := math.Abs(f)
	if a != 0 && (a < 1e-4 || a >= 1e16) {
		return strconv.FormatFloat(f, 'e', -1, 64)
	}
	s := strconv.FormatFloat(f, 'f', -1, 64)
	if !strings.ContainsAny(s, ".eE") {
		s += ".0"
	}
	return s
}

func writeIndent(b *bytes.Buffer, level int) {
	for i := 0; i < level; i++ {
		b.WriteString("  ")
	}
}

func encodeValue(b *bytes.Buffer, v any, level int) error {
	switch t := v.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		if t {
			b.WriteString("true")
		} else {
			b.WriteString("false")
		}
	case string:
		b.WriteString(encodeJSONString(t))
	case json.Number:
		b.WriteString(string(t))
	case int:
		b.WriteString(strconv.Itoa(t))
	case int64:
		b.WriteString(strconv.FormatInt(t, 10))
	case int32:
		b.WriteString(strconv.FormatInt(int64(t), 10))
	case float64:
		if math.IsNaN(t) || math.IsInf(t, 0) {
			return fmt.Errorf("unsupported float value: %v", t)
		}
		b.WriteString(formatFloat(t))
	case float32:
		b.WriteString(formatFloat(float64(t)))
	case *OrderedObject:
		if t == nil || t.Len() == 0 {
			b.WriteString("{}")
			return nil
		}
		b.WriteString("{\n")
		for i, k := range t.keys {
			writeIndent(b, level+1)
			b.WriteString(encodeJSONString(k))
			b.WriteString(": ")
			if err := encodeValue(b, t.vals[k], level+1); err != nil {
				return err
			}
			if i < len(t.keys)-1 {
				b.WriteByte(',')
			}
			b.WriteByte('\n')
		}
		writeIndent(b, level)
		b.WriteByte('}')
	case []any:
		if len(t) == 0 {
			b.WriteString("[]")
			return nil
		}
		b.WriteString("[\n")
		for i, item := range t {
			writeIndent(b, level+1)
			if err := encodeValue(b, item, level+1); err != nil {
				return err
			}
			if i < len(t)-1 {
				b.WriteByte(',')
			}
			b.WriteByte('\n')
		}
		writeIndent(b, level)
		b.WriteByte(']')
	default:
		return fmt.Errorf("unsupported JSON value type %T", v)
	}
	return nil
}

// EncodeOrdered writes obj as JSON matching
// json.dumps(obj, ensure_ascii=False, indent=2) + "\n".
func EncodeOrdered(w io.Writer, obj *OrderedObject) error {
	var b bytes.Buffer
	if err := encodeValue(&b, obj, 0); err != nil {
		return err
	}
	b.WriteByte('\n')
	_, err := w.Write(b.Bytes())
	return err
}

// MarshalOrdered returns the EncodeOrdered bytes.
func MarshalOrdered(obj *OrderedObject) ([]byte, error) {
	var b bytes.Buffer
	if err := EncodeOrdered(&b, obj); err != nil {
		return nil, err
	}
	return b.Bytes(), nil
}

// ValueEqual compares two decoded JSON values with Python-ish equality
// (numbers compare numerically, objects/slices recursively).
func ValueEqual(a, b any) bool {
	if a == nil || b == nil {
		return a == nil && b == nil || (isNil(a) && isNil(b))
	}
	if fa, ok := AsFloat(a); ok {
		if fb, ok := AsFloat(b); ok {
			return fa == fb
		}
		return false
	}
	switch ta := a.(type) {
	case string:
		tb, ok := b.(string)
		return ok && ta == tb
	case bool:
		tb, ok := b.(bool)
		return ok && ta == tb
	case *OrderedObject:
		tb, ok := b.(*OrderedObject)
		if !ok || ta.Len() != tb.Len() {
			return false
		}
		for _, k := range ta.keys {
			vb, exists := tb.Get(k)
			if !exists || !ValueEqual(ta.vals[k], vb) {
				return false
			}
		}
		return true
	case []any:
		tb, ok := b.([]any)
		if !ok || len(ta) != len(tb) {
			return false
		}
		for i := range ta {
			if !ValueEqual(ta[i], tb[i]) {
				return false
			}
		}
		return true
	default:
		return fmt.Sprintf("%v", a) == fmt.Sprintf("%v", b)
	}
}

func isNil(v any) bool {
	if v == nil {
		return true
	}
	if o, ok := v.(*OrderedObject); ok {
		return o == nil
	}
	return false
}
