package bluegraph

import (
	"fmt"
	"os"
	"testing"

	"neko-olmr/go/internal/registry"
)

func roundTrip(v any) any {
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
			out[i] = roundTrip(t[i])
		}
		return out
	default:
		return v
	}
}

// orderedEqual compares two JSON value trees requiring identical object key order.
func orderedEqual(want, got any) string {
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
			if m := orderedEqual(w.GetOrNil(wk[i]), g.GetOrNil(gk[i])); m != "" {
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
			if m := orderedEqual(w[i], g[i]); m != "" {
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

func TestPresetsAndGraphsMatchPythonGoldens(t *testing.T) {
	raw, err := os.ReadFile("testdata/goldens.json")
	if err != nil {
		t.Fatalf("read goldens: %v", err)
	}
	doc, err := registry.DecodeOrderedBytes(raw)
	if err != nil {
		t.Fatalf("decode goldens: %v", err)
	}
	cases, _ := doc.GetSlice("cases")
	if len(cases) == 0 {
		t.Fatal("no golden cases")
	}
	for _, c := range cases {
		obj, ok := c.(*registry.OrderedObject)
		if !ok {
			t.Fatalf("bad case entry %T", c)
		}
		name, _ := obj.GetString("name")
		kind, _ := obj.GetString("kind")
		switch kind {
		case "preset":
			key, _ := obj.GetString("key")
			expectObj, _ := obj.GetObj("expect")
			expect := roundTrip(expectObj.GetOrNil("graph"))
			got := roundTrip(PresetGraph(key))
			if msg := orderedEqual(expect, got); msg != "" {
				t.Errorf("%s: %s", name, msg)
			}
		case "graph":
			gobj, _ := obj.GetObj("graph")
			cleanWant := roundTrip(obj.GetOrNil("clean"))
			errWant, _ := obj.GetString("validate_error")
			clean, errMsg := ValidateGraph(gobj)
			if errMsg != errWant {
				t.Errorf("%s: validate error want=%q got=%q", name, errWant, errMsg)
				continue
			}
			if msg := orderedEqual(cleanWant, roundTrip(clean)); msg != "" {
				t.Errorf("%s: clean graph: %s", name, msg)
			}
			compileWant := obj.GetOrNil("compile")
			if compileWant == nil {
				continue
			}
			cwObj, ok := compileWant.(*registry.OrderedObject)
			if !ok {
				t.Fatalf("%s: compile expectation not object", name)
			}
			okWant, _ := cwObj.GetBool("ok")
			out, cErr := CompileGraph(clean)
			if !okWant {
				if cErr == "" {
					t.Errorf("%s: expected compile error, got none", name)
				}
				continue
			}
			if cErr != "" {
				t.Errorf("%s: unexpected compile error: %s", name, cErr)
				continue
			}
			if msg := orderedEqual(roundTrip(cwObj.GetOrNil("out")), roundTrip(out)); msg != "" {
				t.Errorf("%s: compile out: %s", name, msg)
			}
		default:
			t.Fatalf("unknown case kind %q", kind)
		}
	}
}

func TestPresetGraphFivePresetsNonEmpty(t *testing.T) {
	for _, k := range []string{"instant", "accelerate", "hedged", "backoff", "off"} {
		g := PresetGraph(k)
		if g == nil {
			t.Fatalf("preset %s nil", k)
		}
		if _, ok := g.GetSlice("nodes"); !ok {
			t.Fatalf("preset %s missing nodes", k)
		}
	}
}
