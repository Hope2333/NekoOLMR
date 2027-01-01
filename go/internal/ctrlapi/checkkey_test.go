package ctrlapi

import (
	"encoding/json"
	"net/url"
	"os"
	"path/filepath"
	"testing"
)

func TestCheckKey(t *testing.T) {
	home := t.TempDir()
	sec := filepath.Join(home, ".secrets")
	if err := os.MkdirAll(sec, 0o700); err != nil {
		t.Fatal(err)
	}
	fp := filepath.Join(sec, "k.txt")
	if err := os.WriteFile(fp, []byte("secret\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	_, ts := newTestServer(t, v1Fixture, func(s *Server) { s.HomeDir = home })

	// Empty path.
	resp, body := doReq(t, "GET", ts.URL+"/api/ui/check-key", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("empty status=%d body=%s", resp.StatusCode, body)
	}
	var m map[string]any
	if err := json.Unmarshal(body, &m); err != nil {
		t.Fatal(err)
	}
	if m["ok"] != false || m["exists"] != false || m["error"] != "path 为空" {
		t.Fatalf("empty: %s", body)
	}

	// Existing allowed file.
	resp, body = doReq(t, "GET", ts.URL+"/api/ui/check-key?path="+url.QueryEscape("~/.secrets/k.txt"), "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("status=%d body=%s", resp.StatusCode, body)
	}
	if err := json.Unmarshal(body, &m); err != nil {
		t.Fatal(err)
	}
	if m["ok"] != true || m["exists"] != true || m["mode"] != "0o600" {
		t.Fatalf("existing: %s", body)
	}
	if _, ok := m["bytes"]; !ok {
		t.Fatalf("missing bytes: %s", body)
	}

	// Missing allowed file.
	_, body = doReq(t, "GET", ts.URL+"/api/ui/check-key?path="+url.QueryEscape("~/.secrets/nope.txt"), "", nil, nil)
	if err := json.Unmarshal(body, &m); err != nil {
		t.Fatal(err)
	}
	if m["ok"] != true || m["exists"] != false {
		t.Fatalf("missing: %s", body)
	}

	// Outside allowed root.
	_, body = doReq(t, "GET", ts.URL+"/api/ui/check-key?path="+url.QueryEscape("~/.config/neko-olmr/k.txt"), "", nil, nil)
	if err := json.Unmarshal(body, &m); err != nil {
		t.Fatal(err)
	}
	if m["ok"] != false || m["exists"] != false || m["error"] != "仅允许 ~/.secrets/ 内的密钥文件" {
		t.Fatalf("outside: %s", body)
	}
}

func TestURLPublicAllowed(t *testing.T) {
	allowed := []string{
		"https://api.example.com/v1",
		"http://8.8.8.8/v1",
	}
	for _, u := range allowed {
		if !urlPublicAllowed(u) {
			t.Errorf("expected allowed: %s", u)
		}
	}
	denied := []string{
		"http://localhost/x",
		"http://127.0.0.1:8080/v1",
		"http://10.0.0.1/",
		"http://192.168.1.1/",
		"http://169.254.169.254/latest/meta-data",
		"http://metadata.google.internal/",
		"http://0x7f.0.0.1/",
		"http://foo.localhost/",
		"ftp://example.com/",
		"http://[::1]/",
		"",
	}
	for _, u := range denied {
		if urlPublicAllowed(u) {
			t.Errorf("expected denied: %s", u)
		}
	}
}
