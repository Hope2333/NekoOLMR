package catalog

import (
	"os"
	"path/filepath"
	"testing"

	"neko-olmr/go/internal/registry"
)

func writeTemp(t *testing.T, content string) string {
	t.Helper()
	p := filepath.Join(t.TempDir(), "data.json")
	if err := os.WriteFile(p, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
	return p
}

func TestCatalogSearch(t *testing.T) {
	cat := `{
		"openrouter": {"name":"OpenRouter","env":["OPENROUTER_API_KEY"],"models":{"gemini-2.5-pro":{"name":"Gemini 2.5 Pro","description":"agg dup","limit":{"context":1000000,"output":65536}}}},
		"google": {"name":"Google","env":["GEMINI_API_KEY","G2","G3"],"models":{
			"gemini-2.5-pro":{"name":"Gemini 2.5 Pro Native","description":"native flagship","limit":{"context":1048576,"output":65536}},
			"gemma-3":{"name":"Gemma 3","description":"small model","limit":{"context":131072,"output":8192}}
		}}
	}`
	t.Setenv("NEKO_OPENCODE_CATALOG_PATH", writeTemp(t, cat))

	res := CatalogSearch("gemini", 60, true)
	if q, _ := res.GetString("q"); q != "gemini" {
		t.Errorf("q=%q", q)
	}
	if c, _ := res.GetInt("count"); c != 1 {
		t.Fatalf("count=%d", c)
	}
	tm, _ := res.GetInt("total_matches")
	if tm != 2 {
		t.Errorf("total_matches=%d want 2", tm)
	}
	if src, _ := res.GetString("source"); src != CatalogSourceLabel {
		t.Errorf("source=%q", src)
	}
	hit, ok := res.GetSlice("items")
	if !ok || len(hit) != 1 {
		t.Fatalf("items=%v", hit)
	}
	first, ok := hit[0].(*registry.OrderedObject)
	if !ok {
		t.Fatalf("item type %T", hit[0])
	}
	if pid, _ := first.GetString("provider"); pid != "google" {
		t.Errorf("provider=%q want google", pid)
	}
	if mid, _ := first.GetString("model"); mid != "gemini-2.5-pro" {
		t.Errorf("model=%q", mid)
	}
	if hint, _ := first.GetString("key_hint"); hint != "~/.secrets/gemini-api-key" {
		t.Errorf("key_hint=%q", hint)
	}
	if envs, _ := first.GetSlice("key_env"); len(envs) != 2 || envs[0] != "GEMINI_API_KEY" || envs[1] != "G2" {
		t.Errorf("key_env=%v", envs)
	}
	if ctx, ok := registry.AsInt(first.GetOrNil("ctx")); !ok || ctx != 1048576 {
		t.Errorf("ctx=%v", first.GetOrNil("ctx"))
	}
	// dedupe=false keeps both, ranked native first.
	res = CatalogSearch("gemini", 60, false)
	if c, _ := res.GetInt("count"); c != 2 {
		t.Errorf("dedupe=false count=%d want 2", c)
	}
	// limit truncation.
	res = CatalogSearch("", 1, false)
	if c, _ := res.GetInt("count"); c != 1 {
		t.Errorf("limit=1 count=%d", c)
	}
	if tr, _ := res.GetBool("truncated"); !tr {
		t.Errorf("expected truncated=true")
	}
	// no matches.
	res = CatalogSearch("zzzz-nope", 60, true)
	if c, _ := res.GetInt("count"); c != 0 {
		t.Errorf("no-match count=%d", c)
	}
}

func TestCatalogMissingFile(t *testing.T) {
	t.Setenv("NEKO_OPENCODE_CATALOG_PATH", filepath.Join(t.TempDir(), "nope.json"))
	res := CatalogSearch("gemini", 60, true)
	if c, _ := res.GetInt("count"); c != 0 {
		t.Errorf("count=%d want 0", c)
	}
	if items, _ := res.GetSlice("items"); len(items) != 0 {
		t.Errorf("items=%v", items)
	}
}

func TestCostDB(t *testing.T) {
	tmp := writeTemp(t, `{"entries":{"DeepSeek/V3.1":[{"currency":"USD","input":1.0,"output":2.0,"cache_read":0.1,"cache_write":0.2}],"gpt-4o":[{"currency":"CNY","input":5.0,"output":15.0}]}}`)
	t.Setenv("NEKO_MODEL_COSTS_PATH", tmp)
	if n := CostDBEntries(); n != 2 {
		t.Errorf("CostDBEntries=%d want 2", n)
	}
	rate := 7.0
	matches := ModelCostMatch("DeepSeek/V3.1", 10, &rate)
	if len(matches) != 2 {
		t.Fatalf("matches len=%d want 2 (usd + derived cny): %v", len(matches), matches)
	}
	first, _ := matches[0].(*registry.OrderedObject)
	if id, _ := first.GetString("id"); id != "DeepSeek/V3.1" {
		t.Errorf("id=%q", id)
	}
	if m, _ := first.GetString("match"); m != "exact" {
		t.Errorf("match=%q want exact", m)
	}
	if in, _ := registry.AsFloat(first.GetOrNil("input")); in != 1.0 {
		t.Errorf("input=%v", in)
	}
	derived, _ := matches[1].(*registry.OrderedObject)
	if c, _ := derived.GetString("currency"); c != "CNY" {
		t.Errorf("derived currency=%q", c)
	}
	if d, _ := derived.GetBool("derived"); !d {
		t.Errorf("derived flag false")
	}
	if in, _ := registry.AsFloat(derived.GetOrNil("input")); in != 7.0 {
		t.Errorf("derived input=%v want 7", in)
	}
	// CNY-native entry: no derived row.
	matches = ModelCostMatch("gpt-4o", 10, &rate)
	if len(matches) != 1 {
		t.Fatalf("gpt-4o matches=%d want 1: %v", len(matches), matches)
	}
	// no rate: no derived row.
	if m := ModelCostMatch("DeepSeek/V3.1", 10, nil); len(m) != 1 {
		t.Errorf("nil rate matches=%d want 1", len(m))
	}
	// nonsense query.
	if m := ModelCostMatch("qwzzxx", 10, &rate); len(m) != 0 {
		t.Errorf("nonsense matches=%v", m)
	}
}

func TestBillingAndResponse(t *testing.T) {
	b := BillingFromSettings(map[string]any{"billing_currency": "CNY", "fx_usd_cny": 7.2})
	if b.Currency != "CNY" || b.Symbol != "¥" || b.Rate != 7.2 || b.USDToCNY == nil || *b.USDToCNY != 7.2 {
		t.Errorf("billing=%+v", b)
	}
	def := BillingFromSettings(map[string]any{})
	if def.Currency != "USD" || def.Symbol != "$" || def.Rate != 1.0 || def.USDToCNY != nil {
		t.Errorf("default billing=%+v", def)
	}
	t.Setenv("NEKO_MODEL_COSTS_PATH", writeTemp(t, `{"entries":{}}`))
	resp := CostDBResponse("abc", 10, b)
	for _, k := range []string{"query", "count", "matches", "entries", "billing"} {
		if _, ok := resp.Get(k); !ok {
			t.Errorf("response missing %s", k)
		}
	}
}

func TestEmbeddedCostDB(t *testing.T) {
	if CostDBEntries() < 100 {
		t.Errorf("embedded cost DB entries=%d want >100", CostDBEntries())
	}
}
