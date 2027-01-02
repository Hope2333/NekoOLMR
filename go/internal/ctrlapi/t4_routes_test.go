package ctrlapi

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"neko-olmr/go/internal/registry"
)

// TestT4RoutesHaveHandlers asserts the 9 T4 routes resolve to real handlers
// (none returns the 501 placeholder).
func TestT4RoutesHaveHandlers(t *testing.T) {
	t4 := []contractRoute{
		{"GET", "/api/ui/blueprints"},
		{"POST", "/api/ui/blueprints"},
		{"GET", "/api/ui/config/schema"},
		{"GET", "/api/ui/config/handbook"},
		{"POST", "/api/ui/config/lint"},
		{"POST", "/api/ui/config/complete"},
		{"GET", "/api/ui/opencode-catalog"},
		{"GET", "/api/ui/model-cost-db"},
		{"GET", "/api/ui/about"},
	}
	_, ts := newTestServer(t, v2Fixture)
	for _, r := range t4 {
		url := ts.URL + r.Path
		var resp *httpResponse
		if r.Method == "GET" {
			resp = doGet(t, url)
		} else {
			resp = doPost(t, url)
		}
		if resp.status == 501 {
			t.Fatalf("%s %s still returns 501", r.Method, r.Path)
		}
		if resp.status >= 500 {
			t.Fatalf("%s %s status=%d body=%s", r.Method, r.Path, resp.status, resp.body)
		}
	}
}

func decodeT4(t *testing.T, body []byte) *registry.OrderedObject {
	t.Helper()
	o, err := registry.DecodeOrderedBytes(body)
	if err != nil {
		t.Fatalf("decode response %s: %v", body, err)
	}
	return o
}

