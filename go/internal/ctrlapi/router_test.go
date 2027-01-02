package ctrlapi

import (
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"testing"
)

type contractRoute struct {
	Method string `json:"method"`
	Path   string `json:"path"`
}

func TestRouteTableMatchesContracts(t *testing.T) {
	raw, err := os.ReadFile(filepath.Join("..", "..", "..", "contracts", "routes.json"))
	if err != nil {
		t.Fatalf("read contracts/routes.json: %v", err)
	}
	var doc struct {
		Routes []contractRoute `json:"routes"`
	}
	if err := json.Unmarshal(raw, &doc); err != nil {
		t.Fatalf("parse routes.json: %v", err)
	}
	want := map[string]bool{}
	for _, r := range doc.Routes {
		if len(r.Path) >= 8 && r.Path[:8] == "/api/ui/" {
			want[r.Method+" "+r.Path] = true
		}
	}
	if len(want) != 45 {
		t.Fatalf("contracts /api/ui routes = %d, want 45", len(want))
	}
	got := map[string]bool{}
	for _, r := range RouteTable() {
		got[r.Method+" "+r.Path] = true
	}
	if len(got) != len(want) {
		t.Fatalf("RouteTable size=%d contracts=%d", len(got), len(want))
	}
	var missing, extra []string
	for k := range want {
		if !got[k] {
			missing = append(missing, k)
		}
	}
	for k := range got {
		if !want[k] {
			extra = append(extra, k)
		}
	}
	sort.Strings(missing)
	sort.Strings(extra)
	if len(missing) > 0 || len(extra) > 0 {
		t.Fatalf("route mismatch missing=%v extra=%v", missing, extra)
	}
}

func TestT3RoutesHaveHandlers(t *testing.T) {
	t3 := []contractRoute{
		{"GET", "/api/ui/providers"},
		{"POST", "/api/ui/providers"},
		{"GET", "/api/ui/keys"},
		{"POST", "/api/ui/keys"},
		{"GET", "/api/ui/check-key"},
		{"GET", "/api/ui/teams"},
		{"POST", "/api/ui/teams"},
		{"GET", "/api/ui/rules"},
		{"POST", "/api/ui/rules"},
		{"POST", "/api/ui/policy"},
		{"GET", "/api/ui/plugins"},
		{"POST", "/api/ui/plugins"},
		{"GET", "/api/ui/gp/propose"},
		{"POST", "/api/ui/gp/apply"},
		{"POST", "/api/ui/gp/refresh"},
	}
	_, ts := newTestServer(t, v2Fixture)
	for _, r := range t3 {
		url := ts.URL + r.Path
		var resp *httpResponse
		if r.Method == "GET" {
			resp = doGet(t, url)
		} else {
			resp = doPost(t, url)
		}
		if resp.status == 501 {
			t.Fatalf("%s %s still returns 501", r.Method, r.Path)
		}
	}
}

type httpResponse struct {
	status int
	body   []byte
}

func doGet(t *testing.T, url string) *httpResponse {
	t.Helper()
	resp, body := doReq(t, "GET", url, "", nil, nil)
	return &httpResponse{status: resp.StatusCode, body: body}
}

func doPost(t *testing.T, url string) *httpResponse {
	t.Helper()
	resp, body := postJSON(t, url, `{}`)
	return &httpResponse{status: resp.StatusCode, body: body}
}

// TestAllNativeHandlersWired asserts every RouteNative entry resolves to a real
// handler (not the 501 placeholder); 29 native + 16 bridge = 45.
func TestAllNativeHandlersWired(t *testing.T) {
	srv, _ := newTestServer(t, v2Fixture)
	native, bridge := 0, 0
	ph := reflect.ValueOf(notImplementedHandler).Pointer()
	for _, rt := range RouteTable() {
		if rt.Kind == RouteBridge {
			bridge++
			continue
		}
		native++
		h := srv.nativeHandler(rt.Method, rt.Path)
		if h == nil {
			t.Fatalf("%s %s: nil handler", rt.Method, rt.Path)
		}
		if reflect.ValueOf(h).Pointer() == ph {
			t.Fatalf("%s %s: still placeholder", rt.Method, rt.Path)
		}
	}
	if native != 29 || bridge != 16 {
		t.Fatalf("native=%d bridge=%d, want 29/16", native, bridge)
	}
}
