package ctrlapi

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func newTeamsServer(t *testing.T) (*Server, *httptest.Server) {
	t.Helper()
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"data":[]}`))
	}))
	t.Cleanup(upstream.Close)
	raw := `{"version":1,"default":"m1","providers":{"prov":{"backend":"online","base_url":"` +
		upstream.URL + `","models":{"m1":{}}}},"models":{"static1":{"backend":"static"}},"teams":{"g":{"members":["model:m1","model:static1"],"kind":"model","ctx_min":1000},"tagt":{"kind":"tag"}}}`
	return newTestServer(t, raw)
}

func TestTeamsGetAndEdit(t *testing.T) {
	srv, ts := newTeamsServer(t)
	resp, body := doReq(t, "GET", ts.URL+"/api/ui/teams", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("GET: %d %s", resp.StatusCode, body)
	}
	var out struct {
		Teams      map[string]map[string]any `json:"teams"`
		Cooling    map[string]any            `json:"cooling"`
		ProbeCache map[string]any            `json:"probe_cache"`
	}
	if err := json.Unmarshal(body, &out); err != nil {
		t.Fatal(err)
	}
	g, ok := out.Teams["g"]
	if !ok {
		t.Fatalf("missing g: %s", body)
	}
	if _, ok := out.Teams["tagt"]; ok {
		t.Fatalf("tag team should be filtered: %s", body)
	}
	if g["blueprint"] != "" {
		t.Fatalf("blueprint: %v", g["blueprint"])
	}
	rs, ok := g["rule_sources"].(map[string]any)
	if !ok || rs["retry"] != "default" || rs["limits"] != "default" || rs["notify"] != "default" {
		t.Fatalf("rule_sources: %s", body)
	}

	resp, body = postJSON(t, ts.URL+"/api/ui/teams", `{"op":"update","name":"g","cfg":{"weight":2}}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"fields":["weight"]`) {
		t.Fatalf("update: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/teams", `{"op":"update","name":"g","cfg":{"ctx_min":"x"}}`)
	if resp.StatusCode != 400 {
		t.Fatalf("invalid cfg: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/teams", `{"op":"manual","name":"g"}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"op":"manual"`) {
		t.Fatalf("manual: %d %s", resp.StatusCode, body)
	}
	teamsObj, _ := srv.Reg.Data.GetObj("teams")
	ent, _ := teamsObj.GetObj("g")
	if !isTruthy(ent.GetOrNil("manual")) {
		t.Fatal("manual not stored")
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/teams", `{"op":"update","name":"nope","cfg":{"weight":1}}`)
	if resp.StatusCode != 404 || !strings.Contains(string(body), "团组不存在: nope") {
		t.Fatalf("missing: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/teams", `{"op":"bogus","name":"g"}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "未知 op: bogus") {
		t.Fatalf("unknown op: %d %s", resp.StatusCode, body)
	}
}

func TestTeamsProbe(t *testing.T) {
	_, ts := newTeamsServer(t)
	resp, body := postJSON(t, ts.URL+"/api/ui/teams", `{"op":"probe","name":"g"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("probe: %d %s", resp.StatusCode, body)
	}
	var out struct {
		Results []map[string]any `json:"results"`
		Cooling map[string]any   `json:"cooling"`
	}
	if err := json.Unmarshal(body, &out); err != nil {
		t.Fatal(err)
	}
	if len(out.Results) != 2 {
		t.Fatalf("results: %s", body)
	}
	byModel := map[string]map[string]any{}
	for _, r := range out.Results {
		byModel[r["model"].(string)] = r
	}
	if byModel["m1"]["ok"] != true || byModel["m1"]["status"] != float64(200) {
		t.Fatalf("online probe: %s", body)
	}
	if byModel["static1"]["ok"] != true || byModel["static1"]["state"] != "local" {
		t.Fatalf("local probe: %s", body)
	}
	_, body = doReq(t, "GET", ts.URL+"/api/ui/teams", "", nil, nil)
	if !strings.Contains(string(body), `"probe_cache"`) || !strings.Contains(string(body), `"m1"`) {
		t.Fatalf("probe cache not in GET: %s", body)
	}
}

func TestTeamsReadOnly(t *testing.T) {
	srv, ts := newTeamsServer(t)
	srv.Reg.SetReadOnly(true)
	resp, body := postJSON(t, ts.URL+"/api/ui/teams", `{"op":"update","name":"g","cfg":{"weight":2}}`)
	if resp.StatusCode != 409 {
		t.Fatalf("readonly update: %d %s", resp.StatusCode, body)
	}
}
