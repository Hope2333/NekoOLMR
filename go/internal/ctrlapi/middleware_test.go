package ctrlapi

import (
	"bytes"
	"compress/gzip"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"neko-olmr/go/internal/registry"
)

const v1Fixture = `{"version":1,"default":"a","models":{"a":{"backend":"static"}}}`

const v2Fixture = `{"version":1,"default":"m1","providers":{"prov":{"backend":"online","base_url":"http://127.0.0.1:9/v1","models":{"m1":{},"m2":{}}}},"models":{}}`

func newTestServer(t *testing.T, raw string, mutate ...func(*Server)) (*Server, *httptest.Server) {
	t.Helper()
	dir := t.TempDir()
	path := filepath.Join(dir, "registry.json")
	if err := os.WriteFile(path, []byte(raw), 0o644); err != nil {
		t.Fatalf("write registry: %v", err)
	}
	reg, err := registry.Load(path)
	if err != nil {
		t.Fatalf("load registry: %v", err)
	}
	srv := New(reg, Config{})
	for _, m := range mutate {
		m(srv)
	}
	ts := httptest.NewServer(srv.Handler())
	t.Cleanup(ts.Close)
	return srv, ts
}

func doReq(t *testing.T, method, url, contentType string, body []byte, headers map[string]string) (*http.Response, []byte) {
	t.Helper()
	var rd io.Reader
	if body != nil {
		rd = bytes.NewReader(body)
	}
	req, err := http.NewRequest(method, url, rd)
	if err != nil {
		t.Fatalf("new request: %v", err)
	}
	if contentType != "" {
		req.Header.Set("Content-Type", contentType)
	}
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("do request: %v", err)
	}
	defer resp.Body.Close()
	b, err := io.ReadAll(resp.Body)
	if err != nil {
		t.Fatalf("read body: %v", err)
	}
	return resp, b
}

func TestNoCacheOnUIPaths(t *testing.T) {
	_, ts := newTestServer(t, v1Fixture)
	for _, p := range []string{"/ui", "/ui/", "/ui/app.js"} {
		resp, _ := doReq(t, "GET", ts.URL+p, "", nil, nil)
		if got := resp.Header.Get("Cache-Control"); got != "no-cache, must-revalidate" {
			t.Fatalf("%s Cache-Control = %q", p, got)
		}
	}
	resp, _ := doReq(t, "GET", ts.URL+"/health", "", nil, nil)
	if got := resp.Header.Get("Cache-Control"); got != "" {
		t.Fatalf("/health got Cache-Control %q", got)
	}
}

func TestHostCheck(t *testing.T) {
	srv, _ := newTestServer(t, v1Fixture)
	h := srv.Handler()
	call := func(remote, host string) *httptest.ResponseRecorder {
		req := httptest.NewRequest("GET", "/health", nil)
		req.RemoteAddr = remote
		req.Host = host
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, req)
		return rec
	}
	if rec := call("127.0.0.1:5000", ""); rec.Code != 403 || !strings.Contains(rec.Body.String(), "缺少 Host 头") {
		t.Fatalf("missing host: %d %s", rec.Code, rec.Body.String())
	}
	if rec := call("127.0.0.1:5000", "evil.example"); rec.Code != 403 || !strings.Contains(rec.Body.String(), "Host 不允许：evil.example") {
		t.Fatalf("bad host: %d %s", rec.Code, rec.Body.String())
	}
	if rec := call("127.0.0.1:5000", "localhost:8100"); rec.Code != 200 {
		t.Fatalf("localhost expected 200, got %d", rec.Code)
	}
	if rec := call("192.168.1.9:5000", "127.0.0.1:8100"); rec.Code != 403 || !strings.Contains(rec.Body.String(), "局域网访问未开启") {
		t.Fatalf("lan disabled: %d %s", rec.Code, rec.Body.String())
	}
	// Enable LAN access.
	srv.LanAccess.Store(true)
	if rec := call("192.168.1.9:5000", "192.168.1.20:8100"); rec.Code != 200 {
		t.Fatalf("lan enabled private host: %d %s", rec.Code, rec.Body.String())
	}
	if rec := call("192.168.1.9:5000", "evil.example"); rec.Code != 403 {
		t.Fatalf("lan enabled bad host should fail: %d", rec.Code)
	}
	if rec := call("8.8.8.8:5000", "192.168.1.20:8100"); rec.Code != 403 || !strings.Contains(rec.Body.String(), "来源地址不允许：8.8.8.8") {
		t.Fatalf("public source: %d %s", rec.Code, rec.Body.String())
	}
}

