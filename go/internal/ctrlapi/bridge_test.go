package ctrlapi

import (
	"compress/gzip"
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync"
	"testing"
)

type seenReq struct {
	Method string
	Path   string
	Query  string
	Host   string
	Header http.Header
	Body   []byte
}

func TestRouteTable45(t *testing.T) {
	rt := RouteTable()
	if len(rt) != 45 {
		t.Fatalf("route table len = %d, want 45", len(rt))
	}
	bridge, native := 0, 0
	seen := map[string]bool{}
	for _, r := range rt {
		key := r.Method + " " + r.Path
		if seen[key] {
			t.Fatalf("duplicate route %s", key)
		}
		seen[key] = true
		if r.Kind == RouteBridge {
			bridge++
		} else {
			native++
		}
	}
	if bridge != 16 || native != 29 {
		t.Fatalf("bridge=%d native=%d, want 16/29", bridge, native)
	}
}

func TestBridgeUnconfigured503(t *testing.T) {
	_, ts := newTestServer(t, v1Fixture)
	resp, body := doReq(t, "GET", ts.URL+"/api/ui/overview", "", nil, nil)
	if resp.StatusCode != 503 || !strings.Contains(string(body), "数据面未配置（OLMR_DATA_PLANE_URL）") {
		t.Fatalf("unconfigured: %d %s", resp.StatusCode, body)
	}
}

func TestBridgeUnreachable503(t *testing.T) {
	srv, ts := newTestServer(t, v1Fixture)
	u, _ := url.Parse("http://127.0.0.1:1")
	srv.DataPlane = u
	resp, body := doReq(t, "GET", ts.URL+"/api/ui/overview", "", nil, nil)
	if resp.StatusCode != 503 || !strings.Contains(string(body), "数据面不可达:") {
		t.Fatalf("unreachable: %d %s", resp.StatusCode, body)
	}
}

func TestBridgeAll16Routes(t *testing.T) {
	var mu sync.Mutex
	var seen []seenReq
	fake := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		b, _ := io.ReadAll(r.Body)
		mu.Lock()
		seen = append(seen, seenReq{r.Method, r.URL.Path, r.URL.RawQuery, r.Host, r.Header.Clone(), b})
		mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte(`{"proxied":true}`))
	}))
	defer fake.Close()
	u, _ := url.Parse(fake.URL)
	srv, ts := newTestServer(t, v1Fixture, func(s *Server) { s.DataPlane = u })
	_ = srv

	var bridgeRoutes []Route
	for _, r := range RouteTable() {
		if r.Kind == RouteBridge {
			bridgeRoutes = append(bridgeRoutes, r)
		}
	}
	for i, r := range bridgeRoutes {
		var body []byte
		if r.Method == "POST" {
			body = []byte(`{"n":` + string(rune('0'+i%10)) + `}`)
		}
		resp, respBody := doReq(t, r.Method, ts.URL+r.Path+"?q=7", "application/json", body, map[string]string{"X-Session-ID": "sess-123"})
		if resp.StatusCode != 200 || !strings.Contains(string(respBody), `"proxied":true`) {
			t.Fatalf("%s %s: %d %s", r.Method, r.Path, resp.StatusCode, respBody)
		}
	}
	mu.Lock()
	defer mu.Unlock()
	if len(seen) != 16 {
		t.Fatalf("data plane saw %d requests, want 16", len(seen))
	}
	for i, s := range seen {
		r := bridgeRoutes[i]
		if s.Method != r.Method || s.Path != r.Path || s.Query != "q=7" {
			t.Fatalf("seen[%d] = %s %s?%s, want %s %s?q=7", i, s.Method, s.Path, s.Query, r.Method, r.Path)
		}
		if s.Header.Get("X-Session-ID") != "sess-123" {
			t.Fatalf("X-Session-ID lost for %s %s", r.Method, r.Path)
		}
		if s.Host != u.Host {
			t.Fatalf("Host = %q, want %q (rewrite)", s.Host, u.Host)
		}
		if r.Method == "POST" && len(s.Body) == 0 {
			t.Fatalf("POST body dropped for %s", r.Path)
		}
	}
}

func TestBridgePassthroughStatusHeadersGzip(t *testing.T) {
	var gzPayload bytes.Buffer
	zw := gzip.NewWriter(&gzPayload)
	_, _ = zw.Write([]byte(`{"compressed":"from upstream"}`))
	_ = zw.Close()
	rawGz := gzPayload.Bytes()

	fake := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("Content-Encoding", "gzip")
		w.Header().Set("X-Upstream", "yes")
		w.WriteHeader(http.StatusTeapot)
		_, _ = w.Write(rawGz)
	}))
	defer fake.Close()
	u, _ := url.Parse(fake.URL)
	_, ts := newTestServer(t, v1Fixture, func(s *Server) { s.DataPlane = u })

	// Use a raw client so Go does not auto-decompress the gzip body.
	req, _ := http.NewRequest("GET", ts.URL+"/api/ui/overview", nil)
	req.Header.Set("Accept-Encoding", "identity")
	tr := &http.Transport{DisableCompression: true}
	client := &http.Client{Transport: tr}
	resp, err := client.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	got, _ := io.ReadAll(resp.Body)
	if resp.StatusCode != http.StatusTeapot {
		t.Fatalf("status = %d", resp.StatusCode)
	}
	if !bytes.Equal(got, rawGz) {
		t.Fatalf("gzip body not passed verbatim (len got=%d want=%d)", len(got), len(rawGz))
	}
	if resp.Header.Get("Content-Encoding") != "gzip" || resp.Header.Get("X-Upstream") != "yes" {
		t.Fatalf("headers lost: %v", resp.Header)
	}
}

func TestActionForwardedToDataPlane(t *testing.T) {
	var got seenReq
	fake := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		b, _ := io.ReadAll(r.Body)
		got = seenReq{r.Method, r.URL.Path, r.URL.RawQuery, r.Host, r.Header.Clone(), b}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"ok":true}`))
	}))
	defer fake.Close()
	u, _ := url.Parse(fake.URL)
	_, ts := newTestServer(t, v1Fixture, func(s *Server) { s.DataPlane = u })
	payload := `{"action":"clear-sessions"}`
	resp, body := postJSON(t, ts.URL+"/api/ui/action", payload)
	if resp.StatusCode != 200 || !strings.Contains(string(body), `"ok":true`) {
		t.Fatalf("forwarded action: %d %s", resp.StatusCode, body)
	}
	if got.Method != "POST" || got.Path != "/api/ui/action" || string(got.Body) != payload {
		t.Fatalf("data plane got %+v", got)
	}
	if got.Host != u.Host {
		t.Fatalf("host not rewritten: %q", got.Host)
	}
}

func TestDataPlaneWithBasePath(t *testing.T) {
	var gotPath string
	fake := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotPath = r.URL.Path
		_ = json.NewEncoder(w).Encode(map[string]any{"ok": true})
	}))
	defer fake.Close()
	u, _ := url.Parse(fake.URL + "/base/")
	_, ts := newTestServer(t, v1Fixture, func(s *Server) { s.DataPlane = u })
	resp, _ := doReq(t, "GET", ts.URL+"/api/ui/metrics", "", nil, nil)
	if resp.StatusCode != 200 {
		t.Fatalf("status = %d", resp.StatusCode)
	}
	if gotPath != "/base/api/ui/metrics" {
		t.Fatalf("target path = %q", gotPath)
	}
}
