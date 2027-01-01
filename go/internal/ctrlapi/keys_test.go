package ctrlapi

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func newKeyServer(t *testing.T, upstreamBody string) (*Server, *httptest.Server, *httptest.Server) {
	t.Helper()
	home := t.TempDir()
	sec := filepath.Join(home, ".secrets")
	if err := os.MkdirAll(sec, 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(sec, "k.txt"), []byte("sk-secret-123\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/v1/models" {
			w.WriteHeader(404)
			return
		}
		if r.Header.Get("Authorization") != "Bearer sk-secret-123" {
			w.WriteHeader(401)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(upstreamBody))
	}))
	t.Cleanup(upstream.Close)
	raw := `{"version":1,"default":"m1","providers":{"prov":{"backend":"online","base_url":"` +
		upstream.URL + `/v1","key_path":"~/.secrets/k.txt","models":{"m1":{},"m2":{}}}},"models":{}}`
	srv, ts := newTestServer(t, raw, func(s *Server) {
		s.HomeDir = home
		s.PublicURLAllowed = func(string) bool { return true }
	})
	return srv, ts, upstream
}

func TestKeysGetNoPlaintext(t *testing.T) {
	_, ts, _ := newKeyServer(t, `{"data":[]}`)
	resp, body := doReq(t, "GET", ts.URL+"/api/ui/keys", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("status=%d body=%s", resp.StatusCode, body)
	}
	if strings.Contains(string(body), "sk-secret-123") {
		t.Fatalf("plaintext key leaked: %s", body)
	}
	var out struct {
		Keys []struct {
			Provider  string `json:"provider"`
			Account   string `json:"account"`
			KeyPath   string `json:"key_path"`
			Exists    bool   `json:"exists"`
			Models    int    `json:"models"`
			ProviderL string `json:"provider_label"`
		} `json:"keys"`
		Providers []struct {
			ID      string `json:"id"`
			Enabled bool   `json:"enabled"`
			Builtin bool   `json:"builtin"`
		} `json:"providers"`
		Groups []any `json:"groups"`
	}
	if err := json.Unmarshal(body, &out); err != nil {
		t.Fatal(err)
	}
	if len(out.Keys) != 1 {
		t.Fatalf("keys: %s", body)
	}
	k := out.Keys[0]
	if k.Provider != "prov" || k.Account != "主" || !k.Exists || k.Models != 2 || k.ProviderL != "prov" {
		t.Fatalf("key entry: %+v", k)
	}
	if len(out.Providers) != 1 || out.Providers[0].Builtin || !out.Providers[0].Enabled {
		t.Fatalf("providers: %s", body)
	}
	if out.Groups == nil {
		t.Fatalf("groups should be array: %s", body)
	}
}

func TestKeysTestAndSyncAndAccounts(t *testing.T) {
	srv, ts, _ := newKeyServer(t, `{"data":[{"id":"newm","output_modalities":["text"]}]}`)
	resp, body := postJSON(t, ts.URL+"/api/ui/keys",
		`{"op":"test","provider":"prov","key_path":"~/.secrets/k.txt"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("test op: %d %s", resp.StatusCode, body)
	}
	var tr map[string]any
	if err := json.Unmarshal(body, &tr); err != nil {
		t.Fatal(err)
	}
	if tr["ok"] != true || tr["status"] != float64(200) || tr["count"] != float64(1) {
		t.Fatalf("test result: %s", body)
	}

	resp, body = postJSON(t, ts.URL+"/api/ui/keys",
		`{"op":"add-account","provider":"prov","name":"acc2","key_path":"~/.secrets/k.txt"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("add-account: %d %s", resp.StatusCode, body)
	}
	if !strings.Contains(string(body), `"newm"`) {
		t.Fatalf("sync should add newm: %s", body)
	}
	if models, ok := srv.Reg.Data.GetObj("models"); !ok {
		t.Fatal("models missing")
	} else if _, ok := models.Get("newm"); !ok {
		t.Fatalf("newm not added: %v", models)
	}
	if strings.Contains(string(body), "sk-secret-123") {
		t.Fatalf("leaked key: %s", body)
	}

	resp, body = postJSON(t, ts.URL+"/api/ui/keys",
		`{"op":"add-account","provider":"prov","name":"acc2","key_path":"~/.secrets/k.txt"}`)
	if resp.StatusCode != 409 || !strings.Contains(string(body), "帐号名重复") {
		t.Fatalf("dup: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/keys",
		`{"op":"update-account","provider":"prov","name":"acc2","new_name":"acc3"}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"account":"acc3"`) {
		t.Fatalf("update-account: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/keys",
		`{"op":"update-account","provider":"prov","name":"nope","key_path":"~/.secrets/k.txt"}`)
	if resp.StatusCode != 404 || !strings.Contains(string(body), "帐号 nope 不存在") {
		t.Fatalf("update missing: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/keys",
		`{"op":"remove-account","provider":"prov","name":"acc3"}`)
	if resp.StatusCode != 409 || !strings.Contains(string(body), "至少保留一个帐号") {
		t.Fatalf("remove last: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/keys",
		`{"op":"add-account","provider":"prov","name":"acc4","key_path":"~/.secrets/k.txt"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("add acc4: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/keys",
		`{"op":"remove-account","provider":"prov","name":"acc3"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("remove acc3: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/keys",
		`{"op":"add-account","provider":"prov","name":"bad","key_path":"/etc/passwd"}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "key_path 不允许") {
		t.Fatalf("bad key path: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/keys", `{"op":"bogus","provider":"prov"}`)
	if resp.StatusCode != 400 || !strings.Contains(string(body), "未知 op") {
		t.Fatalf("unknown op: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/keys", `{"op":"sync-models","provider":"prov"}`)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"ok":true`) {
		t.Fatalf("sync-models: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/keys", `{"op":"test","provider":"nope"}`)
	if resp.StatusCode != 404 || !strings.Contains(string(body), "provider 不存在") {
		t.Fatalf("test missing provider: %d %s", resp.StatusCode, body)
	}
}

func TestKeysReadOnly(t *testing.T) {
	srv, ts, _ := newKeyServer(t, `{"data":[]}`)
	srv.Reg.SetReadOnly(true)
	resp, body := postJSON(t, ts.URL+"/api/ui/keys", `{"op":"add-account","provider":"prov","name":"x","key_path":"~/.secrets/k.txt"}`)
	if resp.StatusCode != 409 {
		t.Fatalf("readonly add: %d %s", resp.StatusCode, body)
	}
	resp, body = postJSON(t, ts.URL+"/api/ui/keys", `{"op":"test","provider":"prov","key_path":"~/.secrets/k.txt"}`)
	if resp.StatusCode != 200 {
		t.Fatalf("readonly test should still work: %d %s", resp.StatusCode, body)
	}
}
