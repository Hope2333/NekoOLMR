package configapi

import (
	"fmt"
	"os"
	"strings"
	"testing"

	"neko-olmr/go/internal/registry"
)

func cfRoundTrip(v any) any {
	switch t := v.(type) {
	case *registry.OrderedObject:
		if t == nil {
			return nil
		}
		bs, err := registry.MarshalOrdered(t)
		if err != nil {
			panic(err)
		}
		o, err := registry.DecodeOrderedBytes(bs)
		if err != nil {
			panic(err)
		}
		return o
	case []any:
		out := make([]any, len(t))
		for i := range t {
			out[i] = cfRoundTrip(t[i])
		}
		return out
	default:
		return v
	}
}

func cfOrderedEqual(want, got any) string {
	switch w := want.(type) {
	case *registry.OrderedObject:
		g, ok := got.(*registry.OrderedObject)
		if !ok {
			return fmt.Sprintf("type mismatch: want object, got %T", got)
		}
		wk, gk := w.Keys(), g.Keys()
		if len(wk) != len(gk) {
			return fmt.Sprintf("key count want=%v got=%v", wk, gk)
		}
		for i := range wk {
			if wk[i] != gk[i] {
				return fmt.Sprintf("key order want=%v got=%v", wk, gk)
			}
			if m := cfOrderedEqual(w.GetOrNil(wk[i]), g.GetOrNil(gk[i])); m != "" {
				return wk[i] + ": " + m
			}
		}
		return ""
	case []any:
		g, ok := got.([]any)
		if !ok {
			return fmt.Sprintf("type mismatch: want array, got %T", got)
		}
		if len(w) != len(g) {
			return fmt.Sprintf("array len want=%d got=%d", len(w), len(g))
		}
		for i := range w {
			if m := cfOrderedEqual(w[i], g[i]); m != "" {
				return fmt.Sprintf("[%d]: %s", i, m)
			}
		}
		return ""
	default:
		if !registry.ValueEqual(want, got) {
			return fmt.Sprintf("value mismatch want=%#v got=%#v", want, got)
		}
		return ""
	}
}

func loadCFGoldens(t *testing.T) *registry.OrderedObject {
	t.Helper()
	raw, err := os.ReadFile("testdata/goldens.json")
	if err != nil {
		t.Fatalf("read goldens: %v", err)
	}
	doc, err := registry.DecodeOrderedBytes(raw)
	if err != nil {
		t.Fatalf("decode goldens: %v", err)
	}
	return doc
}

func TestSchemaViewMatchesPythonGolden(t *testing.T) {
	doc := loadCFGoldens(t)
	want := cfRoundTrip(doc.GetOrNil("schema"))
	if msg := cfOrderedEqual(want, cfRoundTrip(SchemaView())); msg != "" {
		t.Fatalf("schema_view: %s", msg)
	}
}

func TestHandbookMatchesPythonGolden(t *testing.T) {
	doc := loadCFGoldens(t)
	items, _ := doc.GetSlice("handbooks")
	if len(items) == 0 {
		t.Fatal("no handbook goldens")
	}
	for _, it := range items {
		o, ok := it.(*registry.OrderedObject)
		if !ok {
			t.Fatalf("bad handbook golden %T", it)
		}
		key, _ := o.GetString("key")
		want := cfRoundTrip(o.GetOrNil("expect"))
		if msg := cfOrderedEqual(want, cfRoundTrip(Handbook(key))); msg != "" {
			t.Errorf("handbook(%q): %s", key, msg)
		}
	}
}

func TestCompleteMatchesPythonGolden(t *testing.T) {
	doc := loadCFGoldens(t)
	items, _ := doc.GetSlice("completes")
	if len(items) == 0 {
		t.Fatal("no complete goldens")
	}
	for _, it := range items {
		o, ok := it.(*registry.OrderedObject)
		if !ok {
			t.Fatalf("bad complete golden %T", it)
		}
		name, _ := o.GetString("name")
		text, _ := o.GetString("text")
		pos, _ := o.GetInt("pos")
		want := cfRoundTrip(o.GetOrNil("expect"))
		if msg := cfOrderedEqual(want, cfRoundTrip(Complete(text, pos))); msg != "" {
			t.Errorf("complete(%s, %d): %s", name, pos, msg)
		}
	}
}

func TestLintMatchesPythonGolden(t *testing.T) {
	doc := loadCFGoldens(t)
	items, _ := doc.GetSlice("lints")
	if len(items) == 0 {
		t.Fatal("no lint goldens")
	}
	for _, it := range items {
		o, ok := it.(*registry.OrderedObject)
		if !ok {
			t.Fatalf("bad lint golden %T", it)
		}
		name, _ := o.GetString("name")
		text, _ := o.GetString("text")
		want := cfRoundTrip(o.GetOrNil("expect"))
		res := Lint(text)
		if res.TooDeep {
			t.Errorf("lint(%s): unexpected TooDeep", name)
			continue
		}
		if msg := cfOrderedEqual(want, cfRoundTrip(res.Body)); msg != "" {
			t.Errorf("lint(%s): %s", name, msg)
		}
	}
}

func TestLintTooDeepFlag(t *testing.T) {
	deep := `{"a":` + strings.Repeat("[", 2000) + strings.Repeat("]", 2000) + "}"
	res := Lint(deep)
	if !res.TooDeep {
		t.Fatalf("expected TooDeep for deeply nested config, got body=%v", res.Body)
	}
	// A moderate nesting must not trip the guard.
	ok := Lint(`{"retry": {"max": 1}}`)
	if ok.TooDeep {
		t.Fatal("shallow config flagged TooDeep")
	}
}
