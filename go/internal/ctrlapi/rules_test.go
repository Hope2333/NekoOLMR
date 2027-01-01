package ctrlapi

import (
	"encoding/json"
	"strings"
	"testing"

	"neko-olmr/go/internal/registry"
)

func TestRulesGet(t *testing.T) {
	_, ts := newTestServer(t, v2Fixture)
	resp, body := doReq(t, "GET", ts.URL+"/api/ui/rules", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("GET: %d %s", resp.StatusCode, body)
	}
	var out struct {
		OK        bool                        `json:"ok"`
		Global    map[string]any              `json:"global"`
		Defaults  map[string][]map[string]any `json:"defaults"`
		Providers map[string]map[string]any   `json:"providers"`
		Presets   map[string]map[string]any   `json:"presets"`
		Client    string                      `json:"client_note"`
	}
	if err := json.Unmarshal(body, &out); err != nil {
		t.Fatal(err)
	}
	if !out.OK || out.Client == "" {
		t.Fatalf("basic: %s", body)
	}
	for _, name := range []string{"instant", "hedged", "accelerate", "backoff", "off"} {
		if _, ok := out.Presets[name]; !ok {
			t.Fatalf("missing preset %s: %s", name, body)
		}
	}
	if len(out.Defaults["rate_limit"]) != 3 {
		t.Fatalf("defaults rate_limit: %s", body)
	}
	p, ok := out.Providers["prov"]
	if !ok {
		t.Fatalf("providers: %s", body)
	}
	if p["preset"] != "" || p["id"] != "prov" {
		t.Fatalf("provider entry: %s", body)
	}
	src, _ := p["sources"].(map[string]any)
	if src["retry"] != "default" || src["limits"] != "default" || src["notify"] != "default" {
		t.Fatalf("sources: %s", body)
	}
	co, _ := p["child_overrides"].(map[string]any)
	if co["retry"] != float64(0) || co["limits"] != float64(0) {
		t.Fatalf("child_overrides: %s", body)
	}
}

func TestRulesPostApplyAndSetProvider(t *testing.T) {
	srv, ts := newTestServer(t, v2Fixture)
	// Seed child + global model overrides to verify cleanup semantics.
	provs, _ := srv.Reg.Data.GetObj("providers")
	prov, _ := provs.GetObj("prov")
	children, _ := prov.GetObj("models")
	m1, _ := children.GetObj("m1")
	m1.Set("retry", orderedKV("max", 9))

	resp, body := postJSON(t, ts.URL+"/api/ui/rules", `{"op":"apply","provider":"prov","preset":"instant"}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"preset":"instant"`) {
		t.Fatalf("apply: %d %s", resp.StatusCode, body)
	}
	if _, ok := m1.Get("retry"); ok {
		t.Fatal("child retry should be removed")
	}

	resp, body = postJSON(t, ts.URL+"/api/ui/rules",
		`{"op":"set-provider","provider":"prov","retry":{"max":2,"on":{"rate_limit":[{"kind":"retry","wait_ms":250}]}},"limits":{"rpm":5}}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"preset":"backoff"`) {
		t.Fatalf("set-provider: %d %s", resp.StatusCode, body)
	}
	rv, _ := prov.GetObj("retry")
	if got := pyStrAny(rv.GetOrNil("max")); got != "2" {
		t.Fatalf("retry max: %s", body)
	}
	lv, _ := prov.GetObj("limits")
	if got := pyStrAny(lv.GetOrNil("rpm")); got != "5" {
		t.Fatalf("limits rpm: %s", body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/rules", `{"op":"set-provider","provider":"prov"}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "retry 与 limits 至少给一项") {
		t.Fatalf("empty set-provider: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/rules",
		`{"op":"set-provider","provider":"prov","retry":{"max":-2}}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "retry.max 必须 >= -1（-1 表示不限）") {
		t.Fatalf("bad retry: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/rules",
		`{"op":"set-provider","provider":"prov","limits":{"rpm":-1}}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "limits.rpm 必须 >= 0") {
		t.Fatalf("bad limits: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/rules", `{"op":"clear-provider","provider":"prov"}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"preset":""`) {
		t.Fatalf("clear: %d %s", resp.StatusCode, body)
	}
	if _, ok := prov.Get("retry"); ok {
		t.Fatal("provider retry should be cleared")
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/rules", `{"op":"apply","provider":"prov","preset":"nope"}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "未知预设: nope") {
		t.Fatalf("bad preset: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/rules", `{"op":"apply","provider":"nope","preset":"off"}`)
	if resp.StatusCode != 404 || !strings.Contains(string(body), "未知提供者: nope") {
		t.Fatalf("bad provider: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/rules", `{"op":"bogus","provider":"prov"}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "未知 op: bogus") {
		t.Fatalf("unknown op: %d %s", resp.StatusCode, body)
	}
}

func TestRulesValidationHelpers(t *testing.T) {
	if p := presetOf(orderedKV("hedge", orderedKV("n", 4, "delay_ms", 320, "adaptive", false))); p != "hedged" {
		t.Fatalf("hedged preset = %q", p)
	}
	if p := presetOf(orderedKV("hedge", orderedKV("adaptive", true))); p != "accelerate" {
		t.Fatalf("accelerate preset = %q", p)
	}
	if _, msg := validateRetryPayload(map[string]any{"hedge": map[string]any{"n": 9}}); msg != "retry.hedge.n 必须在 2..4" {
		t.Fatalf("hedge msg = %q", msg)
	}
	if _, msg := validateRetryPayload(map[string]any{"on": map[string]any{"bogus": []any{}}}); msg != "未知错误类: bogus" {
		t.Fatalf("class msg = %q", msg)
	}
	if _, msg := validateLimitsPayload(map[string]any{"tpm": "abc"}); msg != "limits.tpm 必须是整数" {
		t.Fatalf("limits msg = %q", msg)
	}
}

func TestRulesReadOnly(t *testing.T) {
	srv, ts := newTestServer(t, v2Fixture)
	srv.Reg.SetReadOnly(true)
	resp, body := postJSON(t, ts.URL+"/api/ui/rules", `{"op":"clear-provider","provider":"prov"}`)
	if resp.StatusCode != 409 {
		t.Fatalf("readonly: %d %s", resp.StatusCode, body)
	}
	resp, body = doReq(t, "GET", ts.URL+"/api/ui/rules", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("readonly GET: %d %s", resp.StatusCode, body)
	}
}

var _ = registry.NewOrderedObject
