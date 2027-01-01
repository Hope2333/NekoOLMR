package ctrlapi

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestProvidersGetV2(t *testing.T) {
	_, ts := newTestServer(t, v2Fixture)
	resp, body := doReq(t, "GET", ts.URL+"/api/ui/providers", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("status=%d body=%s", resp.StatusCode, body)
	}
	var out struct {
		Providers map[string]struct {
			Enabled       bool           `json:"enabled"`
			Builtin       bool           `json:"builtin"`
			ProviderGroup string         `json:"provider_group"`
			Health        any            `json:"health"`
			Models        map[string]any `json:"models"`
		} `json:"providers"`
		Count  int   `json:"count"`
		Groups []any `json:"groups"`
	}
	if err := json.Unmarshal(body, &out); err != nil {
		t.Fatal(err)
	}
	if out.Count != 1 {
		t.Fatalf("count: %s", body)
	}
	p, ok := out.Providers["prov"]
	if !ok {
		t.Fatalf("missing prov: %s", body)
	}
	if !p.Enabled || p.Builtin || p.ProviderGroup != "" || p.Health != nil {
		t.Fatalf("provider fields: %s", body)
	}
	m1, ok := p.Models["m1"].(map[string]any)
	if !ok {
		t.Fatalf("missing m1: %s", body)
	}
	if _, ok := m1["overrides"].([]any); !ok {
		t.Fatalf("m1 overrides not array: %s", body)
	}
	if out.Groups == nil {
		t.Fatalf("groups should be [] not null: %s", body)
	}
}

func TestProvidersGroupsAndDisplay(t *testing.T) {
	_, ts := newTestServer(t, v2Fixture)
	resp, body := postJSON(t, ts.URL+"/api/ui/providers", `{"op":"add-group","name":"g1"}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"name":"g1"`) {
		t.Fatalf("add-group: %d %s", resp.StatusCode, body)
	}
	var addResp struct {
		Group struct {
			ID string `json:"id"`
		} `json:"group"`
	}
	if err := json.Unmarshal(body, &addResp); err != nil || addResp.Group.ID == "" {
		t.Fatalf("add-group id: %s", body)
	}
	gid := addResp.Group.ID
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"add-group"}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "name 必填") {
		t.Fatalf("add-group empty: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"set-group","name":"prov","group":"`+gid+`"}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"group":"`+gid+`"`) {
		t.Fatalf("set-group: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"set-provider-display","name":"prov","display_name":"Prov X"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("display: %d %s", resp.StatusCode, body)
	}
	_, body = doReq(t, "GET", ts.URL+"/api/ui/providers", "", nil, nil)
	if !strings.Contains(string(body), `"provider_group":"`+gid+`"`) || !strings.Contains(string(body), `"provider_display_name":"Prov X"`) {
		t.Fatalf("GET after display: %s", body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"rename-group","id":"`+gid+`","name":"g2"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("rename: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"remove-group","id":"`+gid+`"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("remove: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"rename-group","id":"nope","name":"x"}`)
	if resp.StatusCode != 404 {
		t.Fatalf("rename missing: %d %s", resp.StatusCode, body)
	}
}

func TestProvidersSetEnabledAndModelOps(t *testing.T) {
	_, ts := newTestServer(t, v2Fixture)
	resp, body := postJSON(t, ts.URL+"/api/ui/providers", `{"op":"set-enabled","name":"prov","enabled":"no"}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "enabled 须为布尔值") {
		t.Fatalf("bad enabled: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"set-enabled","name":"prov","enabled":false}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"enabled":false`) {
		t.Fatalf("disable: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"set-enabled","name":"nope","enabled":true}`)
	if resp.StatusCode != 404 || !strings.Contains(string(body), "provider nope 不存在") {
		t.Fatalf("missing provider: %d %s", resp.StatusCode, body)
	}
	// Re-enable before model ops so the provider children are in the derived mirror.
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"set-enabled","name":"prov","enabled":true}`)
	if resp.StatusCode != 200 {
		t.Fatalf("re-enable: %d %s", resp.StatusCode, body)
	}
	// Model ops.
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"update-model","model":"m1","cfg":{"base_url":"http://127.0.0.1:10/v1"}}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "FROZEN 字段") {
		t.Fatalf("frozen: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"remove-model","model":"m2"}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"op":"remove-model"`) {
		t.Fatalf("remove-model: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"restore-inherit","model":"m1","fields":["ctx"]}`)
	if resp.StatusCode != 200 {
		t.Fatalf("restore-inherit: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"restore-inherit","model":"nope"}`)
	if resp.StatusCode != 404 {
		t.Fatalf("restore(inherit) missing: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"bogus"}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "unknown op 'bogus'") {
		t.Fatalf("unknown op: %d %s", resp.StatusCode, body)
	}
}

func TestProvidersAddUpdateRemove(t *testing.T) {
	srv, ts := newTestServer(t, v2Fixture)
	resp, body := postJSON(t, ts.URL+"/api/ui/providers", `{"op":"remove","name":"token-sensenova-cn"}`)
	if resp.StatusCode != 409 || !strings.Contains(string(body), "内置提供者不可删除（可禁用）") {
		t.Fatalf("builtin remove: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"add","name":"a/b"}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "provider name 必填且不可含 /") {
		t.Fatalf("slash name: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"add","name":"p2","cfg":{"backend":"online","base_url":"http://127.0.0.1:12/v1","models":{"x":{}}}}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"name":"p2"`) {
		t.Fatalf("add provider: %d %s", resp.StatusCode, body)
	}
	if !srv.Reg.HasProviders() {
		t.Fatal("provider not stored")
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"update","name":"p2","cfg":{"backend":"online","base_url":"http://127.0.0.1:11/v1"}}`)
	if resp.StatusCode != 200 {
		t.Fatalf("update provider: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"remove","name":"prov"}`)
	if resp.StatusCode != 409 {
		t.Fatalf("remove provider with children should conflict: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"remove","name":"prov","cascade":true}`)
	if resp.StatusCode != 409 || !strings.Contains(string(body), "属于该 provider") {
		t.Fatalf("remove default provider cascade: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/providers", `{"op":"remove","name":"p2","cascade":true}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"removed":["x"]`) {
		t.Fatalf("remove cascade: %d %s", resp.StatusCode, body)
	}
}

func TestProvidersReadOnly(t *testing.T) {
	srv, ts := newTestServer(t, v2Fixture)
	srv.Reg.SetReadOnly(true)
	resp, body := postJSON(t, ts.URL+"/api/ui/providers", `{"op":"set-enabled","name":"prov","enabled":false}`)
	if resp.StatusCode != 409 {
		t.Fatalf("readonly: %d %s", resp.StatusCode, body)
	}
	resp, body = doReq(t, "GET", ts.URL+"/api/ui/providers", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("readonly GET: %d %s", resp.StatusCode, body)
	}
}