func TestCSRFJSONWrite(t *testing.T) {
	_, ts := newTestServer(t, v1Fixture)
	resp, body := doReq(t, "POST", ts.URL+"/api/ui/settings", "text/plain", []byte(`{}`), nil)
	if resp.StatusCode != 415 || !strings.Contains(string(body), "写端点要求 Content-Type: application/json") {
		t.Fatalf("text/plain: %d %s", resp.StatusCode, body)
	}
	resp, _ = doReq(t, "GET", ts.URL+"/api/ui/settings", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("GET should not require JSON CT: %d", resp.StatusCode)
	}
}

func TestBodySizeCap(t *testing.T) {
	srv, _ := newTestServer(t, v1Fixture)
	srv.MaxBodyBytes = 16
	srv.Handler() // rebuild mux not needed; middleware reads srv.MaxBodyBytes
	h := srv.Handler()
	req := httptest.NewRequest("POST", "/api/ui/action", strings.NewReader("0123456789abcdefXYZ"))
	req.Host = "127.0.0.1"
	req.RemoteAddr = "127.0.0.1:5000"
	req.Header.Set("Content-Type", "application/json")
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != 413 || !strings.Contains(rec.Body.String(), "请求体超过上限 16 字节") {
		t.Fatalf("413 expected, got %d %s", rec.Code, rec.Body.String())
	}
}

func TestBadJSON(t *testing.T) {
	_, ts := newTestServer(t, v1Fixture)
	resp, body := doReq(t, "POST", ts.URL+"/api/ui/settings", "application/json", []byte(`{bad`), nil)
	if resp.StatusCode != 400 {
		t.Fatalf("status = %d body=%s", resp.StatusCode, body)
	}
	var m map[string]any
	if err := json.Unmarshal(body, &m); err != nil {
		t.Fatalf("invalid json: %v", err)
	}
	if m["ok"] != false || !strings.Contains(m["error"].(string), "JSON 解析失败") {
		t.Fatalf("unexpected error body: %s", body)
	}
}

func TestGzipAndETag(t *testing.T) {
	_, ts := newTestServer(t, v1Fixture)
	resp, plain := doReq(t, "GET", ts.URL+"/api/ui/settings", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("settings status = %d", resp.StatusCode)
	}
	if resp.Header.Get("Content-Encoding") == "gzip" {
		t.Fatalf("unexpected gzip without Accept-Encoding")
	}
	if len(plain) < 1024 {
		t.Logf("settings payload len=%d (<1024); gzip trigger threshold not exercised", len(plain))
	}
	respGz, gzBody := doReq(t, "GET", ts.URL+"/api/ui/settings", "", nil, map[string]string{"Accept-Encoding": "gzip"})
	if len(plain) >= 1024 {
		if respGz.Header.Get("Content-Encoding") != "gzip" {
			t.Fatalf("expected gzip, got %q", respGz.Header.Get("Content-Encoding"))
		}
		if !strings.Contains(respGz.Header.Get("Vary"), "Accept-Encoding") {
			t.Fatalf("missing Vary Accept-Encoding: %q", respGz.Header.Get("Vary"))
		}
		zr, err := gzip.NewReader(bytes.NewReader(gzBody))
		if err != nil {
			t.Fatalf("gzip reader: %v", err)
		}
		dec, err := io.ReadAll(zr)
		if err != nil {
			t.Fatalf("gzip read: %v", err)
		}
		if !bytes.Equal(dec, plain) {
			t.Fatalf("gzip decoded body mismatch")
		}
	}

	resp, body := doReq(t, "GET", ts.URL+"/api/ui/registry", "", nil, nil)
	etag := resp.Header.Get("ETag")
	if etag == "" || !strings.HasPrefix(etag, `W/"`) {
		t.Fatalf("missing weak ETag: %q", etag)
	}
	resp304, b304 := doReq(t, "GET", ts.URL+"/api/ui/registry", "", nil, map[string]string{"If-None-Match": etag})
	if resp304.StatusCode != 304 || len(b304) != 0 {
		t.Fatalf("expected 304 empty, got %d len=%d", resp304.StatusCode, len(b304))
	}
	if resp304.Header.Get("ETag") != etag {
		t.Fatalf("304 ETag mismatch: %q", resp304.Header.Get("ETag"))
	}
	_ = body
}