func TestBlueprintsRoutes(t *testing.T) {
	srv, ts := newTestServer(t, v2Fixture)

	resp, body := doReq(t, "GET", ts.URL+"/api/ui/blueprints", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("GET blueprints status=%d body=%s", resp.StatusCode, body)
	}
	o := decodeT4(t, body)
	bps, _ := o.GetSlice("blueprints")
	if len(bps) != 6 {
		t.Fatalf("builtin blueprints=%d want 6", len(bps))
	}
	presets, _ := o.GetObj("presets")
	if presets == nil || presets.Len() != 5 {
		t.Fatalf("presets=%v", presets)
	}
	if pg, _ := o.GetObj("preset_graphs"); pg == nil || pg.Len() != 5 {
		t.Fatalf("preset_graphs=%v", pg)
	}

	// validate ok
	resp, body = postJSON(t, ts.URL+"/api/ui/blueprints", `{"op":"validate","spec":{"retry":{"max":2}}}`)
	if resp.StatusCode != 200 {
		t.Fatalf("validate status=%d body=%s", resp.StatusCode, body)
	}
	if okv, _ := decodeT4(t, body).GetBool("ok"); !okv {
		t.Fatalf("validate ok=false body=%s", body)
	}
	// validate bad
	resp, body = postJSON(t, ts.URL+"/api/ui/blueprints", `{"op":"validate","spec":{"retry":{"max":-2}}}`)
	if resp.StatusCode != 400 {
		t.Fatalf("validate bad status=%d want 400 body=%s", resp.StatusCode, body)
	}
	if okv, _ := decodeT4(t, body).GetBool("ok"); okv {
		t.Fatalf("validate bad ok=true body=%s", body)
	}

	// save user blueprint
	resp, body = postJSON(t, ts.URL+"/api/ui/blueprints", `{"op":"save","name":"My BP","hint":"hi","spec":{"retry":{"max":2}}}`)
	if resp.StatusCode != 200 {
		t.Fatalf("save status=%d body=%s", resp.StatusCode, body)
	}
	so := decodeT4(t, body)
	if id, _ := so.GetString("id"); id != "my-bp" {
		t.Fatalf("save id=%q body=%s", id, body)
	}
	bp, _ := so.GetObj("blueprint")
	if bp == nil {
		t.Fatalf("save missing blueprint: %s", body)
	}
	if _, has := bp.Get("applied_to"); has {
		t.Fatalf("save blueprint view must not include applied_to: %s", body)
	}

	// builtin cannot be deleted / overridden
	resp, body = postJSON(t, ts.URL+"/api/ui/blueprints", `{"op":"delete","id":"instant"}`)
	if resp.StatusCode != 400 {
		t.Fatalf("delete builtin status=%d body=%s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/blueprints", `{"op":"save","id":"instant","name":"x","spec":{}}`)
	if resp.StatusCode != 400 {
		t.Fatalf("override builtin status=%d body=%s", resp.StatusCode, body)
	}

	// apply-provider
	resp, body = postJSON(t, ts.URL+"/api/ui/blueprints", `{"op":"apply-provider","blueprint":"my-bp","name":"prov"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("apply-provider status=%d body=%s", resp.StatusCode, body)
	}
	ao := decodeT4(t, body)
	if at, _ := ao.GetString("applied_to"); at != "provider:prov" {
		t.Fatalf("applied_to=%q body=%s", at, body)
	}
	provs, _ := srv.Reg.Data.GetObj("providers")
	prov, _ := provs.GetObj("prov")
	if bpn, _ := prov.GetString("blueprint"); bpn != "my-bp" {
		t.Fatalf("provider blueprint=%q", bpn)
	}
	if r, _ := prov.GetObj("retry"); r == nil {
		t.Fatalf("provider retry not applied")
	}

	// GET now shows 7 views with applied_to
	resp, body = doReq(t, "GET", ts.URL+"/api/ui/blueprints", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("GET2 status=%d", resp.StatusCode)
	}
	bps2, _ := decodeT4(t, body).GetSlice("blueprints")
	if len(bps2) != 7 {
		t.Fatalf("blueprints after save=%d want 7", len(bps2))
	}

	// apply missing blueprint -> 404
	resp, body = postJSON(t, ts.URL+"/api/ui/blueprints", `{"op":"apply-provider","blueprint":"nope","name":"prov"}`)
	if resp.StatusCode != 404 {
		t.Fatalf("apply missing bp status=%d body=%s", resp.StatusCode, body)
	}

	// delete user blueprint
	resp, body = postJSON(t, ts.URL+"/api/ui/blueprints", `{"op":"delete","id":"my-bp"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("delete user status=%d body=%s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/blueprints", `{"op":"delete","id":"my-bp"}`)
	if resp.StatusCode != 404 {
		t.Fatalf("delete missing status=%d body=%s", resp.StatusCode, body)
	}

	// unknown op
	resp, body = postJSON(t, ts.URL+"/api/ui/blueprints", `{"op":"bogus"}`)
	if resp.StatusCode != 400 {
		t.Fatalf("unknown op status=%d body=%s", resp.StatusCode, body)
	}
}

func TestBlueprintsReadOnly(t *testing.T) {
	srv, ts := newTestServer(t, v2Fixture)
	srv.Reg.SetReadOnly(true)
	resp, body := postJSON(t, ts.URL+"/api/ui/blueprints", `{"op":"save","name":"X"}`)
	if resp.StatusCode != 409 {
		t.Fatalf("readonly save status=%d want 409 body=%s", resp.StatusCode, body)
	}
	// validate is read-only-safe and still works
	resp, body = postJSON(t, ts.URL+"/api/ui/blueprints", `{"op":"validate","spec":{"retry":{"max":1}}}`)
	if resp.StatusCode != 200 {
		t.Fatalf("readonly validate status=%d body=%s", resp.StatusCode, body)
	}
}

func TestConfigRoutes(t *testing.T) {
	_, ts := newTestServer(t, v2Fixture)

	resp, body := doReq(t, "GET", ts.URL+"/api/ui/config/schema", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("schema status=%d body=%s", resp.StatusCode, body)
	}
	so := decodeT4(t, body)
	for _, k := range []string{"fields", "error_classes", "action_kinds", "node_types", "presets"} {
		if v := so.GetOrNil(k); v == nil {
			t.Fatalf("schema missing %s: %s", k, body)
		}
	}

	resp, body = doReq(t, "GET", ts.URL+"/api/ui/config/handbook?key=retry", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("handbook status=%d body=%s", resp.StatusCode, body)
	}
	ho := decodeT4(t, body)
	if f, _ := ho.GetBool("found"); !f {
		t.Fatalf("handbook retry found=false: %s", body)
	}
	resp, body = doReq(t, "GET", ts.URL+"/api/ui/config/handbook", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("handbook empty status=%d body=%s", resp.StatusCode, body)
	}
	if f, _ := decodeT4(t, body).GetBool("found"); !f {
		t.Fatalf("handbook empty found=false: %s", body)
	}

	resp, body = postJSON(t, ts.URL+"/api/ui/config/lint", `{"text":"{\"retry\":{\"max\":2}}"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("lint valid status=%d body=%s", resp.StatusCode, body)
	}
	lo := decodeT4(t, body)
	if okv, _ := lo.GetBool("ok"); !okv {
		t.Fatalf("lint valid ok=false: %s", body)
	}

	resp, body = postJSON(t, ts.URL+"/api/ui/config/lint", `{"text":"{\"retry\": {"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("lint syntax status=%d body=%s", resp.StatusCode, body)
	}
	lo = decodeT4(t, body)
	if okv, _ := lo.GetBool("ok"); okv {
		t.Fatalf("lint syntax ok=true: %s", body)
	}

	// deep nesting -> 400 recursion guard
	deep := `{"retry":` + strings.Repeat("[", 1000) + "0" + strings.Repeat("]", 1000) + "}"
	payload, _ := json.Marshal(map[string]string{"text": deep})
	resp, body = doReq(t, "POST", ts.URL+"/api/ui/config/lint", "application/json", payload, nil)
	if resp.StatusCode != 400 {
		t.Fatalf("lint deep status=%d want 400 body=%s", resp.StatusCode, body[:200])
	}
	do := decodeT4(t, body)
	if okv, _ := do.GetBool("ok"); okv {
		t.Fatalf("lint deep ok=true")
	}
	diags, _ := do.GetSlice("diagnostics")
	if len(diags) != 1 {
		t.Fatalf("lint deep diagnostics=%d", len(diags))
	}
	d0, _ := diags[0].(*registry.OrderedObject)
	if msg, _ := d0.GetString("message"); !strings.Contains(msg, "配置嵌套过深") {
		t.Fatalf("lint deep message=%q", msg)
	}

	pre := `{"retry": {"on": {"rate_limit": [{"kind": "`
	cp, _ := json.Marshal(map[string]any{"text": pre, "pos": len(pre)})
	resp, body = doReq(t, "POST", ts.URL+"/api/ui/config/complete", "application/json", cp, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("complete status=%d body=%s", resp.StatusCode, body)
	}
	co := decodeT4(t, body)
	items, _ := co.GetSlice("items")
	if len(items) == 0 {
		t.Fatalf("complete items empty: %s", body)
	}
	found := false
	for _, it := range items {
		io, _ := it.(*registry.OrderedObject)
		if l, _ := io.GetString("label"); l == "retry" {
			if k, _ := io.GetString("kind"); k != "action" {
				t.Fatalf("complete retry kind=%q want action", k)
			}
			found = true
		}
	}
	if !found {
		t.Fatalf("complete missing retry action: %s", body)
	}
}

func TestCatalogRoute(t *testing.T) {
	catalogPath := filepath.Join(t.TempDir(), "models.json")
	fixture := `{"openrouter":{"name":"OpenRouter","env":["OPENROUTER_API_KEY","X","Z"],"models":{"dup-model":{"name":"Dup","limit":{"context":100000,"output":1000},"description":"dupe"}}},"google":{"name":"Google","env":["GEMINI_API_KEY"],"models":{"gemma-3":{"name":"Gemma 3","limit":{"context":131072,"output":8192},"description":"gemma"}}}}`
	if err := os.WriteFile(catalogPath, []byte(fixture), 0o644); err != nil {
		t.Fatal(err)
	}
	t.Setenv("NEKO_OPENCODE_CATALOG_PATH", catalogPath)
	_, ts := newTestServer(t, v2Fixture)

	resp, body := doReq(t, "GET", ts.URL+"/api/ui/opencode-catalog?q=gemma", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("catalog status=%d body=%s", resp.StatusCode, body)
	}
	o := decodeT4(t, body)
	if c, _ := o.GetInt("count"); c != 1 {
		t.Fatalf("count=%d body=%s", c, body)
	}
	items, _ := o.GetSlice("items")
	it, _ := items[0].(*registry.OrderedObject)
	if p, _ := it.GetString("provider"); p != "google" {
		t.Fatalf("provider=%q", p)
	}
	if ctx, _ := registry.AsInt(it.GetOrNil("ctx")); ctx != 131072 {
		t.Fatalf("ctx=%v", it.GetOrNil("ctx"))
	}

	// missing catalog file -> empty, no crash
	t.Setenv("NEKO_OPENCODE_CATALOG_PATH", filepath.Join(t.TempDir(), "missing.json"))
	resp, body = doReq(t, "GET", ts.URL+"/api/ui/opencode-catalog", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("missing catalog status=%d body=%s", resp.StatusCode, body)
	}
	if c, _ := decodeT4(t, body).GetInt("count"); c != 0 {
		t.Fatalf("missing count=%d", c)
	}
}

func TestModelCostDBRoute(t *testing.T) {
	_, ts := newTestServer(t, v2Fixture)
	resp, body := doReq(t, "GET", ts.URL+"/api/ui/model-cost-db?q=gpt-4o", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("costdb status=%d body=%s", resp.StatusCode, body)
	}
	o := decodeT4(t, body)
	matches, _ := o.GetSlice("matches")
	if len(matches) == 0 {
		t.Fatalf("matches empty: %s", body)
	}
	m0, _ := matches[0].(*registry.OrderedObject)
	if id, _ := m0.GetString("id"); id != "gpt-4o" {
		t.Fatalf("match id=%q", id)
	}
	bill, _ := o.GetObj("billing")
	if cur, _ := bill.GetString("currency"); cur != "USD" {
		t.Fatalf("billing currency=%q", cur)
	}
	if _, has := bill.Get("usd_to_cny"); !has {
		t.Fatalf("billing missing usd_to_cny")
	}
}

func TestAboutRoute(t *testing.T) {
	_, ts := newTestServer(t, v2Fixture)
	resp, body := doReq(t, "GET", ts.URL+"/api/ui/about", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("about status=%d body=%s", resp.StatusCode, body)
	}
	o := decodeT4(t, body)
	if n, _ := o.GetString("name"); n != "NekoOLMR" {
		t.Fatalf("name=%q", n)
	}
	for _, k := range []string{"version", "git", "patches", "uncommitted", "runtime"} {
		if o.GetOrNil(k) == nil {
			t.Fatalf("about missing %s: %s", k, body)
		}
	}
	rt, _ := o.GetObj("runtime")
	if rt == nil {
		t.Fatalf("runtime not obj")
	}
	if _, has := rt.Get("python"); !has {
		t.Fatalf("runtime missing python key")
	}
	if py := rt.GetOrNil("python"); py != nil {
		t.Fatalf("runtime.python=%v want null", py)
	}
	if g, _ := rt.GetString("go"); g == "" {
		t.Fatalf("runtime.go empty")
	}
	if u, ok := registry.AsInt(rt.GetOrNil("uptime_s")); !ok || u < 0 {
		t.Fatalf("runtime.uptime_s=%v", rt.GetOrNil("uptime_s"))
	}
}
