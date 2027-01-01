package ipcheck

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

const echoPayload = `{"ip":"203.0.113.7","country_name":"United States","region":"California","org":"AS15169 Google LLC"}`

const ipsbPayload = `{"ip":"198.51.100.23","country":"Japan","country_code":"JP","region":"Tokyo","asn":4713,"asn_organization":"NTT Communications Corporation"}`

func fakeJSONServer(t *testing.T, routes map[string]struct {
	status  int
	payload string
	delay   time.Duration
}) (*httptest.Server, *[]string, *sync.Mutex) {
	t.Helper()
	var mu sync.Mutex
	calls := []string{}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		calls = append(calls, r.URL.Path)
		mu.Unlock()
		route, ok := routes[r.URL.Path]
		if !ok {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		if route.delay > 0 {
			time.Sleep(route.delay)
		}
		if route.status != 0 {
			w.WriteHeader(route.status)
		}
		_, _ = w.Write([]byte(route.payload))
	}))
	t.Cleanup(server.Close)
	return server, &calls, &mu
}

func TestCheckBindingRoutesThroughListenerPort(t *testing.T) {
	var mu sync.Mutex
	var requestedHosts []string
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		requestedHosts = append(requestedHosts, r.URL.String())
		mu.Unlock()
		_, _ = w.Write([]byte(echoPayload))
	}))
	defer proxy.Close()

	checker := NewIpChecker(nil, map[string]any{"muse": map[string]any{"node": ""}, "hy3": map[string]any{"node": ""}}, CheckerOptions{
		URL: "http://ipapi.example/json/",
		ProxyURL: func(port int) string {
			mu.Lock()
			requestedHosts = append(requestedHosts, "port="+strconv.Itoa(port))
			mu.Unlock()
			return proxy.URL
		},
		Order: []string{"muse", "hy3"},
	})
	if port, ok := checker.ListenerPort("muse"); !ok || port != 7891 {
		t.Fatalf("muse port = %d, %v", port, ok)
	}
	if port, ok := checker.ListenerPort("hy3"); !ok || port != 7892 {
		t.Fatalf("hy3 port = %d, %v", port, ok)
	}
	if _, ok := checker.ListenerPort("nope"); ok {
		t.Fatalf("unknown binding should have no port")
	}
	result := checker.CheckBinding(context.Background(), "muse")
	if result["ip"] != "203.0.113.7" {
		t.Fatalf("unexpected result: %v", result)
	}
	if result["country"] != "United States" || result["region"] != "California" || result["isp"] != "AS15169 Google LLC" {
		t.Fatalf("unexpected parsed fields: %v", result)
	}
	if _, ok := result["latency_ms"].(int); !ok {
		t.Fatalf("latency_ms is not int: %T", result["latency_ms"])
	}
	mu.Lock()
	defer mu.Unlock()
	joined := strings.Join(requestedHosts, "|")
	if !strings.Contains(joined, "port=7891") || !strings.Contains(joined, "http://ipapi.example/json/") {
		t.Fatalf("request did not go through listener proxy: %s", joined)
	}
}

func TestCheckBindingUnknownBindingErrorNoRequest(t *testing.T) {
	var calls int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		atomic.AddInt32(&calls, 1)
		_, _ = w.Write([]byte(echoPayload))
	}))
	defer server.Close()
	checker := NewIpChecker(nil, map[string]any{"muse": map[string]any{}}, CheckerOptions{
		URL: server.URL, HTTPClient: server.Client(),
	})
	result := checker.CheckBinding(context.Background(), "nope")
	if _, ok := result["error"]; !ok {
		t.Fatalf("expected error result: %v", result)
	}
	if atomic.LoadInt32(&calls) != 0 {
		t.Fatalf("no request expected for unknown binding")
	}
}

