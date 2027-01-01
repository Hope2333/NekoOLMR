package ctrlapi

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"
)

func postJSON(t *testing.T, url string, payload string) (*http.Response, []byte) {
	t.Helper()
	return doReq(t, "POST", url, "application/json", []byte(payload), nil)
}

func TestRegistryGet(t *testing.T) {
	_, ts := newTestServer(t, v1Fixture)
	resp, body := doReq(t, "GET", ts.URL+"/api/ui/registry", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("status=%d body=%s", resp.StatusCode, body)
	}
	var m struct {
		Registry map[string]json.RawMessage `json:"registry"`
		Runtime  map[string]map[string]any  `json:"runtime"`
	}
	if err := json.Unmarshal(body, &m); err != nil {
		t.Fatalf("json: %v body=%s", err, body)
	}
	if _, ok := m.Registry["models"]; !ok {
		t.Fatalf("registry missing models: %s", body)
	}
	rt, ok := m.Runtime["a"]
	if !ok {
		t.Fatalf("runtime missing model a: %s", body)
	}
	for _, k := range []string{"static", "online", "running", "port", "active", "idle_seconds", "cooldown_seconds", "pid"} {
		if _, ok := rt[k]; !ok {
			t.Fatalf("runtime.a missing %q: %v", k, rt)
		}
	}
	if rt["static"] != true || rt["running"] != true {
		t.Fatalf("unexpected runtime: %v", rt)
	}
}

func TestRegistryPostToolMode(t *testing.T) {
	_, ts := newTestServer(t, v1Fixture)
	resp, body := postJSON(t, ts.URL+"/api/ui/registry", `{"op":"set-tool-mode","mode":"passthrough"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("status=%d body=%s", resp.StatusCode, body)
	}
	var m map[string]any
	if err := json.Unmarshal(body, &m); err != nil {
		t.Fatal(err)
	}
	if m["ok"] != true || m["tool_mode"] != "passthrough" {
		t.Fatalf("unexpected: %s", body)
	}
	if _, ok := m["backup"]; !ok {
		t.Fatalf("missing backup: %s", body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/registry", `{"op":"set-tool-mode","mode":"bogus"}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "mode 须为 inject|passthrough|none") {
		t.Fatalf("bad mode: %d %s", resp.StatusCode, body)
	}
}

func TestRegistryModelLifecycleV1(t *testing.T) {
	_, ts := newTestServer(t, v1Fixture)
	resp, body := postJSON(t, ts.URL+"/api/ui/registry", `{"op":"add-model","name":"b","cfg":{"backend":"static"}}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"section":"models"`) {
		t.Fatalf("add: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/registry", `{"op":"update-model","name":"b","cfg":{"display_name":"Bee"}}`)
	if resp.StatusCode != 200 {
		t.Fatalf("update: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/registry", `{"op":"remove-model","name":"a"}`)
	if resp.StatusCode != 409 || !strings.Contains(string(body), "不能删除默认模型（先 pin-default 换一个）") {
		t.Fatalf("remove default: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/registry", `{"op":"remove-model","name":"b"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("remove: %d %s", resp.StatusCode, body)
	}
}

func TestRegistryPostErrors(t *testing.T) {
	_, ts := newTestServer(t, v1Fixture)
	cases := []struct {
		body string
		code int
		want string
	}{
		{`{"op":"zzz"}`, 400, "unknown op 'zzz'"},
		{`{"op":"add-model","name":"b","cfg":{}}`, 400, "cfg 须为非空对象"},
		{`{"op":"add-model","name":"a/b","cfg":{"backend":"static"}}`, 400, "name 必填且不可含 /"},
		{`{"op":"add-model","name":"a","cfg":{"backend":"static"}}`, 409, "a 已存在"},
		{`{"op":"update-model","name":"nope","cfg":{"display_name":"x"}}`, 404, "nope 不在 models"},
		{`{"op":"add-model","name":"x","cfg":{"backend":"online"}}`, 400, "base_url 必填（如 https://host/v1）"},
		{`{"op":"add-model","name":"x","cfg":{"backend":"static","key_path":"/etc/passwd"}}`, 400, "key_path 不允许"},
		{`{"op":"add-image-model","name":"img1","cfg":{"backend":"static"}}`, 200, ""},
		{`{"op":"add-image-model","name":"img1","cfg":{"backend":"static"}}`, 409, "img1 已存在于 image_models"},
		{`{"op":"update-image-model","name":"noimg","cfg":{"backend":"static"}}`, 404, "noimg 不在 image_models"},
		{`{"op":"rename-group","name":"g1"}`, 404, "在线组 g1 不存在"},
	}
	for i, c := range cases {
		resp, body := postJSON(t, ts.URL+"/api/ui/registry", c.body)
		if resp.StatusCode != c.code {
			t.Fatalf("case %d %s: status=%d body=%s want=%d", i, c.body, resp.StatusCode, body, c.code)
		}
		if c.want != "" && !strings.Contains(string(body), c.want) {
			t.Fatalf("case %d %s: missing %q in %s", i, c.body, c.want, body)
		}
	}
}

func TestRegistryReadOnly(t *testing.T) {
	srv, ts := newTestServer(t, v1Fixture)
	srv.Reg.SetReadOnly(true)
	resp, body := postJSON(t, ts.URL+"/api/ui/registry", `{"op":"set-tool-mode","mode":"inject"}`)
	if resp.StatusCode != 409 || !strings.Contains(string(body), "registry 写者不是本进程（D9 单写者）") {
		t.Fatalf("readonly: %d %s", resp.StatusCode, body)
	}
	// Reads still work.
	resp, _ = doReq(t, "GET", ts.URL+"/api/ui/registry", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("readonly GET status=%d", resp.StatusCode)
	}
}

func TestRegistryV2FrozenProvider(t *testing.T) {
	_, ts := newTestServer(t, v2Fixture)
	// m1 is defined under provider prov; changing base_url at model level must be FROZEN 400.
	resp, body := postJSON(t, ts.URL+"/api/ui/registry", `{"op":"update-model","name":"m1","cfg":{"base_url":"http://127.0.0.1:10/v1"}}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "FROZEN 字段 ['base_url'] 不可经模型级覆盖修改") {
		t.Fatalf("frozen: %d %s", resp.StatusCode, body)
	}
}
