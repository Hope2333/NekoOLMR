package ctrlapi

import (
	"encoding/json"
	"os"
	"strings"
	"testing"
)

func TestSettingsGetShape(t *testing.T) {
	_, ts := newTestServer(t, v1Fixture)
	resp, body := doReq(t, "GET", ts.URL+"/api/ui/settings", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("status=%d body=%s", resp.StatusCode, body)
	}
	var m struct {
		Groups []struct {
			ID    string `json:"id"`
			Label string `json:"label"`
			Items []map[string]any
		} `json:"groups"`
		Values map[string]any `json:"values"`
		Hot    bool            `json:"hot"`
	}
	if err := json.Unmarshal(body, &m); err != nil {
		t.Fatalf("json: %v", err)
	}
	if !m.Hot || len(m.Groups) != 8 {
		t.Fatalf("hot=%v groups=%d", m.Hot, len(m.Groups))
	}
	total := 0
	foundIdle, foundModel := false, false
	for _, g := range m.Groups {
		for _, it := range g.Items {
			total++
			if it["key"] == "idle_seconds" {
				foundIdle = true
				if _, ok := it["value"]; !ok {
					t.Fatalf("item missing value")
				}
				if _, ok := it["default"]; !ok {
					t.Fatalf("item missing default")
				}
			}
			if it["type"] == "model" {
				foundModel = true
				opts, _ := it["options"].([]any)
				if len(opts) == 0 || opts[0] != "inherit" {
					t.Fatalf("model options = %v", it["options"])
				}
			}
		}
	}
	if total != 51 || !foundIdle || !foundModel {
		t.Fatalf("total=%d idle=%v model=%v", total, foundIdle, foundModel)
	}
}

func TestSettingsApplyPersistAndHook(t *testing.T) {
	srv, ts := newTestServer(t, v1Fixture)
	resp, body := postJSON(t, ts.URL+"/api/ui/settings", `{"changes":{"lan_access":true,"idle_seconds":42}}`)
	if resp.StatusCode != 200 {
		t.Fatalf("status=%d body=%s", resp.StatusCode, body)
	}
	var m struct {
		OK      bool           `json:"ok"`
		Applied map[string]any `json:"applied"`
		Values  map[string]any `json:"values"`
	}
	if err := json.Unmarshal(body, &m); err != nil {
		t.Fatal(err)
	}
	if !m.OK || len(m.Applied) != 2 || m.Values["lan_access"] != true {
		t.Fatalf("unexpected: %s", body)
	}
	if !srv.LanAccess.Load() {
		t.Fatalf("LanAccess hook did not fire")
	}
	if got := srv.IdleSecondsValue(); got != 42 {
		t.Fatalf("IdleSeconds = %v", got)
	}
	// Persisted to disk.
	raw, err := os.ReadFile(srv.Reg.Path)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(raw), `"lan_access"`) {
		t.Fatalf("persisted registry missing lan_access: %s", raw)
	}
	// GET reflects new value.
	_, body2 := doReq(t, "GET", ts.URL+"/api/ui/settings", "", nil, nil)
	var g struct {
		Values map[string]any `json:"values"`
	}
	if err := json.Unmarshal(body2, &g); err != nil {
		t.Fatal(err)
	}
	if g.Values["lan_access"] != true {
		t.Fatalf("GET values lan_access = %v", g.Values["lan_access"])
	}
}

func TestSettingsPostErrors(t *testing.T) {
	srv, ts := newTestServer(t, v1Fixture)
	before, err := os.ReadFile(srv.Reg.Path)
	if err != nil {
		t.Fatal(err)
	}
	resp, body := postJSON(t, ts.URL+"/api/ui/settings", `{}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "changes 不能为空") {
		t.Fatalf("empty changes: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/settings", `{"changes":{"bogus_key":1}}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "未知设置项: bogus_key") {
		t.Fatalf("unknown key: %d %s", resp.StatusCode, body)
	}
	after, _ := os.ReadFile(srv.Reg.Path)
	if string(before) != string(after) {
		t.Fatalf("failed settings write changed registry on disk")
	}
	// Read-only → 409.
	srv.Reg.SetReadOnly(true)
	resp, body = postJSON(t, ts.URL+"/api/ui/settings", `{"changes":{"lan_access":true}}`)
	if resp.StatusCode != 409 || !strings.Contains(string(body), "registry 写者不是本进程（D9 单写者）") {
		t.Fatalf("readonly: %d %s", resp.StatusCode, body)
	}
}

func TestSettingsBadJSON(t *testing.T) {
	_, ts := newTestServer(t, v1Fixture)
	resp, body := doReq(t, "POST", ts.URL+"/api/ui/settings", "application/json", []byte(`{"changes":`), nil)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "JSON 解析失败") {
		t.Fatalf("bad json: %d %s", resp.StatusCode, body)
	}
}
