package ctrlapi

import (
	"encoding/json"
	"testing"
)

func TestGPProposeApplyRefresh(t *testing.T) {
	_, ts := newTestServer(t, v2Fixture)
	resp, body := doReq(t, "GET", ts.URL+"/api/ui/gp/propose", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("propose status=%d body=%s", resp.StatusCode, body)
	}
	var prop struct {
		Groups   map[string][]string `json:"groups"`
		Count    int                 `json:"count"`
		Registry string              `json:"registry"`
	}
	if err := json.Unmarshal(body, &prop); err != nil {
		t.Fatal(err)
	}
	if prop.Registry != "v2" || prop.Count != len(prop.Groups) {
		t.Fatalf("propose: %s", body)
	}

	resp, body = postJSON(t, ts.URL+"/api/ui/gp/apply", `{}`)
	if resp.StatusCode != 200 {
		t.Fatalf("apply status=%d body=%s", resp.StatusCode, body)
	}
	var applied struct {
		Applied []string `json:"applied"`
		Skipped []string `json:"skipped"`
		Count   int      `json:"count"`
	}
	if err := json.Unmarshal(body, &applied); err != nil {
		t.Fatal(err)
	}
	if applied.Count != prop.Count {
		t.Fatalf("apply count=%d propose=%d body=%s", applied.Count, prop.Count, body)
	}

	resp, body = postJSON(t, ts.URL+"/api/ui/gp/refresh", `{}`)
	if resp.StatusCode != 200 {
		t.Fatalf("refresh status=%d body=%s", resp.StatusCode, body)
	}
	var refreshed map[string]any
	if err := json.Unmarshal(body, &refreshed); err != nil {
		t.Fatal(err)
	}
	for _, k := range []string{"added", "updated", "skipped_manual"} {
		if _, ok := refreshed[k]; !ok {
			t.Fatalf("refresh missing %s: %s", k, body)
		}
	}
}

func TestGPProposeV1(t *testing.T) {
	_, ts := newTestServer(t, v1Fixture)
	resp, body := doReq(t, "GET", ts.URL+"/api/ui/gp/propose", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("status=%d body=%s", resp.StatusCode, body)
	}
	var out map[string]any
	if err := json.Unmarshal(body, &out); err != nil {
		t.Fatal(err)
	}
	if out["registry"] != "v1" {
		t.Fatalf("registry: %s", body)
	}
}

func TestGPReadOnly(t *testing.T) {
	srv, ts := newTestServer(t, v2Fixture)
	srv.Reg.SetReadOnly(true)
	for _, p := range []string{"/api/ui/gp/apply", "/api/ui/gp/refresh"} {
		resp, body := postJSON(t, ts.URL+p, `{}`)
		if resp.StatusCode != 409 {
			t.Fatalf("%s readonly: %d %s", p, resp.StatusCode, body)
		}
	}
}