func TestCheckBindingCacheTTLAndFailureTTL(t *testing.T) {
	var calls int32
	var fail atomic.Bool
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		atomic.AddInt32(&calls, 1)
		if fail.Load() {
			w.WriteHeader(http.StatusInternalServerError)
			return
		}
		_, _ = w.Write([]byte(echoPayload))
	}))
	defer server.Close()

	checker := NewIpChecker(nil, map[string]any{"muse": map[string]any{}}, CheckerOptions{
		URL: server.URL, HTTPClient: server.Client(), TTL: 0.05, FailTTL: 0.05,
	})
	first := checker.CheckBinding(context.Background(), "muse")
	if first["ip"] != "203.0.113.7" {
		t.Fatalf("first result: %v", first)
	}
	checker.CheckBinding(context.Background(), "muse")
	if atomic.LoadInt32(&calls) != 1 {
		t.Fatalf("expected cache hit, calls=%d", calls)
	}
	time.Sleep(80 * time.Millisecond)
	checker.CheckBinding(context.Background(), "muse")
	if atomic.LoadInt32(&calls) != 2 {
		t.Fatalf("expected recheck after ttl, calls=%d", calls)
	}

	fail.Store(true)
	// Fresh checker for failure TTL behaviour.
	atomic.StoreInt32(&calls, 0)
	failChecker := NewIpChecker(nil, map[string]any{"muse": map[string]any{}}, CheckerOptions{
		URL: server.URL, HTTPClient: server.Client(), TTL: 0.05, FailTTL: 0.05,
	})
	result := failChecker.CheckBinding(context.Background(), "muse")
	if _, ok := result["error"]; !ok {
		t.Fatalf("expected error, got %v", result)
	}
	failChecker.CheckBinding(context.Background(), "muse")
	if atomic.LoadInt32(&calls) != 1 {
		t.Fatalf("expected failure cache hit, calls=%d", calls)
	}
	time.Sleep(80 * time.Millisecond)
	failChecker.CheckBinding(context.Background(), "muse")
	if atomic.LoadInt32(&calls) != 2 {
		t.Fatalf("expected failure recheck, calls=%d", calls)
	}
}

func TestCheckBindingTimeoutReturnsError(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		time.Sleep(150 * time.Millisecond)
		_, _ = w.Write([]byte(echoPayload))
	}))
	defer server.Close()
	client := &http.Client{Timeout: 20 * time.Millisecond}
	checker := NewIpChecker(nil, map[string]any{"muse": map[string]any{}}, CheckerOptions{
		URL: server.URL, HTTPClient: client,
	})
	result := checker.CheckBinding(context.Background(), "muse")
	if result["error"] != "timeout" {
		t.Fatalf("expected timeout error, got %v", result)
	}
}

func TestCheckBindingHTTPErrorReturnsError(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
	}))
	defer server.Close()
	checker := NewIpChecker(nil, map[string]any{"muse": map[string]any{}}, CheckerOptions{
		URL: server.URL, HTTPClient: server.Client(),
	})
	result := checker.CheckBinding(context.Background(), "muse")
	if _, ok := result["error"]; !ok {
		t.Fatalf("expected error result, got %v", result)
	}
	if !strings.Contains(result["error"].(string), "echo status 500") {
		t.Fatalf("unexpected error text: %v", result["error"])
	}
}

func TestCheckAllSkipsDirectAndChecksAllBindings(t *testing.T) {
	var calls int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		atomic.AddInt32(&calls, 1)
		_, _ = w.Write([]byte(echoPayload))
	}))
	defer server.Close()
	checker := NewIpChecker(nil, map[string]any{
		"muse": map[string]any{}, "hy3": map[string]any{}, "direct": map[string]any{},
	}, CheckerOptions{URL: server.URL, HTTPClient: server.Client(), Order: []string{"muse", "hy3", "direct"}})
	results := checker.CheckAll(context.Background())
	if len(results) != 2 {
		t.Fatalf("expected 2 results (direct skipped), got %v", results)
	}
	if results["muse"]["ip"] != "203.0.113.7" || results["hy3"]["ip"] != "203.0.113.7" {
		t.Fatalf("unexpected results: %v", results)
	}
	if atomic.LoadInt32(&calls) != 2 {
		t.Fatalf("expected 2 calls, got %d", calls)
	}
	snapshot := checker.Snapshot()
	if len(snapshot) != 2 {
		t.Fatalf("snapshot should include both bindings: %v", snapshot)
	}
}

func TestCheckBindingEnhancedFields(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(echoPayload))
	}))
	defer server.Close()
	checker := NewIpChecker(nil, map[string]any{"muse": map[string]any{}}, CheckerOptions{
		URL: server.URL, HTTPClient: server.Client(),
	})
	result := checker.CheckBinding(context.Background(), "muse")
	if result["org"] != "AS15169 Google LLC" {
		t.Fatalf("org = %v", result["org"])
	}
	if result["country_code"] != nil || result["asn"] != nil {
		t.Fatalf("expected nil country_code/asn, got %v %v", result["country_code"], result["asn"])
	}
}

func TestCheckIPPrimarySuccessNormalized(t *testing.T) {
	server, calls, mu := fakeJSONServer(t, map[string]struct {
		status  int
		payload string
		delay   time.Duration
	}{"/geoip": {payload: ipsbPayload}})
	primary := server.URL + "/geoip"
	result, err := CheckIP(context.Background(), CheckIPOptions{
		PrimaryURL: primary,
		Cache:      NewCheckIPCache(),
	})
	if err != nil {
		t.Fatalf("CheckIP: %v", err)
	}
	if result["ip"] != "198.51.100.23" || result["country"] != "Japan" || result["country_code"] != "JP" || result["region"] != "Tokyo" {
		t.Fatalf("unexpected result: %v", result)
	}
	if result["org"] != "NTT Communications Corporation" || result["isp"] != "NTT Communications Corporation" {
		t.Fatalf("unexpected org/isp: %v %v", result["org"], result["isp"])
	}
	mu.Lock()
	defer mu.Unlock()
	if len(*calls) != 1 || (*calls)[0] != "/geoip" {
		t.Fatalf("expected only primary call, got %v", *calls)
	}
}

func TestCheckIPPrimaryFallsBack(t *testing.T) {
	server, calls, mu := fakeJSONServer(t, map[string]struct {
		status  int
		payload string
		delay   time.Duration
	}{"/geoip": {status: 503}, "/json": {payload: echoPayload}})
	primary := server.URL + "/geoip"
	fallback := server.URL + "/json"
	result, err := CheckIP(context.Background(), CheckIPOptions{
		PrimaryURL: primary, FallbackURL: &fallback, Cache: NewCheckIPCache(),
	})
	if err != nil {
		t.Fatalf("CheckIP: %v", err)
	}
	if result["ip"] != "203.0.113.7" || result["country"] != "United States" || result["country_code"] != nil {
		t.Fatalf("unexpected result: %v", result)
	}
	if result["org"] != "AS15169 Google LLC" || result["isp"] != "AS15169 Google LLC" {
		t.Fatalf("unexpected org/isp: %v %v", result["org"], result["isp"])
	}
	mu.Lock()
	defer mu.Unlock()
	if len(*calls) != 2 || (*calls)[0] != "/geoip" || (*calls)[1] != "/json" {
		t.Fatalf("expected primary then fallback, got %v", *calls)
	}
}

func TestCheckIPBothFailRaisesAndNotCached(t *testing.T) {
	server, calls, mu := fakeJSONServer(t, map[string]struct {
		status  int
		payload string
		delay   time.Duration
	}{"/geoip": {status: 500}, "/json": {status: 502}})
	primary := server.URL + "/geoip"
	fallback := server.URL + "/json"
	cache := NewCheckIPCache()
	for i := 0; i < 2; i++ {
		_, err := CheckIP(context.Background(), CheckIPOptions{
			PrimaryURL: primary, FallbackURL: &fallback, Cache: cache,
		})
		if err == nil {
			t.Fatalf("expected error")
		}
		var ipErr *IPCheckError
		if !asIPCheckError(err, &ipErr) {
			t.Fatalf("expected *IPCheckError, got %T", err)
		}
		if !strings.Contains(err.Error(), "geoip status 500") || !strings.Contains(err.Error(), "geoip status 502") {
			t.Fatalf("unexpected message: %v", err)
		}
	}
	mu.Lock()
	defer mu.Unlock()
	if len(*calls) != 4 {
		t.Fatalf("failures must not be cached; calls=%d", len(*calls))
	}
}

func asIPCheckError(err error, target **IPCheckError) bool {
	value, ok := err.(*IPCheckError)
	if ok {
		*target = value
	}
	return ok
}

func TestCheckIPNoFallbackWhenDisabled(t *testing.T) {
	server, calls, mu := fakeJSONServer(t, map[string]struct {
		status  int
		payload string
		delay   time.Duration
	}{"/geoip": {status: 404}})
	disabled := ""
	_, err := CheckIP(context.Background(), CheckIPOptions{
		PrimaryURL: server.URL + "/geoip", FallbackURL: &disabled, Cache: NewCheckIPCache(),
	})
	if err == nil {
		t.Fatalf("expected error")
	}
	mu.Lock()
	defer mu.Unlock()
	if len(*calls) != 1 {
		t.Fatalf("expected only primary call, got %v", *calls)
	}
}

func TestNormalizeGeoIPMissingFieldsNil(t *testing.T) {
	empty := NormalizeGeoIP(map[string]any{})
	for _, key := range []string{"ip", "country", "country_code", "region", "asn", "org", "isp"} {
		if empty[key] != nil {
			t.Fatalf("expected %s nil, got %v", key, empty[key])
		}
	}
	result := NormalizeGeoIP(map[string]any{"ip": "1.2.3.4", "country_name": "X", "asn": "AS1", "org": "AS1 Org"})
	if result["country"] != "X" || result["org"] != "AS1 Org" || result["isp"] != "AS1 Org" {
		t.Fatalf("unexpected normalized: %v", result)
	}
	// Non-map input behaves like empty.
	nonMap := NormalizeGeoIP("garbage")
	if nonMap["ip"] != nil {
		t.Fatalf("non-map input should yield nil fields: %v", nonMap)
	}
}

func TestCheckIPCacheTTLAndClock(t *testing.T) {
	server, calls, mu := fakeJSONServer(t, map[string]struct {
		status  int
		payload string
		delay   time.Duration
	}{"/geoip": {payload: ipsbPayload}})
	now := 100.0
	clock := func() float64 { return now }
	cache := NewCheckIPCache()
	opts := CheckIPOptions{PrimaryURL: server.URL + "/geoip", Cache: cache, Clock: clock, TTL: 600}
	if _, err := CheckIP(context.Background(), opts); err != nil {
		t.Fatalf("CheckIP: %v", err)
	}
	now = 699
	if _, err := CheckIP(context.Background(), opts); err != nil {
		t.Fatalf("CheckIP: %v", err)
	}
	now = 701
	result, err := CheckIP(context.Background(), opts)
	if err != nil {
		t.Fatalf("CheckIP: %v", err)
	}
	if result["ip"] != "198.51.100.23" {
		t.Fatalf("unexpected result: %v", result)
	}
	mu.Lock()
	defer mu.Unlock()
	if len(*calls) != 2 {
		t.Fatalf("expected 2 calls (cache hit then expiry), got %d", len(*calls))
	}
}

func TestCheckIPCacheKeyIncludesTTL(t *testing.T) {
	server, calls, mu := fakeJSONServer(t, map[string]struct {
		status  int
		payload string
		delay   time.Duration
	}{"/geoip": {payload: ipsbPayload}})
	cache := NewCheckIPCache()
	if _, err := CheckIP(context.Background(), CheckIPOptions{PrimaryURL: server.URL + "/geoip", Cache: cache, TTL: 600}); err != nil {
		t.Fatalf("CheckIP: %v", err)
	}
	if _, err := CheckIP(context.Background(), CheckIPOptions{PrimaryURL: server.URL + "/geoip", Cache: cache, TTL: 120}); err != nil {
		t.Fatalf("CheckIP: %v", err)
	}
	mu.Lock()
	defer mu.Unlock()
	if len(*calls) != 2 {
		t.Fatalf("different ttl must not share cache; calls=%d", len(*calls))
	}
}

func TestCheckIPInflightDedup(t *testing.T) {
	server, calls, mu := fakeJSONServer(t, map[string]struct {
		status  int
		payload string
		delay   time.Duration
	}{"/geoip": {payload: ipsbPayload, delay: 60 * time.Millisecond}})
	cache := NewCheckIPCache()
	var wait sync.WaitGroup
	results := make([]map[string]any, 5)
	for i := 0; i < 5; i++ {
		i := i
		wait.Add(1)
		go func() {
			defer wait.Done()
			result, err := CheckIP(context.Background(), CheckIPOptions{
				PrimaryURL: server.URL + "/geoip", Cache: cache, TTL: 600,
			})
			if err != nil {
				t.Errorf("CheckIP: %v", err)
				return
			}
			results[i] = result
		}()
	}
	wait.Wait()
	for _, result := range results {
		if result["ip"] != "198.51.100.23" {
			t.Fatalf("unexpected result: %v", result)
		}
	}
	mu.Lock()
	defer mu.Unlock()
	if len(*calls) != 1 {
		t.Fatalf("expected single in-flight fetch, got %d", len(*calls))
	}
}

func TestRedactIP(t *testing.T) {
	if got := RedactIP("1.2.3.4"); got != "1.2.x.x" || got == "1.2.3.4" {
		t.Fatalf("RedactIP(1.2.3.4) = %q", got)
	}
	if got := RedactIP("2001:db8:85a3:0:0:8a2e:370:7334"); got != "2001:db8:85a3:…" {
		t.Fatalf("RedactIP(ipv6) = %q", got)
	}
	if got := RedactIP(""); got != "<none>" {
		t.Fatalf("RedactIP(empty) = %q", got)
	}
	if got := RedactIP(nil); got != "<none>" {
		t.Fatalf("RedactIP(nil) = %q", got)
	}
	if got := RedactIP("weird"); got != "<redacted>" {
		t.Fatalf("RedactIP(weird) = %q", got)
	}
}
